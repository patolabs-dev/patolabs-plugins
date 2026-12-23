"""Private observer process: independently read exact synthetic source facts."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sys

from foundry.campaign_runtime import CampaignEffectStore
from foundry.qa_promotion import (
    FixtureMergeObservation, QAPromotionHttpClient,
    observe_stored_fixture_merge, observe_stored_fixture_delivery,
)

packet = json.load(sys.stdin)
store = CampaignEffectStore(Path(packet["state_dir"]) / "campaigns" / packet["command"] / "primitive-receipts.sqlite3")


def merged(pr):
    facts = json.loads(Path(packet["merge_facts"]).read_text())
    assert facts["pr"] == pr
    return FixtureMergeObservation(facts["merge_commit_sha"], facts["merged_at_ms"],
                                   facts["artifact_id"], tuple(facts["ticket_ids"]))


client = QAPromotionHttpClient(packet["base"], packet["token"], enabled=True,
                               isolated_qa=True, projects=("NRP", "NRS"))


class SourcePublishingClient:
    def observe_merge(self, **request):
        Path(packet["server_merge_path"]).write_text(json.dumps(request["payload"]))
        return client.observe_merge(**request)


class TargetPublishingClient:
    def observe_delivery(self, **request):
        result = client.observe_delivery(**request)
        return {**result, "receipt": request["payload"]["receipt"]} if result is not None else None


try:
    if packet["mode"] == "merge":
        result = observe_stored_fixture_merge(SourcePublishingClient(), read_coordinate=store.qa_coordinate,
            effect_id=packet["effect_id"], read_source=merged)
    else:
        def target():
            return json.loads(Path(packet["target_path"]).read_text())
        result = observe_stored_fixture_delivery(TargetPublishingClient(), read_coordinate=store.qa_coordinate,
            effect_id=packet["effect_id"], read_merge_source=merged, read_target_source=target,
            contract=packet["contract"],
            evaluated_at=packet.get("evaluated_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
except ValueError:
    if not packet.get("expect_refused"):
        raise
    result = {"refused": True, "before_receipt": True}

if result is None and packet.get("expect_refused"):
    result = {"refused": True, "before_receipt": False}
assert result is not None, "observer route refused durable proof"
print(json.dumps(result))
