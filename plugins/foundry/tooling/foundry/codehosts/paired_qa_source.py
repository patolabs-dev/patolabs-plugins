"""Recognizers for the narrow paired-QA runner protocol, never execute source."""
from __future__ import annotations

import re

RUNNER_PATHS = (
    "scripts/run-tracker-ci.ts",
    "scripts/run-tracker-vps-ci.ts",
    "scripts/run-tracker-qa-pair-ci.ts",
)

# Preserve strings (including templates) as indivisible tokens; remove comments
# only when outside strings. This is a fixed protocol recognizer, not a TS parser.
_TOKEN = re.compile(
    r'''(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|'''
    r'''(?P<literal>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|'''
    r'''(?P<word>[A-Za-z_$][\w$]*|[0-9][0-9_]*)|(?P<space>\s+)|(?P<other>.)''',
    re.DOTALL,
)
_DIAG = '"<diagnostic>"'


def tokens(text):
    return [match.group() for match in _TOKEN.finditer(text)
            if match.lastgroup not in {"comment", "space"}]


def _diagnostics(items):
    result = list(items)
    for index in range(len(result) - 4):
        if result[index:index + 3] in (["new", "Error", "("], ["console", ".", "error"]):
            offset = 3 if result[index] == "new" else 4
            if (index + offset + 1 < len(result)
                    and result[index:index + offset][-1] == "("
                    and result[index + offset].startswith(('"', "'"))
                    and result[index + offset + 1] == ")"):
                result[index + offset] = _DIAG
    return result


def _equal(actual, expected):
    return _diagnostics(actual) == _diagnostics(tokens(expected))


def _locate(items, pattern):
    expected = tokens(pattern)
    matches = [index for index in range(len(items) - len(expected) + 1)
               if items[index:index + len(expected)] == expected]
    if len(matches) != 1:
        raise ValueError("paired QA source protocol declaration missing or ambiguous")
    return matches[0], len(expected)


def _body(items, signature):
    start, size = _locate(items, signature)
    begin = start + size - 1
    if items[begin] != "{":
        raise ValueError("paired QA source protocol missing body")
    depth = 1
    for index in range(begin + 1, len(items)):
        if items[index] == "{":
            depth += 1
        elif items[index] == "}":
            depth -= 1
            if depth == 0:
                return items[begin + 1:index]
    raise ValueError("paired QA source protocol unclosed body")


def _require(condition):
    if not condition:
        raise ValueError("paired QA source guard or dispatch differs from recognized protocol")


def _at(body, pattern):
    index, _ = _locate(body, pattern)
    return index


def _top_at(body, pattern):
    index = _at(body, pattern)
    # A critical guard must be unconditionally reached in main's top-level
    # statement sequence, not inside an unrelated branch/function.
    depth = 0
    for token in body[:index]:
        if token in {"{", "(", "["}:
            depth += 1
        elif token in {"}", ")", "]"}:
            depth -= 1
    _require(depth == 0 and (index == 0 or body[index - 1] in {";", "}"}))
    return index


def _ordered(body, patterns, *, top=False):
    locate = _top_at if top else _at
    positions = [locate(body, pattern) for pattern in patterns]
    _require(positions == sorted(set(positions)))
    return positions


def _throw_guard(body, condition):
    index, size = _locate(body, "if(" + condition + ")throw new Error(")
    _top_at(body, "if(" + condition + ")throw new Error(")
    end = index + size
    _require(end + 2 < len(body) and body[end].startswith(('"', "'"))
             and body[end + 1:end + 3] == [")", ";"])
    return index, end + 3


