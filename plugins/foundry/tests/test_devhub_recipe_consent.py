from copy import deepcopy

import pytest

from foundry.devhub_recipe_consent import SCHEMA, verified_receipt_id


@pytest.fixture
def receipt():
    actor = "human:00000000-0000-0000-0000-000000000001"
    binding = {
        "project": "FAKE", "command_id": "cmd", "command_version": 2,
        "campaign_id": "campaign", "attempt_id": "attempt-1", "attempt": 1, "issue": "FAKE-1",
        "issue_version": 3, "pause_sequence": 8, "pr_url": "https://example.invalid/fixture/1",
        "head_sha": "a" * 40, "review_digest": "b" * 64, "ci_digest": "c" * 64,
        "effect_id": "effect", "binding_digest": "d" * 64, "request_id": "req",
        "requested_actor": actor, "expires_at": 6000, "access_epoch": 3,
        "governance_version": 4,
    }
    return {"schema_version": SCHEMA, "receipt_id": "fixture-receipt",
            "actor": actor, "accepted_at": 4000, "binding": binding}


def test_exact_current_receipt(receipt):
    assert verified_receipt_id(
        receipt, authoritative=deepcopy(receipt["binding"]), now_ms=5000,
    ) == "fixture-receipt"


@pytest.mark.parametrize("key", [
    "project", "command_id", "command_version", "campaign_id", "attempt_id",
    "issue", "issue_version", "pause_sequence", "pr_url", "head_sha", "review_digest", "ci_digest",
    "effect_id", "binding_digest", "request_id", "requested_actor", "expires_at",
    "access_epoch", "governance_version",
])
def test_any_binding_mismatch_fails_closed(receipt, key):
    expected = deepcopy(receipt["binding"])
    receipt["binding"][key] = not receipt["binding"][key]
    assert verified_receipt_id(receipt, authoritative=expected, now_ms=5000) is None


@pytest.mark.parametrize("update,now_ms", [
    ({"actor": "human"}, 5000), ({"accepted_at": 5001}, 5000),
    ({}, 6000), ({"schema_version": "v1"}, 5000),
    ({"receipt_id": ""}, 5000), ({"shadow": True}, 5000),
])
def test_wrong_actor_shape_schema_or_time_fails_closed(receipt, update, now_ms):
    expected = deepcopy(receipt["binding"])
    receipt.update(update)
    assert verified_receipt_id(receipt, authoritative=expected, now_ms=now_ms) is None


def test_withdrawn_receipt_has_no_verdict(receipt):
    assert verified_receipt_id(
        None, authoritative=receipt["binding"], now_ms=5000,
    ) is None


def test_devhub_authority_is_rechecked_without_persisting_or_fallback(tmp_path, receipt):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from foundry.campaign_runtime import FoundryPrimitiveRunner
    from foundry.devhub_recipe_consent import DevHubConsentPort

    b = receipt["binding"]
    reads = Mock(side_effect=[(receipt, deepcopy(b)), None])
    store = Mock()
    runner = FoundryPrimitiveRunner(
        tmp_path, worktree_directory=tmp_path / "work", receipts=store,
        attempt_id=b["attempt_id"], devhub_consent=DevHubConsentPort(reads),
        now_ms=lambda: 5000,
    )
    pr = SimpleNamespace(sha=b["head_sha"], url=b["pr_url"], number=1, base_sha="e" * 40)
    from foundry.campaign_coordinator import EffectEnvelope

    envelope = EffectEnvelope(
        campaign_id=b["campaign_id"], issue_id=b["issue"], attempt=b["attempt"],
        effect_id=b["effect_id"], binding_digest=b["binding_digest"], step="human-gate",
        command_id="cmd", project="FAKE", epic_id="FAKE-2", work_id="work",
        lease_id="lease", lease_expires_at=6000, snapshot_digest="8" * 64,
        policy_digest="9" * 64, selected_tier=None, cost_ceiling_cents=0,
    )
    b["request_id"] = b["effect_id"]
    review = (SimpleNamespace(proof_digest=b["review_digest"], effect_id="review"), pr.number, pr.sha, pr.base_sha)
    ci = (SimpleNamespace(proof_digest=b["ci_digest"], effect_id="ci"), pr.number, pr.sha, pr.base_sha)
    runner._review_observation = Mock(return_value=(review[0], pr, True))
    runner._ci_observation = Mock(return_value=(ci[0], pr))
    reads.side_effect = [(receipt, deepcopy(b)), None]
    assert runner._human_authority(envelope, pr=pr, review=review, ci=ci) == "fixture-receipt"
    assert runner._human_authority(envelope, pr=pr, review=review, ci=ci) is None
    assert reads.call_count == 2
    assert not store.mock_calls


