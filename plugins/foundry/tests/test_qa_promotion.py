"""Synthetic QA only: native runner, inherited boundary, real issue.merge."""
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from foundry import issue, write
from foundry.campaign_coordinator import CampaignRevalidationError, EffectEnvelope, StepReceipt, _digest
from foundry.campaign_runtime import CampaignEffectStore, FoundryPrimitiveRunner
from foundry.devhub_recipe_consent import DevHubConsentPort
from foundry.qa_promotion import (
    FixtureMergeObservation, QAPromotionHttpClient, SyntheticQAMergeChild,
    observe_stored_fixture_merge,
)
from test_issue_merge import _valid_review_proof, _youtrack_transport

HEAD, BASE, RESULT = "a" * 40, "c" * 40, "b" * 40


class FixtureAdmission:
    """Server boundary double; source proof is read from the codehost journal."""
    def __init__(self, events, mode):
        self.events, self.mode, self.armed = events, mode, False
        self.cas = {"id": "reservation-1", "version": 1, "context_digest": "d" * 64}
        self.payload = None

    def reserve(self, **request):
        self.events.append("reserve")
        self.payload = request["payload"]
        if self.mode == "busy":
            return {"stage": "busy", "dispatch_authority": False}
        return {**self.cas, "stage": "held", "dispatch_authority": False}

    def arm(self, **request):
        self.events.append("arm")
        assert request["payload"] == {**self.payload, "cas": self.cas}
        if self.armed:
            return {"stage": "armed", "dispatch_authority": False}
        self.armed = True
        if self.mode == "lost":
            return None
        self.arm_response = {**self.cas, "version": 2, "stage": "armed", "dispatch_id": "dispatch-1",
                             "dispatch_authority": True, "deadline_ms": int(time.time() * 1000) + 60_000}
        return self.arm_response

    def confirm_merge(self, **request):
        self.events.append("confirm-merge")
        assert request["payload"]["merge_commit_sha"] == RESULT
        if self.mode == "disagreement":
            return None
        return {**self.arm_response, "dispatch_authority": False, "merge_result_sha": RESULT}

    def status(self, **request):
        self.events.append("status")
        assert request["reservation_id"] == self.cas["id"]
        return {**getattr(self, "arm_response", {}), "dispatch_authority": False}


