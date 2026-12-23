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
    r'''(?P<regex>/\^[A-Za-z0-9_:,\[\]{}()|?*+\-]+\$/)|'''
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


def _safe_env_properties(body):
    """Recognize the direct object passed to the fixed spawnSync loop.

    Split only commas at the direct object's depth, preserving nested call args
    and arrays. A single initial input spread is the only supported spread;
    subsequent direct properties must be unique, named protocol bindings.
    """
    prefix = "const safeEnv:NodeJS.ProcessEnv={"
    start, size = _locate(body, prefix)
    _top_at(body, prefix)
    stack = ["{"]
    segments, segment = [], []
    closing = {")": "(", "]": "[", "}": "{"}
    end = None
    for index in range(start + size, len(body)):
        token = body[index]
        if token in {"(", "[", "{"}:
            stack.append(token)
        elif token in closing:
            _require(bool(stack) and stack[-1] == closing[token])
            stack.pop()
            if not stack:
                if segment:
                    segments.append(segment)
                end = index
                break
        elif token == "," and len(stack) == 1:
            _require(bool(segment))
            segments.append(segment)
            segment = []
            continue
        segment.append(token)
    _require(end is not None and end + 1 < len(body) and body[end + 1] == ";"
             and bool(segments) and segments[0] == tokens("...env"))
    # Recognize the three actual path bindings, plus only the known protocol
    # flags. Their values cannot conceal assignments or secondary spreads.
    required = {
        "QA_PAIR_TEST": tokens('join(source,"tooling/qa/plp434/paired_worker_native.py")'),
        "QA_PAIR_OBSERVER": tokens('join(source,"tooling/qa/plp434/observer.py")'),
        "PYTHONPATH": tokens('[join(source,"tooling"),join(source,"tests")].join(":")'),
        "DEVHUB_NAMED_RECIPES_QUALIFICATION": tokens('"1"'),
        "QA_PAIR_NATIVE_WORKER": tokens('"1"'),
    }
    optional = {
        "SESSION_SECRET": tokens('randomBytes(32).toString("hex")'),
        "PYTHONDONTWRITEBYTECODE": tokens('"1"'),
    }
    expected = required | optional
    seen = set()
    for part in segments[1:]:
        _require(len(part) >= 3 and part[0] in expected and part[1] == ":"
                 and part[0] not in seen and part[2:] == expected[part[0]])
        seen.add(part[0])
    _require(set(required) <= seen)


def _guard(items):
    body = _body(items, "async function main(){")
    # Verify bindings of the actual filesystem and git executable, then both
    # unavoidable top-level identity guards. These narrow protocol predicates
    # do not reproduce the private program or claim general TS analysis.
    _top_at(items, 'import{execFileSync,spawnSync}from"node:child_process";')
    _top_at(items, 'import{readFileSync,realpathSync}from"node:fs";')
    _top_at(items, 'import{join,resolve}from"node:path";')
    # Exactly the recognized native bindings and their recognized references.
    # "join" includes the single array method in the asserted PYTHONPATH
    # expression; the other references are direct path calls. There is no
    # allowance for another binding, shadow or reassignment.
    _require(items.count("join") == 9 and items.count("resolve") == 2
             and all(items.count(name) == 2 for name in
                     ("execFileSync", "spawnSync", "readFileSync", "realpathSync")))
    _ordered(body, ["const env=process.env;", "const mode=env.DEVHUB_QA_PAIR_CASE;"], top=True)
    git_binding = 'const git=(root:string,args:string[])=>execFileSync("git",["-C",root,...args],{encoding:"utf8"}).trim();'
    coordinates = _ordered(body, [
        'const repo=resolve(process.cwd()),foundry=realpathSync(join(repo,".qa-foundry"));',
        'const pin=readFileSync(join(repo,"scripts/qa/plp434/foundry-revision.txt"),"utf8").trim();',
        git_binding,
    ], top=True)
    identity_prefix = "const assertSourceIdentity=()=>{"
    identity = _top_at(body, identity_prefix)
    guards, identity_finish = _block(body, identity + len(tokens(identity_prefix)) - 1)
    first, first_end = _throw_guard(guards,
        'git(foundry,["rev-parse","HEAD"])!==pin||git(foundry,["status","--porcelain","--untracked-files=no"])')
    subject, subject_end = _throw_guard(guards, '!env.DEVHUB_QA_HEAD||git(repo,["rev-parse","HEAD"])!==env.DEVHUB_QA_HEAD'
        '||git(repo,["status","--porcelain","--untracked-files=no"])')
    _require(first == 0 and first_end == subject and subject_end == len(guards)
             and identity == coordinates[-1] + len(tokens(git_binding))
             and items.count("assertSourceIdentity") == 4)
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
    # Resolve worker/observer/import paths in the exact child object, never
    # from a nested or unrelated declaration elsewhere in main.
    _safe_env_properties(body)
    launch = _top_at(body, 'for(const args of')
    _require(body[identity_finish:setup[0]] == tokens(";assertSourceIdentity();"))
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
    loop_prefix = ('for(const args of [["pnpm","db:migrate"],'
        '["pnpm","exec","vitest","run","--no-file-parallelism","tests/foundry-named-recipe.integration.test.ts"]]){')
    loop, loop_finish = _block(body, launch + len(tokens(loop_prefix)) - 1)
    _require(body[launch:launch + len(tokens(loop_prefix))] == tokens(loop_prefix))
    # The same two-source check must bracket every child, with no alternate
    # child arguments or bypass. The post-Vitest check is immediately before
    # the marker, so no successful child can leave persistent tracked drift.
    _require(_equal(loop,
        'assertSourceIdentity();'
        'const result=spawnSync("corepack",args,{stdio:"inherit",env:safeEnv});'
        'if(result.status!==0)throw new Error("<diagnostic>");'
        'assertSourceIdentity();'))
    marker = _top_at(body, 'console.log(`QA_PAIR_VERIFIED mode=${mode} devhub=${env.DEVHUB_QA_HEAD} foundry=${pin}`);')
    _require(coordinates[-1] < identity < source < launch < marker and loop_finish == marker)
    _require(body[marker:] == tokens(
        'console.log(`QA_PAIR_VERIFIED mode=${mode} devhub=${env.DEVHUB_QA_HEAD} foundry=${pin}`);'))
    _require(not ({"return", "try", "catch", "while", "switch", "function", "eval"} & set(body))
             and body.count("for") == 1 and body.count("spawnSync") == 1
             and body.count("execFileSync") == 1 and body.count("pin") == 3
             and all(body.count(key) == 1 for key in ("QA_PAIR_TEST", "QA_PAIR_OBSERVER", "PYTHONPATH"))
             and body.count("QA_PAIR_DISTINCT") == 2
             and body.count("safeEnv") == 4 and body.count("source") == 5)
    _locate(items, "main().catch(")
    _require(sum("QA_PAIR_VERIFIED" in token for token in items) == 1)


