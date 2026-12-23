"""PLP-435: narrow provider-read evidence protocol for native paired QA."""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
import os
import re
import selectors
import subprocess
import time

WORKFLOW = ".github/workflows/ci.yml"
JOB = "tracker-qa-pair"
QA_STEP = "Native joint QA on common and distinct targets"
QA_COMMANDS = (
    b"DEVHUB_QA_PAIR_CASE=shared pnpm exec tsx scripts/run-tracker-ci.ts",
    b"DEVHUB_QA_PAIR_CASE=distinct pnpm exec tsx scripts/run-tracker-ci.ts",
)
PIN = "scripts/qa/plp434/foundry-revision.txt"
MODES = ("shared", "distinct")
# These exact REST bounds drive marker attribution and must also survive the
# final metadata snapshot comparison. Do not retain a separate transient bound.
STEP_TIME_FIELDS = ("step_started_at", "step_completed_at", "cleanup_started_at")
SNAPSHOT_IDENTIFIERS = ("workflow_id", "run_id", "run_attempt", "job_id", "check_id", "step_number")
SNAPSHOT_FIELDS = (*SNAPSHOT_IDENTIFIERS, "head_ref", "base_ref", "merge_sha", "status", "conclusion",
                   "job", "step", "step_status", "step_conclusion", *STEP_TIME_FIELDS)
SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+")
MAX_SOURCE = 256 * 1024
MAX_LOG = 8 * 1024 * 1024
MAX_RUNS = 100


class PairedQAError(RuntimeError):
    """Fixed diagnostic only; remote payloads and private logs must not escape."""


def require(condition, reason):
    if not condition:
        raise PairedQAError(reason)


def _posint(value):
    return type(value) is int and value > 0


def _repo_valid(value):
    return (isinstance(value, str) and REPO.fullmatch(value) is not None
            and all(part not in {".", ".."} for part in value.split("/")))


def _get(host, endpoint):
    # Endpoint assembled exclusively from validated canonical identifiers and constants.
    # The packet's canonical repository identity is github.com. Never let
    # a user's GH_HOST/default Enterprise instance choose the evidence host.
    return json.loads(host._gh("api", "--hostname", "github.com", endpoint))


def _content(host, repo, path, head):
    data = _get(host, f"repos/{repo}/contents/{path}?ref={head}")
    require(isinstance(data, dict) and data.get("path") == path
            and data.get("type") == "file" and data.get("encoding") == "base64"
            and isinstance(data.get("content"), str)
            and len(data["content"]) <= MAX_SOURCE * 2
            and type(data.get("size")) is int and 0 <= data["size"] <= MAX_SOURCE,
            "paired QA exact source unavailable")
    try:
        body = base64.b64decode("".join(data["content"].split()), validate=True)
    except ValueError:
        raise PairedQAError("paired QA exact source unavailable") from None
    require(len(body) == data["size"] and len(body) <= MAX_SOURCE,
            "paired QA exact source size mismatch")
    git_blob = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
    require(data.get("sha") == git_blob, "paired QA exact source digest mismatch")
    return body


