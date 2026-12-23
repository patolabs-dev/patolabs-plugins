"""Overlay only the pinned disposable native integration fixture."""
from pathlib import Path
import sys

path = Path(sys.argv[1])
source = path.read_text()
assert "nativePlan?:" not in source, "overlay already applied"
# The seed supplies actual immutable command coordinates before sealing its request.
source = source.replace(
    "qaDigests?:{ci:string;review:string}",
    "qaDigests?:{ci:string;review:string};nativePlan?:(packet:any)=>Promise<any>",
    1,
)
start = source.index("   const requestId=", source.index(" const seedPausedRecipe="))
end = source.index("   const attempt=", start)
source = source[:start] + """   const otherLease="nrp_other_lease_"+index;
   const packet=fixture?.nativePlan?await fixture.nativePlan({
     project:fixtureKey,commandId:otherCommand,epic:otherEpic,issue:otherIssue,expires_at:expires,
     pr:{repository:fixture.repository,number:number+1,url:otherPr,base:"main",base_sha:"d".repeat(40),head_sha:head},
     recipe_testers:testers,recipe_plan_digest:commandDigest(binding),native_plan_digest:commandDigest(otherPlan),
     native_command:{id:otherCommand,project:fixtureKey,preview_id:otherPreview,approval_id:otherApproval,
       preview_digest:otherDigest,snapshot_digest:otherScopeDigest,policy_digest:policy,epic_id:otherEpic,
       planning_version_id:otherVersion,max_cost_cents:limits.max_cost_cents,max_concurrency:limits.max_concurrency,
       state:"running",projection_stale:false,next_event_sequence:4,scheduled_for:null,
       lease:{id:otherLease,worker_id:workerId,expires_at:Date.now()+120000,heartbeat_at:Date.now()},
       version:3,created_at:born,updated_at:born}}):null;
   const requestId=packet?.coordinates.request_id??("nrp_other_effect_"+index);
""" + source[end:]
old = "const other={...record,project:fixtureKey"
assert old in source
source = source.replace(old, "const other={...record,...(packet?{campaign_id:otherCommand,binding_digest:packet.coordinates.binding_digest}:{}),project:fixtureKey", 1)
old = "ci_digest:fixture.qaDigests.ci,review_digest:fixture.qaDigests.review"
# Both the independently displayed and immutable request bindings use these proofs.
source = source.replace(old,
    "ci_digest:packet?.coordinates.ci_digest??fixture.qaDigests.ci,review_digest:packet?.coordinates.review_digest??fixture.qaDigests.review", 2)
