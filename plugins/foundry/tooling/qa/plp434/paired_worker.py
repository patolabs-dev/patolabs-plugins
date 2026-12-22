"""Synthetic QA only: native runner, inherited boundary, real issue.merge."""
import os
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from foundry import issue, merge_boundary, write, campaign_runtime as runtime
from foundry.command_worker import ExecutionAuthorization, _binding_digest
from test_campaign_runtime import command as fixture_command, observation, FakeRouting, FakeEscalationStore
from foundry.campaign_coordinator import CampaignRevalidationError, EffectEnvelope, StepReceipt, _digest
from foundry.campaign_runtime import FoundryPrimitiveRunner
from foundry.devhub_recipe_consent import DevHubConsentPort
from foundry.qa_promotion import (
    FixtureMergeObservation, QAPromotionHttpClient, QAPromotionFixture,
)
from test_issue_merge import _valid_review_proof, _youtrack_transport

HEAD, BASE, RESULT = "a" * 40, "d" * 40, "b" * 40


@pytest.mark.parametrize("mode", ["paired"])
def test_native_qa_boundary(tmp_path, monkeypatch, mode):
    cfg = json.loads(os.environ["QA_PAIRED_COORD"])
    project, command, request, lease, child_issue = (cfg[k] for k in ("project","commandId","requestId","leaseId","issue"))
    repo, number = cfg["pr"]["repository"], cfg["pr"]["number"]
    events, journal = [], []
    native = {"state": "review"}
    url = cfg["pr"]["url"]
    tracker, _ = _youtrack_transport(monkeypatch, native, pr_url=url)
    fixture_request=tracker._req
    def tracker_request(method,path,*args,**kwargs):
        assert path=="/issues/"+child_issue
        value=fixture_request(method,"/issues/DEMO-7",*args,**kwargs)
        return {**value,"idReadable":child_issue}
    tracker._req=tracker_request
    get_issue = tracker.get_issue
    monkeypatch.setattr(tracker, "get_issue", lambda name: replace(get_issue(name), version=1))
    pr = SimpleNamespace(number=number, url=url, sha=HEAD, base_sha=BASE,
                         head="feat/demo-7", base="main", state="open", merged=False, merge_sha=None)
    def read_pr(*_):
        events.append("read")
        if mode == "base_drift" and "arm" in events:
            return SimpleNamespace(**{**vars(pr), "base_sha": "e" * 40})
        return pr
    def merge(*_, **kwargs):
        assert events[-1] == "read"  # No network admission after final native read.
        assert kwargs["sha"] == HEAD
        from pathlib import Path
        facts=Path(cfg["merge_facts"])
        item=FixtureMergeObservation(RESULT,int(time.time()*1000),"sha256:"+"f"*64,(child_issue,))
        with facts.open("x") as stream:
            json.dump({"pr":{key:val for key,val in cfg["pr"].items() if key not in {"review_digest","ci_digest"}},
                     "merge_commit_sha":RESULT,"merged_at_ms":item.merged_at_ms,"artifact_id":item.artifact_id,
                     "ticket_ids":[child_issue]},stream)
        journal.append(item)
        pr.merged, pr.merge_sha, pr.state = True, RESULT, "closed"
        events.append("merge")
        if mode == "lost_merge":
            raise RuntimeError("fixture transport lost after actual merge")
        return SimpleNamespace(merged=True, sha=RESULT, head=pr.head)
    host = SimpleNamespace(isolated_qa=True,name="github", resolve_repo=lambda: repo, get_pr=read_pr,
                           merge_pr=merge, delete_branch=lambda *_: None)
    monkeypatch.setattr(issue.foundry, "tracker", lambda: tracker)
    monkeypatch.setattr(issue.foundry, "codehost", lambda: host)
    monkeypatch.setattr(write, "issue_binding", lambda *_: None)
    monkeypatch.setattr(issue, "_observe_receipt", lambda *_: None)
    monkeypatch.setattr(write, "preflight_merge_effect", lambda *_: None)
    gate = {"passed": True, "waived": False, "total": 1, "pending": [], "failing": [],
            "native_evidence": {"check_runs": [[1, "build", "completed", "completed", "success"]],
                                "commit_statuses": []}}
    monkeypatch.setattr(write, "ci_gate", lambda *_a, **_kw: gate)
    monkeypatch.setattr(issue, "git_head", lambda: HEAD)
    monkeypatch.setattr(issue, "git_diff", lambda **_: b"exact-diff")
    monkeypatch.setattr(issue, "_cleanup_branch", lambda *_: "linked-worktree")
    _valid_review_proof(monkeypatch)
    digests = {"ci": _digest(write.ci_proof_material("effect-ci", HEAD, gate, named=True)),
               "review": _digest(["effect-review", "d" * 64, "all-ac-pass"])}
    if os.environ.get("QA_PAIRED_DIGEST_ONLY"):
        print(json.dumps(digests))
        return
    client = QAPromotionHttpClient(cfg["base"], cfg["token"], enabled=True, isolated_qa=True, projects=("NRP","NRS"))
    item=replace(fixture_command(), id=command, project=project, epic_id=cfg["epic"])
    state=cfg["state_dir"]
    authority=SimpleNamespace(observation=observation(),waves=((child_issue,),),blockers=(),
                              recipe_testers=((child_issue,"fixture-tester"),))
    source=SimpleNamespace(load=lambda _:authority,now_ms=lambda:int(time.time()*1000))
    monkeypatch.setattr(runtime,"_load_claude_policy",lambda *_a,**_k:FakeRouting())
    monkeypatch.setattr(runtime.RecipeConsentHttpReader,"from_scoped_client",
                        lambda _:SimpleNamespace(mode=lambda **_: "named-v2"))
    profile=SimpleNamespace(selected_tier="balanced",cost_ceiling_cents=100,
                            concurrency_units=1,provider_invocation_ceiling_cents=100)
    auth=ExecutionAuthorization(item.id,_binding_digest(item),"balanced",100,1,100,1,"balanced",100)
    assembled=[]
    def primitive(*args,**kwargs):
        runner=FoundryPrimitiveRunner(*args,**kwargs)
        runner.worktree=lambda *_:tmp_path
        runner._codehost_coordinates=lambda _:(tmp_path,host,repo,read_pr())
        runner._human_authority=lambda *_a,**_k:"receipt-fixture"
        runner._read_named_authority=lambda *_a,**_k:(int(time.time()*1000)+60000,1)
        runner._run=child
        assembled.append(runner)
        return runner
    def compose():
        fixture=QAPromotionFixture(client,((project,command,_binding_digest(item)),),
                    primitive,lambda *_a,**_k:object(),host,isolated_qa=True)
        from pathlib import Path
        provider=runtime.CampaignCommandEffectProvider(source,root=tmp_path,state_directory=Path(state),
                    owner_id="fixture-worker",recipe_client=object(),qa_fixture=fixture,
                    escalation_store_factory=lambda _:FakeEscalationStore())
        monkeypatch.setattr(provider,"_recipe_port",lambda _:DevHubConsentPort(lambda _:None))
        monkeypatch.setattr(provider,"_verified_recipe_plan",lambda *_:{})
        monkeypatch.setattr(provider,"_route_limits",lambda _:(authority,None,None))
        monkeypatch.setattr(provider,"_profile",lambda *_:profile)
        result=provider._composition(item,auth,heartbeat=lambda:item,attempt_id=cfg["attempt_id"])
        assert result.spec.command_id==command
        return assembled[-1]
    def child(argv, **_kwargs):
        try:
            merge_boundary.main([argv[-5], argv[-4], argv[-3], str(os.dup(int(argv[-2]))), argv[-1]])
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from None
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    runner=compose()
    envelope = EffectEnvelope(command, command, project, cfg["epic"], child_issue, 1,
                              "merge", command+"-fixture-merge", "work-merge", lease,
                              int(time.time() * 1000) + 60_000, "d" * 64, "e" * 64, "f" * 64, None, 0)
    for step in ("human-gate","review","ci"):
        ident=request if step=="human-gate" else "effect-"+step
        runner.receipts.record(replace(envelope,step=step,effect_id=ident),
            StepReceipt(ident,"completed",digests.get(step,"d"*64)),pr_number=number,head_sha=HEAD,
            base_sha=BASE,now_ms=int(time.time()*1000))
    markers = []
    def engage(authority):
        deadline = authority()
        markers.append(True)
        events.append("marker")
        return deadline
    mode=cfg["mode"]
    if mode == "ok":
        receipt = runner.merge_issue(envelope, engage=engage)
        assert receipt.proof_digest == runner._receipt(envelope, "completed", [envelope.effect_id, number, RESULT]).proof_digest
    else:
        with pytest.raises((CampaignRevalidationError, RuntimeError),
                           match="qa_promotion_busy" if mode=="busy" else "fixture transport lost"):
            runner.merge_issue(envelope, engage=engage)
    assert len(journal) == (1 if mode in {"ok", "lost_merge"} else 0)
    assert markers == ([True] if mode in {"ok", "lost_merge", "base_drift"} else [])

    if mode == "lost_merge":
        # The fake codehost committed but its response was lost. Recover read-only
        # against the same immutable PR; no second arm or merge dispatch.
        runner=compose()
        receipt = runner.merge_issue(envelope, engage=None)
        assert receipt.proof_digest == runner._receipt(envelope, "completed", [envelope.effect_id, number, RESULT, "reconciled"]).proof_digest
        assert len(journal) == 1 and events.count("merge") == 1
    if mode=="busy":
        assert runner.receipts.qa_coordinate(envelope.effect_id) is None
    evidence = {"merge_count": len(journal), "markers": len(markers)}
    if journal:
        item=journal[0]
        durable = runner.receipts.qa_coordinate(envelope.effect_id)
        assert durable["phase"]=="armed"
        evidence.update(effect_id=envelope.effect_id, merge_commit_sha=item.merge_commit_sha, merged_at_ms=item.merged_at_ms,
                        artifact_id=item.artifact_id, ticket_ids=list(item.ticket_ids),
                        reservation_id=durable["cas"]["id"], dispatch_id=durable["armed"]["dispatch_id"])
    print("PAIR_RESULT=" + json.dumps(evidence))