def read_job_log(host, repo, job_id):
    """Return bounded private job log bytes, solely for local exact marker extraction."""
    require(_repo_valid(repo) and _posint(job_id), "paired QA invalid log coordinates")
    # GitHub job logs can contain terminal control bytes. gh otherwise refuses
    # the whole response; allow them only into the bounded private byte pipe.
    # Never render them: _verify_markers accepts strict ASCII protocol lines.
    proc = subprocess.Popen(
        ("gh", "api", "--hostname", "github.com", "--allow-escape-sequences",
         f"repos/{repo}/actions/jobs/{job_id}/logs"),
        cwd=host.cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60
        data = bytearray()
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                ready = sel.select(max(0, deadline - time.monotonic()))
                require(bool(ready) and time.monotonic() < deadline,
                        "paired QA log unavailable")
                chunk = os.read(proc.stdout.fileno(), min(65536, MAX_LOG + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                require(len(data) <= MAX_LOG, "paired QA log outside bound")
        require(proc.wait(timeout=max(0.01, deadline - time.monotonic())) == 0,
                "paired QA log unavailable")
        return bytes(data)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def _second(value):
    """The REST job step timestamps have whole-second UTC precision."""
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value),
            "paired QA invalid step timestamp")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise PairedQAError("paired QA invalid step timestamp") from None


def _verified_step(job, number):
    steps = job.get("steps")
    require(isinstance(steps, list) and 1 <= len(steps) <= 100
            and all(isinstance(step, dict) and _posint(step.get("number")) for step in steps),
            "paired QA job steps missing or outside bound")
    numbers = [step["number"] for step in steps]
    require(numbers == sorted(set(numbers)), "paired QA ambiguous job step order")
    matching = [step for step in steps if step.get("name") == QA_STEP]
    require(len(matching) == 1, "paired QA named job step missing or ambiguous")
    step = matching[0]
    require(step["number"] == number and step.get("status") == "completed"
            and step.get("conclusion") == "success", "paired QA named job step not successful")
    start, end = _second(step.get("started_at")), _second(step.get("completed_at"))
    index = steps.index(step)
    # This fixed workflow has the QA step last, after the setup/checkout steps.
    # An immediately following provider post step must bound the tail of its log.
    require(0 < index < len(steps) - 1 and start <= end
            and numbers[:index + 1] == list(range(1, number + 1)),
            "paired QA named step bounds or order unavailable")
    previous, post = steps[index - 1], steps[index + 1]
    require(previous.get("status") == "completed" and previous.get("conclusion") == "success"
            and _second(previous.get("completed_at")) <= start
            and isinstance(post.get("name"), str) and post["name"].startswith("Post ")
            and post.get("status") == "completed" and post.get("conclusion") == "success",
            "paired QA adjacent step bounds unavailable")
    post_start = _second(post.get("started_at"))
    require(end <= post_start, "paired QA overlapping step timestamps")
    return {
        "step": QA_STEP, "step_number": number, "step_started_at": step["started_at"],
        "step_completed_at": step["completed_at"], "step_status": "completed",
        "step_conclusion": "success", "cleanup_started_at": post["started_at"],
    }


def _mode_result_line(body):
    """Classify only the Vitest file/results syntax of the paired protocol."""
    plain = re.sub(rb"\x1b\[[0-9;]*m", b"", body).strip()
    if plain.startswith(b"Test Files"):
        return "files", plain
    if plain.startswith(b"Tests"):
        return "tests", plain
    target = b"tests/foundry-named-recipe.integration.test.ts"
    glyphs = (b"\xe2\x9c\x93", b"\xe2\x9c\x97", b"\xe2\x86\x93",
              b"\xc3\x97", b"\xe2\x9d\xaf")
    if (target in plain and (plain.startswith(glyphs) or b"(1 test" in plain)
            or plain.startswith(glyphs) and re.search(rb"\.(?:test|spec)\.[A-Za-z0-9]+(?:[ \t]|$)", plain)):
        return "file", plain
    return None, plain


def _positive_mode_result(lines, *, start, end, previous_time, marker_time):
    """Require the existing single native integration test's positive result.

    Exit zero alone is insufficient (Vitest can skip an entire suite). Bind
    the exact file and both summaries to one mode's timestamped output
    interval, before its corresponding marker. No raw lines leave the reader.
    """
    expected_file = re.compile(
        rb"\xe2\x9c\x93 tests/foundry-named-recipe\.integration\.test\.ts "
        rb"\(1 test\) [1-9][0-9]*ms"
    )
    outcomes = []
    last_time = previous_time
    for second, fractional, body in lines:
        outcome, plain = _mode_result_line(body)
        if outcome == "file":
            require(expected_file.fullmatch(plain) is not None, "paired QA test file not positively executed")
        elif outcome == "files":
            require(re.fullmatch(rb"Test Files[ \t]+1 passed \(1\)", plain) is not None,
                    "paired QA test files not positively executed")
        elif outcome == "tests":
            require(re.fullmatch(rb"Tests[ \t]+1 passed \(1\)", plain) is not None,
                    "paired QA tests not positively executed")
        else:
            continue
        require(second is not None and start <= second <= end
                and last_time <= (second, fractional) < marker_time,
                "paired QA test result outside its mode interval")
        outcomes.append(outcome)
        last_time = (second, fractional)
    require(outcomes == ["file", "files", "tests"], "paired QA positive per-mode test result missing or ambiguous")


def _verify_markers(log, companion_head, reviewed_head, *, start, end, post_start):
    require(isinstance(log, bytes) and len(log) <= MAX_LOG, "paired QA log outside bound")
    # GitHub's raw step output uses timestamped lines, and the runner frames each
    # shell command preamble with a group followed by endgroup. The preamble is
    # not the end of the step: actual output lies between that endgroup and the
    # next runner step's "Post job cleanup." line. Step REST timestamps have only
    # whole-second precision, so use physical log order to distinguish same-second
    # trailing QA output from the following post-step output.
    line_pattern = re.compile(rb"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z (.*)$")
    marker = re.compile(
        rb"QA_PAIR_VERIFIED mode=(shared|distinct) devhub=([0-9a-f]{40}) "
        rb"foundry=([0-9a-f]{40})"
    )
    lines = []
    for line in log.splitlines():
        parsed = line_pattern.fullmatch(line)
        if parsed is None:
            require(not re.match(rb"^(?:\d{4}-\d{2}-\d{2}T\S+ )?QA_PAIR_VERIFIED(?: |$)", line),
                    "paired QA marker missing valid UTC timestamp")
            lines.append((None, None, line))
            continue
        second = _second(parsed[1].decode("ascii") + "Z")
        fractional = int((parsed[2] or b"0").ljust(9, b"0"))
        lines.append((second, fractional, parsed[3]))
    group = b"##[group]Run " + QA_COMMANDS[0]
    positions = [index for index, (_, _, body) in enumerate(lines) if body == group]
    require(len(positions) == 1, "paired QA exact runner command group missing or ambiguous")
    begin = positions[0]
    require(lines[begin][0] == start, "paired QA runner command group outside expected step")
    close = next((index for index in range(begin + 1, len(lines))
                  if lines[index][2] == b"##[endgroup]"), None)
    require(close is not None and lines[close][0] is not None
            and start <= lines[close][0] <= end, "paired QA runner command preamble not closed in step")
    commands, command_time = [], (lines[begin][0], lines[begin][1])
    close_time = (lines[close][0], lines[close][1])
    for second, fractional, body in lines[begin + 1:close]:
        plain = re.sub(rb"\x1b\[[0-9;]*m", b"", body)
        if plain in QA_COMMANDS:
            require(second is not None and second == start
                    and command_time <= (second, fractional) <= close_time,
                    "paired QA runner command outside preamble")
            commands.append(plain)
            command_time = (second, fractional)
        require(not body.startswith(b"##[group]"), "paired QA runner command group ambiguous")
    require(tuple(commands) == QA_COMMANDS, "paired QA exact runner command preamble missing")
    require(not any(_mode_result_line(body)[0] is not None for _, _, body in lines[begin + 1:close]),
            "paired QA test result outside either mode interval")
    post = next((index for index in range(close + 1, len(lines))
                 if lines[index][2] == b"Post job cleanup."), None)
    require(post is not None and lines[post][0] == post_start,
            "paired QA runner post-step boundary unavailable")
    require(not any(body.startswith((b"##[group]", b"##[endgroup]"))
                    for _, _, body in lines[close + 1:post]),
            "paired QA intervening runner step or ambiguous group boundary")
    modes, last_time = [], (lines[close][0], lines[close][1])
    post_time = (lines[post][0], lines[post][1])
    previous_index = close
    for index, (second, fractional, body) in enumerate(lines):
        if re.match(rb"^QA_PAIR_VERIFIED(?: |$)", body):
            match = marker.fullmatch(body)
            require(match is not None, "paired QA malformed marker")
            require(close < index < post and second is not None and start <= second <= end
                    and last_time <= (second, fractional) < post_time,
                    "paired QA marker outside successful runner step")
            mode, head, peer = (value.decode("ascii") for value in match.groups())
            require(head == companion_head and peer == reviewed_head and mode not in modes,
                    "paired QA conflicting marker")
            marker_time = (second, fractional)
            _positive_mode_result(lines[previous_index + 1:index], start=start, end=end,
                                  previous_time=last_time, marker_time=marker_time)
            modes.append(mode)
            last_time, previous_index = marker_time, index
    require(tuple(modes) == MODES, "paired QA both target modes not verified")
    # Together with the preamble check and the two disjoint per-mode slices,
    # this covers the whole actual QA step. A later cleanup/step is outside it.
    require(not any(_mode_result_line(body)[0] is not None for _, _, body in lines[previous_index + 1:post]),
            "paired QA test result outside either mode interval")
    return list(MODES)


def _one_page(payload, key):
    rows = payload.get(key)
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
            and type(payload.get("total_count")) is int
            and 0 <= payload["total_count"] == len(rows) <= MAX_RUNS,
            "paired QA provider listing incomplete or outside bound")
    return rows