def test_http_reader_fresh_auth_bound_request_never_reuses_conflict(receipt, monkeypatch):
    from email.message import Message
    import io
    import json
    from urllib.error import HTTPError

    from foundry.devhub_recipe_consent import RecipeConsentHttpReader

    token = "ephemeral-synthetic-token-for-tests"
    observed = []

    class Response(io.BytesIO):
        status = 200
        headers = Message()
        headers["Content-Type"] = "application/json"
        headers["X-DevHub-Contract"] = SCHEMA

    class Opener:
        def open(self, request, *, timeout):
            assert request.get_header("Authorization") == "Bearer " + token
            assert request.get_header("Cache-control") == "no-store"
            assert request.get_header("X-devhub-recipe-lease") == "own"
            assert timeout == 2
            observed.append((request.get_method(), request.full_url, request.data))
            if len(observed) == 1:
                return Response(json.dumps(receipt).encode())
            if len(observed) == 2:
                raise HTTPError(request.full_url, 409, "consent no longer valid", None, None)
            assert request.get_method() == "POST"
            response = Response(json.dumps(
                {"schema_version": SCHEMA, "request_id": "effect", "checked_at": 5000}
            ).encode())
            response.status = 201
            return response

    def make_opener(proxy, redirect):
        assert proxy.proxies == {}
        assert redirect.redirect_request(None, None, 302, "", None, "") is None
        return Opener()

    monkeypatch.setattr("urllib.request.build_opener", make_opener)
    reader = RecipeConsentHttpReader("http://127.0.0.1:32199", token)
    args = {"project": "FAKE", "command_id": "cmd", "request_id": "req", "lease_id": "own"}
    assert reader.get(**args) == receipt
    assert reader.get(**args) is None
    b = dict(receipt["binding"], request_id="effect")
    assert reader.publish(project="FAKE", command_id="cmd", effect_id="effect", binding=b, lease_id="own")
    assert observed[0][1].endswith("/commands/cmd/recipe-consents/req")
    assert observed[2][1].endswith("/commands/cmd/recipe-requests/effect")
    assert json.loads(observed[2][2]) == {"schema_version": SCHEMA, "binding": b}


@pytest.mark.parametrize("deadline", [False, True])
@pytest.mark.parametrize("shift", ["keep", "short_lease", "lease", "expiry", "version", "sequence", "epoch", "revoked", "receipt_expires_during_read", "lease_expires_during_final_binding"])
def test_scoped_port_rechecks_cas_before_yielding_receipt(receipt, shift, deadline):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from foundry.devhub_recipe_consent import leased_consent_port

    b = dict(receipt["binding"], request_id="effect")
    receipt["binding"] = deepcopy(b)

    def state(*, lease="own", expiry=6001, version=4, sequence=8):
        return SimpleNamespace(
            id="cmd", project="FAKE", state="paused", projection_stale=False,
            version=version, next_event_sequence=sequence,
            lease=SimpleNamespace(id=lease, worker_id="worker", expires_at=expiry),
        )

    pre = state(expiry=5500) if shift == "lease_expires_during_final_binding" else state()
    post = {"lease": state(lease="other"), "expiry": state(expiry=5000),
            "version": state(version=5), "sequence": state(sequence=9),
            "short_lease": state(expiry=5700)}.get(shift, pre)
    get_command = Mock(side_effect=[pre, post])
    time = [5000]

    def final_binding():
        assert get_command.call_count == 1
        if shift == "lease_expires_during_final_binding":
            time[0] = 5500  # Receipt remains valid until 6000; only the lease expires.
        return dict(b, access_epoch=4) if shift == "epoch" else b

    get_binding = Mock(side_effect=lambda _: b if get_binding.call_count == 1 else final_binding())
    get_receipt = Mock(return_value=None if shift == "revoked" else receipt)
    clock = Mock(side_effect=lambda: 6000 if shift == "receipt_expires_during_read" and clock.call_count == 3 else time[0])
    port = leased_consent_port(
        project="FAKE", command_id="cmd", lease_id="own", worker_id="worker",
        now_ms=clock, read_command=get_command, read_binding=get_binding,
        read_receipt=get_receipt,
    )
    if deadline:
        assert port.read_deadline(now_ms=5000, effect_id="effect") == {
            "keep": 6000, "short_lease": 5700,
        }.get(shift)
    else:
        assert port.read_authority(now_ms=5000, effect_id="effect") == (
            "fixture-receipt" if shift in {"keep", "short_lease"} else None
        )
    assert get_command.call_count == 2
    get_receipt.assert_called_once_with(project="FAKE", command_id="cmd", request_id="effect", lease_id="own")


