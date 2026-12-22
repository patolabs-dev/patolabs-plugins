from pathlib import Path
import sys
p=Path(sys.argv[1])
s=p.read_text()
a=s.index('   if (process.env.QA_PAIR_TEST) {')
b=s.index('   } else {\n   const targets=[];',a)
t=s[a:b]
t=t.replace('req.method!=="POST"','!(["GET","POST"].includes(req.method??""))')
t=t.replace('body:JSON.parse(body),','...(req.method==="POST"?{body:JSON.parse(body)}:{}),')
t=t.replace('   const targets: Array<','   if(process.env.QA_PAIR_DISTINCT==="1"){config.NRS.target_id="nrs-independent";process.env.DEVHUB_QA_PROMOTION_FIXTURES=JSON.stringify(config);}\n   const targets: Array<')
t=t.replace('project:"NRP"|"NRS";commandId','project:"NRP"|"NRS";attempt_id:string;state_dir:string;merge_facts:string;commandId')
t=t.replace('targets.push({project:key,commandId:', '''const candidate=(await pool.query("SELECT candidate FROM foundry_recipe_requests WHERE command_id=$1",[seeded.otherCommand])).rows[0].candidate;
    targets.push({project:key,attempt_id:candidate.attempt_id,state_dir:join(directory,key+"-worker"),merge_facts:join(directory,key+"-fake-codehost-facts.json"),commandId:''')
t=t.replace('const {merge_count,markers,...data}=m;','const {merge_count,markers,effect_id,...data}=m;')
i=t.index('     await writeFile(f.codehost_path,JSON.stringify(evidence));')
j=t.index('     await assertVerifiedLot',i)
t=t[:i]+'''     const prefix=`projects/${x.project}/commands/${x.commandId}/qa-promotion/`;
     const observe=async(mode:"merge"|"delivery",token:string|undefined)=>new Promise<any>((ok,bad)=>{
       const proc=execFile(process.env.QA_PAIR_PYTHON??"python3",[join(process.env.QA_PAIR_TEST!,"../observer.py")],
         {timeout:3000},(err,out)=>{if(err){bad(new Error("paired observer failed: "+clean(out)+" "+clean((err as any)?.stderr)));return;}try{ok(JSON.parse(out));}catch(e){bad(e);}});
       proc.stdin!.end(JSON.stringify({...x,command:x.commandId,mode,token,base,effect_id,server_merge_path:f.codehost_path,target_path:f.target_path}));
     });
     await status(await native(prefix+"observe-merge",{bearer:fixtureTokens.get(f.worker_credential_id),qaCap:true,body:evidence}),403);
     assert.equal((await observe("merge",fixtureTokens.get(f.merge_credential_id))).stage,"merged_waiting_proof");
     if(i===0&&process.env.QA_PAIR_DISTINCT!=="1")assert.deepEqual(await runWorker(1,"busy"),{merge_count:0,markers:0});
     const stamp=new Date(Math.floor(Date.now()/1000)*1000).toISOString().replace(".000Z","Z");
     const facts={schema:"foundry-native-delivery-observation.v1",project:f.repository,target:{id:f.target_id,kind:"oci_runtime"},
       source:{id:f.source_id,adapter:"oci_runtime_readonly",version:"v1"},commit:evidence.merge_commit_sha,artifact_id:evidence.artifact_id,
       observed_at:stamp,state:"present",checks:{healthy:true,smoke:true}};
     await writeFile(f.target_path,JSON.stringify(facts));
     const receipt=qaReceiptFromObservation(f,evidence,facts,stamp);
     await status(await native(prefix+"observe-delivery",{bearer:fixtureTokens.get(f.worker_credential_id),qaCap:true,body:{reservation_id:evidence.reservation_id,dispatch_id:evidence.dispatch_id,receipt}}),403);
     assert.equal((await observe("delivery",fixtureTokens.get(f.delivery_credential_id))).stage,"verified");
'''+t[j:]
t=t.replace('   assert.deepEqual(await runWorker(1,"busy"),{merge_count:0,markers:0});\n   await attest(0,a);\n   await attest(1,await runWorker(1,"ok"));','''   if(process.env.QA_PAIR_DISTINCT==="1"){
     const b=await runWorker(1,"ok"); // A is still armed; a separate lane must progress.
     await attest(0,a); await attest(1,b);
   } else {
     assert.deepEqual(await runWorker(1,"busy"),{merge_count:0,markers:0});
     await attest(0,a); await attest(1,await runWorker(1,"ok"));
   }''')
t=t.replace('B_busy_before_and_after_merge=true','lane_behavior_verified=true')
s=s[:a]+t+s[b:]
old='params:Promise.resolve({path:path.split("/")})'
new='params:Promise.resolve({path:target.pathname.slice("/api/tracker/v1/".length).split("/")})'
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