def _guard(items):
    body = _body(items, "async function main(){")
    # Verify bindings of the actual filesystem and git executable, then both
    # unavoidable top-level identity guards. These narrow protocol predicates
    # do not reproduce the private program or claim general TS analysis.
    _locate(items, 'import{execFileSync,spawnSync}from"node:child_process";')
    _locate(items, 'import{readFileSync,realpathSync}from"node:fs";')
    _ordered(body, ["const env=process.env;", "const mode=env.DEVHUB_QA_PAIR_CASE;"], top=True)
    coordinates = _ordered(body, [
        'const repo=resolve(process.cwd()),foundry=realpathSync(join(repo,".qa-foundry"));',
        'const pin=readFileSync(join(repo,"scripts/qa/plp434/foundry-revision.txt"),"utf8").trim();',
        'const git=(root:string,args:string[])=>execFileSync("git",["-C",root,...args],{encoding:"utf8"}).trim();',
    ], top=True)
    identity, identity_end = _throw_guard(body,
        'git(foundry,["rev-parse","HEAD"])!==pin||git(foundry,["status","--porcelain","--untracked-files=no"])')
    subject, subject_end = _throw_guard(body, '!env.DEVHUB_QA_HEAD||git(repo,["rev-parse","HEAD"])!==env.DEVHUB_QA_HEAD')
    source = _top_at(body, 'const source=join(foundry,"plugins/foundry"),python=env.QA_PAIR_PYTHON;')
    # Only the existing bounded setup of the child environment lies between the
    # identity guard and the test loop. No additional top-level statements.
    setup = _ordered(body, [
        "await assertFreshTrackerDatabase(env.DATABASE_URL);",
        'const source=join(foundry,"plugins/foundry"),python=env.QA_PAIR_PYTHON;',
        'if(!python||!python.startsWith("/"))throw new Error(',
        'const safeEnv:NodeJS.ProcessEnv={...env,',
        'delete safeEnv.QA_PAIR_DISTINCT;',
        'if(mode==="distinct")safeEnv.QA_PAIR_DISTINCT="1";',
    ], top=True)
    # Both mode commands must resolve the validated checkout's worker and
    # observer. Duplicate occurrences of these keys are not supported.
    _ordered(body, [
        'QA_PAIR_TEST:join(source,"tooling/qa/plp434/paired_worker_native.py")',
        'QA_PAIR_OBSERVER:join(source,"tooling/qa/plp434/observer.py")',
        'PYTHONPATH:[join(source,"tooling"),join(source,"tests")].join(":")',
    ])
    launch = _top_at(body, 'for(const args of')
    _require(identity_end == subject and subject_end == setup[0])
    depth, terminators = 0, []
    for index in range(setup[0], launch):
        token = body[index]
        if token in {"{", "(", "["}:
            depth += 1
        elif token in {"}", ")", "]"}:
            depth -= 1
        elif token == ";" and depth == 0:
            terminators.append(index)
    _require(len(terminators) == len(setup)
             and [setup[0], *(index + 1 for index in terminators[:-1])] == setup
             and terminators[-1] + 1 == launch)
    loop = _body(body,
        'for(const args of [["pnpm","db:migrate"],'
        '["pnpm","exec","vitest","run","--no-file-parallelism","tests/foundry-named-recipe.integration.test.ts"]]){')
    # No bypass within the small actual test loop.
    _require(_equal(loop,
        'const result=spawnSync("corepack",args,{stdio:"inherit",env:safeEnv});'
        'if(result.status!==0)throw new Error("<diagnostic>");'))
    marker = _top_at(body, 'console.log(`QA_PAIR_VERIFIED mode=${mode} devhub=${env.DEVHUB_QA_HEAD} foundry=${pin}`);')
    _require(coordinates[-1] < identity < subject < source < launch < marker)
    _require(body[marker:] == tokens(
        'console.log(`QA_PAIR_VERIFIED mode=${mode} devhub=${env.DEVHUB_QA_HEAD} foundry=${pin}`);'))
    _require(not ({"return", "try", "catch", "while", "switch", "function", "eval"} & set(body))
             and body.count("for") == 1 and body.count("spawnSync") == 1
             and body.count("execFileSync") == 1 and body.count("pin") == 3
             and all(body.count(key) == 1 for key in ("QA_PAIR_TEST", "QA_PAIR_OBSERVER", "PYTHONPATH"))
             and body.count("QA_PAIR_DISTINCT") == 2)
    _locate(items, "main().catch(")
    _require(sum("QA_PAIR_VERIFIED" in token for token in items) == 1)


def _entry(items):
    _locate(items, 'import{runTrackerVpsCi,vpsCiTarget}from"./run-tracker-vps-ci";')
    body = _body(items, "export async function runTrackerCi(environment=process.env):Promise<void>{")
    _ordered(body, [
        'if(environment.PATOLABS_ORB_CI==="1"){',
        'await runTrackerVpsCi({environment:readMacCiEnvironment(environment)});',
        'await runTrackerVpsCi({environment});',
    ])
    _require(items.count("runTrackerVpsCi") == 3 and items.count("runTrackerCi") == 2
             and "return" not in body and body.count("await") == 2)
    _locate(items, 'if(process.argv[1]?.endsWith("run-tracker-ci.ts")){runTrackerCi().catch(')


def _dispatch(items):
    target = _body(items, "export function vpsCiTarget(environment:NodeJS.ProcessEnv):VpsCiTarget{")
    _top_at(target, "const job=environment.GITHUB_JOB;")
    _locate(target, "job:job as keyof typeof JOBS")
    _require(target.count("return") == 1)
    suite = _body(items, "async function runSuite(environment:NodeJS.ProcessEnv,target:VpsCiTarget):Promise<void>{")
    _require(suite[:len(tokens('const args=target.job==="tracker-qa-pair"?'))] ==
             tokens('const args=target.job==="tracker-qa-pair"?'))
    _ordered(suite, [
        'target.job==="tracker-qa-pair"?["pnpm","exec","tsx","scripts/run-tracker-qa-pair-ci.ts"]:',
        'const child=spawn("corepack",args,{env:environment,stdio:"inherit",detached:true});',
        'await new Promise<void>((resolve,reject)=>{',
        'child.once("exit",(code,signal)=>code===0&&!interrupted?resolve():reject(new Error(',
    ])
    _require(suite.count("spawn") == 1 and suite.count("args") == 2 and "return" not in suite)
    dispatch = _body(items, "export async function runTrackerVpsCi(options:{environment?:NodeJS.ProcessEnv;"
                           "runSuite?:(environment:NodeJS.ProcessEnv,target:VpsCiTarget)=>Promise<void>;}"
                           "={}):Promise<void>{")
    index, size = _locate(dispatch, 'await(options.runSuite??runSuite)(vpsCiChildEnvironment(environment,target),target);')
    _ordered(dispatch, ['const environment=options.environment??process.env;',
                        'const target=vpsCiTarget(environment);',
                        'await(options.runSuite??runSuite)(vpsCiChildEnvironment(environment,target),target);'])
    _require("return" not in dispatch and index > 0 and dispatch[index - 1] in {";", "{"}
             and dispatch[index + size:index + size + 3] == ["}", "finally", "{"])
    _require(items.count("runSuite") == 4)


def verify_sources(sources):
    """Recognize the required source guards and dispatch links, not arbitrary semantics."""
    _require(set(sources) == set(RUNNER_PATHS))
    parsed = [tokens(sources[path].decode("utf-8")) for path in RUNNER_PATHS]
    _require(not any("QA_PAIR_VERIFIED" in token for source in parsed[:2] for token in source))
    _entry(parsed[0])
    _dispatch(parsed[1])
    _guard(parsed[2])