def _workflow_job_bounds(workflow_source):
    """Only recognize actual mapping boundaries in the known YAML subset.

    Do not treat arbitrary text as mapping keys. Reject unsupported multiline
    quoted/flow values, aliases, directives and scalar root/jobs headers.
    The existing run block scalars are the only multiline values supported;
    their indented content cannot supply a sibling job.
    """
    require(not any(ch in workflow_source for ch in
                    (b"\r", b"\t", b"\xc2\x85", b"\xe2\x80\xa8", b"\xe2\x80\xa9")),
            "paired QA unsupported workflow whitespace")
    lines = workflow_source.split(b"\n")
    mapping = re.compile(rb"( *)(- )?([A-Za-z0-9_-]+):(?: (.*))?")
    nodes = []
    scalar_indent = None
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(b" "))
        if scalar_indent is not None and indent > scalar_indent:
            continue
        scalar_indent = None
        if line.lstrip().startswith(b"#"):
            continue
        match = mapping.fullmatch(line)
        require(match is not None and indent % 2 == 0,
                "paired QA unsupported workflow mapping syntax")
        _, sequence, key, value = match.groups()
        value = value or b""
        # Additional leading spaces must not hide a quoted/flow scalar start.
        require(value == value.strip(b" "), "paired QA unsupported workflow scalar spacing")
        nodes.append((index, indent, sequence, key, value))
        if value == b"|":
            require(key == b"run" and sequence is None,
                    "paired QA unsupported workflow block scalar")
            scalar_indent = indent
        elif value.startswith(b'"'):
            require(re.fullmatch(rb'"(?:[^"\\]|\\.)*"', value) is not None,
                    "paired QA unsupported multiline workflow quote")
        elif value.startswith(b"'"):
            require(re.fullmatch(rb"'(?:[^']|'')*'", value) is not None,
                    "paired QA unsupported multiline workflow quote")
        elif value.startswith(b"["):
            require(re.fullmatch(rb"\[[A-Za-z0-9_-]+(?:, [A-Za-z0-9_-]+)*\]", value) is not None,
                    "paired QA unsupported multiline workflow flow value")
        elif value:
            require(value[:1] not in b"-?:,[]{}#&*!|>'\"%@`"
                    and b": " not in value and b" #" not in value
                    and not value.endswith(b":"),
                    "paired QA unsupported workflow scalar")
    roots = [node for node in nodes if node[1] == 0]
    require(len(roots) == 4 and all(node[2] is None for node in roots)
            and [(node[3], node[4]) for node in roots] in [
                [(b"name", b"ci"), (b"on", b""), (b"permissions", b""), (b"jobs", b"")],
                [(b"name", b"ci"), (b"on", b"pull_request"), (b"permissions", b""), (b"jobs", b"")],
            ] and nodes[0] == roots[0],
            "paired QA workflow top-level defaults or environment unsupported")
    jobs_index = roots[-1][0]
    children = [node for node in nodes if node[0] > jobs_index]
    jobs = [node for node in children if node[1] == 2]
    require(bool(jobs) and children[0] == jobs[0]
            and all(node[2] is None and not node[4] and re.fullmatch(rb"[a-z0-9_-]+", node[3])
                    for node in jobs)
            and len({node[3] for node in jobs}) == len(jobs),
            "paired QA committed workflow jobs mapping missing or ambiguous")
    anchors = [index for index, node in enumerate(jobs) if node[3] == JOB.encode()]
    require(len(anchors) == 1, "paired QA committed workflow job missing or ambiguous")
    pos = anchors[0]
    return lines, jobs[pos][0] + 1, jobs[pos + 1][0] if pos + 1 < len(jobs) else len(lines)


