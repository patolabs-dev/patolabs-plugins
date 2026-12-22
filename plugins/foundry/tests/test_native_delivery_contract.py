"""Portable delivery evidence: only read facts about the exact deployed subject."""
import copy
import inspect
import json

import pytest

from foundry import delivery_contract as gate


PROJECT = "fixture-org/sample"
SHA = "a" * 40
OTHER_SHA = "b" * 40
IMAGE = "sha256:" + "a" * 64
OTHER_IMAGE = "sha256:" + "b" * 64
BUILD = "build:123"
START = "2026-12-01T10:00:00Z"
OBSERVED = "2026-12-01T10:02:00Z"
NOW = "2026-12-01T10:03:00Z"


def contract(kind="oci_runtime"):
    return {
        "schema": gate.NATIVE_DELIVERY_CONTRACT_SCHEMA,
        "project": PROJECT,
        "target": {"id": "test_target", "kind": kind},
        "source": {"id": "fixture_source", "adapter": kind + "_readonly", "version": "v1"},
        "max_age_seconds": 120,
    }


def observed(kind="oci_runtime", **overrides):
    expected = contract(kind)
    return {
        "schema": gate.NATIVE_DELIVERY_OBSERVATION_SCHEMA,
        "project": PROJECT,
        "target": expected["target"],
        "source": expected["source"],
        "commit": SHA,
        "artifact_id": IMAGE if kind == "oci_runtime" else BUILD,
        "observed_at": OBSERVED,
        "state": "present",
        "checks": {"smoke": True, "healthy" if kind == "oci_runtime" else "installed": True},
        **overrides,
    }


def receipt(kind="oci_runtime", observation=None, **kw):
    return gate.observe_native_delivery(
        contract(kind), commit=SHA, artifact_id=IMAGE if kind == "oci_runtime" else BUILD,
        ticket_ids=["EX-2", "EX-1"], not_before=START,
        evaluated_at=NOW, observation=observation, **kw,
    )


@pytest.mark.parametrize("kind", ["oci_runtime", "installed_build"])
def test_exact_fresh_target_identity_and_checks_yield_verified(kind):
    proof = observed(kind)
    result = receipt(kind, proof)
    assert result["status"] == "verified_on_target"
    assert result["observation"] == proof
    assert result["subject"]["ticket_ids"] == ["EX-1", "EX-2"]
    assert result["subject"]["commit"] == SHA
    assert result["target"] == proof["target"]
    assert result["source"] == proof["source"]
    assert result["evaluated_at"] == NOW
    assert len(result["contract"]["digest"]) == 64
    proof["checks"]["smoke"] = False
    assert result["observation"]["checks"]["smoke"] is True


def test_a_merge_or_wake_is_not_delivery_confirmation():
    assert receipt()["status"] == "merged"
    wake = {"kind": "deployment_status", "status": "success", "commit": SHA}
    result = receipt(observation=wake)
    assert (result["status"], result["reason"]) == ("pending", "unsupported-observation")
    assert result["observation"] is None
    assert "wake" not in inspect.signature(gate.observe_native_delivery).parameters