def test_pending_is_separate_read_and_rejects_receipt_shape(receipt, monkeypatch):
    from unittest.mock import Mock

    from foundry.devhub_recipe_consent import RecipeConsentHttpReader

    client = RecipeConsentHttpReader(
        "http://127.0.0.1:32199", "ephemeral-synthetic-token-for-tests",
    )
    pending = {"schema_version": SCHEMA, "binding": receipt["binding"]}
    request = Mock(side_effect=[pending, receipt])
    monkeypatch.setattr(client, "_request", request)
    args = {"project": "FAKE", "command_id": "cmd", "effect_id": "effect", "lease_id": "own"}
    assert client.pending(**args) == receipt["binding"]
    assert client.pending(**args) is None
    request.assert_called_with(
        "GET", "/api/tracker/v1/projects/FAKE/commands/cmd/recipe-requests/effect",
        status=200, lease_id="own",
    )


def test_publication_requires_exact_named_assignment_and_pause(receipt):
    from types import SimpleNamespace

    from foundry.devhub_recipe_consent import build_publication_binding

    b = dict(receipt["binding"], request_id="effect")
    local = {k: b[k] for k in ("campaign_id", "attempt_id", "attempt", "issue", "pr_url",
                              "head_sha", "review_digest", "ci_digest", "effect_id", "binding_digest")}
    meta = {k: b[k] for k in ("access_epoch", "governance_version", "issue_version",
                             "expires_at", "project", "command_id", "issue",
                             "command_version", "pause_sequence")}
    meta["eligible_actor"] = b["requested_actor"]
    command = SimpleNamespace(
        state="paused", projection_stale=False, project=b["project"], id=b["command_id"],
        version=b["command_version"], next_event_sequence=b["pause_sequence"],
        lease=SimpleNamespace(worker_id="worker", expires_at=6001),
    )
    kwargs = dict(command=command, local=local, worker_id="worker", now_ms=5000)
    assert build_publication_binding(**kwargs, tester=b["requested_actor"], metadata=meta) == b
    assert build_publication_binding(**kwargs, tester="human", metadata=meta) is None
    assert build_publication_binding(**kwargs, tester=None, metadata=meta) is None
    assert build_publication_binding(
        **kwargs, tester=b["requested_actor"], metadata=dict(meta, pause_sequence=99),
    ) is None
    assert build_publication_binding(
        **kwargs, tester=b["requested_actor"], metadata=dict(meta, expires_at=4999),
    ) is None


def test_recipe_plan_verifies_both_digests_and_exact_map():
    from types import SimpleNamespace
    from foundry.command_worker import _digest
    from foundry.devhub_recipe_consent import PLAN_SCHEMA, verified_recipe_plan

    testers = {"FAKE-1": "human:00000000-0000-0000-0000-000000000001"}
    command = SimpleNamespace(
        project="FAKE", preview_id="preview", preview_digest="a"*64,
        snapshot_digest="b"*64, policy_digest="c"*64,
    )
    binding = {
        "schema_version": PLAN_SCHEMA, **vars(command), "preview_version": 1,
        "plan_digest": "d"*64, "access_epoch": 1, "governance_version": 2,
        "approver": next(iter(testers.values())), "expires_at": 6000, "recipe_testers": testers,
    }
    value = {"schema_version": PLAN_SCHEMA, "approved": {
        "digest": _digest(binding), "approval_id": "00000000-0000-0000-0000-000000000002",
        "approved_at": 4000, "binding": binding,
    }}
    inputs = dict(command=command, approved_digest=_digest(binding),
                  native_plan_digest="d"*64, testers=testers, now_ms=5000)
    assert verified_recipe_plan(value, **inputs) == binding
    assert verified_recipe_plan(value, **dict(inputs, native_plan_digest="e"*64)) is None
    assert verified_recipe_plan(value, **dict(inputs, now_ms=6000)) is None
    assert verified_recipe_plan(None, **inputs) is None
    corrupted = deepcopy(value)
    corrupted["approved"]["binding"]["recipe_testers"]["FAKE-1"] = "human:00000000-0000-0000-0000-000000000004"
    corrupted["approved"]["digest"] = _digest(corrupted["approved"]["binding"])
    assert verified_recipe_plan(corrupted, **inputs) is None


