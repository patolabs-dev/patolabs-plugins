"""Synthetic QA entry: actual provider launch/resume and durable coordinator."""
import json
import os
from pathlib import Path

from foundry.campaign_coordinator import CampaignStore
from foundry.command_worker import _binding_digest
from foundry.qa_promotion import QAPromotionHttpClient
from qa_native_fixture import native_coordinates, native_provider


def test_native_qa_campaign(monkeypatch):
    packet = json.loads(os.environ["QA_PAIRED_COORD"])
    if os.environ.get("QA_PAIRED_DIGEST_ONLY"):
        print(json.dumps(native_coordinates(packet, monkeypatch)))
        return
    client = QAPromotionHttpClient(packet["base"], packet["token"], enabled=True,
                                   isolated_qa=True, projects=("NRP", "NRS"))
    provider, command, authorization = native_provider(packet, monkeypatch, client)
    prior = provider.resolve(command.id, _binding_digest(command))
    database = Path(packet["state_dir"]) / "campaigns" / command.id / "campaign.sqlite3"
    if packet["mode"] == "recover":
        assert prior is not None
        before = CampaignStore(database)
        assert before.issue(command.id, packet["issue"])["merge_dispatch_started"] is True
        assert before.effect(command.id, packet["issue"], 1, "merge")[2] == "intent"
    if prior is None:
        result = provider.launch(command, authorization, effect_id=command.id,
            heartbeat=lambda: command, reconcile_capacity=lambda _: None)
    elif prior.status == "completed":
        # Terminal commands are resolved, never resumed or dispatched again.
        assert packet["mode"] == "replay"
        result = prior
    else:
        result = provider.resume(command, prior, authorization,
            heartbeat=lambda: command, reconcile_capacity=lambda _: None)
    store = CampaignStore(database)
    row = store.campaign(command.id)
    merge = store.effect(command.id, packet["issue"], 1, "merge")
    assert merge is not None, row.reason
    evidence = {"merge_count": 0, "markers": 0, "native_state": row.state,
                "native_reason": row.reason, "effect_id": merge[0],
                "coordinator_merge_status": merge[2]}
    facts_path = Path(packet["merge_facts"])
    if packet["mode"] == "busy":
        assert (result.status, row.reason) == ("paused", "qa_promotion_busy")
        assert merge[2] == "intent" and not facts_path.exists()
        assert not store.issue(command.id, packet["issue"])["merge_dispatch_started"]
    else:
        assert facts_path.exists(), (row.state, row.reason, result.status)
        facts = json.loads(facts_path.read_text())
        assert facts["coordinator_dispatch_started"] is True
        assert facts["coordinator_effect_id"] == merge[0]
        if packet["mode"] == "lost_merge":
            assert row.reason == "host_or_effect_failure" and merge[2] == "intent"
            assert store.issue(command.id, packet["issue"])["merge_dispatch_started"]
        else:
            assert (result.status, row.reason) == ("completed", None)
            assert merge[2] == "completed"
            assert store.effect(command.id, command.epic_id, 1, "sync-parent-acceptance")[2] == "completed"
            assert store.effect(command.id, command.epic_id, 1, "close-epic")[2] == "completed"
        from foundry.campaign_runtime import CampaignEffectStore
        primitive = provider.state / "campaigns" / command.id / "primitive-receipts.sqlite3"
        durable = CampaignEffectStore(primitive).qa_coordinate(merge[0])
        assert durable["phase"] == "armed"
        evidence.update(merge_count=1, markers=1,
            merge_commit_sha=facts["merge_commit_sha"], merged_at_ms=facts["merged_at_ms"],
            artifact_id=facts["artifact_id"], ticket_ids=facts["ticket_ids"],
            reservation_id=durable["cas"]["id"], dispatch_id=durable["armed"]["dispatch_id"])
    print("PAIR_RESULT=" + json.dumps(evidence))