def _verify_workflow(workflow_source, reviewed_repo):
    """Recognize the narrow PLP-434 pin-to-checkout protocol, not arbitrary YAML.

    Require each complete step rather than accepting matching lines in comments,
    unrelated run scripts, or a checkout that occurs before the pin is computed.
    """
    lines, start, end = _workflow_job_bounds(workflow_source)
    job = lines[start:end]
    steps = [index for index, line in enumerate(job) if line == b"    steps:"]
    require(len(steps) == 1, "paired QA committed workflow steps missing or ambiguous")
    header = [line for line in job[:steps[0]] if line.strip() and not line.lstrip().startswith(b"#")]
    require(len(header) == 6 and header[0] ==
            b"    if: github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository"
            and header[1] == b"    timeout-minutes: 20"
            and header[2].startswith(b"    runs-on: ")
            and header[3:] == [b"    concurrency:", b"      group: devhub-tracker-qa-pair",
                                b"      cancel-in-progress: false"],
            "paired QA job defaults or environment unsupported")
    job = job[steps[0] + 1:]
    # Only actual step anchors at the expected YAML indentation qualify.
    boundaries = [index for index, line in enumerate(job) if line.startswith(b"      - ")]
    require(bool(boundaries) and all(not line.strip() or line.lstrip().startswith(b"#")
                                     for line in job[:boundaries[0]]),
            "paired QA unexpected content before first workflow step")
    blocks = [tuple(line for line in job[a:b]
                    if line.strip() and not line.lstrip().startswith(b"#"))
              for a, b in zip(boundaries, boundaries[1:] + [len(job)])]
    primary = (
        b"      - uses: actions/checkout@v4",
        b"        with:",
        b"          ref: ${{ github.event.pull_request.head.sha || github.sha }}",
        b"          persist-credentials: false",
    )
    pin = (
        b"      - id: pin",
        b"        run: |",
        f"          sha=$(cat {PIN})".encode(),
        b'          [[ "$sha" =~ ^[0-9a-f]{40}$ ]]',
        b"""          printf 'sha=%s\\n' "$sha" >> "$GITHUB_OUTPUT" """.rstrip(),
    )
    secondary = (
        b"      - uses: actions/checkout@v4",
        b"        with:",
        f"          repository: {reviewed_repo}".encode(),
        b"          ref: ${{ steps.pin.outputs.sha }}",
        b"          path: .qa-foundry",
        b"          persist-credentials: false",
    )
    manual = (
        b"      - name: Bind manual Mac qualification to the exact revision",
        b"        if: github.event_name == 'workflow_dispatch' && runner.arch == 'ARM64'",
        b"        env:",
        b"          QUALIFICATION_SHA: ${{ inputs.qualification_sha }}",
        b"        run: |",
        b'          test "${#QUALIFICATION_SHA}" -eq 40',
        b'          test "$QUALIFICATION_SHA" = "$GITHUB_SHA"',
    )
    node = (b"      - uses: actions/setup-node@v4", b"        with:", b"          node-version: 22")
    python = (b"      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
              b"        with:", b"          python-version: '3.13'")
    dependencies = (
        b"      - name: Install pinned QA dependencies", b"        run: |",
        b'          test "$(id -u)" -ne 0',
        b"          corepack enable",
        b"          corepack prepare pnpm@10.33.0 --activate",
        b"          pnpm install --frozen-lockfile",
        b'          python -m venv "$RUNNER_TEMP/devhub-qa-pair-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"',
        b'          "$RUNNER_TEMP/devhub-qa-pair-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/bin/pip" install pytest==9.2.0',
        b'          echo "QA_PAIR_PYTHON=$RUNNER_TEMP/devhub-qa-pair-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/bin/python" >> "$GITHUB_ENV"',
    )
    # Only these workflow env inputs are part of the recognized recipe; no
    # arbitrary env/working-directory/defaults values can redirect checkout.
    qa_env = tuple(
        ("          DEVHUB_CI_PG_" + key + ": ${{ runner.arch == 'X64' && " +
         ("secrets." if key == "PASSWORD" else "vars.") +
         "DEVHUB_CI_PG_" + key + " || '' }}").encode()
        for key in ("HOST", "PORT", "SYSTEM_IDENTIFIER", "PASSWORD")
    )
    qa = (
        b"      - name: " + QA_STEP.encode(), b"        env:", *qa_env,
        b"          DEVHUB_CI_SLOWDOWN: ${{ runner.arch == 'X64' && '4' || '' }}",
        b"          DEVHUB_QA_HEAD: ${{ github.event.pull_request.head.sha || github.sha }}",
        b"        run: |", *(b"          " + command for command in QA_COMMANDS),
    )
    expected = [manual, primary, pin, secondary, node, python, dependencies, qa]
    require(blocks == expected, "paired QA committed workflow sequence or options differ from protocol")
    return len(expected) + 1  # implicit GitHub "Set up job" is REST step #1