@pytest.mark.parametrize("mode,reopen", [(mode, False) for mode in ["ok", "busy", "lost", "lost_merge", "base_drift", "crash_armed"]] + [("lost_merge", True)] + [("post_" + kind, False) for kind in ("mixed", "open", "missing", "unknown_state", "unknown_merged", "wrong_number", "wrong_head", "wrong_base", "wrong_url", "closed_unmerged", "head_result", "base_result", "invalid_result")])
def test_native_qa_boundary(tmp_path, monkeypatch, mode, reopen):
    events, journal = [], []
    native = {"state": "review"}
    url = "https://github.com/acme/demo/pull/12"
    tracker, _ = _youtrack_transport(monkeypatch, native, pr_url=url)
    get_issue = tracker.get_issue
    monkeypatch.setattr(tracker, "get_issue", lambda name: replace(get_issue(name), version=3))
    pr = SimpleNamespace(number=12, url=url, sha=HEAD, base_sha=BASE,
                         head="feat/demo-7", base="main", state="open", merged=False, merge_sha=None)
    def read_pr(*_):
        events.append("read")
        if mode == "base_drift" and "arm" in events:
            return SimpleNamespace(**{**vars(pr), "base_sha": "e" * 40})
        if mode.startswith("post_") and journal and "initial-observation" not in events:
            events.append("initial-observation")
            changes = {
                "post_mixed": {"merged": True, "state": "open", "merge_sha": "9" * 40},
                "post_open": {"merged": False, "state": "open", "merge_sha": "9" * 40},
                "post_missing": {"merged": True, "state": "closed", "merge_sha": None},
                "post_unknown_state": {"state": None}, "post_unknown_merged": {"merged": None},
                "post_wrong_number": {"number": 13}, "post_wrong_head": {"sha": "e" * 40},
                "post_wrong_base": {"base_sha": "e" * 40}, "post_wrong_url": {"url": url + "x"},
                "post_closed_unmerged": {"merged": False, "state": "closed"},
                "post_head_result": {"merge_sha": HEAD}, "post_base_result": {"merge_sha": BASE},
                "post_invalid_result": {"merge_sha": "invalid"},
            }[mode]
            return SimpleNamespace(**{**vars(pr), **changes})
        return pr
    def merge(*_, **kwargs):
        assert events[-1] == "read"  # No network admission after final native read.
        assert kwargs["sha"] == HEAD
        journal.append(FixtureMergeObservation(RESULT, int(time.time() * 1000), "sha256:" + "f" * 64, ("DEMO-7",)))
        pr.merged, pr.merge_sha, pr.state = True, RESULT, "closed"
        events.append("merge")
        if mode == "lost_merge":
            raise RuntimeError("fixture transport lost after actual merge")
        return SimpleNamespace(merged=True, sha=RESULT, head=pr.head)
    tracker.isolated_qa = True
    host = SimpleNamespace(isolated_qa=True, name="github", resolve_repo=lambda *_: "acme/demo", get_pr=read_pr,
                           merge_pr=merge, delete_branch=lambda *_: None)
    def forbidden(*_args, **_kwargs):
        raise AssertionError("configured service or external child reached by QA")
    monkeypatch.setattr(issue.foundry, "tracker", forbidden)
    monkeypatch.setattr(issue.foundry, "codehost", forbidden)
    monkeypatch.setattr(write, "issue_binding", lambda *_: None)
    monkeypatch.setattr(issue, "_observe_receipt", lambda *_: None)
    monkeypatch.setattr(write, "preflight_merge_effect", lambda *_: None)
    gate = {"passed": True, "waived": False, "total": 1, "pending": [], "failing": [],
            "native_evidence": {"check_runs": [[1, "build", "completed", "completed", "success"]],
                                "commit_statuses": []}}
    monkeypatch.setattr(write, "ci_gate", lambda *_a, **_kw: gate)
    monkeypatch.setattr(issue, "git_head", lambda: HEAD)
    monkeypatch.setattr(issue, "git_diff", lambda **_: b"exact-diff")
    monkeypatch.setattr(issue, "_cleanup_branch", lambda *_: "linked-worktree")
    _valid_review_proof(monkeypatch)
    digests = {"ci": _digest(write.ci_proof_material("effect-ci", HEAD, gate, named=True)),
               "review": _digest(["effect-review", "d" * 64, "all-ac-pass"])}
    records = []
    class Receipts(CampaignEffectStore):
        def coordinates(self, _campaign, _issue, _attempt, step):
            return StepReceipt("effect-" + step, "completed", digests.get(step, "d" * 64)), 12, HEAD, BASE
        def record(self, envelope, receipt, **_):
            records.append(receipt)
            return receipt
    promotion = FixtureAdmission(events, mode)
    child = SyntheticQAMergeChild(host, tracker)
    runner = FoundryPrimitiveRunner(tmp_path, worktree_directory=tmp_path / "trees", receipts=Receipts(tmp_path / "effects.sqlite3"),
                                    attempt_id="attempt-1", devhub_consent=DevHubConsentPort(lambda _: None),
                                    qa_promotion=promotion, qa_codehost=host, qa_child=child, qa_native_lease_id="native-lease-1", runner=forbidden)
    runner.worktree = lambda *_: tmp_path
    runner._codehost_coordinates = lambda _: (tmp_path, host, "acme/demo", read_pr())
    # Authenticated receipt transport verdict; native child PR/CI/review rechecks stay real.
    runner._human_authority = lambda *_a, **_kw: "receipt-1"
    runner._read_named_authority = lambda *_a, **_kw: (int(time.time() * 1000) + 60_000, 3)
    envelope = EffectEnvelope("campaign-1", "command-1", "NRP", "DEMO-1", "DEMO-7", 1,
                              "merge", "effect-merge", "work-merge", "lease-1",
                              int(time.time() * 1000) + 60_000, "d" * 64, "e" * 64, "f" * 64, None, 0)
    markers = []
    def engage(authority):
        deadline = authority()
        markers.append(True)
        events.append("marker")
        if mode == "crash_armed":
            raise RuntimeError("fixture stopped after armed journal")
        return deadline
    if mode == "ok":
        receipt = runner.merge_issue(envelope, engage=engage)
        assert receipt.proof_digest == runner._receipt(envelope, "completed", [envelope.effect_id, 12, RESULT]).proof_digest
    elif mode.startswith("post_"):
        reason = ("qa_promotion_merge_observation_pending" if mode in {"post_mixed", "post_open", "post_missing", "post_unknown_state", "post_unknown_merged"}
                  else "qa_promotion_coordinate_changed")
        with pytest.raises(CampaignRevalidationError, match=reason):
            runner.merge_issue(envelope, engage=engage)
        assert runner.receipts.qa_coordinate(envelope.effect_id).get("merge_result_sha") is None
        assert events.count("confirm-merge") == 0 and not records
        assert len(journal) == events.count("arm") == 1
        runner.merge_issue(envelope, engage=None)
        assert runner.receipts.qa_coordinate(envelope.effect_id)["merge_result_sha"] == RESULT
        assert len(journal) == events.count("arm") == events.count("confirm-merge") == 1
    else:
        with pytest.raises((CampaignRevalidationError, RuntimeError)):
            runner.merge_issue(envelope, engage=engage)
    assert len(journal) == (1 if mode in {"ok", "lost_merge"} or mode.startswith("post_") else 0)
    assert markers == ([True] if mode in {"ok", "lost_merge", "base_drift", "crash_armed"} or mode.startswith("post_") else [])
    if mode == "lost":
        with pytest.raises(CampaignRevalidationError, match="dispatch_unknown"):
            runner.merge_issue(envelope, engage=engage)
        assert not journal and not markers
    if mode in {"lost_merge", "crash_armed"}:
        # Reopen the private native SQLite store and runner after process loss.
        recovered = FoundryPrimitiveRunner(
            tmp_path, worktree_directory=tmp_path / "trees",
            receipts=Receipts(tmp_path / "effects.sqlite3"), attempt_id="attempt-1",
            devhub_consent=DevHubConsentPort(lambda _: None), qa_promotion=promotion,
            qa_codehost=host, qa_child=child, qa_native_lease_id="native-lease-1", runner=forbidden,
        )
        recovered._codehost_coordinates = runner._codehost_coordinates
        if mode == "lost_merge":
            original_base = pr.base_sha
            pr.base_sha = "e" * 40
            before = list(events)
            with pytest.raises(CampaignRevalidationError, match="coordinate_changed"):
                recovered.merge_issue(envelope, engage=None)
            assert not recovered.receipts.qa_coordinate(envelope.effect_id).get("merge_result_sha")
            assert events.count("confirm-merge") == before.count("confirm-merge")
            pr.base_sha = original_base
            # Provider visibility can lag the actual squash. No confirmation,
            # tracker write or new dispatch before exact positive observation.
            for merged, state, sha in ((False, "open", None), (False, "open", "9" * 40),
                                       (False, "open", HEAD), (True, "open", "9" * 40), (True, "closed", None),
                                       (True, None, RESULT), (None, "closed", RESULT)):
                pr.merged, pr.state, pr.merge_sha = merged, state, sha
                before = list(events)
                with pytest.raises(CampaignRevalidationError, match="qa_promotion_merge_observation_pending"):
                    recovered.merge_issue(envelope, engage=None)
                assert native["state"] == "review" and len(journal) == 1
                assert not recovered.receipts.qa_coordinate(envelope.effect_id).get("merge_result_sha")
                assert events.count("confirm-merge") == before.count("confirm-merge")
            for merged, state, sha in ((False, "closed", None), (True, "closed", HEAD), (True, "closed", BASE), (True, "closed", "invalid")):
                pr.merged, pr.state, pr.merge_sha = merged, state, sha
                with pytest.raises(CampaignRevalidationError, match="coordinate_changed"):
                    recovered.merge_issue(envelope, engage=None)
                assert native["state"] == "review" and len(journal) == 1
            pr.merged, pr.state, pr.merge_sha = True, "closed", RESULT
            promotion.mode = "disagreement"
            if reopen:
                fresh = SimpleNamespace(**{**vars(pr), "number": 13, "url": url.replace("12", "13"),
                                           "state": "open", "merged": False, "merge_sha": None})
                host.list_prs = lambda *_: [pr, fresh]
                host.get_pr = lambda _repo, number: pr if number == 12 else fresh
                recovered.worktree = lambda *_: tmp_path
                recovered._git = lambda *_a, **_kw: pr.head
                recovered._codehost_coordinates = FoundryPrimitiveRunner._codehost_coordinates.__get__(recovered)
            # Never close the wrong child, or delete a branch now reused by a PR.
            host.delete_branch = forbidden
            assert native["state"] == "review"
            original_confirm = promotion.confirm_merge
            def confirm_after_tracker(**request):
                assert native["state"] == "done"
                return original_confirm(**request)
            promotion.confirm_merge = confirm_after_tracker
            with pytest.raises(CampaignRevalidationError, match="merge_consensus_unavailable"):
                recovered.merge_issue(envelope, engage=None)
            assert len(journal) == 1 and events.count("arm") == 1
            assert native["state"] == "done"
            promotion.mode = "ok"
            recovered.merge_issue(envelope, engage=None)
            assert len(journal) == 1
            assert native["state"] == "done"
        else:
            with pytest.raises(CampaignRevalidationError, match="merge_observation_pending"):
                recovered.merge_issue(envelope, engage=None)
            assert not journal
        assert events.count("arm") == 1
    if journal:
        class Observer:
            def observe_merge(self, **request):
                assert request["payload"]["merge_commit_sha"] == RESULT != HEAD
                return request
        independent_store = CampaignEffectStore(tmp_path / "effects.sqlite3")
        observed = observe_stored_fixture_merge(
            Observer(), read_coordinate=independent_store.qa_coordinate,
            effect_id=envelope.effect_id, read_source=lambda exact: journal[0],
        )
        assert observed["payload"]["artifact_id"] == journal[0].artifact_id

        from datetime import datetime, timezone
        from foundry.qa_promotion import observe_stored_fixture_delivery
        observed_at = datetime.fromtimestamp((journal[0].merged_at_ms + 999) // 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        contract = {"schema": "foundry-native-delivery-contract.v1", "project": "acme/demo",
                    "target": {"id": "fixture-target", "kind": "oci_runtime"},
                    "source": {"id": "fixture-source", "adapter": "oci_runtime_readonly", "version": "v1"},
                    "max_age_seconds": 60}
        target_facts = {"schema": "foundry-native-delivery-observation.v1", "project": "acme/demo",
                        "target": dict(contract["target"]), "source": dict(contract["source"]),
                        "commit": journal[0].merge_commit_sha, "artifact_id": journal[0].artifact_id,
                        "observed_at": observed_at, "state": "present",
                        "checks": {"healthy": True, "smoke": True}}
        class DeliveryObserver:
            def observe_delivery(self, **request):
                return request["payload"]
        delivery = observe_stored_fixture_delivery(
            DeliveryObserver(), read_coordinate=independent_store.qa_coordinate,
            effect_id=envelope.effect_id, read_merge_source=lambda exact: journal[0],
            read_target_source=lambda: dict(target_facts), contract=contract, evaluated_at=observed_at,
        )
        assert delivery["dispatch_id"] == observed["payload"]["dispatch_id"]
        assert delivery["reservation_id"] == observed["payload"]["reservation_id"]
        assert delivery["receipt"]["status"] == "verified_on_target"
        assert delivery["receipt"]["subject"]["commit"] == RESULT != HEAD


