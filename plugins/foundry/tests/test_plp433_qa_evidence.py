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


@pytest.mark.parametrize("case", ["missing", "revoked"])
@pytest.mark.parametrize("generation, runtime_hash", [
    ("g3", "9d3323ca89a95fd62e3b26fab67521cbe1d49b29bf862f22fa1b9886e8d8edb2"),
    ("g4", "00e9e4f3b3b819a7685f48a5691a3201496e5f102306913a239f2213d43fa47b"),
    ("g5", "2659dded436078b1b84f74a04cb8bf47b69951afae647db752bc8d872e7e7da9"),
    ("g6", "2659dded436078b1b84f74a04cb8bf47b69951afae647db752bc8d872e7e7da9"),
    ("g7", "2659dded436078b1b84f74a04cb8bf47b69951afae647db752bc8d872e7e7da9"),
    ("g8", "fddad44cdffdbeb80e4119507d5b4a856917ab572e8fc04cb6325a711d3791d5"),
    ("g9", "88e37a7c755724638017415387e8838fca0906a8256c4468abe794f080bac66b"),
    ("g10", "2e651e7292e7a449ae94eee4c97192db5dab476d0aeea0d347ccc8625ad29beb"),
    ("g11", "cf33b637d3f926bc4dd6650de60df2f9df86dd136f660f30574eed385c90c48e"),
    ("g12", "cf33b637d3f926bc4dd6650de60df2f9df86dd136f660f30574eed385c90c48e"),
    ("g13", "cf33b637d3f926bc4dd6650de60df2f9df86dd136f660f30574eed385c90c48e"),
])
def test_native_vm_cold_boot_receipts(case, generation, runtime_hash):
    """Each exact revision used independent Linux kernels and the same retained disk."""
    from uuid import UUID

    suffix = "" if generation == "g3" else f"-{generation}"
    result = json.loads((ROOT / f"plp-433-native-vm{suffix}-{case}.json").read_text())
    assert result["schema"] == "plp433-native-qa.v1"
    assert result["devhub_revision"] == "50a82a3b1d7787ddb5e3705ec0d4e059554ada28"
    assert result["scope"] == {
        "adapters": "synthetic", "database": "disposable-postgresql",
        "transport": "native-http", "provider": "inert-fixture", "production": False,
    }
    producer_hash = {
        "g3": "65d2a20b36e985b507212738b159d19b04e7513aa29e8b8e127bf3eca7adf3c5",
        "g4": "65d2a20b36e985b507212738b159d19b04e7513aa29e8b8e127bf3eca7adf3c5",
        "g5": "036d586aee88e86cd55f323d053d214716ab317e7627b3cc6818a87af84d3933",
        "g6": "cebe8ec0b7c5dd1577a858f868dbab840c861f24bdf183733419994830288b75",
        "g7": "4dd0a473a862bc1c177bb9b2177385c3b90b3ee3834472a348253237b23357ad",
        "g8": "9fe8f757e3542af94ebf7601743e14011c1fafbe53f9ac51476b099637311639",
        "g9": "0b9a32ed15105c2f42c9f084223c90142e777ee78c581be7772a722067216192",
        "g10": "510faca0343bbcf984b8685344f96115cf40c8ecae1944f766c836e5ecb50aea",
        "g11": "39005c4cc5363171a2f0cdcc2b0faff65bbce949190905de245e1f02a67a40a1",
        "g12": "8f33392fb63f82b94b3031788fb741f55e06608b1119b00ee94c87dbaee9abd2",
        "g13": "00e2385c4ee8a2ecf1334f44d72e13bc8507f2ec748bb8050c6bfc726ceb91d8",
    }[generation]
    assert result["source_hashes"]["foundry"] == {
        "authority_producer.py": producer_hash,
        "command_runtime.py": runtime_hash,
        "command_worker.py": "592365bf4f795bf316d17601a66ce4b883e1a67280fef1495b20cb9f90e195a1",
    }
    assert set(result["source_hashes"]["harness"]) == {
        "run.sh", "check.ts", "foundry_worker.py", "vmctl.py", "guest-entry.py",
        "plp433-disposable-qa.service",
    }
    assert all(len(value) == 64 for value in result["source_hashes"]["harness"].values())
    o = result["observations"]
    pause, consent, running, expiry, refusal = (o[key] for key in (
        "pause", "consent", "running", "expiry", "refusal"))
    assert pause["command_id"] == consent["command_id"] == running["command_id"]
    assert pause["issue_id"] == consent["issue_id"] == running["issue_id"]
    assert pause["attempt_id"] == consent["attempt_id"] == running["attempt_id"]
    assert pause["lease_id"] == o["original_lease"]["id"] == expiry["lease_id"] != running["lease_id"]
    assert pause["sequence"] + 1 == consent["pause_sequence"] == running["sequence"]
    assert o["process_exit"] == {"code": 255, "signal": None}  # SSH disconnect, not a Linux exit code
    host = o["host_lifecycle"]
    assert host["kind"] == "isolated-qemu-linux"
    assert host["network"] == "qemu-restrict-single-guestfwd"
    before, stopped, replacement = (host[key] for key in (
        "original_running", "original_stopped", "replacement_completed"))
    assert UUID(before["boot_id"]) == UUID(stopped["boot_id"]) != UUID(replacement["boot_id"])
    assert before["disk_inode"] == stopped["disk_inode"] == replacement["disk_inode"] > 0
    assert before["running"] is True and stopped["running"] is False
    assert all(stopped[key] is True for key in ("qemu_exited", "qmp_unavailable", "ssh_unavailable"))
    assert replacement["service"] == "plp433-disposable-qa.service"
    report = replacement["guest_report"]
    assert report["exit_code"] == 0 and report["boot_id"] == replacement["boot_id"]
    assert UUID(report["systemd_invocation"])
    assert refusal["kind"] == f"authority-{case}"
    assert refusal["append_count"] == 0
    assert refusal["event_ids_before"] == refusal["event_ids_after"]
    assert pause["event_id"] in refusal["event_ids_before"]
    assert running["event_id"] not in refusal["event_ids_before"]
    assert refusal["worker_report"]["snapshot_removed"] is True
    assert refusal["worker_report"]["snapshot_prior_checked_at_ms"] < refusal["worker_report"]["snapshot_prior_valid_until_ms"]
    # Use host/DevHub timestamps; guest wall clock can be slightly skewed.
    assert pause["received_at_ms"] < refusal["at_ms"] <= stopped["stopped_observed_at_ms"]
    assert stopped["stopped_observed_at_ms"] <= consent["accepted_at_ms"] < expiry["expired_at_ms"]
    assert expiry["expired_at_ms"] <= expiry["observed_unknown_at_ms"] <= running["worker_started_at_ms"]
    assert running["worker_started_at_ms"] <= replacement["recovery_requested_at_ms"]
    assert replacement["recovery_requested_at_ms"] <= running["received_at_ms"] <= replacement["guest_report_observed_at_ms"]
    assert running["event_count"] == 1 and running["receipt_slots_empty"] is True
