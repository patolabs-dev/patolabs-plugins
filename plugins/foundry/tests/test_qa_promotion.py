"""Synthetic QA only: native runner, inherited boundary, real issue.merge."""
import os
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from foundry import issue, merge_boundary, write
from foundry.campaign_coordinator import CampaignRevalidationError, EffectEnvelope, StepReceipt, _digest
from foundry.campaign_runtime import CampaignEffectStore, FoundryPrimitiveRunner
from foundry.devhub_recipe_consent import DevHubConsentPort
from foundry.qa_promotion import (
    FixtureMergeObservation, QAPromotionHttpClient, observe_stored_fixture_merge,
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

    def status(self, **request):
        self.events.append("status")
        assert request["reservation_id"] == self.cas["id"]
        return {**getattr(self, "arm_response", {}), "dispatch_authority": False}


@pytest.mark.parametrize("mode", ["ok", "busy", "lost", "lost_merge", "base_drift", "crash_armed"])
def test_native_qa_boundary(tmp_path, monkeypatch, mode):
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
    host = SimpleNamespace(name="github", resolve_repo=lambda: "acme/demo", get_pr=read_pr,
                           merge_pr=merge, delete_branch=lambda *_: None)
    monkeypatch.setattr(issue.foundry, "tracker", lambda: tracker)
    monkeypatch.setattr(issue.foundry, "codehost", lambda: host)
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
    runner = FoundryPrimitiveRunner(tmp_path, worktree_directory=tmp_path / "trees", receipts=Receipts(tmp_path / "effects.sqlite3"),
                                    attempt_id="attempt-1", devhub_consent=DevHubConsentPort(lambda _: None),
                                    qa_promotion=promotion)
    runner.worktree = lambda *_: tmp_path
    runner._codehost_coordinates = lambda _: (tmp_path, host, "acme/demo", read_pr())
    # Authenticated receipt transport verdict; native child PR/CI/review rechecks stay real.
    runner._human_authority = lambda *_a, **_kw: "receipt-1"
    runner._read_named_authority = lambda *_a, **_kw: (int(time.time() * 1000) + 60_000, 3)
    def child(argv, **_kwargs):
        try:
            merge_boundary.main([argv[-5], argv[-4], argv[-3], str(os.dup(int(argv[-2]))), argv[-1]])
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from None
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    runner._run = child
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
    else:
        with pytest.raises((CampaignRevalidationError, RuntimeError)):
            runner.merge_issue(envelope, engage=engage)
    assert len(journal) == (1 if mode in {"ok", "lost_merge"} else 0)
    assert markers == ([True] if mode in {"ok", "lost_merge", "base_drift", "crash_armed"} else [])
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
        )
        recovered._codehost_coordinates = runner._codehost_coordinates
        if mode == "lost_merge":
            recovered.merge_issue(envelope, engage=None)
            assert len(journal) == 1
        else:
            with pytest.raises(CampaignRevalidationError, match="dispatch_held"):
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
        observed_at = datetime.fromtimestamp((journal[0].merged_at_ms + 1) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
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


@pytest.mark.parametrize("mode,approved,scoped", [
    ("named-v2", True, True), ("local-v1", True, True),
    ("named-v2", False, True), ("named-v2", True, False),
])
def test_native_provider_composes_only_exact_named_fixture(tmp_path, monkeypatch, mode, approved, scoped):
    from foundry import campaign_runtime as runtime
    from foundry.command_worker import ExecutionAuthorization, _binding_digest
    from foundry.qa_promotion import QAPromotionFixture
    from test_campaign_runtime import command, observation, FakeRouting, FakeEscalationStore

    item = replace(command(), project="NRP", epic_id="NRP-1")
    authority = SimpleNamespace(observation=observation(), waves=(("NRP-2",),), blockers=(),
                                recipe_testers=(("NRP-2", "fixture-tester"),))
    source = SimpleNamespace(load=lambda _: authority, now_ms=lambda: 10_000)
    client = QAPromotionHttpClient("http://127.0.0.1:8000", "x" * 32, enabled=True,
                                   isolated_qa=True, projects=("NRP", "NRS"))
    assembled = []
    def fixture_primitive(*args, **kwargs):
        runner = FoundryPrimitiveRunner(*args, **kwargs)
        assembled.append(runner)
        return runner
    fixture = QAPromotionFixture(
        client, (("NRP", item.id, _binding_digest(item) if scoped else "e" * 64),),
        fixture_primitive, lambda *_a, **_kw: object(),
        SimpleNamespace(isolated_qa=True, get_pr=lambda *_: None,
                        merge_pr=lambda *_: None, resolve_repo=lambda *_: "fixture/repo"),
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
