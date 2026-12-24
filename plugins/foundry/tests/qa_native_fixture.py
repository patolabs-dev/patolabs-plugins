"""Bounded synthetic adapters for the PLP-434 native coordinator qualification."""
from __future__ import annotations

import json
import hashlib
import threading
import secrets
import time
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from foundry import campaign_runtime as runtime, issue, routing, write
from foundry.campaign_coordinator import (
    CampaignCoordinator, CampaignSpec, CampaignStore, ImplementationProposal,
    _digest,
)
from foundry.command_worker import ExecutionAuthorization, RevalidationObservation, _binding_digest
from foundry.devhub_commands import CommandLease, DevHubCommand
from foundry.devhub_recipe_consent import DevHubConsentPort
from foundry.models import (
    Check, EpicClosureChild, EpicClosureOutcome, EpicClosureReceipt, Issue, Link, Project,
)
from foundry.qa_promotion import (
    QAPromotionFixture, SyntheticQAMergeChild,
)
from test_campaign_runtime import FakeEscalationStore, FakeRouting

HEAD, BASE, RESULT = "a" * 40, "d" * 40, "b" * 40
DIFF = b"synthetic immutable native QA diff\n"
BODY = "## Acceptance criteria\n- [x] synthetic child evidence\n"
PARENT_BODY = "## Acceptance criteria\n- [ ] synthetic child evidence\n"


def children(packet):
    return packet.get("children", [{"issue": packet["issue"], "pr": packet["pr"], "merge_facts": packet["merge_facts"]}])


def parent_body(packet):
    return PARENT_BODY if "children" not in packet else "## Acceptance criteria\n" + "".join(
        f"- [ ] synthetic evidence for {child['issue']}\n" for child in children(packet))


def child_diff(packet, child):
    return DIFF if "children" not in packet else (f"synthetic immutable native QA diff {child['issue']}\n").encode()


def command_from_packet(packet):
    values = dict(packet["native_command"])
    values["lease"] = CommandLease(**values["lease"]) if values["lease"] else None
    return DevHubCommand(**values)


def spec_for(command, child, expires):
    return CampaignSpec(
        campaign_id=command.id, command_id=command.id, project=command.project,
        epic_id=command.epic_id, preview_id=command.preview_id, approval_id=command.approval_id,
        planning_version_id=command.planning_version_id, preview_digest=command.preview_digest,
        snapshot_digest=command.snapshot_digest, policy_digest=command.policy_digest,
        waves=tuple((item,) for item in child) if isinstance(child, list) else ((child,),), dependencies=(), max_concurrency=command.max_concurrency,
        budget_cents=command.max_cost_cents, expires_at=expires, scheduled_for=None,
        minimum_tier="frontier", max_attempts_per_issue=3, blockers=(),
    )