def test_qa_transport_is_off_without_explicit_fixture():
    with pytest.raises(ValueError, match="isolated"):
        QAPromotionHttpClient("http://127.0.0.1:8000", "x" * 32)
    with pytest.raises(ValueError, match="isolated"):
        QAPromotionHttpClient("https://example.invalid", "x" * 32, enabled=True,
                              isolated_qa=True, projects=("NRP", "NRS"))


@pytest.mark.parametrize("missing", ["child", "codehost", "mismatched-child"])
def test_qa_refuses_missing_synthetic_child_before_any_external_action(tmp_path, missing):
    host = SimpleNamespace(isolated_qa=True)
    child = SyntheticQAMergeChild(host, SimpleNamespace(isolated_qa=True))
    calls = []
    options = dict(qa_promotion=object(), qa_codehost=host, qa_child=child)
    if missing == "child":
        options["qa_child"] = None
    elif missing == "codehost":
        options["qa_codehost"] = None
    else:
        options["qa_child"] = SyntheticQAMergeChild(SimpleNamespace(isolated_qa=True), child.tracker)
    with pytest.raises(ValueError, match="synthetic QA child"):
        FoundryPrimitiveRunner(tmp_path, worktree_directory=tmp_path / "trees",
            receipts=object(), runner=lambda *_a, **_k: calls.append(True),
            devhub_consent=DevHubConsentPort(lambda _: None), **options)
    assert calls == []
    assert not (tmp_path / "trees").exists()


def test_explicit_qa_fixture_cannot_fall_back_to_any_external_child(tmp_path):
    host = SimpleNamespace(isolated_qa=True)
    runner = FoundryPrimitiveRunner(tmp_path, worktree_directory=tmp_path / "trees",
        receipts=object(), devhub_consent=DevHubConsentPort(lambda _: None),
        qa_promotion=object(), qa_codehost=host,
        qa_child=SyntheticQAMergeChild(host, SimpleNamespace(isolated_qa=True)))
    with pytest.raises(CampaignRevalidationError, match="external_child_forbidden"):
        runner._run(["unused"], cwd=tmp_path, operation="merge")
    with pytest.raises(CampaignRevalidationError, match="external_child_forbidden"):
        runner.runner(["unused"])
    with pytest.raises(CampaignRevalidationError, match="synthetic_worktree_required"):
        runner.worktree("campaign-1", "NRP-2")
    with pytest.raises(CampaignRevalidationError, match="synthetic_primitive_required"):
        runner._issue_command(None, "start")


@pytest.mark.parametrize("merged_ms,stamp,accepted", [
    (1797940800900, "2026-12-22T12:00:00Z", False),
    (1797940800900, "2026-12-22T12:00:01Z", True),
    (1797940800000, "2026-12-22T12:00:00Z", True),
    (1797940800000, "2026-12-22T11:59:59Z", False),
    (1797940800900, "2026-12-22T12:00:00.900Z", False),
    (1797940800900, None, False),
])
def test_stored_delivery_refuses_noncausal_target_before_receipt(monkeypatch, merged_ms, stamp, accepted):
    from dataclasses import asdict
    from foundry import delivery_contract
    from foundry.qa_promotion import observe_stored_fixture_delivery

    envelope = EffectEnvelope("campaign-1", "command-1", "NRP", "NRP-1", "NRP-2", 1,
                              "merge", "effect-merge", "work-merge", "lease-1", merged_ms + 1000,
                              "d" * 64, "e" * 64, "f" * 64, None, 0)
    record = {"phase": "armed", "envelope": asdict(envelope), "cas": {"id": "reservation-1"},
              "armed": {"dispatch_id": "dispatch-1", "deadline_ms": merged_ms + 1000},
              "payload": {"pr": {"head_sha": HEAD}}}
    calls = []
    def receipt(*_args, **kwargs):
        calls.append(kwargs)
        return {"subject": {"not_before": kwargs["not_before"]}}
    monkeypatch.setattr(delivery_contract, "observe_native_delivery", receipt)
    client = SimpleNamespace(observe_delivery=lambda **kwargs: kwargs["payload"]["receipt"])
    def observe():
        return observe_stored_fixture_delivery(client, read_coordinate=lambda _: record,
            effect_id=envelope.effect_id, read_merge_source=lambda _: FixtureMergeObservation(
                RESULT, merged_ms, "sha256:" + "f" * 64, (envelope.issue_id,)),
            read_target_source=lambda: {"observed_at": stamp}, contract={}, evaluated_at=stamp)
    if accepted:
        result = observe()
        # Exact server-v1 subject and digest input remain rounded down, while
        # the independent target observation satisfies the millisecond boundary.
        assert result["subject"]["not_before"] == "2026-12-22T12:00:00Z"
        assert len(calls) == 1
    else:
        with pytest.raises(ValueError, match="actual fixture merge"):
            observe()
        assert calls == []


@pytest.mark.parametrize("change,expected", [
    (None, "verified_on_target"), ("commit", "pending"), ("artifact_id", "failed"),
    ("target", "failed"), ("source", "failed"), ("observed_at", "pending"),
    ("checks", "failed"), ("absent", "merged"),
])
def test_independent_target_observer_uses_native_receipt(change, expected):
    from foundry.qa_promotion import observe_fixture_delivery

    contract = {"schema": "foundry-native-delivery-contract.v1", "project": "acme/demo",
                "target": {"id": "fixture-target", "kind": "oci_runtime"},
                "source": {"id": "fixture-source", "adapter": "oci_runtime_readonly", "version": "v1"},
                "max_age_seconds": 60}
    artifact = "sha256:" + "f" * 64
    facts = {"schema": "foundry-native-delivery-observation.v1", "project": "acme/demo",
             "target": dict(contract["target"]), "source": dict(contract["source"]),
             "commit": RESULT, "artifact_id": artifact, "observed_at": "2026-12-22T12:00:10Z",
             "state": "present", "checks": {"healthy": True, "smoke": True}}
    if change == "commit":
        facts[change] = HEAD
    elif change == "artifact_id":
        facts[change] = "sha256:" + "e" * 64
    elif change in {"target", "source"}:
        facts[change]["id"] = "other-fixture"
    elif change == "observed_at":
        facts[change] = "2026-12-22T11:00:10Z"
    elif change == "checks":
        facts[change]["smoke"] = False
    class TargetObserver:
        def observe_delivery(self, **request):
            return request["payload"]["receipt"]
    receipt = observe_fixture_delivery(TargetObserver(), read_source=lambda: None if change == "absent" else facts,
                                       project="NRP", command_id="command-1", reservation_id="reservation-1",
                                       dispatch_id="dispatch-1", contract=contract, commit=RESULT,
                                       artifact_id=artifact, ticket_ids=["DEMO-7"],
                                       not_before="2026-12-22T12:00:00Z", evaluated_at="2026-12-22T12:00:11Z")
    assert receipt["status"] == expected
    assert receipt["subject"]["commit"] == RESULT != HEAD
    assert receipt["contract"]["schema"] == contract["schema"]