def _block(items, start):
    _require(start < len(items) and items[start] == "{")
    depth = 1
    for index in range(start + 1, len(items)):
        if items[index] == "{":
            depth += 1
        elif items[index] == "}":
            depth -= 1
            if depth == 0:
                return items[start + 1:index], index + 1
    raise ValueError("paired QA source protocol unclosed block")


def _direct_statements(items, prefixes):
    """Recognize only direct semicolon-terminated statements in known order."""
    depth, starts = 0, [0]
    for index, token in enumerate(items):
        if token in {"{", "(", "["}:
            depth += 1
        elif token in {"}", ")", "]"}:
            depth -= 1
        elif token == ";" and depth == 0:
            starts.append(index + 1)
    _require(depth == 0 and starts[-1] == len(items) and len(starts) == len(prefixes) + 1)
    statements = [items[a:b] for a, b in zip(starts, starts[1:])]
    for statement, prefix in zip(statements, prefixes):
        expected = tokens(prefix)
        _require(statement[:len(expected)] == expected)
    return statements


def _entry(items):
    _locate(items, 'import{runTrackerVpsCi,vpsCiTarget}from"./run-tracker-vps-ci";')
    body = _body(items, "export async function runTrackerCi(environment=process.env):Promise<void>{")
    condition = tokens('if(environment.PATOLABS_ORB_CI==="1"){')
    _require(body[:len(condition)] == condition)
    mac, next_index = _block(body, len(condition) - 1)
    _require(mac == tokens('await runTrackerVpsCi({environment:readMacCiEnvironment(environment)});')
             and body[next_index:next_index + 2] == ["else", "{"])
    other, finish = _block(body, next_index + 1)
    _require(finish == len(body))
    guard = 'if(process.arch==="arm64"&&environment.CI==="true")throw new Error('
    statements = _direct_statements(other, [guard, 'await runTrackerVpsCi({environment});'])
    _require(_equal(statements[0], guard + '"<diagnostic>");')
             and statements[1] == tokens('await runTrackerVpsCi({environment});'))
    _require(items.count("runTrackerVpsCi") == 3 and items.count("runTrackerCi") == 2
             and "return" not in body and body.count("await") == 2)
    _locate(items, 'if(process.argv[1]?.endsWith("run-tracker-ci.ts")){runTrackerCi().catch(')


