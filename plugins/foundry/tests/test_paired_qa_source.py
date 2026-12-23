"""Small synthetic source protocol and mutations, never load a private checkout."""
import pytest
from foundry.codehosts import paired_qa_source as protocol


def synthetic_sources():
    leaf = """
import {execFileSync,spawnSync} from "node:child_process";
import {readFileSync,realpathSync} from "node:fs";
async function main(){
 const env=process.env;
 const mode=env.DEVHUB_QA_PAIR_CASE;
 const repo=resolve(process.cwd()),foundry=realpathSync(join(repo,".qa-foundry"));
 const pin=readFileSync(join(repo,"scripts/qa/plp434/foundry-revision.txt"),"utf8").trim();
 if(!/^[a-f0-9]{40}$/.test(pin))throw new Error("fixture");
 const git=(root:string,args:string[])=>execFileSync("git",["-C",root,...args],{encoding:"utf8"}).trim();
 if(git(foundry,["rev-parse","HEAD"])!==pin||git(foundry,["status","--porcelain","--untracked-files=no"]))
   throw new Error("fixture");
 if(!env.DEVHUB_QA_HEAD||git(repo,["rev-parse","HEAD"])!==env.DEVHUB_QA_HEAD)throw new Error("fixture");
 await assertFreshTrackerDatabase(env.DATABASE_URL);
 const source=join(foundry,"plugins/foundry"),python=env.QA_PAIR_PYTHON;
 if(!python||!python.startsWith("/"))throw new Error("fixture");
 const safeEnv:NodeJS.ProcessEnv={...env,QA_PAIR_TEST:join(source,"tooling/qa/plp434/paired_worker_native.py"),
   QA_PAIR_OBSERVER:join(source,"tooling/qa/plp434/observer.py"),PYTHONPATH:[join(source,"tooling"),join(source,"tests")].join(":")};
 delete safeEnv.QA_PAIR_DISTINCT;
 if(mode==="distinct")safeEnv.QA_PAIR_DISTINCT="1";
 for(const args of [["pnpm","db:migrate"],["pnpm","exec","vitest","run","--no-file-parallelism","tests/foundry-named-recipe.integration.test.ts"]]){
   const result=spawnSync("corepack",args,{stdio:"inherit",env:safeEnv});
   if(result.status!==0)throw new Error("fixture");
 }
 console.log(`QA_PAIR_VERIFIED mode=${mode} devhub=${env.DEVHUB_QA_HEAD} foundry=${pin}`);
}
main().catch(()=>{});
"""
    entry = """
import {runTrackerVpsCi,vpsCiTarget} from "./run-tracker-vps-ci";
export async function runTrackerCi(environment=process.env):Promise<void>{
 if(environment.PATOLABS_ORB_CI==="1"){
   await runTrackerVpsCi({environment:readMacCiEnvironment(environment)});
 }else{
   await runTrackerVpsCi({environment});
 }
}
if(process.argv[1]?.endsWith("run-tracker-ci.ts")){runTrackerCi().catch(()=>{});}
"""
    dispatch = """
export function vpsCiTarget(environment:NodeJS.ProcessEnv):VpsCiTarget{
 const job=environment.GITHUB_JOB;
 return {job:job as keyof typeof JOBS};
}
async function runSuite(environment:NodeJS.ProcessEnv,target:VpsCiTarget):Promise<void>{
 const args=target.job==="tracker-qa-pair"?["pnpm","exec","tsx","scripts/run-tracker-qa-pair-ci.ts"]:["pnpm","other"];
 const child=spawn("corepack",args,{env:environment,stdio:"inherit",detached:true});
 await new Promise<void>((resolve,reject)=>{
  child.once("exit",(code,signal)=>code===0&&!interrupted?resolve():reject(new Error("fixture")));
 });
}
export async function runTrackerVpsCi(options:{environment?:NodeJS.ProcessEnv;runSuite?:(environment:NodeJS.ProcessEnv,target:VpsCiTarget)=>Promise<void>;}={}):Promise<void>{
 const environment=options.environment??process.env;
 const target=vpsCiTarget(environment);
 try{await(options.runSuite??runSuite)(vpsCiChildEnvironment(environment,target),target);}
 finally{}
}
"""
    return dict(zip(protocol.RUNNER_PATHS, (entry.encode(), dispatch.encode(), leaf.encode())))


def test_recognized_synthetic_runner_dispatch_and_guard():
    protocol.verify_sources(synthetic_sources())


@pytest.mark.parametrize("index,old,new", [
    (2, b'["rev-parse","HEAD"])!==pin', b'["rev-parse","HEAD"])===pin'),
    (2, b'||git(foundry,["status","--porcelain","--untracked-files=no"])', b''),
    (2, b'!env.DEVHUB_QA_HEAD||git(repo,["rev-parse","HEAD"])!==env.DEVHUB_QA_HEAD', b'false'),
    (2, b'if(git(foundry,', b'if(false&&git(foundry,'),
    (2, b'await assertFreshTrackerDatabase', b'return;await assertFreshTrackerDatabase'),
    (2, b'const source=join(foundry,', b'const source=join(repo,'),
    (2, b'const source=join(foundry,', b'changeCheckout();const source=join(foundry,'),
    (2, b'const result=spawnSync("corepack",args', b'const result=spawnSync("echo",args'),
    (2, b'if(result.status!==0)throw', b'if(false)throw'),
    (2, b'console.log(`QA_PAIR_VERIFIED', b'// console.log(`QA_PAIR_VERIFIED'),
    (2, b'import {execFileSync,spawnSync} from "node:child_process";',
        b'import {execFileSync,spawnSync} from "./mock";'),
    (0, b'await runTrackerVpsCi({environment});', b'return;'),
    (0, b'./run-tracker-vps-ci', b'./fake'),
    (1, b'scripts/run-tracker-qa-pair-ci.ts', b'scripts/fake.ts'),
    (1, b'const job=environment.GITHUB_JOB;', b'const job="another";'),
    (1, b'const child=spawn("corepack",args', b'const child=spawn("echo",args'),
    (1, b'await new Promise<void>', b'return;await new Promise<void>'),
    (1, b'await(options.runSuite??runSuite)', b'if(false)await(options.runSuite??runSuite)'),
])
def test_control_flow_or_revision_guard_change_refused(index, old, new):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[index]
    assert old in sources[path]
    sources[path] = sources[path].replace(old, new, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)