def test_qa_http_wire_and_separate_observer_credentials(monkeypatch):
    import json
    import urllib.error
    from email.message import Message
    from foundry import qa_promotion

    requests = []
    headers = Message()
    headers["Content-Type"] = "application/json"
    class Response:
        status = 200
        def __init__(self):
            self.headers = headers
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def read(self, _limit):
            return b'{"stage":"armed","dispatch_authority":false}'
    class Opener:
        def open(self, request, **_):
            requests.append(request)
            if request.full_url.endswith("/arm"):
                raise urllib.error.URLError("fixture timeout")
            return Response()
    monkeypatch.setattr(qa_promotion.urllib.request, "build_opener", lambda *_: Opener())
    def client(token):
        return QAPromotionHttpClient("http://127.0.0.1:8000", token, enabled=True,
                                     isolated_qa=True, projects=("NRP", "NRS"))
    worker, codehost_observer, target_observer = [client(value * 32) for value in ("w", "c", "t")]
    worker.reserve(project="NRP", command_id="command-1", payload={"request_id": "request-1"})
    assert worker.arm(project="NRP", command_id="command-1", payload={}) is None
    codehost_observer.observe_merge(project="NRP", command_id="command-1", payload={})
    target_observer.observe_delivery(project="NRP", command_id="command-1", payload={})
    worker.status(project="NRP", command_id="command-1", request_id="request-1", reservation_id="reservation-1")
    assert len(requests) == 5  # Failed arm was never retried.
    assert requests[0].full_url.endswith("/commands/command-1/qa-promotion/reserve")
    assert json.loads(requests[0].data) == {"request_id": "request-1"}
    assert len({requests[i].get_header("Authorization") for i in (0, 2, 3)}) == 3
    assert all(req.get_header("X-foundry-qa-promotion-capability") == qa_promotion.CAPABILITY for req in requests)
    assert requests[-1].method == "GET"
    with pytest.raises(ValueError, match="scope"):
        worker.reserve(project="OTHER", command_id="command-1", payload={})


@pytest.mark.parametrize("issues", [("APP-2",), ("APP-2", "APP-3")])
def test_busy_native_journal_resumes_same_intent_without_human_click(tmp_path, issues):
    from test_campaign_coordinator import FakePipeline, campaign, coordinator

    spec = campaign(waves=(issues,), dependencies=(), max_concurrency=len(issues))
    class BusyPipeline(FakePipeline):
        busy = True
        def resolve_effect(self, envelope, *, engage_merge=None):
            if envelope.step == "merge" and engage_merge is not None:
                return self.merge_issue(envelope, engage=engage_merge)
            prior = super().resolve_effect(envelope, engage_merge=engage_merge)
            if prior is not None:
                return prior
            # Mirror the native primitive's exact-identity recovery path for
            # a sibling interrupted after intent but before its gate call.
            # This fixture never starts a second merge or implementation.
            methods = {"start": self.start_issue, "open-pr": self.open_pr,
                       "review": self.review, "ci": self.ci_gate, "human-gate": self.human_gate}
            if envelope.step in methods:
                return methods[envelope.step](envelope)
            return None
        def merge_issue(self, envelope, *, engage=None):
            if self.busy:
                raise CampaignRevalidationError("qa_promotion_busy")
            return super().merge_issue(envelope, engage=engage)
    pipeline = BusyPipeline(spec)
    engine, store, _, _ = coordinator(tmp_path, spec, pipeline=pipeline)
    first = engine.run(spec)
    assert (first.state, first.reason) == ("suspended", "qa_promotion_busy")
    intents = {child: store.effect(spec.campaign_id, child, 1, "merge") for child in issues}
    intents = {child: record for child, record in intents.items() if record is not None}
    assert intents and all(record[2] == "intent" for record in intents.values())
    assert not store.engaged_merge_issues(spec.campaign_id)
    pipeline.busy = False
    assert engine.revalidate_paused_projection(spec) is True
    outcome = engine.run(spec)
    assert outcome.state == "completed", outcome.reason
    for child in issues:
        completed = store.effect(spec.campaign_id, child, 1, "merge")
        if child in intents:
            assert completed[:2] == intents[child][:2]
        assert completed[2] == "completed"
        assert pipeline.calls.count((child, 1, "merge")) == 1


@pytest.mark.parametrize("field,value", [
    ("dispatch_authority", False), ("id", "other-reservation"), ("context_digest", "e" * 64),
    ("version", 1), ("deadline_ms", 100), ("dispatch_id", None),
])
def test_invalid_or_replayed_arm_cannot_authorize(field, value):
    from foundry.qa_promotion import armed_deadline

    cas = {"id": "reservation-1", "version": 1, "context_digest": "d" * 64}
    response = {**cas, "stage": "armed", "version": 2, "dispatch_authority": True,
                "dispatch_id": "dispatch-1", "deadline_ms": 200}
    response[field] = value
    with pytest.raises(CampaignRevalidationError, match="arm_unknown"):
        armed_deadline(response, cas, now_ms=100)