def _dispatch(items):
    # The sole dispatch call must resolve to the native named import, not an
    # aliased, shadowed, reassigned or repository-local spawn implementation.
    _top_at(items, 'import{spawn}from"node:child_process";')
    _require(items.count("spawn") == 2)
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
    await_prefix = 'try{await new Promise<void>((resolve,reject)=>{'
    try_at = _top_at(suite, await_prefix)
    before = _direct_statements(suite[:try_at], [
        'const args=target.job==="tracker-qa-pair"?',
        'const child=spawn("corepack",args,',
        'const stop=(signal:NodeJS.Signals)=>{',
        'let interrupted=false;', 'let killTimer:ReturnType<typeof setTimeout>|undefined;',
        'const onSignal=(signal:NodeJS.Signals)=>{',
        'const terminate=()=>onSignal("SIGTERM");', 'const interrupt=()=>onSignal("SIGINT");',
        'process.once("SIGTERM",terminate);', 'process.once("SIGINT",interrupt);',
    ])
    _require(before[1] == tokens('const child=spawn("corepack",args,{env:environment,stdio:"inherit",detached:true});'))
    # The selected true branch is the exact argv array above. Do not permit a
    # comma operator or extra const binding at declaration depth afterwards.
    depth = 0
    for token in before[0]:
        if token in {"{", "(", "["}:
            depth += 1
        elif token in {"}", ")", "]"}:
            depth -= 1
        elif token == ",":
            _require(depth > 0)
    # Handler bodies are not interpreted; declarations must be dormant arrow
    # functions, not immediate invocations or initializers with side effects.
    for index, prefix in ((2, 'const stop=(signal:NodeJS.Signals)=>{'),
                          (5, 'const onSignal=(signal:NodeJS.Signals)=>{')):
        _, finish = _block(before[index], len(tokens(prefix)) - 1)
        _require(before[index][finish:] == [";"])
    waiting, next_index = _block(suite, try_at + 1)
    _direct_statements(waiting, ['await new Promise<void>((resolve,reject)=>{'])
    promise = _body(waiting, 'await new Promise<void>((resolve,reject)=>{')
    _direct_statements(promise, [
        'child.once("error",()=>reject(new Error(',
        'child.once("exit",(code,signal)=>code===0&&!interrupted?resolve():reject(new Error(',
    ])
    _require(suite[next_index:next_index + 2] == ["finally", "{"])
    _, finish = _block(suite, next_index + 1)
    _require(finish == len(suite) and suite.count("spawn") == 1
             and suite.count("args") == 2 and "return" not in suite)
    dispatch = _body(items, "export async function runTrackerVpsCi(options:{environment?:NodeJS.ProcessEnv;"
                           "runSuite?:(environment:NodeJS.ProcessEnv,target:VpsCiTarget)=>Promise<void>;}"
                           "={}):Promise<void>{")
    try_at = _top_at(dispatch, 'try{await client.connect();')
    declarations = _direct_statements(dispatch[:try_at], [
        'const environment=options.environment??process.env;',
        'const target=vpsCiTarget(environment);',
        'const client=adminClient(target);',
        'let ownership:DatabaseOwnership|undefined;',
    ])
    _require(all(len(statement) == len(tokens(prefix)) for statement, prefix in zip(
        declarations, ['const environment=options.environment??process.env;',
                       'const target=vpsCiTarget(environment);', 'const client=adminClient(target);',
                       'let ownership:DatabaseOwnership|undefined;'])))
    setup, next_index = _block(dispatch, try_at + 1)
    final_call = 'await(options.runSuite??runSuite)(vpsCiChildEnvironment(environment,target),target);'
    statements = _direct_statements(setup, [
        'await client.connect();',
        'await verifyVpsCiServer(client,target);',
        'await client.query(',
        'ownership=await createVpsCiDatabase(client,target);',
        final_call,
    ])
    _require(statements[-1] == tokens(final_call)
             and len(statements[2]) == len(tokens('await client.query("fixture",[target.databaseName]);'))
             and statements[2][5].startswith(('"', "'"))
             and statements[2][6:] == tokens(',[target.databaseName]);'))
    _require(dispatch[next_index:next_index + 2] == ["finally", "{"])
    _, finish = _block(dispatch, next_index + 1)
    _require(finish == len(dispatch) and "return" not in dispatch)
    _require(items.count("runSuite") == 4)


def verify_sources(sources):
    """Recognize the required source guards and dispatch links, not arbitrary semantics."""
    _require(set(sources) == set(RUNNER_PATHS))
    decoded = [sources[path].decode("utf-8") for path in RUNNER_PATHS]
    # The recognized protocol has no Unicode escapes. Reject their raw prefix
    # before tokenization: JS identifier escapes can hide a native binding's
    # canonical spelling, including inside template interpolations that this
    # deliberately small lexer treats as opaque. Conservative even in strings
    # and comments, so lexical context ambiguity cannot hide an escape.
    forbidden = (r"\u", "\r", "\u2028", "\u2029", "<!--", "-->", "#!")
    _require(all(not any(mark in source for mark in forbidden) for source in decoded))
    parsed = [tokens(source) for source in decoded]
    for items in parsed:
        # Only LF separates lines, and the known regex literals are anchored
        # simple patterns without internal slashes or escapes. A stray slash
        # could otherwise introduce a regex whose contents mimic a comment.
        _require(not ({"/", "'", '"', "`"} & set(items)))
        for item in items:
            if item.startswith("`"):
                # Opaque template lexemes may not nest or contain an unfinished
                # interpolation: a nested backtick can change lexical context.
                expressions = re.findall(r"\$\{([^{}]*)\}", item)
                _require(item.count("${") == len(expressions) and "\\" not in item
                         and all("/" not in expression and "\n" not in expression for expression in expressions))
    _require(not any("QA_PAIR_VERIFIED" in token for source in parsed[:2] for token in source))
    _entry(parsed[0])
    _dispatch(parsed[1])
    _guard(parsed[2])