class SyntheticTracker:
    isolated_qa = True
    name = "devhub"
    requires_mutation_binding = False
    acceptance_sync_supported = True
    epic_closure_supported = True

    def __init__(self, packet):
        self.packet = packet
        self.path = Path(packet["state_dir"]) / "synthetic-tracker.json"
        self.project = Project(packet["project"], "fixture-project")
        if self.path.exists():
            value = json.loads(self.path.read_text())
            parent = value["parent"]
            parent["links"] = [Link(**item) for item in parent["links"]]
            self.parent = Issue(**parent)
            self.children = {key: Issue(**item) for key, item in value.get("children", {packet["issue"]: value["child"]}).items()}
            self.closure = value["closure"]
        else:
            self.parent = Issue(packet["epic"], "Synthetic epic", state="in-progress", type="Epic",
                version=1, ac_done=0, ac_total=len(children(packet)), body=parent_body(packet),
                links=[Link("parent-of", "inward", child["issue"]) for child in children(packet)])
            self.children = {child["issue"]: Issue(child["issue"], "Synthetic child", state="review", type="Task",
                version=1, ac_done=1, ac_total=1, body=BODY, pr_url=child["pr"]["url"]) for child in children(packet)}
            self.closure = None
            self.save()

    @property
    def child(self):
        return self.children[self.packet["issue"]]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"parent": asdict(self.parent), "child": asdict(self.child),
                                         "children": {key: asdict(value) for key, value in self.children.items()}, "closure": self.closure}))

    def get_issue(self, name):
        assert name in {self.parent.id, *self.children}
        return replace(self.parent if name == self.parent.id else self.children[name])

    def resolve_project(self, _repo):
        return self.project

    def validate_issue_binding(self, project, *names):
        assert project == self.project and set(names) <= {self.parent.id, *self.children}

    def set_state(self, name, state, **_kwargs):
        assert name in self.children
        self.children[name].state = state
        self.save()

    def sync_acceptance_body(self, name, before, after, _proof, **_kwargs):
        assert name == self.parent.id and before == self.parent.body
        self.parent.body, self.parent.ac_done = after, len(self.children)
        self.parent.version += 1
        self.save()
        return True

    def close_epic(self, project, receipt):
        self.validate_issue_binding(project, receipt.parent_id)
        assert all(child.state == "done" for child in self.children.values()) and self.parent.version == receipt.parent_version
        self.parent.state, self.parent.version = "done", self.parent.version + 1
        result = EpicClosureOutcome(receipt, self.parent.version, "audit:synthetic:close")
        self.closure = asdict(result)
        self.save()
        return result

    def get_epic_closure(self, project, parent):
        self.validate_issue_binding(project, parent)
        if self.closure is None:
            return None
        value = dict(self.closure)
        receipt = dict(value.pop("receipt"))
        receipt["children"] = tuple(EpicClosureChild(**child) for child in receipt["children"])
        receipt["dependencies"] = tuple(receipt["dependencies"])
        receipt["accepted_overrides"] = tuple(receipt["accepted_overrides"])
        return EpicClosureOutcome(EpicClosureReceipt(**receipt), **{**value, "replayed": True})

    def preflight_issue_operation(self, _operation):
        pass

    def preflight_merge_effect(self):
        assert any(child.state == "review" for child in self.children.values())