@pytest.mark.parametrize("mode,approved,scoped,fallback", [
    ("named-v2", True, True, None), ("local-v1", True, True, None),
    ("named-v2", False, True, None), ("named-v2", True, False, None),
    ("named-v2", True, True, "primitive"), ("named-v2", True, True, "executor"),
])
def test_native_provider_composes_only_exact_named_fixture(tmp_path, monkeypatch, mode, approved, scoped, fallback):
    from foundry import campaign_runtime as runtime
    from foundry.command_worker import ExecutionAuthorization, _binding_digest
    from foundry.qa_promotion import QAPromotionFixture
    from test_campaign_runtime import command, observation, FakeRouting, FakeEscalationStore

    from foundry.devhub_commands import CommandLease
    item = replace(command(), project="NRP", epic_id="NRP-1",
                   lease=CommandLease("native-lease", "fixture-worker", 60_000, 10_000))
    authority = SimpleNamespace(observation=observation(), waves=(("NRP-2",),), blockers=(),
                                recipe_testers=(("NRP-2", "fixture-tester"),))
    source = SimpleNamespace(load=lambda _: authority, now_ms=lambda: 10_000)
    client = QAPromotionHttpClient("http://127.0.0.1:8000", "x" * 32, enabled=True,
                                   isolated_qa=True, projects=("NRP", "NRS"))
    assembled = []
    def fixture_primitive(*args, **kwargs):
        if fallback == "primitive":
            kwargs = {key: value for key, value in kwargs.items() if not key.startswith("qa_")}
        runner = FoundryPrimitiveRunner(*args, **kwargs)
        assembled.append(runner)
        return runner
    host = SimpleNamespace(isolated_qa=True, get_pr=lambda *_: None,
                           merge_pr=lambda *_: None, resolve_repo=lambda *_: "fixture/repo")
    fixture = QAPromotionFixture(
        client, (("NRP", item.id, _binding_digest(item) if scoped else "e" * 64),),
        fixture_primitive, lambda *_a, **_kw: (
            object.__new__(runtime.IsolatedClaudeIssueExecutor) if fallback == "executor" else object()),
        host, synthetic_child=SyntheticQAMergeChild(host, SimpleNamespace(isolated_qa=True)),
        isolated_qa=True,
    )
    monkeypatch.setattr(runtime, "_load_claude_policy", lambda *_a, **_kw: FakeRouting())
    monkeypatch.setattr(runtime.RecipeConsentHttpReader, "from_scoped_client",
                        lambda _: SimpleNamespace(mode=lambda **_: mode))
    provider = runtime.CampaignCommandEffectProvider(
        source, root=tmp_path, state_directory=tmp_path / "state", owner_id="fixture-worker",
        recipe_client=object(), qa_fixture=fixture,
        escalation_store_factory=lambda _: FakeEscalationStore(),
    )
    monkeypatch.setattr(provider, "_recipe_port", lambda _: DevHubConsentPort(lambda _: None))
    monkeypatch.setattr(provider, "_verified_recipe_plan", lambda *_: {} if approved else None)
    profile = SimpleNamespace(selected_tier="balanced", cost_ceiling_cents=100,
                              concurrency_units=1, provider_invocation_ceiling_cents=100)
    monkeypatch.setattr(provider, "_route_limits", lambda _: (authority, None, None))
    monkeypatch.setattr(provider, "_profile", lambda *_: profile)
    authorization = ExecutionAuthorization(item.id, _binding_digest(item), "balanced", 100, 1,
                                           100, 1, "balanced", 100)
    if mode != "named-v2" or not approved or not scoped:
        with pytest.raises(CampaignRevalidationError):
            provider._composition(item, authorization, heartbeat=lambda: item, attempt_id="attempt-1")
        assert assembled == []
    elif fallback:
        with pytest.raises(CampaignRevalidationError, match="synthetic_.*_required"):
            provider._composition(item, authorization, heartbeat=lambda: item, attempt_id="attempt-1")
        with pytest.raises(CampaignRevalidationError, match="external_child_forbidden"):
            provider.implementation_runner(["unused"])
    else:
        # start and resume share this actual provider assembly; no direct primitive injection.
        for _ in range(2):
            composition = provider._composition(item, authorization, heartbeat=lambda: item,
                                                attempt_id="attempt-1")
            assert composition.spec.command_id == item.id
            assert assembled[-1].qa_promotion is client
            assert isinstance(assembled[-1].receipts, CampaignEffectStore)


def test_native_provider_off_does_not_compose_promotion(tmp_path, monkeypatch):
    from foundry import campaign_runtime as runtime
    from test_campaign_runtime import FakeSource, FakeRouting, FakeExecutor, FakePrimitives, command
    from foundry.command_worker import ExecutionAuthorization, _binding_digest
    monkeypatch.setattr(runtime, "_load_claude_policy", lambda *_a, **_kw: FakeRouting())
    options = []
    def capture(*args, **kwargs):
        options.append(kwargs)
        return FakePrimitives(*args, **kwargs)
    provider = runtime.CampaignCommandEffectProvider(
        FakeSource(), root=tmp_path, state_directory=tmp_path / "state", owner_id="fixture-worker",
        primitive_runner=capture, executor_factory=FakeExecutor,
        escalation_store_factory=lambda _: object(),
    )
    item = command()
    profile = provider.execution_profile(item, None)
    authorization = ExecutionAuthorization(item.id, _binding_digest(item), profile.selected_tier,
                                           profile.cost_ceiling_cents, profile.concurrency_units,
                                           profile.cost_ceiling_cents, profile.concurrency_units,
                                           "frontier", profile.provider_invocation_ceiling_cents)
    provider._composition(item, authorization, heartbeat=lambda: item)
    assert "qa_promotion" not in options[0]


@pytest.mark.parametrize("change", [None, "dispatch_id", "context_digest", "id", "deadline_ms", "absent", "local_marker"])
def test_reopened_armed_coordinate_never_redispatches(tmp_path, change):
    from foundry.qa_promotion import reconcile_status
    from dataclasses import asdict

    envelope = EffectEnvelope("campaign-1", "command-1", "NRP", "NRP-1", "NRP-2", 1,
                              "merge", "effect-merge", "work-merge", "lease-1", 100,
                              "d" * 64, "e" * 64, "f" * 64, None, 0)
    cas = {"id": "reservation-1", "version": 1, "context_digest": "a" * 64}
    armed = {**cas, "version": 2, "dispatch_id": "dispatch-1", "deadline_ms": 100}
    store = CampaignEffectStore(tmp_path / "effects.sqlite3")
    for phase in ("held", "arm_intent", "armed"):
        store.record_qa_coordinate(envelope, payload={"request_id": "request-1"}, cas=cas,
                                   phase=phase, attempt_id="attempt-1",
                                   armed=armed if phase == "armed" else None)
    reopened = CampaignEffectStore(tmp_path / "effects.sqlite3")
    record = reopened.qa_coordinate(envelope.effect_id)
    assert record["envelope"] == asdict(envelope)
    assert record["armed"] == armed
    status = {**armed, "stage": "armed", "dispatch_authority": False}
    if change == "absent":
        status = None
    elif change == "local_marker":
        record["phase"] = "arm_intent"
    elif change:
        status[change] = "mismatched"
    if change:
        with pytest.raises(CampaignRevalidationError, match="dispatch_unknown"):
            reconcile_status(status, record)
    else:
        # Expired deadline is evidence only, never renewed dispatch authority.
        assert reconcile_status(status, record) == armed
    with pytest.raises(CampaignRevalidationError, match="coordinate_changed"):
        reopened.record_qa_coordinate(envelope, payload={"request_id": "other"}, cas=cas,
                                      phase="armed", attempt_id="attempt-1", armed=armed)

@pytest.mark.parametrize("scenario", ["held", "already_abandoned", "armed", "arm_intent", "missing", "cas_changed",
                                      "lost_abandon"])