@pytest.mark.parametrize(("overrides", "status", "reason"), [
    ({"commit": OTHER_SHA}, "pending", "different-commit-observed"),
    ({"artifact_id": OTHER_IMAGE}, "failed", "different-artifact-observed"),
    ({"commit": None}, "pending", "unknown-artifact-or-commit"),
    ({"artifact_id": None}, "pending", "unknown-artifact-or-commit"),
    ({"project": "fixture-org/not-sample"}, "failed", "wrong-project"),
    ({"target": {"id": "not_this_target", "kind": "oci_runtime"}}, "failed", "wrong-target"),
    ({"source": {"id": "other_source", "adapter": "oci_runtime_readonly", "version": "v1"}},
     "failed", "wrong-source"),
    ({"observed_at": "2026-12-01T09:59:59Z"}, "pending", "stale-observation"),
    ({"observed_at": "2026-12-01T10:00:00Z"}, "pending", "stale-observation"),
    ({"observed_at": "2026-12-01T10:03:01Z"}, "pending", "future-observation"),
    ({"state": "pending"}, "pending", "source-pending"),
    ({"state": "unavailable"}, "pending", "source-unavailable"),
    ({"state": "failed"}, "failed", "source-failed"),
    ({"checks": {"healthy": True, "smoke": False}}, "failed", "required-check-failed"),
    ({"checks": {"healthy": True, "smoke": None}}, "pending", "required-check-unknown"),
    ({"checks": {"healthy": True}}, "pending", "required-check-unknown"),
    ({"checks": {"healthy": True, "smoke": 1}}, "pending", "unsupported-observation"),
])
def test_incomplete_bad_stale_and_unbound_evidence_is_never_verified(overrides, status, reason):
    result = receipt(observation=observed(**overrides))
    assert (result["status"], result["reason"]) == (status, reason)
    if reason in {"wrong-project", "wrong-source", "wrong-target"}:
        assert result["observation"] is None


def test_namespace_kind_and_build_install_are_checked():
    other_kind = receipt(observation=observed("installed_build"))
    assert other_kind["reason"] == "wrong-target"
    assert receipt("installed_build", observed("installed_build", checks={
        "installed": False, "smoke": True,
    }))["reason"] == "required-check-failed"
    assert receipt("installed_build", observed("installed_build", checks={
        "installed": None, "smoke": True,
    }))["reason"] == "required-check-unknown"


def test_stale_evidence_uses_subject_lower_bound_even_inside_max_age():
    late_subject = gate.observe_native_delivery(
        contract(), commit=SHA, artifact_id=IMAGE, ticket_ids=["EX-1"],
        not_before="2026-12-01T10:02:01Z", evaluated_at=NOW, observation=observed(),
    )
    assert late_subject["reason"] == "stale-observation"


@pytest.mark.parametrize("field", ["url", "hook", "command", "token", "promotion", "rollback"])
def test_contract_and_proof_do_not_accept_executable_or_payload_fields(field):
    bad = contract()
    bad["source"][field] = "not-a-secret-test-value"
    with pytest.raises(gate.DeliveryContractError, match="unsupported fields"):
        gate.validate_native_delivery_contract(bad)
    result = receipt(observation=observed(**{field: "not-a-secret-test-value"}))
    assert result["reason"] == "unsupported-observation"
    assert "not-a-secret-test-value" not in json.dumps(result)


def test_contract_and_expected_subject_validation_fail_closed():
    snapshot = contract()
    reversed_keys = dict(reversed(list(snapshot.items())))
    c1 = gate.validate_native_delivery_contract(snapshot)
    c2 = gate.validate_native_delivery_contract(reversed_keys)
    assert c1 == c2
    snapshot["source"]["id"] = "modified"
    assert c1["source"]["id"] == "fixture_source"
    for extra in (
        {"source": {"id": "fixture_source", "adapter": "custom", "version": "v1"}},
        {"target": {"id": "http://example.test/target", "kind": "oci_runtime"}},
        {"max_age_seconds": True},
    ):
        with pytest.raises(gate.DeliveryContractError):
            gate.validate_native_delivery_contract({**contract(), **extra})
    for extra in (
        {"ticket_ids": ["EX-1", "EX-1"]}, {"artifact_id": "main"},
        {"commit": SHA[:7]}, {"evaluated_at": "2026-12-01T09:59:00Z"},
    ):
        args = {
            "commit": SHA, "artifact_id": IMAGE, "ticket_ids": ["EX-1"],
            "not_before": START, "evaluated_at": NOW,
        }
        with pytest.raises(gate.DeliveryContractError):
            gate.observe_native_delivery(contract(), **(args | extra))


def test_repeated_observation_is_deterministic_and_does_not_run_provider(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("pure native observation must not open a provider transport")

    monkeypatch.setattr(gate.urllib.request, "build_opener", forbidden)
    first = receipt(observation=observed())
    second = receipt(observation=copy.deepcopy(observed()))
    assert first == second
