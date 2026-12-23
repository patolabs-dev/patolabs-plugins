"""Small synthetic source protocol and mutations, never load a private checkout."""
import pytest
from foundry.codehosts import paired_qa_source as protocol


def synthetic_sources():
    leaf = """
import {execFileSync,spawnSync} from "node:child_process";
import {readFileSync,realpathSync} from "node:fs";
import {join,resolve} from "node:path";
async function main(){
 const env=process.env;
 const mode=env.DEVHUB_QA_PAIR_CASE;
 const repo=resolve(process.cwd()),foundry=realpathSync(join(repo,".qa-foundry"));
 const pin=readFileSync(join(repo,"scripts/qa/plp434/foundry-revision.txt"),"utf8").trim();
 if(!/^[a-f0-9]{40}$/.test(pin))throw new Error("fixture");
 const git=(root:string,args:string[])=>execFileSync("git",["-C",root,...args],{encoding:"utf8"}).trim();
 const assertSourceIdentity=()=>{
 if(git(foundry,["rev-parse","HEAD"])!==pin||git(foundry,["status","--porcelain","--untracked-files=no"]))
   throw new Error("fixture");
 if(!env.DEVHUB_QA_HEAD||git(repo,["rev-parse","HEAD"])!==env.DEVHUB_QA_HEAD||git(repo,["status","--porcelain","--untracked-files=no"]))throw new Error("fixture");
 };
 assertSourceIdentity();
 await assertFreshTrackerDatabase(env.DATABASE_URL);
 const source=join(foundry,"plugins/foundry"),python=env.QA_PAIR_PYTHON;
 if(!python||!python.startsWith("/"))throw new Error("fixture");
 const safeEnv:NodeJS.ProcessEnv={...env,QA_PAIR_TEST:join(source,"tooling/qa/plp434/paired_worker_native.py"),
   QA_PAIR_OBSERVER:join(source,"tooling/qa/plp434/observer.py"),DEVHUB_NAMED_RECIPES_QUALIFICATION:"1",QA_PAIR_NATIVE_WORKER:"1",PYTHONPATH:[join(source,"tooling"),join(source,"tests")].join(":")};
 delete safeEnv.QA_PAIR_DISTINCT;
 if(mode==="distinct")safeEnv.QA_PAIR_DISTINCT="1";
 for(const args of [["pnpm","db:migrate"],["pnpm","exec","vitest","run","--no-file-parallelism","tests/foundry-named-recipe.integration.test.ts"]]){
   assertSourceIdentity();
   const result=spawnSync("corepack",args,{stdio:"inherit",env:safeEnv});
   if(result.status!==0)throw new Error("fixture");
   assertSourceIdentity();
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
   if(process.arch==="arm64"&&environment.CI==="true")throw new Error("fixture");
   await runTrackerVpsCi({environment});
 }
}
if(process.argv[1]?.endsWith("run-tracker-ci.ts")){runTrackerCi().catch(()=>{});}
"""
    dispatch = """
import {spawn} from "node:child_process";
export function vpsCiTarget(environment:NodeJS.ProcessEnv):VpsCiTarget{
 const job=environment.GITHUB_JOB;
 return {job:job as keyof typeof JOBS};
}
async function runSuite(environment:NodeJS.ProcessEnv,target:VpsCiTarget):Promise<void>{
 const args=target.job==="tracker-qa-pair"?["pnpm","exec","tsx","scripts/run-tracker-qa-pair-ci.ts"]:["pnpm","other"];
 const child=spawn("corepack",args,{env:environment,stdio:"inherit",detached:true});
 const stop=(signal:NodeJS.Signals)=>{};
 let interrupted=false;
 let killTimer:ReturnType<typeof setTimeout>|undefined;
 const onSignal=(signal:NodeJS.Signals)=>{};
 const terminate=()=>onSignal("SIGTERM");
 const interrupt=()=>onSignal("SIGINT");
 process.once("SIGTERM",terminate);
 process.once("SIGINT",interrupt);
 try{
  await new Promise<void>((resolve,reject)=>{
   child.once("error",()=>reject(new Error("fixture")));
   child.once("exit",(code,signal)=>code===0&&!interrupted?resolve():reject(new Error("fixture")));
  });
 }finally{}
}
export async function runTrackerVpsCi(options:{environment?:NodeJS.ProcessEnv;runSuite?:(environment:NodeJS.ProcessEnv,target:VpsCiTarget)=>Promise<void>;}={}):Promise<void>{
 const environment=options.environment??process.env;
 const target=vpsCiTarget(environment);
 const client=adminClient(target);
 let ownership:DatabaseOwnership|undefined;
 try{
  await client.connect();
  await verifyVpsCiServer(client,target);
  await client.query("fixture query",[target.databaseName]);
  ownership=await createVpsCiDatabase(client,target);
  await(options.runSuite??runSuite)(vpsCiChildEnvironment(environment,target),target);
 }finally{}
}
"""
    return dict(zip(protocol.RUNNER_PATHS, (entry.encode(), dispatch.encode(), leaf.encode())))