def test_explicit_abandon_only_definitive_unarmed_fixture(tmp_path, scenario):
    from foundry.qa_promotion import abandon_stored_unarmed_fixture
    envelope = EffectEnvelope("campaign-1", "command-1", "NRP", "NRP-1", "NRP-2", 1,
                              "merge", "effect-merge", "work-merge", "lease-1", 100,
                              "d" * 64, "e" * 64, "f" * 64, None, 0)
    cas = {"id": "reservation-1", "version": 1, "context_digest": "a" * 64}
    payload = {"request_id": "request-1", "lease_id": "lease-1", "pr": {}}
    store = CampaignEffectStore(tmp_path / "effects.sqlite3")
    store.record_qa_coordinate(envelope, payload=payload, cas=cas, phase="held", attempt_id="attempt-1")
    if scenario == "arm_intent":
        store.record_qa_coordinate(envelope, payload=payload, cas=cas, phase="arm_intent", attempt_id="attempt-1")
    reopened = CampaignEffectStore(tmp_path / "effects.sqlite3")
    held = {**cas, "stage": "held", "dispatch_authority": False}
    abandoned = {**held, "stage": "abandoned_before_dispatch", "version": 2}
    status = {"already_abandoned": abandoned, "armed": {**held, "stage": "armed", "dispatch_id": "dispatch"},
              "missing": None, "cas_changed": {**held, "version": 2}}.get(scenario, held)
    writes = []
    def abandon(**kwargs):
        writes.append(kwargs)
        return None if scenario == "lost_abandon" else abandoned
    client = SimpleNamespace(status=lambda **kwargs: status, abandon=abandon)
    if scenario in {"held", "already_abandoned"}:
        assert abandon_stored_unarmed_fixture(client, read_coordinate=reopened.qa_coordinate,
                                               effect_id=envelope.effect_id) == abandoned
    else:
        with pytest.raises(CampaignRevalidationError, match="abandon_unknown"):
            abandon_stored_unarmed_fixture(client, read_coordinate=reopened.qa_coordinate, effect_id=envelope.effect_id)
    assert writes == ([{"project": "NRP", "command_id": "command-1", "payload": {**payload, "cas": cas}}]
                      if scenario in {"held", "lost_abandon"} else [])


@pytest.mark.parametrize("mode", ["ok", "lost_merge", "lost_merge_status", "busy", "lost"])
def test_native_provider_start_and_restart_reach_parent_proof_boundary(tmp_path, monkeypatch, mode):
    from dataclasses import asdict
    from foundry import devhub_recipe_consent as recipe
    from foundry.campaign_coordinator import CampaignStore
    from foundry.devhub_commands import CommandLease
    from foundry.command_worker import _binding_digest
    from qa_native_fixture import native_coordinates, native_provider
    from test_campaign_runtime import command

    now = int(time.time() * 1000)
    item = replace(command(), project="NRP", epic_id="NRP-1", state="running", max_cost_cents=500,
                   max_concurrency=1, lease=CommandLease("lease-1", "fixture-worker", now + 60000, now))
    actor = "human:00000000-0000-0000-0000-000000000001"
    plan_binding = {"schema_version": recipe.PLAN_SCHEMA, "project": item.project,
        "preview_id": item.preview_id, "preview_version": 1, "preview_digest": item.preview_digest,
        "snapshot_digest": item.snapshot_digest, "policy_digest": item.policy_digest, "plan_digest": "f" * 64,
        "access_epoch": 1, "governance_version": 1, "approver": actor, "expires_at": now + 60000,
        "recipe_testers": {"NRP-2": actor}}
    packet = {"native_command": asdict(item), "project": "NRP", "commandId": item.id,
        "epic": item.epic_id, "issue": "NRP-2", "state_dir": str(tmp_path / "state"),
        "merge_facts": str(tmp_path / "fake-codehost.json"),
        "mode": "lost_merge" if mode == "lost_merge_status" else mode, "expires_at": now + 60000,
        "pr": {"repository": "fixture/synthetic", "number": 2, "url": "https://github.com/fixture/synthetic/pull/2",
               "base": "main", "base_sha": "d" * 40, "head_sha": HEAD},
        "recipe_testers": {"NRP-2": actor}, "recipe_plan_digest": _digest(plan_binding),
        "native_plan_digest": "f" * 64, "base": "http://127.0.0.1:8000", "token": "x" * 32}
    coords = native_coordinates(packet, monkeypatch)
    packet["pr"].update(review_digest=coords["review_digest"], ci_digest=coords["ci_digest"])
    binding = {key: value for key, value in coords.items() if key != "merge_effect_id"}
    binding.update(project="NRP", command_id=item.id, command_version=item.version,
        attempt=1, issue="NRP-2", issue_version=1, pause_sequence=4, pr_url=packet["pr"]["url"], head_sha=HEAD,
        effect_id=coords["request_id"], requested_actor=actor, expires_at=now + 60000,
        access_epoch=1, governance_version=1)
    def recipe_read(_self, _method, path, **_kwargs):
        if path.endswith("/recipe-mode"):
            return {"schema_version": recipe.MODE_SCHEMA, "project": "NRP", "command_id": item.id,
                    "preview_id": item.preview_id, "recipe_mode": "named-v2"}
        if "/recipe-plans/" in path:
            return {"schema_version": recipe.PLAN_SCHEMA, "approved": {"digest": _digest(plan_binding),
                "approval_id": "00000000-0000-0000-0000-000000000002", "approved_at": now - 1, "binding": plan_binding}}
        if "/recipe-requests/" in path:
            return {"schema_version": recipe.SCHEMA, "binding": binding}
        assert "/recipe-consents/" in path
        return {"schema_version": recipe.SCHEMA, "receipt_id": "receipt-1", "actor": actor,
                "accepted_at": now - 1, "binding": binding}
    monkeypatch.setattr(recipe.RecipeConsentHttpReader, "_request", recipe_read)
    client = QAPromotionHttpClient(packet["base"], packet["token"], enabled=True,
                                   isolated_qa=True, projects=("NRP", "NRS"))
    events = []
    admission = FixtureAdmission(events, mode)
    monkeypatch.setattr(client, "reserve", admission.reserve)
    monkeypatch.setattr(client, "arm", admission.arm)
    monkeypatch.setattr(client, "status", admission.status)
    monkeypatch.setattr(client, "confirm_merge", admission.confirm_merge)
    provider, command, authorization = native_provider(packet, monkeypatch, client)
    result = provider.launch(command, authorization, effect_id=command.id,
                             heartbeat=lambda: command, reconcile_capacity=lambda _: None)
    store = CampaignStore(tmp_path / "state" / "campaigns" / item.id / "campaign.sqlite3")
    merge = store.effect(item.id, packet["issue"], 1, "merge")
    assert merge is not None, store.campaign(item.id).reason
    if mode == "busy":
        assert (result.status, store.campaign(item.id).reason) == ("paused", "qa_promotion_busy")
        assert store.issue(item.id, packet["issue"])["merge_dispatch_started"] is False
        admission.mode = "ok"
    elif mode == "lost":
        assert result.status == "paused"
        assert not (tmp_path / "fake-codehost.json").exists()
        assert not store.issue(item.id, packet["issue"])["merge_dispatch_started"]
    elif mode in {"lost_merge", "lost_merge_status"}:
        assert result.status == "paused"
        assert store.issue(item.id, packet["issue"])["merge_dispatch_started"] is True
        assert merge[2] == "intent"
    else:
        assert (result.status, store.campaign(item.id).reason) == ("completed", None)
    if mode != "ok":
        # A new provider instance must recover exclusively from durable ledgers.
        provider, command, authorization = native_provider(packet, monkeypatch, client)
        if mode == "lost_merge_status":
            confirmations_before = events.count("confirm-merge")
            for observation in ("unavailable", "open", "open_sha", "missing_sha"):
                host = provider.qa_fixture.fixture_codehost
                original = host.get_pr
                injected = []
                def transient_get(*args):
                    value = original(*args)
                    if value.merged and not injected:
                        injected.append(True)
                        if observation == "unavailable":
                            raise OSError("temporary synthetic codehost read unavailable")
                        return SimpleNamespace(**{**vars(value), "merged": observation == "missing_sha",
                            "state": "closed" if observation == "missing_sha" else "open",
                            "merge_sha": "9" * 40 if observation == "open_sha" else None})
                    return value
                monkeypatch.setattr(host, "get_pr", transient_get)
                waiting = provider.resume(command, provider.resolve(item.id, _binding_digest(item)), authorization,
                                          heartbeat=lambda: command, reconcile_capacity=lambda _: None)
                primitive = CampaignEffectStore(tmp_path / "state" / "campaigns" / item.id / "primitive-receipts.sqlite3")
                coordinate = primitive.qa_coordinate(merge[0])
                assert injected and waiting.status == "paused"
                assert provider.retains_qa_running_projection(command, waiting)
                assert not coordinate.get("merge_result_sha") and events.count("confirm-merge") == confirmations_before
                assert events.count("arm") == 1 and store.effect(item.id, packet["issue"], 1, "merge")[:3] == merge[:3]
                provider, command, authorization = native_provider(packet, monkeypatch, client)
            monkeypatch.setattr(client, "status", lambda **_: None)
            lost = provider.resume(command, provider.resolve(item.id, _binding_digest(item)), authorization,
                                   heartbeat=lambda: command, reconcile_capacity=lambda _: None)
            primitive = CampaignEffectStore(tmp_path / "state" / "campaigns" / item.id / "primitive-receipts.sqlite3")
            coordinate = primitive.qa_coordinate(merge[0])
            assert lost.status == "paused"
            assert coordinate["merge_result_sha"] == RESULT
            assert coordinate["payload"]["pr"]["head_sha"] == HEAD
            assert store.effect(item.id, packet["issue"], 1, "merge")[:3] == merge[:3]
            assert events.count("confirm-merge") == confirmations_before
            assert events.count("arm") == 1
            assert provider.retains_qa_running_projection(command, lost)
            monkeypatch.setattr(client, "status", admission.status)
            provider, command, authorization = native_provider(packet, monkeypatch, client)
        result = provider.resume(command, provider.resolve(item.id, _binding_digest(item)), authorization,
                                  heartbeat=lambda: command, reconcile_capacity=lambda _: None)
    if mode == "lost":
        assert result.status == "paused"
        assert events.count("arm") == 1
        assert not (tmp_path / "fake-codehost.json").exists()
    else:
        # The exact QA squash result now survives parent acceptance verification
        # without replacing PR-head coordinates or weakening legacy proofs.
        assert (result.status, store.campaign(item.id).reason) == ("completed", None)
        assert store.effect(item.id, packet["issue"], 1, "merge")[:2] == merge[:2]
        assert store.effect(item.id, packet["issue"], 1, "merge")[2] == "completed"
        assert store.effect(item.id, item.epic_id, 1, "sync-parent-acceptance")[2] == "completed"
        assert store.effect(item.id, item.epic_id, 1, "close-epic")[2] == "completed"
        primitive = CampaignEffectStore(tmp_path / "state" / "campaigns" / item.id / "primitive-receipts.sqlite3")
        persisted = primitive.qa_coordinate(merge[0])
        assert persisted["merge_result_sha"] == RESULT
        assert persisted["payload"]["pr"]["head_sha"] == HEAD
        assert persisted["payload"]["lease_id"] == item.lease.id
        assert persisted["payload"]["lease_id"] != persisted["envelope"]["lease_id"]
        from foundry.campaign_coordinator import ParentAcceptanceProof, CampaignError
        exact_receipt = primitive.coordinates(item.id, packet["issue"], 1, "merge")[0]
        parent_proof = ParentAcceptanceProof(item.id, item.epic_id, persisted["envelope"]["binding_digest"],
            item.snapshot_digest, 1, ((packet["issue"], merge[0], exact_receipt.proof_digest),),
            (("ac-1", "a" * 64, packet["issue"]),))
        primitive.verify_parent_acceptance_proof(parent_proof)
        with pytest.raises(CampaignError, match="merge parent contradictoire"):
            primitive.verify_parent_acceptance_proof(replace(parent_proof, children=(
                (packet["issue"], merge[0], _digest([merge[0], packet["pr"]["number"], HEAD])),)))
        with pytest.raises(CampaignRevalidationError, match="coordinate_changed"):
            primitive.record_qa_merge_result(EffectEnvelope(**persisted["envelope"]),
                                             "e" * 40, attempt_id=persisted["attempt_id"])
        assert events.count("arm") == 1


