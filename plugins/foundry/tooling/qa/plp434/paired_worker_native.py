"""One bounded native worker iteration against the isolated DevHub HTTP fixture."""
import json
import os
from pathlib import Path

from foundry.campaign_coordinator import CampaignStore
from foundry.campaign_runtime import CampaignEffectStore
from foundry.command_worker import CommandWorker, ReceiptStore
from foundry.devhub_commands import DevHubCommandClient
from foundry.qa_promotion import QAPromotionHttpClient
from qa_native_fixture import children, native_coordinates, native_provider


def test_native_worker_pair(monkeypatch):
    packet = json.loads(os.environ['QA_PAIRED_COORD'])
    if os.environ.get('QA_PAIRED_DIGEST_ONLY'):
        print(json.dumps(native_coordinates(packet, monkeypatch)))
        return
    base, token = packet['base'], packet['token']
    client = DevHubCommandClient(url=base, token=token, timeout=5)
    observed = client.get_command(packet['commandId'])
    # The packet is a frozen authority fixture; the actual current command comes
    # exclusively from the DevHub route before each bounded native worker turn.
    from dataclasses import asdict
    packet['native_command'] = asdict(observed)
    promotion = QAPromotionHttpClient(base, token, enabled=True, isolated_qa=True, projects=('NRP','NRS'))
    if packet.get("mode") == "lost_confirm":
        marker = Path(packet["state_dir"]) / "lost-confirmation-response"
        original = promotion.confirm_merge
        def lose_reply(**request):
            response = original(**request)
            if not marker.exists() and response is not None:
                marker.write_text("exact server confirmation committed; synthetic reply lost\n")
                return None
            return response
        monkeypatch.setattr(promotion, "confirm_merge", lose_reply)
    if packet.get("mode") == "lost_status":
        marker = Path(packet["state_dir"]) / "lost-first-status-response"
        original_status = promotion.status
        def lose_status(**request):
            response = original_status(**request)
            if not marker.exists() and response is not None:
                marker.write_text("first reconciliation status read; synthetic reply lost\n")
                return None
            return response
        monkeypatch.setattr(promotion, "status", lose_status)
    provider, command, _ = native_provider(packet, monkeypatch, promotion)
    worker = CommandWorker(provider.recipe_client, ReceiptStore(Path(packet['state_dir'])/'worker.sqlite3'),
        provider, worker_id=packet['worker_id'], lease_seconds=120, execution_receipts=provider.execution_receipts)
    if command.state == 'requested':
        outcome = [worker._execute(command)]  # exact scoped command; don't scan unrelated QA rows
    elif command.terminal:
        outcome = []
    else:
        outcome = worker.resume_command(command.project, command.id)
    latest = client.get_command(command.id)
    path = provider.state / 'campaigns' / command.id
    store = CampaignStore(path/'campaign.sqlite3')
    primitive = CampaignEffectStore(path/'primitive-receipts.sqlite3')
    row = store.campaign(command.id)
    merges = []
    tracker_state = json.loads((Path(packet['state_dir'])/'synthetic-tracker.json').read_text())
    for child in children(packet):
        effect = store.effect(command.id, child['issue'], 1, 'merge')
        if effect is None:
            continue
        coord = primitive.qa_coordinate(effect[0])
        facts = Path(child['merge_facts'])
        host = provider.qa_fixture.fixture_codehost
        host.select(child['issue'])
        branch_prs = host.list_prs(host.resolve_repo(), host.pr.head)
        value = {'issue':child['issue'],'effect_id':effect[0],'coordinator_merge_status':effect[2],
                 'merge_count':int(facts.exists()), 'tracker_state':tracker_state['children'][child['issue']]['state'],
                 'newer_pr_present':any(p.number != child['pr']['number'] and p.state == 'open' for p in branch_prs)}
        if facts.exists():
            info = json.loads(facts.read_text())
            assert info['coordinator_effect_id'] == effect[0] and coord['phase'] == 'armed'
            value.update(info, reservation_id=coord['cas']['id'], dispatch_id=coord['armed']['dispatch_id'],
                         recorded_merge_result_sha=coord.get('merge_result_sha'))
        merges.append(value)
    print('PAIR_RESULT='+json.dumps({'native_state':latest.state,'native_sequence':latest.next_event_sequence,
        'coordinator_state':row.state,'reason':row.reason,'outcomes':[x.status for x in outcome],
        'outcome_reason':[x.detail for x in outcome],'merges':merges,
        'lost_confirmation_reply':(Path(packet['state_dir'])/'lost-confirmation-response').is_file(),
        'lost_first_status_reply':(Path(packet['state_dir'])/'lost-first-status-response').is_file(),
        'read_unavailable_observed':(Path(packet['state_dir'])/'codehost-observation-read_unavailable').is_file(),
        'stale_open_observed':(Path(packet['state_dir'])/'codehost-observation-stale_open').is_file(),
        'stale_open_sha_observed':(Path(packet['state_dir'])/'codehost-observation-stale_open_sha').is_file(),
        'post_dispatch_mixed_observed':(Path(packet['state_dir'])/'codehost-observation-post_dispatch_mixed').is_file(),
        'missing_result_observed':(Path(packet['state_dir'])/'codehost-observation-missing_result').is_file()}))
