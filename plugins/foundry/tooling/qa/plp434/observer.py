"""Private observer process. Reads exact persisted coordinate and synthetic source separately."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
from foundry.campaign_runtime import CampaignEffectStore
from foundry.qa_promotion import (FixtureMergeObservation,QAPromotionHttpClient,
    observe_stored_fixture_merge,observe_stored_fixture_delivery)
d=json.load(sys.stdin)
store=CampaignEffectStore(Path(d["state_dir"])/"campaigns"/d["command"]/"primitive-receipts.sqlite3")
coordinate=store.qa_coordinate
def merged(pr):
    facts=json.loads(Path(d["merge_facts"]).read_text())
    assert facts.pop("pr")==pr
    return FixtureMergeObservation(facts["merge_commit_sha"],facts["merged_at_ms"],facts["artifact_id"],tuple(facts["ticket_ids"]))
client=QAPromotionHttpClient(d["base"],d["token"],enabled=True,isolated_qa=True,projects=("NRP","NRS"))
if d["mode"]=="merge":
    class SourcePublishingClient:
        def observe_merge(self, **kw):
            Path(d["server_merge_path"]).write_text(json.dumps(kw["payload"]))
            return client.observe_merge(**kw)
    result=observe_stored_fixture_merge(SourcePublishingClient(),read_coordinate=coordinate,effect_id=d["effect_id"],read_source=merged)
else:
    def fetch(): return json.loads(Path(d["target_path"]).read_text())
    facts=fetch()
    contract={"schema":"foundry-native-delivery-contract.v1","project":facts["project"],"target":facts["target"],"source":facts["source"],"max_age_seconds":300}
    result=observe_stored_fixture_delivery(client,read_coordinate=coordinate,effect_id=d["effect_id"],
            read_merge_source=merged,read_target_source=fetch,contract=contract,
            evaluated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
assert result is not None, "observer route refused durable proof"
print(json.dumps(result))