@pytest.mark.parametrize("mode,local,expected", [
    ("named-v2", False, False), ("local-v1", True, False), (None, False, False),
    ("named-v2", True, True), ("local-v1", False, True),
])
def test_preflight_refuses_unverified_mode_or_stale_local_authority(tmp_path, monkeypatch, mode, local, expected):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from foundry.campaign_runtime import CampaignCommandEffectProvider
    from foundry.devhub_recipe_consent import RecipeConsentHttpReader

    source = Mock()
    source.load.return_value = SimpleNamespace(recipe_testers=(("FAKE-1", "fixture"),) if local else None)
    client = Mock()
    reader_factory = Mock(return_value=SimpleNamespace(mode=lambda **_: mode))
    monkeypatch.setattr(RecipeConsentHttpReader, "from_scoped_client", reader_factory)
    provider = CampaignCommandEffectProvider(
        source, root=tmp_path, state_directory=tmp_path / "state", owner_id="worker",
        recipe_client=client,
    )
    command = SimpleNamespace(id="cmd", project="FAKE", preview_id="preview")
    assert provider.preflight_recipe_lease(command) is expected
    assert client.authorize_named_recipe_protocol.call_count == int(mode == "named-v2" and local)


def test_native_claim_preserves_old_header_and_marks_only_prequalified_named(monkeypatch):
    from foundry.devhub_commands import DevHubCommandClient
    from test_devhub_command_worker import command, raw_command
    from unittest.mock import Mock
    from dataclasses import replace

    c = DevHubCommandClient(url="http://127.0.0.1:39199", token="disposable-token-only-for-qa")
    req = Mock(return_value=raw_command())
    monkeypatch.setattr(c, "_request", req)
    cmd = command()
    params = dict(worker_id="worker", lease_seconds=60, idempotency_key="a"*64)
    c.claim(cmd, **params)
    assert "recipe_capability" not in req.call_args.kwargs
    c.authorize_named_recipe_protocol(cmd)
    c.claim(cmd, **params)
    assert req.call_args.kwargs["recipe_capability"] == "devhub-foundry-recipe-mode.v2"
    c.claim(replace(cmd, preview_id="wrong"), **params)
    assert "recipe_capability" not in req.call_args.kwargs

    paused = replace(cmd, state="paused", preview_id="other-preview")
    event = dict(
        event_id="event-1", sequence=paused.next_event_sequence, event_type="running",
        occurred_at=5000, lease_id="lease-1", idempotency_key="b"*64,
        attempt_id="attempt-1", issue_id="DEVHUB-21",
        receipts=dict.fromkeys(("pr", "review", "ci", "merge", "epic_closure")),
    )
    with pytest.raises(ValueError, match="hors commande"):
        c.append_event(paused, **event)
    c.authorize_named_recipe_protocol(paused)
    c.append_event(paused, **event)
    assert req.call_args.kwargs["recipe_capability"] == "devhub-foundry-recipe-mode.v2"