class SyntheticCodehost:
    isolated_qa = True
    name = "github"

    def __init__(self, packet):
        self.packet = packet
        self.selection = threading.local()
        self.all_children = {child["issue"]:child for child in children(packet)}

    def select(self, issue_id):
        self.selection.issue = issue_id

    @property
    def current(self):
        return self.all_children[getattr(self.selection,"issue",self.packet["issue"])]

    @property
    def path(self):
        return Path(self.current["merge_facts"])

    @property
    def pr(self):
        child = self.current
        return SimpleNamespace(number=child["pr"]["number"], url=child["pr"]["url"],
            sha=child["pr"]["head_sha"], base_sha=child["pr"]["base_sha"], head="feat/" + child["issue"].lower(), base="main",
            state="open", merged=False, merge_sha=None)

    def resolve_repo(self, *_args):
        return self.packet["pr"]["repository"]

    def get_pr(self, repo, number):
        assert repo == self.resolve_repo()
        pr = self.pr
        if (self.packet.get("native_worker") and self.path.exists()
                and self.current["issue"] == self.packet["issue"] and number == pr.number + 100000):
            pr.number = number
            pr.url = pr.url.rsplit("/", 1)[0] + "/" + str(number)
            return replace_namespace(pr)
        assert number == pr.number
        if self.path.exists():
            facts = json.loads(self.path.read_text())
            mode = self.packet.get("mode")
            marker = Path(self.packet["state_dir"]) / ("codehost-observation-" + str(mode))
            if self.packet.get("native_worker") and mode in {"stale_open", "stale_open_sha", "missing_result", "read_unavailable", "post_dispatch_mixed"} and not marker.exists():
                marker.write_text("exact original squash visible only after transient codehost GET\n")
                if mode == "read_unavailable":
                    raise OSError("synthetic codehost GET temporarily unavailable")
                if mode == "post_dispatch_mixed":
                    pr.merged, pr.merge_sha, pr.state = True, "9" * 40, "open"
                    return replace_namespace(pr)
                if mode in {"stale_open", "stale_open_sha"}:
                    pr.merged, pr.state = False, "open"
                    pr.merge_sha = "9" * 40 if mode == "stale_open_sha" else None
                    return replace_namespace(pr)
                pr.merged, pr.merge_sha, pr.state = True, None, "closed"
                return replace_namespace(pr)
            pr.merged, pr.merge_sha, pr.state = True, facts["merge_commit_sha"], "closed"
        return replace_namespace(pr)

    def list_prs(self, repo, branch):
        assert branch == self.pr.head
        result = [self.get_pr(repo, self.pr.number)]
        if (self.packet.get("native_worker") and self.path.exists()
                and self.current["issue"] == self.packet["issue"]):
            result.append(self.get_pr(repo, self.pr.number + 100000))
        return result

    def check_runs(self, repo, sha):
        assert repo == self.resolve_repo() and sha == self.pr.sha
        return [Check("build", "completed", "success", 1, "completed")]

    def commit_statuses(self, repo, sha):
        assert repo == self.resolve_repo() and sha == self.pr.sha
        return []

    def merge_pr(self, repo, number, *, sha):
        assert not self.path.exists() and sha == self.pr.sha
        packet = self.packet
        child = self.current
        result_sha = RESULT if "children" not in packet else hashlib.sha1(child["issue"].encode()).hexdigest()
        store = CampaignStore(Path(packet["state_dir"]) / "campaigns" / packet["commandId"] / "campaign.sqlite3")
        assert store.issue(packet["commandId"], child["issue"])["merge_dispatch_started"] is True
        spec = store.campaign_spec(packet["commandId"])
        effect, _work = CampaignCoordinator._identity(spec, child["issue"], 1, "merge")
        assert store.effect(packet["commandId"], child["issue"], 1, "merge")[2] == "intent"
        with self.path.open("x") as stream:
            json.dump({"pr": {key: value for key, value in child["pr"].items()
                              if key not in {"review_digest", "ci_digest"}},
                       "merge_commit_sha": result_sha, "merged_at_ms": int(time.time() * 1000),
                       "artifact_id": "sha256:" + "f" * 64, "ticket_ids": [child["issue"]],
                       "coordinator_effect_id": effect, "coordinator_dispatch_started": True}, stream)
        if packet.get("native_worker") and packet["mode"] == "lost_merge":
            # Actual fixture squash exists, but native issue.merge has not yet
            # observed the merge receipt or transitioned the child to done.
            (Path(packet["state_dir"]) / "lost-child-response").write_text(
                "synthetic squash committed; tracker transition not executed\n")
            raise RuntimeError("synthetic squash reply lost before tracker transition")
        return SimpleNamespace(merged=True, sha=result_sha, head=self.pr.head)

    def delete_branch(self, repo, branch):
        assert repo == self.resolve_repo() and branch == self.pr.head


def replace_namespace(value):
    return SimpleNamespace(**vars(value))


def prepare_native_fixture(packet, monkeypatch):
    """Inject data sources, retaining native gates, bridge and durable stores."""
    root = (Path(packet["state_dir"]) / "synthetic-checkout").resolve()
    root.mkdir(parents=True, exist_ok=True)
    tracker, host = SyntheticTracker(packet), SyntheticCodehost(packet)
    monkeypatch.setattr(runtime, "_load_claude_policy", lambda *_a, **_kw: FakeRouting())
    monkeypatch.setattr(runtime.foundry, "tracker", lambda **_: tracker)
    def no_configured_codehost(**_kwargs):
        raise AssertionError("configured codehost reached by synthetic QA")
    monkeypatch.setattr(runtime.foundry, "codehost", no_configured_codehost)
    for module in (runtime, issue, routing):
        monkeypatch.setattr(module, "git_head", lambda *_a, **_k: host.pr.sha)
        monkeypatch.setattr(module, "git_diff", lambda *_a, **_k: child_diff(packet, host.current))
        if hasattr(module, "repository_identity"):
            monkeypatch.setattr(module, "repository_identity", lambda *_: host.resolve_repo())
    monkeypatch.setattr(issue, "_is_linked_worktree", lambda: True)
    monkeypatch.setattr(routing.registry, "data_dir", lambda: packet["state_dir"])
    proofs = routing.AcceptanceProofStore(host.resolve_repo(), packet["state_dir"])
    for item in children(packet):
        host.select(item["issue"])
        coordinates=dict(issue_id=item["issue"], issue_body=BODY, head=host.pr.sha, diff=child_diff(packet,item), base=host.pr.base_sha)
        try:
            proof = proofs.valid_for_merge(**coordinates)
        except routing.RoutingConfigError:
            ledger = routing.ReviewDeduplicator(host.resolve_repo(), packet["state_dir"])
            claim = ledger.claim_git(routing.review_diff_hash(coordinates["diff"]), coordinates={"root": str(root), "base": host.pr.base_sha},
                                     claim_attempt_token=secrets.token_hex(32))
            assert claim.should_run
            proofs.create(issue_id=item["issue"], issue_body=BODY, reviewer_role="reviewer",
                outcomes=[{**criterion, "verdict": "pass"} for criterion in routing.acceptance_criteria(BODY)],
                quality="mergeable", diff_hash=claim.diff_hash, claim_id=claim.claim_id,
                root=root, base=host.pr.base_sha, state_dir=packet["state_dir"])
            proof = proofs.valid_for_merge(**coordinates)
    host.select(packet["issue"])
    return root, tracker, host, proof