def test_stored_merge_and_delivery_refuse_disagreement_with_native_result():
    from foundry.qa_promotion import observe_stored_fixture_delivery
    from types import SimpleNamespace
    record = {"phase":"armed","envelope":{"effect_id":"effect","project":"NRP",
              "command_id":"command","issue_id":"NRP-2"},
              "armed":{"dispatch_id":"dispatch","deadline_ms":1797940800000},
              "cas":{"id":"reservation"},"payload":{"pr":{"head_sha":HEAD}},
              "merge_result_sha":RESULT}
    called=[]
    client=SimpleNamespace(observe_merge=lambda **kw:called.append(kw),
                           observe_delivery=lambda **kw:called.append(kw))
    def source(_):
        return FixtureMergeObservation("c"*40,1797940800900,"sha256:"+"f"*64,("NRP-2",))
    with pytest.raises(ValueError,match="stored result must agree"):
        observe_stored_fixture_merge(client,read_coordinate=lambda _:record,effect_id="effect",read_source=source)
    with pytest.raises(ValueError,match="stored result must agree"):
        observe_stored_fixture_delivery(client,read_coordinate=lambda _:record,effect_id="effect",
            read_merge_source=source,read_target_source=lambda:pytest.fail("wrong merge must not read target"),
            contract={},evaluated_at="2026-12-22T12:00:01Z")
    assert called==[]


def test_late_exact_merge_observation_is_reconciliation_not_dispatch(monkeypatch):
    from foundry import delivery_contract
    from foundry.qa_promotion import observe_stored_fixture_delivery
    from types import SimpleNamespace
    record = {"phase":"armed","envelope":{"effect_id":"effect","project":"NRP",
              "command_id":"command","issue_id":"NRP-2"},
              "armed":{"dispatch_id":"dispatch","deadline_ms":1797940800000},
              "cas":{"id":"reservation"},"payload":{"pr":{"head_sha":HEAD}},
              "merge_result_sha":RESULT}
    def source(_):
        return FixtureMergeObservation(RESULT,1797940800900,"sha256:"+"f"*64,("NRP-2",))
    called=[]
    client=SimpleNamespace(observe_merge=lambda **kw:called.append(kw) or kw,
                           observe_delivery=lambda **kw:called.append(kw) or kw)
    monkeypatch.setattr(delivery_contract,"observe_native_delivery",lambda *_a,**kw:{"status":"verified_on_target","commit":kw["commit"]})
    observed=observe_stored_fixture_merge(client,read_coordinate=lambda _:record,effect_id="effect",read_source=source)
    assert observed["payload"]["merge_commit_sha"]==RESULT
    observe_stored_fixture_delivery(client,read_coordinate=lambda _:record,effect_id="effect",
        read_merge_source=source,read_target_source=lambda:{"observed_at":"2026-12-22T12:00:01Z"},
        contract={},evaluated_at="2026-12-22T12:00:01Z")
    assert len(called)==2
    assert called[1]["payload"]["receipt"]["commit"]==RESULT