@pytest.mark.parametrize("authorized", [True, False])
def test_private_merge_bridge_sends_only_bounded_deadline(monkeypatch, authorized):
    import os
    from foundry import issue, merge_boundary

    monkeypatch.setattr(merge_boundary.time, "time_ns", lambda: 5_000_000_001)
    monkeypatch.setattr(merge_boundary.time, "monotonic_ns", lambda: 2_000_000_000)

    def simulate_native_merge(_issue_id, _number, *, before_codehost_write, ci_effect_id, review_effect_id):
        assert ci_effect_id == "effect-ci-1"
        permission = before_codehost_write(head="f" * 40)
        assert permission == {"deadline_ms": 6000, "monotonic_ns": 2_999_999_999, "issue_version": 3}
        merge_boundary.require_live_deadline(permission)

    monkeypatch.setattr(issue, "merge", simulate_native_merge)
    with merge_boundary.bridge(lambda _: (6000, 3) if authorized else None) as (fd, invoked, failed, unsent):
        cli = ["effect-review", "DEMO-1", "1", str(os.dup(fd)), "effect-ci-1"]
        if authorized:
            merge_boundary.main(cli)
        else:
            with pytest.raises(SystemExit, match="boundary refused"):
                merge_boundary.main(cli)
    assert bool(invoked) is authorized
    assert bool(failed) is not authorized
    assert not unsent


def test_private_merge_bridge_clock_rewinds_inside_remote_authorization(monkeypatch):
    import os
    from foundry import issue, merge_boundary

    wall = [5_000_000_000]
    monotonic = [2_000_000_000]
    monkeypatch.setattr(merge_boundary.time, "time_ns", lambda: wall[0])
    monkeypatch.setattr(merge_boundary.time, "monotonic_ns", lambda: monotonic[0])

    def remote_reads(_coordinates):
        # Trusted check finishes after the original physical expiry although
        # the stepped-back wall time would allow a new unanchored deadline.
        monotonic[0] += 1_100_000_000
        wall[0] -= 200_000_000
        return 6000, 3

    def simulate_native_merge(_issue_id, _number, *, before_codehost_write, ci_effect_id, review_effect_id):
        permission = before_codehost_write(head="f" * 40)
        assert permission["monotonic_ns"] == 0
        merge_boundary.require_live_deadline(permission)
        pytest.fail("A clock rewind must not permit dispatch")

    monkeypatch.setattr(issue, "merge", simulate_native_merge)
    with merge_boundary.bridge(remote_reads) as (fd, invoked, failed, unsent):
        cli = ["effect-review", "DEMO-1", "1", str(os.dup(fd)), "effect-ci-1"]
        with pytest.raises(merge_boundary.BoundaryRefused, match="deadline"):
            merge_boundary.main(cli)
    assert invoked and not failed and unsent


@pytest.mark.parametrize("which,elapsed", [(1, False), (1, True), (2, True)])
def test_pending_clock_remains_bounded_when_receipt_deadline_is_shorter(receipt, monkeypatch, which, elapsed):
    from types import SimpleNamespace

    from foundry.authority_producer import _AuthorityClock
    from foundry.devhub_recipe_consent import BoundPending, leased_consent_port

    monotonic = [20_000_000_000]
    monkeypatch.setattr("time.monotonic_ns", lambda: monotonic[0])
    binding = dict(receipt["binding"], request_id="effect")
    receipt["binding"] = binding
    calls = []

    def read_binding(_local):
        calls.append(len(calls) + 1)
        clock = _AuthorityClock()
        clock.record(5_950 if calls[-1] == which else 5_000, monotonic[0])
        # Inner authority expires at 7000; receipt's earlier 6000 expiry
        # must preserve the same offset rather than having a new lifetime.
        return BoundPending(binding, clock.deadline(7_000))

    def get_command(_identifier):
        if len(calls) == 2 and elapsed:
            monotonic[0] += 60_000_000
        return SimpleNamespace(id="cmd", project="FAKE", state="paused", projection_stale=False,
                               version=4, next_event_sequence=8,
                               lease=SimpleNamespace(id="own", worker_id="worker", expires_at=8_000))

    port = leased_consent_port(project="FAKE", command_id="cmd", lease_id="own", worker_id="worker",
                               now_ms=lambda: 5_000, read_command=get_command, read_binding=read_binding,
                               read_receipt=lambda **_kw: receipt)
    observed = port.read_verified_authority(now_ms=5_000, effect_id="effect")
    assert calls == [1, 2]
    if elapsed:
        assert observed is None
    else:
        assert observed.deadline_ms == 6_000
        assert observed.deadline.monotonic_ns == 20_049_000_001