def _verified_pr(host, *, repo, pr_number, head, base):
    require(_repo_valid(repo) and _posint(pr_number)
            and all(isinstance(s, str) and SHA.fullmatch(s) for s in (head, base)),
            "paired QA invalid PR coordinates")
    pr = _get(host, f"repos/{repo}/pulls/{pr_number}")
    require(pr.get("number") == pr_number and pr.get("state") == "open"
            and pr.get("merged") is False
            and pr.get("head", {}).get("sha") == head
            and pr.get("base", {}).get("sha") == base
            and isinstance(pr.get("head", {}).get("ref"), str) and pr["head"]["ref"]
            and isinstance(pr.get("base", {}).get("ref"), str) and pr["base"]["ref"]
            and pr.get("head", {}).get("repo", {}).get("full_name", "").lower() == repo
            and pr.get("base", {}).get("repo", {}).get("full_name", "").lower() == repo
            and isinstance(pr.get("merge_commit_sha"), str)
            and SHA.fullmatch(pr["merge_commit_sha"]) is not None
            and pr["merge_commit_sha"] not in {head, base},
            "paired QA companion PR coordinates changed or merge identity unavailable")
    return pr


def verify_pr(host, *, repo, pr_number, head, base):
    """Last lightweight provider read of the exact open PR, with branch identity."""
    pr = _verified_pr(host, repo=repo, pr_number=pr_number, head=head, base=base)
    return {"head_ref": pr["head"]["ref"], "base_ref": pr["base"]["ref"],
            "merge_sha": pr["merge_commit_sha"]}


