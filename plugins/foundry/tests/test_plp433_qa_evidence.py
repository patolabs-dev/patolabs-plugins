"""Check the exported synthetic qualification observations; no live effects."""
import json
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "docs" / "qualification"


@pytest.mark.parametrize("case,durations", [
    ("missing", (31959, 1126, 1061)),
    ("revoked", (32061, 1244, 1123)),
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
    assert o["process_exit"] == {"code": 137, "signal": None}
    host = o["host_lifecycle"]
    assert host["kind"] == "isolated-linux-container-executor"
    assert host["internal_network"] is True
    before, stopped, replacement = (host[key] for key in
                                    ("original_running", "original_stopped", "replacement_completed"))
    assert before["id"] == stopped["id"] != replacement["id"]
    assert before["image"] == stopped["image"] == replacement["image"]
    assert before["running"] is True and stopped["running"] is False
    assert stopped["exit_code"] == 137
    assert replacement["running"] is False and replacement["exit_code"] == 0
    def to_ms(value):
        return int(datetime.fromisoformat(value).timestamp() * 1000)

    assert to_ms(stopped["finished_at"]) <= consent["accepted_at_ms"]
    assert to_ms(stopped["finished_at"]) < o["expiry"]["expired_at_ms"]
    assert to_ms(replacement["started_at"]) >= o["expiry"]["expired_at_ms"]
    assert to_ms(replacement["started_at"]) <= running["received_at_ms"]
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
