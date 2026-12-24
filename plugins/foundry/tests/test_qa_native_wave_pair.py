"""Two independent native synthetic campaigns, with actual ordered wave scheduling.

Part of the DevHub QA composition proof: no model, codehost or real tracker.
Use the pinned Foundry checkout's deterministic FakePipeline/FakeExecutor.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from test_campaign_coordinator import campaign, coordinator, FakePipeline, FakeExecutor


def test_two_projects_progress_independently_on_native_multiwave_graphs(tmp_path):
    a=campaign(campaign_id="qa-wave-a", command_id="qa-wave-a", project="NRP", epic_id="NRP-1",
               waves=(("NRP-2", "NRP-3"), ("NRP-4",)), dependencies=(("NRP-4", "NRP-2"),))
    b=campaign(campaign_id="qa-wave-b", command_id="qa-wave-b", project="NRS", epic_id="NRS-1",
               waves=(("NRS-2", "NRS-3"), ("NRS-4",)), dependencies=(("NRS-4", "NRS-2"),))
    a_entered=Event()
    b_finished=Event()

    class HeldPipeline(FakePipeline):
        def human_gate(self, envelope):
            if envelope.issue_id=="NRP-2":
                a_entered.set()
                assert b_finished.wait(timeout=10), "independent project did not complete"
            return super().human_gate(envelope)

    pipeline_a=HeldPipeline(a)
    pipeline_a.results[("NRP-2", 1, "human-gate")]="waiting"
    pipeline_b=FakePipeline(b)
    (tmp_path/"a").mkdir()
    (tmp_path/"b").mkdir()
    engine_a, store_a, _, _=coordinator(tmp_path/"a",a,pipeline=pipeline_a,
                                       executor=FakeExecutor(synchronize_issues={"NRP-2","NRP-3"}))
    engine_b, store_b, _, _=coordinator(tmp_path/"b",b,pipeline=pipeline_b,
                                       executor=FakeExecutor(synchronize_issues={"NRS-2","NRS-3"}))

    def run_b():
        assert a_entered.wait(timeout=10), "first project never reached gate"
        try:
            outcome=engine_b.run(b)
            assert outcome.state=="completed"
            return outcome
        finally:
            b_finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_a=pool.submit(engine_a.run,a)
        future_b=pool.submit(run_b)
        result_b=future_b.result(timeout=15)
        result_a=future_a.result(timeout=15)

    assert result_a.state=="suspended"
    assert result_a.reason=="human_gate"
    assert ("NRP-4",1,"start") not in pipeline_a.calls
    assert result_b.completed_issues==("NRS-2","NRS-3","NRS-4")
    assert pipeline_b.calls.index(("NRS-4",1,"start"))>max(
        pipeline_b.calls.index((child,1,"merge")) for child in ("NRS-2","NRS-3"))
    assert pipeline_b.calls[-1]==("NRS-1",1,"close-epic")
    assert store_b.campaign(b.campaign_id).state=="completed"

    # Release the exact prior gate, not a second start/merge of the first wave.
    from foundry.campaign_coordinator import StepReceipt, _digest
    gate=store_a.effect(a.campaign_id,"NRP-2",1,"human-gate")
    assert gate is not None
    pipeline_a.receipts[gate[0]]=StepReceipt(gate[0],"completed",_digest([gate[0],"human-approved"]))
    engine_a.resume(a.campaign_id,"proof_available")
    result_a=engine_a.run(a)
    assert result_a.state=="completed"
    assert result_a.completed_issues==("NRP-2","NRP-3","NRP-4")
    assert pipeline_a.calls.count(("NRP-2",1,"human-gate"))==1
    assert pipeline_a.calls.index(("NRP-4",1,"start"))>max(
        pipeline_a.calls.index((child,1,"merge")) for child in ("NRP-2","NRP-3"))
    assert pipeline_a.calls[-1]==("NRP-1",1,"close-epic")
    assert store_a.campaign(a.campaign_id).state=="completed"