def _verify_merge_commit(host, *, repo, merge_sha, base, head):
    """The provider's exact synthetic PR merge must descend from ordered base/head."""
    require(isinstance(merge_sha, str) and SHA.fullmatch(merge_sha) is not None
            and merge_sha not in {base, head}, "paired QA merge identity unavailable")
    commit = _get(host, f"repos/{repo}/git/commits/{merge_sha}")
    parents = commit.get("parents")
    require(commit.get("sha") == merge_sha and isinstance(parents, list)
            and len(parents) == 2 and all(isinstance(parent, dict) for parent in parents)
            and [parent.get("sha") for parent in parents] == [base, head],
            "paired QA synthetic merge ancestry mismatch")


def _latest_run(host, *, repo, workflow_id, head):
    runs_endpoint = f"repos/{repo}/actions/workflows/{workflow_id}/runs?head_sha={head}&per_page=100"
    runs = _one_page(_get(host, runs_endpoint), "workflow_runs")
    require(bool(runs) and all(_posint(run.get("id")) and _posint(run.get("run_number"))
                              and _posint(run.get("run_attempt")) for run in runs),
            "paired QA no valid run")
    require(len({run["id"] for run in runs}) == len(runs)
            and len({run["run_number"] for run in runs}) == len(runs),
            "paired QA ambiguous workflow runs")
    # No cherry-picking an old success when a new run/attempt is pending or red.
    return max(runs, key=lambda run: run["run_number"])

def _validate_run(run, latest, *, repo, workflow_id, head, base, pr_number, pr):
    require(all(run.get(k) == latest.get(k) for k in ("id", "run_number", "run_attempt"))
            and run.get("workflow_id") == workflow_id and run.get("path") == WORKFLOW
            and run.get("head_sha") == head
            and run.get("head_branch") == pr["head"].get("ref")
            and run.get("repository", {}).get("full_name", "").lower() == repo
            and run.get("head_repository", {}).get("full_name", "").lower() == repo
            and run.get("status") == "completed" and run.get("conclusion") == "success"
            and latest.get("status") == "completed" and latest.get("conclusion") == "success",
            "paired QA latest exact run not successful")
    assoc = run.get("pull_requests")
    require(isinstance(assoc, list) and all(isinstance(item, dict) for item in assoc),
            "paired QA invalid PR association")
    # Only the pull_request event attests both parents of the synthetic merge.
    # A branch/HEAD-only workflow_dispatch must not be relabelled with today's PR base.
    # A pull_request run also cannot inherit today's base ref after retargeting
    # to another branch at exactly the same base SHA.
    exact_association = (len(assoc) == 1 and assoc[0].get("number") == pr_number
                         and assoc[0].get("head", {}).get("sha") == head
                         and assoc[0].get("base", {}).get("sha") == base
                         and assoc[0].get("base", {}).get("ref") == pr["base"]["ref"])
    require(run.get("event") == "pull_request" and exact_association,
            "paired QA workflow is not an exact pull_request event")