def native_coordinates(packet, monkeypatch):
    _root, _tracker, host, proof = prepare_native_fixture(packet, monkeypatch)
    command = command_from_packet(packet)
    spec = spec_for(command, [item["issue"] for item in children(packet)], packet["expires_at"])
    proofs = routing.AcceptanceProofStore(host.resolve_repo(), packet["state_dir"])
    def per_child(item):
        host.select(item["issue"])
        proof = proofs.valid_for_merge(issue_id=item["issue"], issue_body=BODY, head=host.pr.sha,
            diff=child_diff(packet,item), base=host.pr.base_sha)
        ids = {step: CampaignCoordinator._identity(spec, item["issue"], 1, step)[0]
               for step in ("human-gate", "review", "ci", "merge")}
        gate = write.ci_gate(host, host.resolve_repo(), host.pr.sha, named=True)
        return {"request_id": ids["human-gate"], "binding_digest": spec.binding_digest,
                "campaign_id": command.id, "attempt_id": runtime.CampaignCommandEffectProvider._attempt_id(command, _binding_digest(command)),
                "ci_digest": _digest(write.ci_proof_material(ids["ci"], host.pr.sha, gate, named=True)),
                "review_digest": _digest([ids["review"], proof["proof_id"], "all-ac-pass"]),
                "merge_effect_id": ids["merge"]}
    result = {item["issue"]: per_child(item) for item in children(packet)}
    return result if packet.get("native_worker") else result[packet["issue"]]


