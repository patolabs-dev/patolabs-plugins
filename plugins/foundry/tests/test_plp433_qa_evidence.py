"""Check the exported synthetic qualification observations; no live effects."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "docs" / "qualification"


@pytest.mark.parametrize("case,durations", [
    ("missing", (31624, 1088, 831)),
    ("revoked", (31347, 820, 776)),
])
def test_native_qa_receipts(case, durations):
    result = json.loads((ROOT / f"plp-433-native-qa-{case}.json").read_text())
    assert result["schema"] == "plp433-native-qa.v1"
    assert result["scope"] == {
        "adapters": "synthetic", "database": "disposable-postgresql",
        "transport": "native-http", "provider": "inert-fixture", "production": False,
    }
    o = result["observations"]
    pause, consent, running = o["pause"], o["consent"], o["running"]
    assert pause["command_id"] == consent["command_id"] == running["command_id"]
    assert pause["issue_id"] == consent["issue_id"] == running["issue_id"]
    assert pause["attempt_id"] == consent["attempt_id"] == running["attempt_id"]
    assert pause["lease_id"] == o["original_lease"]["id"] == o["expiry"]["lease_id"] != running["lease_id"]
    assert pause["sequence"] + 1 == consent["pause_sequence"] == running["sequence"]
    assert o["process_exit"] == {"code": None, "signal": "SIGKILL"}
    refusal = o["refusal"]
    assert refusal["kind"] == f"authority-{case}"
    assert refusal["append_count"] == 0
    assert refusal["event_ids_before"] == refusal["event_ids_after"]
    assert pause["event_id"] in refusal["event_ids_before"]
    assert running["event_id"] not in refusal["event_ids_before"]
    assert refusal["worker_report"]["snapshot_removed"] is True
    assert refusal["worker_report"]["snapshot_prior_checked_at_ms"] < refusal["worker_report"]["snapshot_prior_valid_until_ms"]
    assert pause["received_at_ms"] < consent["accepted_at_ms"] <= refusal["at_ms"] < o["expiry"]["expired_at_ms"]
    assert o["expiry"]["expired_at_ms"] <= o["expiry"]["observed_unknown_at_ms"] <= running["worker_started_at_ms"]
    assert running["occurred_at_ms"] <= running["received_at_ms"]
    assert running["event_count"] == 1 and running["receipt_slots_empty"] is True
    assert tuple(running["received_at_ms"] - value for value in (
        consent["accepted_at_ms"], o["expiry"]["expired_at_ms"], running["worker_started_at_ms"],
    )) == durations