def _verified_job_check(host, *, repo, run, head, qa_step_number):
    jobs_endpoint = (f"repos/{repo}/actions/runs/{run['id']}/attempts/"
                     f"{run['run_attempt']}/jobs?per_page=100")
    jobs = _one_page(_get(host, jobs_endpoint), "jobs")
    matching = [job for job in jobs if job.get("name") == JOB]
    require(len(matching) == 1, "paired QA expected job missing or ambiguous")
    job = matching[0]
    require(_posint(job.get("id")) and job.get("run_id") == run["id"]
            and job.get("run_attempt") == run["run_attempt"]
            and job.get("head_sha") == head and job.get("status") == "completed"
            and job.get("conclusion") == "success",
            "paired QA expected job not successful")
    check_url = job.get("check_run_url")
    match = (re.fullmatch(r"https://api\.github\.com/repos/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"
                          r"/check-runs/([1-9][0-9]*)", check_url)
             if isinstance(check_url, str) else None)
    require(match is not None and match.group(1).lower() == repo,
            "paired QA invalid check identity")
    check_id = match.group(2)
    check = _get(host, f"repos/{repo}/check-runs/{check_id}")
    require(check.get("id") == int(check_id) and check.get("name") == JOB
            and check.get("head_sha") == head and check.get("status") == "completed"
            and check.get("conclusion") == "success"
            and check.get("app", {}).get("slug") == "github-actions"
            and check.get("check_suite", {}).get("id") == run.get("check_suite_id")
            and _posint(run.get("check_suite_id")),
            "paired QA check identity or conclusion mismatch")
    step = _verified_step(job, qa_step_number)
    return job, int(check_id), step


def _active_workflow(host, repo, expected_id=None):
    workflow = _get(host, f"repos/{repo}/actions/workflows/ci.yml")
    workflow_id = workflow.get("id")
    require(_posint(workflow_id) and workflow.get("path") == WORKFLOW
            and workflow.get("state") == "active"
            and (expected_id is None or workflow_id == expected_id),
            "paired QA workflow not active or identity changed")
    return workflow_id


def verify_snapshot(host, *, repo, pr_number, head, base, merge_sha, workflow_id, run_id, run_attempt,
                    job_id, check_id, step_number):
    """Final short-lived metadata snapshot; no slow job-log/content reads.

    Bracket the merge/Actions metadata reads with exact open PR coordinates.
    A new/rerun pending, red, or successful run invalidates the previously
    observed job evidence, even if PR refs are fixed. The final provider read
    detects companion PR drift during those metadata reads.
    """
    require(all(_posint(identifier) for identifier in (workflow_id, run_id, run_attempt, job_id, check_id, step_number)),
            "paired QA invalid snapshot coordinates")
    pr = _verified_pr(host, repo=repo, pr_number=pr_number, head=head, base=base)
    require(pr["merge_commit_sha"] == merge_sha, "paired QA merge identity changed before publication")
    _verify_merge_commit(host, repo=repo, merge_sha=merge_sha, base=base, head=head)
    run = _get(host, f"repos/{repo}/actions/runs/{run_id}")
    require(run.get("id") == run_id and run.get("run_attempt") == run_attempt,
            "paired QA run detail changed before publication")
    job, observed_check, step = _verified_job_check(
        host, repo=repo, run=run, head=head, qa_step_number=step_number,
    )
    require(job["id"] == job_id and observed_check == check_id,
            "paired QA job or check changed before publication")
    latest = _latest_run(host, repo=repo, workflow_id=workflow_id, head=head)
    require(latest.get("id") == run_id and latest.get("run_attempt") == run_attempt,
            "paired QA latest run changed before publication")
    _validate_run(run, latest, repo=repo, workflow_id=workflow_id, head=head,
                  base=base, pr_number=pr_number, pr=pr)
    _active_workflow(host, repo, expected_id=workflow_id)
    refs = {"head_ref": pr["head"]["ref"], "base_ref": pr["base"]["ref"], "merge_sha": merge_sha}
    final_refs = verify_pr(host, repo=repo, pr_number=pr_number, head=head, base=base)
    require(final_refs == refs, "paired QA companion PR changed during final snapshot")
    return {
        **final_refs,
        "workflow_id": workflow_id, "run_id": run_id, "run_attempt": run_attempt,
        "job": JOB, "job_id": job_id, "check_id": check_id,
        "status": "completed", "conclusion": "success", **step,
    }