def native_provider(packet, monkeypatch, promotion, *, consent_port=None):
    root, tracker, host, _proof = prepare_native_fixture(packet, monkeypatch)
    command = command_from_packet(packet)
    def clock():
        return int(time.time() * 1000)
    criteria = routing.acceptance_criteria(parent_body(packet))
    mapping = tuple((criterion["id"], criterion["digest"], item["issue"]) for criterion,item in zip(criteria,children(packet)))

    class Source:
        now_ms = staticmethod(clock)
        def load(self, _command):
            return SimpleNamespace(
                observation=RevalidationObservation(
                    command_id=command.id, project=command.project, preview_id=command.preview_id,
                    approval_id=command.approval_id, approval_state="approved", epic_id=command.epic_id,
                    epic_version=1, planning_version_id=command.planning_version_id,
                    preview_digest=command.preview_digest, snapshot_digest=command.snapshot_digest,
                    policy_digest=command.policy_digest, preview_expires_at=packet["expires_at"],
                    approval_expires_at=packet["expires_at"], approved_minimum_tier="frontier",
                    current_minimum_tier="frontier", local_max_cost_cents=command.max_cost_cents,
                    local_max_concurrency=command.max_concurrency, budget_remaining_cents=command.max_cost_cents,
                    active_concurrency=0, observed_at=clock(), valid_until=packet["expires_at"],
                    host_available=True, required_gates=frozenset({"tests", "independent-review", "human-test"}),
                    provider_invocation_ceiling_cents=100),
                waves=tuple((item["issue"],) for item in children(packet)), blockers=(), acceptance_mapping=mapping,
                recipe_testers=tuple(packet["recipe_testers"].items()),
                recipe_plan_digest=packet["recipe_plan_digest"], native_plan_digest=packet["native_plan_digest"])

    child = SyntheticQAMergeChild(host, tracker)
    class Primitives(runtime.FoundryPrimitiveRunner):
        def __init__(self, *args, **kwargs):
            # Native parent-journal reconciliation also constructs this factory.
            kwargs.update(qa_promotion=promotion, qa_codehost=host, qa_child=child)
            kwargs.setdefault("devhub_consent", consent_port or DevHubConsentPort(lambda _: None))
            super().__init__(*args, **kwargs)

        def worktree(self, _campaign, child_id):
            host.select(child_id)
            path = Path(packet["state_dir"]) / "worktrees" / packet["commandId"] / child_id
            path.mkdir(parents=True,exist_ok=True)
            return path

        def _git(self, *args, **_kwargs):
            assert args == ("branch", "--show-current")
            return host.pr.head

        def _issue_command(self, envelope, action, *extra, **kwargs):
            if action in {"start", "openpr"}:
                tracker.set_state(envelope.issue_id, "review" if action == "openpr" else "in-progress")
                return None
            if action == "close-epic":
                assert not extra
                return write.close_epic(tracker, envelope.issue_id)
            result = super()._issue_command(envelope, action, *extra, **kwargs)
            interruption = Path(packet["state_dir"]) / "lost-child-response"
            if packet["mode"] == "lost_merge" and not interruption.exists():
                interruption.write_text("native child returned; primitive receipt not written\n")
                raise OSError("synthetic child reply lost before primitive receipt")
            return result

        def open_pr(self, envelope):
            self._issue_command(envelope, "openpr")
            _tree, _codehost, _repo, pr = self._codehost_coordinates(envelope)
            return self.receipts.record(envelope, self._receipt(envelope, "completed", [
                envelope.effect_id, pr.number, pr.url, pr.sha, pr.base_sha]),
                pr_number=pr.number, head_sha=pr.sha, base_sha=pr.base_sha, now_ms=clock())

    class Executor:
        def __init__(self, _root, primitives, *, selected_tier, cost_ceiling_cents, **_kwargs):
            self.tier, self.ceiling = selected_tier, cost_ceiling_cents
            self.primitives = primitives
        def execution_profile(self, _issue, _attempt):
            from foundry.campaign_coordinator import AttemptProfile
            return AttemptProfile(self.tier, min(self.ceiling, 1))
        def resolve(self, _work):
            return None
        def execute(self, envelope):
            path = Path(packet["state_dir"]) / ("synthetic-implementation-" + envelope.issue_id + ".json")
            assert not path.exists(), "synthetic implementation dispatched twice"
            path.write_text(json.dumps({"work_id": envelope.work_id}))
            return ImplementationProposal(envelope.work_id, envelope.issue_id, envelope.attempt,
                "completed", _digest([envelope.work_id, "synthetic-proposal"]), 1, self.tier)

    fixture = QAPromotionFixture(promotion, ((command.project, command.id, _binding_digest(command)),),
        Primitives, Executor, host, synthetic_child=child, isolated_qa=True)
    if packet.get("native_worker"):
        from foundry.devhub_commands import DevHubCommandClient
        client = DevHubCommandClient(url=packet["base"], token=packet["token"], timeout=5)
    else:
        client = SimpleNamespace(url=packet["base"], token=packet["token"], timeout=2,
                                 get_command=lambda _: command)
    provider = runtime.CampaignCommandEffectProvider(Source(), root=root,
        state_directory=packet["state_dir"], owner_id=packet.get("worker_id") or command.lease.worker_id,
        recipe_client=client, qa_fixture=fixture,
        escalation_store_factory=lambda _: FakeEscalationStore())
    if consent_port is not None:
        monkeypatch.setattr(provider, "_recipe_port", lambda _: consent_port)
    if packet.get("native_worker"):
        return provider, command, None
    profile = provider.execution_profile(command, None)
    authorization = ExecutionAuthorization(command.id, _binding_digest(command), profile.selected_tier,
        profile.cost_ceiling_cents, profile.concurrency_units, profile.cost_ceiling_cents,
        profile.concurrency_units, "frontier", profile.provider_invocation_ceiling_cents)
    return provider, command, authorization