start = source.index("   const other={", source.index(" const seedPausedRecipe="))
source = source[:start] + """   if(packet){
     if(packet.coordinates.attempt_id!==attempt)throw new Error("native attempt identity mismatch");
     await db.query("UPDATE tracker_issues SET review_digest=$2 WHERE readable_id=$1",[otherIssue,packet.coordinates.review_digest]);
   }
""" + source[start:]
old = "return {otherCommand,otherLease,requestId,attempt,evidenceDigest,otherIssue};"
assert old in source
source = source.replace(old, "return {otherCommand,otherLease,requestId,attempt,evidenceDigest,otherIssue,packet};", 1)
start = source.index("   if (process.env.QA_PAIR_TEST) {")
end = source.index("   } else {\n   const targets=[];", start)
source = source[:start] + r'''   if (process.env.QA_PAIR_TEST) {
   const clean=(value:unknown)=>String(value??"").replace(/[a-f0-9]{48,}/g,"[redacted]").slice(-3500);
   const child=async (coord:unknown,coordinates=false)=>{
     let result;
     try {result=await promisify(execFile)(process.env.QA_PAIR_PYTHON??"python3",
       ["-m","pytest","-q","-s",process.env.QA_PAIR_TEST!],{timeout:15000,env:{...process.env,
         QA_PAIRED_COORD:JSON.stringify(coord),...(coordinates?{QA_PAIRED_DIGEST_ONLY:"1"}:{})}});}
     catch(error){const e=error as any;throw new Error("paired worker failed: "+clean(e.stdout)+" "+clean(e.stderr));}
     const line=result.stdout.split("\n").find(x=>x.startsWith(coordinates?"{":"PAIR_RESULT="));
     assert.ok(line,"paired subprocess returned no bounded result");
     return JSON.parse(coordinates?line:line.slice("PAIR_RESULT=".length));
   };
   const bridge=createServer(async (req,res)=>{
     try {
       if(!(["GET","POST"].includes(req.method??""))||!req.url?.startsWith("/api/tracker/v1/projects/")){
         res.writeHead(404).end();return;
       }
       if(req.method==="POST"&&!req.url.includes("/qa-promotion/")){res.writeHead(404).end();return;}
       let body="";for await(const chunk of req){body+=chunk;if(body.length>65536){res.writeHead(413).end();return;}}
       const ans=await native(req.url.slice("/api/tracker/v1/".length),{
         ...(req.method==="POST"?{body:JSON.parse(body)}:{}),
         bearer:req.headers.authorization?.replace(/^Bearer /,""),
         lease:req.headers["x-devhub-recipe-lease"] as string|undefined,
         qaCap:req.headers["x-foundry-qa-promotion-capability"]===QA_PROMOTION_CAPABILITY});
       res.writeHead(ans.status,{"content-type":"application/json","x-devhub-contract":ans.headers.get("x-devhub-contract")??""}).end(await ans.text());
     } catch {res.writeHead(500).end();}
   });
   await new Promise<void>((ok,bad)=>{bridge.once("error",bad);bridge.listen(0,"127.0.0.1",ok);});
   try {
   const addr=bridge.address();assert.ok(addr&&typeof addr!=="string");const base="http://127.0.0.1:"+addr.port;
   if(process.env.QA_PAIR_DISTINCT==="1"){
     config.NRS.target_id="nrs-independent";process.env.DEVHUB_QA_PROMOTION_FIXTURES=JSON.stringify(config);
   }
   const targets:any[]=[];
   for(const [offset,key] of (["NRP","NRS"] as const).entries()){
     const f=config[key],db=await pool.connect();let seeded;
     try {
       seeded=await seedPausedRecipe(db,String(901+offset),previewExpiry,testerId,true,user.sid,f.worker_credential_id,true,
         {id:key==="NRP"?project:second,key,repository:f.repository,qaDigests:{ci:"0".repeat(64),review:"0".repeat(64)},
          epoch:(await pool.query("SELECT version FROM access_project_state WHERE project_id=$1",[key==="NRP"?project:second])).rows[0].version,
          nativePlan:async(packet:any)=>{
            const coord={...packet,state_dir:join(directory,key+"-worker"),merge_facts:join(directory,key+"-fake-codehost-facts.json"),
              base,token:fixtureTokens.get(f.worker_credential_id),mode:"coordinates"};
            const coordinates=await child(coord,true);
            coord.pr={...coord.pr,review_digest:coordinates.review_digest,ci_digest:coordinates.ci_digest};
            return {...coord,coordinates};
          }});
     } finally {db.release();}
     await pool.query("UPDATE foundry_commands SET recipe_mode='named-v2' WHERE id=$1",[seeded.otherCommand]);
     await pool.query("UPDATE foundry_command_leases SET expires_at=now()+interval '2 minutes' WHERE id=$1",[seeded.otherLease]);
     const prefix="projects/"+key+"/commands/"+seeded.otherCommand;
     await status(await native(prefix+"/recipe-consents/"+seeded.requestId,
       {cookie:tester.cookie,body:{...consent,binding_digest:seeded.packet.coordinates.binding_digest,evidence_digest:seeded.evidenceDigest}}),200);
     await writeFile(f.codehost_path,JSON.stringify(seeded.packet.pr));
     targets.push({...seeded.packet,requestId:seeded.requestId,leaseId:seeded.otherLease});
   }
   const runWorker=(i:number,mode:string)=>child({...targets[i],mode});
   const assertBusy=async()=>{
     const result=await runWorker(1,"busy");
     assert.equal(result.merge_count,0);assert.equal(result.markers,0);
     assert.equal(result.native_reason,"qa_promotion_busy");assert.equal(result.coordinator_merge_status,"intent");
   };
   const observe=async(i:number,m:any,mode:string,expect_refused=false,evaluated_at?:string)=>{
     const x=targets[i],f=config[x.project as "NRP"|"NRS"];
     return new Promise<any>((ok,bad)=>{
       const proc=execFile(process.env.QA_PAIR_PYTHON??"python3",[join(process.env.QA_PAIR_TEST!,"../observer.py")],
         {timeout:3000},(err,out)=>{if(err){bad(new Error("paired observer failed: "+clean(out)+" "+clean((err as any)?.stderr)+" "+clean(err.message)));return;}
           try{ok(JSON.parse(out));}catch(e){bad(e);}});
       proc.stdin!.end(JSON.stringify({...x,command:x.commandId,mode,expect_refused,evaluated_at,effect_id:m.effect_id,
         token:fixtureTokens.get(mode==="merge"?f.merge_credential_id:f.delivery_credential_id),
         server_merge_path:f.codehost_path,target_path:f.target_path,
         contract:{schema:"foundry-native-delivery-contract.v1",project:f.repository,target:{id:f.target_id,kind:"oci_runtime"},
           source:{id:f.source_id,adapter:"oci_runtime_readonly",version:"v1"},max_age_seconds:300}}));
     });
   };
   const attest=async(i:number,m:any)=>{
     const x=targets[i],f=config[x.project as "NRP"|"NRS"];
     assert.equal(m.merge_count,1);assert.equal(m.markers,1);assert.notEqual(m.merge_commit_sha,head);
     assert.equal(m.native_state,"completed");assert.equal(m.coordinator_merge_status,"completed");
     const {review_digest:_r,ci_digest:_c,...pr}=x.pr;
     const evidence={reservation_id:m.reservation_id,dispatch_id:m.dispatch_id,pr,
       merge_commit_sha:m.merge_commit_sha,merged_at_ms:m.merged_at_ms,artifact_id:m.artifact_id,ticket_ids:m.ticket_ids};
     const prefix="projects/"+x.project+"/commands/"+x.commandId+"/qa-promotion/";
     await status(await native(prefix+"observe-merge",{bearer:fixtureTokens.get(f.worker_credential_id),qaCap:true,body:evidence}),403);
     assert.equal((await observe(i,m,"merge")).stage,"merged_waiting_proof");
     const checkBlocked=async()=>{if(i===0&&process.env.QA_PAIR_DISTINCT!=="1")await assertBusy();};
     for(const bad of [{...evidence,pr:{...pr,base_sha:"e".repeat(40)}},{...evidence,pr:{...pr,head_sha:"e".repeat(40)}},
                       {...evidence,merge_commit_sha:head},{...evidence,artifact_id:"sha256:"+"e".repeat(64)}]){
       const response=await native(prefix+"observe-merge",{bearer:fixtureTokens.get(f.merge_credential_id),qaCap:true,body:bad});
       assert.ok([400,409].includes(response.status));await checkBlocked();
     }
     await new Promise(ok=>setTimeout(ok,Math.max(0,Math.ceil(m.merged_at_ms/1000)*1000-Date.now()+1)));
     const stamp=new Date(Math.floor(Date.now()/1000)*1000).toISOString().replace(".000Z","Z");
     const facts={schema:"foundry-native-delivery-observation.v1",project:f.repository,target:{id:f.target_id,kind:"oci_runtime"},
       source:{id:f.source_id,adapter:"oci_runtime_readonly",version:"v1"},commit:m.merge_commit_sha,artifact_id:m.artifact_id,
       observed_at:stamp,state:"present",checks:{healthy:true,smoke:true}};
     const invalid=[
       {...facts,commit:head},{...facts,artifact_id:"sha256:"+"e".repeat(64)},
       {...facts,target:{...facts.target,id:"other-target"}},{...facts,source:{...facts.source,id:"other-source"}},
       {...facts,observed_at:"2026-01-01T00:00:00Z"},{...facts,checks:{healthy:true,smoke:false}},{...facts,state:"unavailable"},
     ];
     if(m.merged_at_ms%1000)invalid.push({...facts,observed_at:new Date(Math.floor(m.merged_at_ms/1000)*1000).toISOString().replace(".000Z","Z")});
     for(const bad of invalid){
       await writeFile(f.target_path,JSON.stringify(bad));
       assert.equal((await observe(i,m,"delivery",true)).refused,true);await checkBlocked();
     }
     await writeFile(f.target_path,JSON.stringify(facts));
     const verified=await observe(i,m,"delivery");
     assert.equal(verified.stage,"verified");
     assert.deepEqual(verified.receipt,qaReceiptFromObservation(f,evidence,facts,verified.receipt.evaluated_at));
     await assertVerifiedLot(x.project,x.commandId,verified.receipt);
     assert.equal((await observe(i,m,"delivery",false,verified.receipt.evaluated_at)).stage,"verified");
     const replay=await runWorker(i,"replay");
     assert.equal(replay.merge_count,1);assert.equal(replay.dispatch_id,m.dispatch_id);
   };
   const interrupted=await runWorker(0,"lost_merge");
   assert.equal(interrupted.native_reason,"host_or_effect_failure");assert.equal(interrupted.coordinator_merge_status,"intent");
   if(process.env.QA_PAIR_DISTINCT!=="1")await assertBusy();
   const a=await runWorker(0,"recover");assert.equal(a.effect_id,interrupted.effect_id);assert.equal(a.dispatch_id,interrupted.dispatch_id);
   if(process.env.QA_PAIR_DISTINCT==="1"){
     const b=await runWorker(1,"ok"); // Separate DevHub lane case; not PLP-434 AC2 proof.
     await attest(0,a);await attest(1,b);
   } else {
     await assertBusy();await attest(0,a);await attest(1,await runWorker(1,"ok"));
   }
   assert.equal((await pool.query("SELECT COUNT(*)::int AS n FROM foundry_qa_promotion_reservations WHERE stage='verified' AND command_id=ANY($1::text[])",[targets.map(x=>x.commandId)])).rows[0].n,2);
   await pool.query("UPDATE foundry_command_leases SET expires_at=now() WHERE id=ANY($1::text[])",[targets.map(t=>t.leaseId)]);
   console.info("PLP434_PAIR native_launch_resume=true durable_dispatches=2 exact_proof_matrix=true native_parent_completion=true");
   } finally {await new Promise<void>(ok=>bridge.close(()=>ok()));}
''' + source[end:]
# The pinned helper previously included query parameters in the path segments.
old = 'params:Promise.resolve({path:path.split("/")})'
new = 'params:Promise.resolve({path:target.pathname.slice("/api/tracker/v1/".length).split("/")})'
assert old in source
source = source.replace(old, new, 1)
# The paired matrix starts independent worker/observer processes. Increase
# only the disposable integration test deadline, never a product lease or
# merge/receipt freshness bound.
assert source.count(" },30_000);") == 1
source = source.replace(" },30_000);", " },90_000);")
path.write_text(source)