def observe(host, *, repo, pr_number, head, base, reviewed_repo, reviewed_head):
    """Exact same-repository PR run, committed workflow + pin, and both target modes."""
    require(_repo_valid(repo) and _repo_valid(reviewed_repo) and repo != reviewed_repo
            and _posint(pr_number) and all(isinstance(s, str) and SHA.fullmatch(s)
                                         for s in (head, base, reviewed_head)),
            "paired QA invalid coordinates")
    pr = _verified_pr(host, repo=repo, pr_number=pr_number, head=head, base=base)
    merge_sha = pr["merge_commit_sha"]
    pr_refs = {"head_ref": pr["head"]["ref"], "base_ref": pr["base"]["ref"], "merge_sha": merge_sha}
    _verify_merge_commit(host, repo=repo, merge_sha=merge_sha, base=base, head=head)
    pin = _content(host, repo, PIN, head)
    require(pin in {reviewed_head.encode(), (reviewed_head + "\n").encode()},
            "paired QA companion pin does not match reviewed head")
    head_workflow = _content(host, repo, WORKFLOW, head)
    # GitHub pull_request workflows use the PR merge ref (see docs/review-packet.md).
    # Run metadata supplies PR HEAD/base, not a separate execution SHA. Require
    # the current provider-issued merge SHA's exact run-associated parents and
    # equal immutable workflow bytes at merge and HEAD.
    workflow_source = _content(host, repo, WORKFLOW, merge_sha)
    require(workflow_source == head_workflow, "paired QA executed workflow differs from companion HEAD")
    qa_step_number = _verify_workflow(workflow_source, reviewed_repo)
    from foundry.codehosts.paired_qa_source import RUNNER_PATHS, verify_sources
    runner_sources = {path: _content(host, repo, path, head) for path in RUNNER_PATHS}
    try:
        verify_sources(runner_sources)
    except (ValueError, UnicodeError):
        raise PairedQAError("paired QA immutable runner source protocol not verified") from None
    runner_source_digests = {path: hashlib.sha256(source).hexdigest()
                             for path, source in runner_sources.items()}
    workflow_id = _active_workflow(host, repo)
    latest = _latest_run(host, repo=repo, workflow_id=workflow_id, head=head)
    run = _get(host, f"repos/{repo}/actions/runs/{latest['id']}")
    _validate_run(run, latest, repo=repo, workflow_id=workflow_id, head=head,
                  base=base, pr_number=pr_number, pr=pr)
    job, check_id, step = _verified_job_check(
        host, repo=repo, run=run, head=head, qa_step_number=qa_step_number,
    )
    start, end, post_start = (_second(step[field]) for field in STEP_TIME_FIELDS)
    modes = _verify_markers(host._paired_qa_job_log(repo, job["id"]), head, reviewed_head,
                            start=start, end=end, post_start=post_start)
    # The log read can be slow. Reject a rerun / newer run that appeared during it,
    # then perform a final PR read (not a cached read of the immutable commit).
    final_run = _latest_run(host, repo=repo, workflow_id=workflow_id, head=head)
    require(all(final_run.get(key) == latest.get(key) for key in
                ("id", "run_number", "run_attempt", "status", "conclusion")),
            "paired QA latest run changed during observation")
    require(verify_pr(host, repo=repo, pr_number=pr_number, head=head, base=base) == pr_refs,
            "paired QA companion PR branch changed during observation")
    return {
        "provider": "github-actions", "repository": f"github.com/{repo}",
        "pr": pr_number, "head": head, "base": base, **pr_refs,
        "reviewed_repository": f"github.com/{reviewed_repo}", "reviewed_head": reviewed_head,
        "pin_path": PIN, "pin_sha256": hashlib.sha256(pin).hexdigest(),
        "workflow_path": WORKFLOW, "workflow_sha256": hashlib.sha256(workflow_source).hexdigest(),
        "runner_source_digests": runner_source_digests,
        "workflow_id": workflow_id, "run_id": run["id"], "run_attempt": run["run_attempt"],
        "job": JOB, "job_id": job["id"], "check_id": int(check_id),
        "status": "completed", "conclusion": "success", **step, "verified_modes": modes,
    }