def test_two_synthetic_children_keep_invocation_local_adapter_identity(monkeypatch):
    import os
    import socket
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from foundry import issue, merge_boundary
    resolver = (issue.foundry.tracker, issue.foundry.codehost)
    children=[SyntheticQAMergeChild(SimpleNamespace(isolated_qa=True,id=f"host-{i}"),
                                    SimpleNamespace(isolated_qa=True,id=f"tracker-{i}")) for i in range(2)]
    barrier=threading.Barrier(2)
    seen={}
    def boundary(args,*,qa_adapters):
        try:
            barrier.wait(timeout=5)
            assert (issue.foundry.tracker,issue.foundry.codehost)==resolver
            seen[args[1]]=qa_adapters
        finally:
            os.close(int(args[3]))
    monkeypatch.setattr(merge_boundary,"main",boundary)
    pairs=[socket.socketpair() for _ in children]
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            runs=[executor.submit(child.merge,review_effect_id="review",issue_id=f"NRP-{i+1}",
                number="1",descriptor=pair[0].fileno(),ci_effect_id="ci")
                for i,(child,pair) in enumerate(zip(children,pairs))]
            assert all(run.result(timeout=10).returncode==0 for run in runs)
        for i,child in enumerate(children):
            assert seen[f"NRP-{i+1}"]==(child.tracker,child.codehost)
        assert (issue.foundry.tracker,issue.foundry.codehost)==resolver
    finally:
        for pair in pairs:
            for endpoint in pair:
                endpoint.close()


def test_qa_wait_never_hides_human_control_or_ordinary_pause(tmp_path, monkeypatch):
    from foundry.campaign_runtime import CampaignCommandEffectProvider
    from foundry.command_worker import EffectReceipt
    from foundry.devhub_commands import CommandLease
    from test_campaign_runtime import command
    c = replace(command(), project="NRP", state="running", lease=CommandLease("lease-1", "worker-1", 10000, 1))
    provider = object.__new__(CampaignCommandEffectProvider)
    provider.state = tmp_path
    provider.qa_fixture = None
    provider._persisted_attempt_id = lambda _: "attempt-1"
    effect = EffectReceipt(c.id, "paused", "a"*64, 0, 0, "attempt-1", 1)
    assert not provider.retains_qa_running_projection(c, effect)
    provider.qa_fixture = SimpleNamespace(permits=lambda *_: True)
    for state in ("paused", "pause-requested", "cancel-requested", "completed"):
        assert not provider.retains_qa_running_projection(replace(c, state=state), effect)
    assert not provider.retains_qa_running_projection(replace(c, projection_stale=True), effect)
    assert not provider.retains_qa_running_projection(c, replace(effect, attempt_id="other"))
    assert not provider.retains_qa_running_projection(c, replace(effect, status="completed"))


@pytest.mark.parametrize("reason,sha,attempt,expected", [
    ("qa_promotion_merge_observation_pending", None, "attempt-1", True),
    ("qa_promotion_merge_observation_pending", RESULT, "attempt-1", True),
    ("qa_promotion_merge_observation_pending", None, "other", False),
    ("qa_promotion_dispatch_held", None, "attempt-1", False),
    ("merge_ambiguous", None, "attempt-1", False),
    ("host_or_effect_failure", None, "attempt-1", True),
    ("qa_promotion_dispatch_unknown", RESULT, "attempt-1", True),
    ("qa_promotion_merge_consensus_unavailable", RESULT, "attempt-1", True),
    ("qa_promotion_tracker_reconciliation_unavailable", RESULT, "attempt-1", True),
    ("qa_promotion_tracker_reconciliation_unavailable", None, "attempt-1", False),
    ("qa_promotion_tracker_reconciliation_unavailable", HEAD, "attempt-1", False),
    ("qa_promotion_tracker_reconciliation_unavailable", RESULT, "other", False),
    ("qa_promotion_dispatch_unknown", None, "attempt-1", False),
    ("qa_promotion_merge_consensus_unavailable", HEAD, "attempt-1", False),
    ("qa_promotion_merge_consensus_unavailable", RESULT, "other", False),
    ("human_gate", RESULT, "attempt-1", False),
])
def test_qa_confirmation_wait_requires_exact_armed_result(tmp_path, monkeypatch, reason, sha, attempt, expected):
    from foundry import campaign_runtime as runtime
    from foundry.command_worker import EffectReceipt
    from foundry.devhub_commands import CommandLease
    from test_campaign_runtime import command
    c = replace(command(), project="NRP", state="running", lease=CommandLease("lease-1", "worker-1", 10000, 1))
    provider = object.__new__(runtime.CampaignCommandEffectProvider)
    provider.state = tmp_path
    provider.qa_fixture = SimpleNamespace(permits=lambda *_: True)
    provider._persisted_attempt_id = lambda _: "attempt-1"
    effect = EffectReceipt(c.id, "paused", "a"*64, 0, 0, "attempt-1", 1)
    store=SimpleNamespace(campaign=lambda _:SimpleNamespace(state="suspended",reason=reason),
        campaign_spec=lambda _:SimpleNamespace(waves=(("NRP-2",),),binding_digest="f"*64), engaged_merge_issues=lambda _:("NRP-2",),
        issue=lambda *_:{"attempt":1,"next_step":"merge"},effect=lambda *_:("exact-effect","work","intent"))
    coordinate={"phase":"armed","attempt_id":attempt,"merge_result_sha":sha,
        "payload":{"pr":{"head_sha":HEAD}},
        "envelope":{"campaign_id":c.id,"command_id":c.id,"project":c.project,"issue_id":"NRP-2",
                    "attempt":1,"step":"merge","effect_id":"exact-effect","binding_digest":"f"*64},
        "cas":{"id":"reservation-1","context_digest":"e"*64,"version":1},
        "armed":{"id":"reservation-1","context_digest":"e"*64,"dispatch_id":"dispatch-1","version":2,"deadline_ms":1000}}
    primitive=SimpleNamespace(qa_coordinate=lambda _:coordinate)
    monkeypatch.setattr(runtime,"CampaignStore",lambda _:store)
    monkeypatch.setattr(runtime,"CampaignEffectStore",lambda _:primitive)
    assert provider.retains_qa_running_projection(c,effect) is expected
    if reason == "qa_promotion_merge_observation_pending" and expected:
        for key in coordinate["envelope"]:
            with monkeypatch.context() as m:
                m.setitem(coordinate["envelope"],key,"wrong")
                assert not provider.retains_qa_running_projection(c,effect)
        for phase in ("held", "arm_intent"):
            with monkeypatch.context() as m:
                m.setitem(coordinate,"phase",phase)
                assert not provider.retains_qa_running_projection(c,effect)
        with monkeypatch.context() as m:
            m.setitem(coordinate,"armed",None)
            assert not provider.retains_qa_running_projection(c,effect)
        with monkeypatch.context() as m:
            m.setattr(store,"engaged_merge_issues",lambda _:())
            assert not provider.retains_qa_running_projection(c,effect)