def test_recognized_synthetic_runner_dispatch_and_guard():
    protocol.verify_sources(synthetic_sources())


@pytest.mark.parametrize("index,old,new", [
    (2, b'["rev-parse","HEAD"])!==pin', b'["rev-parse","HEAD"])===pin'),
    (2, b'||git(foundry,["status","--porcelain","--untracked-files=no"])', b''),
    (2, b'!env.DEVHUB_QA_HEAD||git(repo,["rev-parse","HEAD"])!==env.DEVHUB_QA_HEAD', b'false'),
    (2, b'||git(repo,["status","--porcelain","--untracked-files=no"])', b''),
    (2, b'||git(repo,["status","--porcelain","--untracked-files=no"])',
        b'||git(foundry,["status","--porcelain","--untracked-files=no"])'),
    (2, b'||git(repo,["status","--porcelain","--untracked-files=no"])',
        b'||git(repo,["status","--porcelain","--untracked-files=all"])'),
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


@pytest.mark.parametrize("old,new", [
    # Old recognizer saw all three path pairs, even inside a nested object that
    # never supplies the three QA path variables to the child process.
    (b'{...env,QA_PAIR_TEST:', b'{...env,irrelevant:{QA_PAIR_TEST:'),
])
def test_nested_qa_path_properties_do_not_qualify(old, new):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    leaf = sources[path].replace(old, new, 1)
    leaf = leaf.replace(b'join(source,"tests")].join(":")};',
                        b'join(source,"tests")].join(":")}};', 1)
    assert leaf != sources[path]
    sources[path] = leaf
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("key,value", [
    (b'QA_PAIR_TEST', b'"/wrong/worker.py"'),
    (b'QA_PAIR_OBSERVER', b'"/wrong/observer.py"'),
    (b'PYTHONPATH', b'"/wrong/imports"'),
    # A quoted/computed duplicate can override the direct correct property.
    (b'"QA_PAIR_TEST"', b'"/wrong/worker.py"'),
    (b'["QA_PAIR_OBSERVER"]', b'"/wrong/observer.py"'),
    (b'NODE_OPTIONS', b'"--require /wrong/preload.js"'),
    (b'SESSION_SECRET', b'changeCheckoutAndReturn()'),
])
def test_duplicate_computed_or_nonprotocol_environment_properties_refused(key, value):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    leaf = sources[path]
    anchor = b'join(source,"tests")].join(":")};'
    assert anchor in leaf
    sources[path] = leaf.replace(anchor, b'join(source,"tests")].join(":"),' + key + b':' + value + b'};', 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("rewrite", [
    b',...env',
    b',...otherEnv',
    b',...{QA_PAIR_TEST:"/wrong.py"}',
])
def test_post_binding_spread_cannot_override_paths(rewrite):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    leaf = sources[path]
    anchor = b'join(source,"tests")].join(":")};'
    assert anchor in leaf
    sources[path] = leaf.replace(anchor, b'join(source,"tests")].join(":")' + rewrite + b'};', 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("rewrite", [
    b'safeEnv.QA_PAIR_TEST="/wrong.py";',
    b'Object.assign(safeEnv,{QA_PAIR_OBSERVER:"/wrong.py"});',
    b'source="/wrong";',
])
def test_path_object_cannot_be_reassigned_before_spawn(rewrite):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b'delete safeEnv.QA_PAIR_DISTINCT;'
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, rewrite + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


def test_known_protocol_fields_may_coexist_with_exact_direct_path_properties():
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b'{...env,QA_PAIR_TEST:'
    sources[path] = sources[path].replace(
        anchor,
        b'{...env,SESSION_SECRET:randomBytes(32).toString("hex"),'
        b'PYTHONDONTWRITEBYTECODE:"1",QA_PAIR_TEST:', 1,
    )
    protocol.verify_sources(sources)


@pytest.mark.parametrize("old,new", [
    (b'QA_PAIR_TEST:join(source,', b'QA_PAIR_TEST:join(repo,'),
    (b'QA_PAIR_OBSERVER:join(source,', b'QA_PAIR_OBSERVER:join(repo,'),
    (b'PYTHONPATH:[join(source,"tooling"),join(source,"tests")]', b'PYTHONPATH:[join(repo,"tooling"),join(repo,"tests")]'),
    (b'env:safeEnv', b'env:env'),
])
def test_leaf_path_values_and_spawn_environment_cannot_be_substituted(old, new):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    assert old in sources[path]
    sources[path] = sources[path].replace(old, new, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("index,anchor,inserted", [
    (0, b'await runTrackerVpsCi({environment});',
        b'changeCheckout();'),
    (0, b'await runTrackerVpsCi({environment:readMacCiEnvironment(environment)});',
        b'changeCheckout();'),
    (1, b'const child=spawn("corepack",args,',
        b'changeCheckout();'),
    (1, b'const stop=(signal:NodeJS.Signals)=>{};', b'changeCheckout();'),
    (1, b'await new Promise<void>', b'changeCheckout();'),
    (1, b'child.once("exit",', b'changeCheckout();'),
    (1, b'const client=adminClient(target);', b'changeCheckout();'),
    (1, b'await(options.runSuite??runSuite)', b'changeCheckout();'),
    (1, b'await(options.runSuite??runSuite)', b'if(false) '),
])
def test_dispatch_path_rejects_extra_ambiguous_direct_code(index, anchor, inserted):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[index]
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, inserted + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


def test_signal_handler_cannot_be_immediate_invocation_before_dispatch():
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[1]
    anchor = b'const stop=(signal:NodeJS.Signals)=>{};'
    sources[path] = sources[path].replace(anchor, b'const stop=(signal:NodeJS.Signals)=>{}();', 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


def test_args_declaration_cannot_add_side_effectful_comma_binding():
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[1]
    anchor = b':["pnpm","other"];'
    sources[path] = sources[path].replace(anchor, b':["pnpm","other"], sideEffect=changeCheckout();', 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("replacement", [
    b'',
    b'import {spawn} from "./fake";',
    b'import {fake as spawn} from "node:child_process";',
    b'import {spawn as spawn} from "node:child_process";',
    b'const spawn = () => ({});',
    b'import {spawn} from "node:child_process";\nspawn = fake;',
    b'import {spawn} from "node:child_process";\nfunction spawn() {}',
    b'import * as spawn from "node:child_process";',
])
def test_dispatch_spawn_requires_unique_native_named_import(replacement):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[1]
    anchor = b'import {spawn} from "node:child_process";'
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, replacement, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


def test_dispatch_spawn_cannot_be_shadowed_in_local_scope():
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[1]
    anchor = b'const args=target.job'
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, b'const spawn=fake; ' + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("replacement", [
    b'',
    b'import {join,resolve} from "./fake";',
    b'import {fake as join,resolve} from "node:path";',
    b'import {join,fake as resolve} from "node:path";',
    b'import {join as join,resolve} from "node:path";',
    b'import {join,resolve} from "node:path";\njoin=fake;',
    b'import {join,resolve} from "node:path";\nresolve=fake;',
    b'import {join,resolve} from "node:path";\nfunction join() {}',
    b'import {join,resolve} from "node:path";\nconst resolve=fake;',
])
def test_leaf_path_functions_require_unique_native_named_import(replacement):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b'import {join,resolve} from "node:path";'
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, replacement, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("name", ["join", "resolve", "execFileSync", "spawnSync", "readFileSync", "realpathSync"])
def test_leaf_native_bindings_cannot_be_shadowed_in_main(name):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b'const repo=resolve'
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, f"const {name}=fake; ".encode() + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("name", ["execFileSync", "spawnSync", "readFileSync", "realpathSync"])
def test_leaf_existing_native_bindings_cannot_be_rebound_outside_main(name):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b'async function main(){'
    sources[path] = sources[path].replace(anchor, f"{name}=fake; ".encode() + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("spelling", [
    rb"j\u006fin",
    rb"\u006aoin",
    rb"jo\u{69}n",
    rb"\u{00006A}o\u0069n",
    rb"res\u006flve",
    rb"\u{72}esol\u0076e",
    rb"\u0065xecFileSync",
    rb"spawn\u{53}ync",
    rb"readFile\u0053ync",
    rb"realpath\u{53}ync",
])
def test_leaf_rejects_unicode_escaped_native_shadow(spelling):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b"const repo=resolve"
    sources[path] = sources[path].replace(anchor, b"const " + spelling + b"=fake; " + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("injection", [
    rb"const hidden= `value ${(j\u006fin=fake)}`; ",
    rb"const nested= `value ${`nested ${res\u{6f}lve=fake}`}`; ",
    rb"const text='literal \\u006a'; ",
    rb"/* harmless text \u006a */ ",
])
def test_unsupported_unicode_escape_is_rejected_before_lexing(injection):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b"const repo=resolve"
    sources[path] = sources[path].replace(anchor, injection + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


def test_plain_unicode_comment_without_escape_is_supported():
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    sources[path] = "// Vérification native — sans échappement\n".encode() + sources[path]
    protocol.verify_sources(sources)


@pytest.mark.parametrize("index,anchor,replacement", [
    (2, b"import {join,resolve}", rb"import {j\u006fin,resolve}"),
    (1, b'const args=target.job', rb'const sp\u0061wn=fake; const args=target.job'),
    (0, b'import {runTrackerVpsCi', rb'import {runTrackerVpsC\u0069'),
])
def test_escape_policy_covers_all_runner_sources(index, anchor, replacement):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[index]
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, replacement, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("separator", ["\r", "\r\n", "\u2028", "\u2029"])
@pytest.mark.parametrize("index,anchor", [
    (0, b"await runTrackerVpsCi({environment});"),
    (1, b'const child=spawn'),
    (2, b"const repo=resolve"),
])
def test_unsupported_line_terminator_cannot_hide_executable_code(separator, index, anchor):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[index]
    injection = b"// ignored by old lexer" + separator.encode() + b"changeCheckout();\n"
    assert anchor in sources[path]
    sources[path] = sources[path].replace(anchor, injection + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("injection", [
    b"<!-- ignored by JavaScript\n",
    b"--> ignored by JavaScript\n",
    b"#! unsupported directive\n",
    b"const pattern=/[/*]/; changeCheckout(); // disguise\n",
    b'const pattern=/["//]/; changeCheckout(); // disguise\n',
    b"const hidden=" + bytes([96]) + b"outer ${" + bytes([96]) + b"nested ${changeCheckout()}" + bytes([96]) + b"}" + bytes([96]) + b";\n",
    b"const hidden=" + bytes([96]) + b"text ${'x' /* comment */}" + bytes([96]) + b";\n",
])
def test_ambiguous_lexical_constructs_are_refused(injection):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    anchor = b"const repo=resolve"
    sources[path] = sources[path].replace(anchor, injection + anchor, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)


@pytest.mark.parametrize("flag", [b'DEVHUB_NAMED_RECIPES_QUALIFICATION:"1",', b'QA_PAIR_NATIVE_WORKER:"1",'])
def test_native_qualification_flags_are_mandatory(flag):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    assert flag in sources[path]
    for replacement in (b"", flag.replace(b'"1"', b'"0"')):
        changed = dict(sources)
        changed[path] = sources[path].replace(flag, replacement, 1)
        with pytest.raises(ValueError):
            protocol.verify_sources(changed)


@pytest.mark.parametrize("old,new", [
    (b'assertSourceIdentity();\n await assertFreshTrackerDatabase', b'await assertFreshTrackerDatabase'),
    (b'assertSourceIdentity();\n   const result=spawnSync', b'const result=spawnSync'),
    (b'assertSourceIdentity();\n }\n console.log', b'}\n console.log'),
    (b'assertSourceIdentity();\n }\n console.log', b'assertSourceIdentity();\n }\n changeCheckout();\n console.log'),
    (b'const assertSourceIdentity=()=>{', b'const assertSourceIdentity=()=>{changeCheckout();'),
    (b'assertSourceIdentity();\n   const result=spawnSync', b'if(mode==="shared")assertSourceIdentity();\n   const result=spawnSync'),
    (b'assertSourceIdentity();\n }\n console.log', b'assertSourceIdentity();\n   changeCheckout();\n }\n console.log'),
])
def test_source_identity_must_bracket_every_child_and_marker(old, new):
    sources = synthetic_sources()
    path = protocol.RUNNER_PATHS[2]
    assert old in sources[path]
    sources[path] = sources[path].replace(old, new, 1)
    with pytest.raises(ValueError):
        protocol.verify_sources(sources)
