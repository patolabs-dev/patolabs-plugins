"""PLP-435: actual GitHub adapter boundaries (no external calls)."""
import base64
import copy
import hashlib
import json
import os
import subprocess

import pytest

from foundry.codehosts.github import GitHubCodeHost
from test_paired_qa_source import synthetic_sources
from foundry.codehosts.paired_qa import (
    JOB, PIN, QA_COMMANDS, QA_STEP, WORKFLOW, PairedQAError, _second, _verify_markers,
)

REPO, PEER = "example/dev-hub", "example/foundry"
HEAD, BASE, REVIEWED, MERGE = "a" * 40, "b" * 40, "c" * 40, "9" * 40
PR = 195
START = "2026-12-23T08:18:00Z"
END = "2026-12-23T08:18:03Z"
BOUNDS = dict(start=_second(START), end=_second(END), post_start=_second(END))


def step(number, name, start, end):
    return {"number": number, "name": name, "status": "completed", "conclusion": "success",
            "started_at": start, "completed_at": end}


def blob(path, data):
    return {"path": path, "type": "file", "encoding": "base64",
            "size": len(data), "content": base64.b64encode(data).decode(),
            "sha": hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()}


@pytest.fixture
def provider():
    host = GitHubCodeHost()
    prefix = f"repos/{REPO}"
    repo = {"full_name": REPO}
    pr = {"number": PR, "state": "open", "merged": False, "merge_commit_sha": MERGE,
          "head": {"sha": HEAD, "ref": "branch", "repo": repo},
          "base": {"sha": BASE, "ref": "main", "repo": repo}}
    run = {"id": 20, "run_number": 2, "run_attempt": 1,
           "workflow_id": 10, "path": WORKFLOW, "head_sha": HEAD,
           "head_branch": "branch", "repository": repo, "head_repository": repo,
           "status": "completed", "conclusion": "success", "event": "pull_request",
           "pull_requests": [{"number": PR, "head": {"sha": HEAD}, "base": {"sha": BASE, "ref": "main"}}],
           "check_suite_id": 90}
    job = {"id": 30, "run_id": 20, "run_attempt": 1, "head_sha": HEAD, "name": JOB,
           "status": "completed", "conclusion": "success",
           "check_run_url": f"https://api.github.com/repos/{REPO}/check-runs/40",
           "steps": [
               step(number, "Fixture setup", "2026-12-23T08:17:50Z", "2026-12-23T08:17:55Z")
               for number in range(1, 8)
           ] + [
               step(8, "Install pinned QA dependencies", "2026-12-23T08:17:55Z", START),
               step(9, QA_STEP, START, END),
               step(15, "Post Run actions/checkout@v4", END, "2026-12-23T08:18:04Z"),
           ]}
    check = {"id": 40, "name": JOB, "head_sha": HEAD, "status": "completed",
             "conclusion": "success", "app": {"slug": "github-actions"},
             "check_suite": {"id": 90}}
    workflow_body = """name: ci
on: pull_request
permissions:
  contents: read
jobs:
  tracker-qa-pair:
    if: github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository
    timeout-minutes: 20
    runs-on: ubuntu-latest
    concurrency:
      group: devhub-tracker-qa-pair
      cancel-in-progress: false
    steps:
      - name: Bind manual Mac qualification to the exact revision
        if: github.event_name == 'workflow_dispatch' && runner.arch == 'ARM64'
        env:
          QUALIFICATION_SHA: ${{ inputs.qualification_sha }}
        run: |
          test "${#QUALIFICATION_SHA}" -eq 40
          test "$QUALIFICATION_SHA" = "$GITHUB_SHA"
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha || github.sha }}
          persist-credentials: false
      - id: pin
        run: |
          sha=$(cat PIN_VALUE)
          [[ "$sha" =~ ^[0-9a-f]{40}$ ]]
          printf 'sha=%s\\n' "$sha" >> "$GITHUB_OUTPUT"
      - uses: actions/checkout@v4
        with:
          repository: PEER_VALUE
          ref: ${{ steps.pin.outputs.sha }}
          path: .qa-foundry
          persist-credentials: false
      - uses: actions/setup-node@v4
        with:
          node-version: 22
      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065
        with:
          python-version: '3.13'
      - name: Install pinned QA dependencies
        run: |
          test "$(id -u)" -ne 0
          corepack enable
          corepack prepare pnpm@10.33.0 --activate
          pnpm install --frozen-lockfile
          python -m venv "$RUNNER_TEMP/devhub-qa-pair-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
          "$RUNNER_TEMP/devhub-qa-pair-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/bin/pip" install pytest==9.2.0
          echo "QA_PAIR_PYTHON=$RUNNER_TEMP/devhub-qa-pair-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/bin/python" >> "$GITHUB_ENV"
      - name: Native joint QA on common and distinct targets
        env:
          DEVHUB_CI_PG_HOST: ${{ runner.arch == 'X64' && vars.DEVHUB_CI_PG_HOST || '' }}
          DEVHUB_CI_PG_PORT: ${{ runner.arch == 'X64' && vars.DEVHUB_CI_PG_PORT || '' }}
          DEVHUB_CI_PG_SYSTEM_IDENTIFIER: ${{ runner.arch == 'X64' && vars.DEVHUB_CI_PG_SYSTEM_IDENTIFIER || '' }}
          DEVHUB_CI_PG_PASSWORD: ${{ runner.arch == 'X64' && secrets.DEVHUB_CI_PG_PASSWORD || '' }}
          DEVHUB_CI_SLOWDOWN: ${{ runner.arch == 'X64' && '4' || '' }}
          DEVHUB_QA_HEAD: ${{ github.event.pull_request.head.sha || github.sha }}
        run: |
          DEVHUB_QA_PAIR_CASE=shared pnpm exec tsx scripts/run-tracker-ci.ts
          DEVHUB_QA_PAIR_CASE=distinct pnpm exec tsx scripts/run-tracker-ci.ts
""".replace("PIN_VALUE", PIN).replace("PEER_VALUE", PEER).encode()
    endpoints = {
        f"{prefix}/pulls/{PR}": pr,
        f"{prefix}/contents/{PIN}?ref={HEAD}": blob(PIN, (REVIEWED + "\n").encode()),
        f"{prefix}/contents/{WORKFLOW}?ref={HEAD}": blob(WORKFLOW, workflow_body),
        f"{prefix}/actions/workflows/ci.yml": {"id": 10, "path": WORKFLOW, "state": "active"},
        f"{prefix}/actions/workflows/10/runs?head_sha={HEAD}&per_page=100": {
            "total_count": 1, "workflow_runs": [copy.deepcopy(run)]},
        f"{prefix}/actions/runs/20": run,
        f"{prefix}/actions/runs/20/attempts/1/jobs?per_page=100": {"total_count": 1, "jobs": [job]},
        f"{prefix}/check-runs/40": check,
        f"{prefix}/git/commits/{MERGE}": {"sha": MERGE, "parents": [{"sha": BASE}, {"sha": HEAD}]},
        f"{prefix}/contents/{WORKFLOW}?ref={MERGE}": blob(WORKFLOW, workflow_body),
        # The base branch may differ: pull_request's merge ref, not base-ref
        # workflow, is qualified and must equal the companion HEAD source.
        f"{prefix}/contents/{WORKFLOW}?ref={BASE}": blob(WORKFLOW, b"different base workflow\n"),
    }
    for path, source in synthetic_sources().items():
        endpoints[f"{prefix}/contents/{path}?ref={HEAD}"] = blob(path, source)
    calls = []
    def gh(command, host_flag, hostname, endpoint):
        assert (command, host_flag, hostname) == ("api", "--hostname", "github.com")
        calls.append(endpoint)
        return json.dumps(endpoints[endpoint])
    host._gh = gh
    host._paired_qa_job_log = lambda repo, jobid: (
        b"secret raw text\n"
        b"2026-12-23T08:18:00.0100000Z ##[group]Run " + QA_COMMANDS[0] + b"\n"
        b"2026-12-23T08:18:00.0110000Z \x1b[36;1m" + QA_COMMANDS[0] + b"\x1b[0m\n"
        b"2026-12-23T08:18:00.0120000Z \x1b[36;1m" + QA_COMMANDS[1] + b"\x1b[0m\n"
        b"2026-12-23T08:18:00.0130000Z ##[endgroup]\n"
        + ("2026-12-23T08:18:00.1100000Z \x1b[32m✓ tests/foundry-named-recipe.integration.test.ts (1 test) 37474ms\x1b[0m\n"
           "2026-12-23T08:18:00.1110000Z  Test Files  \x1b[32m1 passed\x1b[0m (1)\n"
           "2026-12-23T08:18:00.1120000Z       Tests  1 passed (1)\n"
           f"2026-12-23T08:18:00.1234008Z QA_PAIR_VERIFIED mode=shared devhub={HEAD} foundry={REVIEWED}\n"
           "2026-12-23T08:18:03.6800000Z ✓ tests/foundry-named-recipe.integration.test.ts (1 test) 36446ms\n"
           "2026-12-23T08:18:03.6810000Z  Test Files  1 passed (1)\n"
           "2026-12-23T08:18:03.6820000Z       Tests  1 passed (1)\n"
           f"2026-12-23T08:18:03.7043169Z QA_PAIR_VERIFIED mode=distinct devhub={HEAD} foundry={REVIEWED}\n").encode()
        + b"2026-12-23T08:18:03.7341102Z Post job cleanup.\n"
    )
    args = {"repo": REPO, "pr_number": PR, "head": HEAD, "base": BASE,
            "reviewed_repo": PEER, "reviewed_head": REVIEWED}
    return host, endpoints, args, calls


def test_exact_provider_result(provider):
    host, _, args, calls = provider
    evidence = host.observe_paired_qa(**args)
    assert evidence["head"] == HEAD and evidence["reviewed_head"] == REVIEWED
    assert evidence["verified_modes"] == ["shared", "distinct"]
    assert evidence["step"] == QA_STEP and evidence["step_number"] == 9
    assert evidence["step_status"] == "completed" and evidence["step_conclusion"] == "success"
    assert evidence["step_started_at"] == START and evidence["step_completed_at"] == END
    assert evidence["cleanup_started_at"] == END
    assert evidence["workflow_id"] == 10 and evidence["run_id"] == 20
    assert evidence["job_id"] == 30 and evidence["check_id"] == 40
    assert "secret" not in json.dumps(evidence)
    assert len(calls) == 15
    assert evidence["runner_source_digests"] == {
        path: hashlib.sha256(source).hexdigest() for path, source in synthetic_sources().items()
    }
    assert calls[-1] == f"repos/{REPO}/pulls/{PR}"
    assert calls[-2] == f"repos/{REPO}/actions/workflows/10/runs?head_sha={HEAD}&per_page=100"
    assert evidence["head_ref"] == "branch" and evidence["base_ref"] == "main"
    assert evidence["merge_sha"] == MERGE
    assert f"repos/{REPO}/git/commits/{MERGE}" in calls
    assert f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}" in calls
    assert f"repos/{REPO}/contents/{WORKFLOW}?ref={BASE}" not in calls


@pytest.mark.parametrize("failure", [
    "pr_moved", "base_moved", "fork", "closed", "wrong_pin", "wrong_workflow",
    "wrong_workflow_id", "wrong_run_head", "wrong_pr", "wrong_repo", "stale_success",
    "pending_run", "red_run", "wrong_job_head", "skipped_job", "missing_job", "duplicate_job",
    "spoof_app", "wrong_check_suite", "wrong_check_head", "red_check", "wrong_check_url",
    "source_unreadable", "source_bad_digest", "wrong_marker", "duplicate_marker", "quoted_marker",
    "incomplete_listing",
])
def test_fail_closed(provider, failure):
    host, ep, args, _ = provider
    keys = list(ep)[:8]
    pr, pin, workflow_content, workflow, runs, run, jobs, check = [ep[key] for key in keys]
    job = jobs["jobs"][0]
    if failure == "pr_moved":
        pr["head"]["sha"] = "d" * 40
    elif failure == "base_moved":
        pr["base"]["sha"] = "d" * 40
    elif failure == "fork":
        pr["head"]["repo"] = {"full_name": "evil/fork"}
    elif failure == "closed":
        pr["state"] = "closed"
    elif failure == "wrong_pin":
        ep[keys[1]] = blob(PIN, ("d" * 40).encode())
    elif failure == "wrong_workflow":
        ep[keys[2]] = blob(WORKFLOW, b"false")
    elif failure == "wrong_workflow_id":
        run["workflow_id"] = 99
    elif failure == "wrong_run_head":
        run["head_sha"] = "d" * 40
    elif failure == "wrong_pr":
        run["pull_requests"][0]["number"] = 999
    elif failure == "wrong_repo":
        run["repository"] = {"full_name": "evil/fork"}
    elif failure == "stale_success":
        newer = dict(run, id=21, run_number=3, status="queued", conclusion=None)
        runs["workflow_runs"].append(newer)
        runs["total_count"] = 2
        ep[f"repos/{REPO}/actions/runs/21"] = newer
    elif failure in {"pending_run", "red_run"}:
        run.update(status="queued" if failure == "pending_run" else "completed",
                   conclusion=None if failure == "pending_run" else "failure")
    elif failure == "wrong_job_head":
        job["head_sha"] = "d" * 40
    elif failure == "skipped_job":
        job["conclusion"] = "skipped"
    elif failure == "missing_job":
        job["name"] = "another"
    elif failure == "duplicate_job":
        jobs["jobs"].append(dict(job, id=999))
        jobs["total_count"] = 2
    elif failure == "spoof_app":
        check["app"]["slug"] = "someone-else"
    elif failure == "wrong_check_suite":
        check["check_suite"]["id"] = 999
    elif failure == "wrong_check_head":
        check["head_sha"] = "d" * 40
    elif failure == "red_check":
        check["conclusion"] = "failure"
    elif failure == "wrong_check_url":
        job["check_run_url"] = "https://evil.invalid/check-runs/40"
    elif failure == "source_unreadable":
        ep[keys[1]] = {}
    elif failure == "source_bad_digest":
        pin["sha"] = "d" * 40
    elif failure in {"wrong_marker", "duplicate_marker", "quoted_marker"}:
        previous = host._paired_qa_job_log(REPO, 30)
        if failure == "wrong_marker":
            log = previous.replace(REVIEWED.encode(), b"d" * 40)
        elif failure == "duplicate_marker":
            log = previous + previous
        else:
            log = previous.replace(b"QA_PAIR_VERIFIED", b"echo QA_PAIR_VERIFIED")
        host._paired_qa_job_log = lambda *_a: log
    elif failure == "incomplete_listing":
        runs["total_count"] = 101
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


def test_partial_or_malformed_markers_are_not_an_observation():
    for log in (b"", b"QA_PAIR_VERIFIED mode=unknown", b"secret\n"):
        with pytest.raises(PairedQAError):
            _verify_markers(log, HEAD, REVIEWED, **BOUNDS)


def test_terminal_controls_are_never_part_of_a_verified_marker(provider):
    host, _, _, _ = provider
    good = host._paired_qa_job_log(REPO, 30)
    assert _verify_markers(b"\x1b[32munrelated\x1b[0m\n" + good, HEAD, REVIEWED, **BOUNDS) == ["shared", "distinct"]
    with pytest.raises(PairedQAError):
        _verify_markers(good.replace(b"mode=shared", b"mode=shared\x1b[0m"), HEAD, REVIEWED, **BOUNDS)


def test_provider_preserves_repo_case_in_check_url(provider):
    host, ep, args, _ = provider
    ep[f"repos/{REPO}/actions/runs/20/attempts/1/jobs?per_page=100"]["jobs"][0][
        "check_run_url"
    ] = "https://api.github.com/repos/Example/Dev-Hub/check-runs/40"
    assert host.observe_paired_qa(**args)["check_id"] == 40


@pytest.mark.parametrize("association", ["exact", "empty", "wrong"])
def test_dispatch_never_qualifies_exact_pr_base(provider, association):
    host, ep, args, _ = provider
    run = ep[f"repos/{REPO}/actions/runs/20"]
    run["event"] = "workflow_dispatch"
    if association == "empty":
        run["pull_requests"] = []
    elif association == "wrong":
        run["pull_requests"][0]["number"] = 222
    with pytest.raises(PairedQAError, match="exact pull_request"):
        host.observe_paired_qa(**args)


def test_protocol_text_in_comments_does_not_replace_paired_job(provider):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    forged = workflow.replace(b"DEVHUB_QA_PAIR_CASE=distinct", b"# DEVHUB_QA_PAIR_CASE=distinct")
    ep[key] = blob(WORKFLOW, forged)
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = blob(WORKFLOW, forged)
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("old,new", [
    (b"- id: pin", b"- id: other"),
    (b'sha=$(cat scripts/qa/plp434/foundry-revision.txt)', b'sha=$(cat alternate)'),
    (b'[[ "$sha" =~ ^[0-9a-f]{40}$ ]]', b"true"),
    (b'>> "$GITHUB_OUTPUT"', b'>> "$GITHUB_ENV"'),
    (b'>> "$GITHUB_OUTPUT"', b'>> "/tmp/irrelevant"'),
    (b"ref: ${{ steps.pin.outputs.sha }}", b"ref: main"),
    (b"path: .qa-foundry", b"path: alternate"),
    (b"- id: pin\n        run:", b"- id: pin\n        if: false\n        run:"),
    (b"ref: ${{ github.event.pull_request.head.sha || github.sha }}", b"ref: main"),
])
def test_pin_step_to_actual_checkout_protocol_is_required(provider, old, new):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    assert old in workflow
    ep[key] = blob(WORKFLOW, workflow.replace(old, new))
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = ep[key].copy()
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


def test_checkout_before_pin_is_refused(provider):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    pin_start = workflow.index(b"      - id: pin")
    checkout = workflow.index(b"      - uses: actions/checkout@v4", pin_start)
    qa = workflow.index(b"      - name: ", checkout)
    ep[key] = blob(WORKFLOW, workflow[:pin_start] + workflow[checkout:qa]
                   + workflow[pin_start:checkout] + workflow[qa:])
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = ep[key].copy()
    with pytest.raises(PairedQAError, match="sequence or options differ"):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("changed", ["head", "base", "head_ref", "closed", "new_run", "merge"])
def test_observation_rejects_companion_drift_during_slow_log(provider, changed):
    host, ep, args, calls = provider
    original = host._paired_qa_job_log
    pr = ep[f"repos/{REPO}/pulls/{PR}"]
    def log(repo, job):
        raw = original(repo, job)
        if changed == "closed":
            pr["state"] = "closed"
        elif changed == "head_ref":
            pr["head"]["ref"] = "other-branch"
        elif changed == "merge":
            pr["merge_commit_sha"] = "f" * 40
        elif changed == "new_run":
            listing = ep[f"repos/{REPO}/actions/workflows/10/runs?head_sha={HEAD}&per_page=100"]
            listing["workflow_runs"].append(dict(listing["workflow_runs"][0], id=21, run_number=3,
                                                 status="queued", conclusion=None))
            listing["total_count"] = 2
        else:
            pr[changed]["sha"] = "f" * 40
        return raw
    host._paired_qa_job_log = log
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)
    if changed != "new_run":
        assert calls[-1] == f"repos/{REPO}/pulls/{PR}"


def _change_run_during_local_pr(ep, change):
    """Same HEAD/base and branch; one previously successful job is no longer newest."""
    key = f"repos/{REPO}/actions/workflows/10/runs?head_sha={HEAD}&per_page=100"
    listing = ep[key]
    detail = ep[f"repos/{REPO}/actions/runs/20"]
    if change.startswith("new_"):
        outcome = change.removeprefix("new_")
        newer = dict(detail, id=21, run_number=3, run_attempt=1,
                     status="queued" if outcome == "pending" else "completed",
                     conclusion=None if outcome == "pending" else outcome)
        listing["workflow_runs"].append(newer)
        listing["total_count"] = 2
    elif change.startswith("rerun_"):
        outcome = change.removeprefix("rerun_")
        for record in (detail, listing["workflow_runs"][0]):
            record.update(run_attempt=2, status="queued" if outcome == "pending" else "completed",
                          conclusion=None if outcome == "pending" else outcome)
    elif change == "detail_red":
        detail.update(status="completed", conclusion="failure")
    elif change == "listing_red":
        listing["workflow_runs"][0].update(status="completed", conclusion="failure")
    else:
        raise AssertionError(change)


# Use the actual GitHub adapter (only fake REST transport), plus native packet
# generation and real local Git/claim fixture, not a simulated final verifier.
from test_review_packet import packet_case, _companion_fixture  # noqa: E402, F401


@pytest.mark.parametrize("change,drift_read,drift_field", [
    (change, None, None) for change in (
        "none", "new_pending", "new_failure", "new_success",
        "rerun_pending", "rerun_failure", "rerun_success", "detail_red", "listing_red",
        "check_deleted", "check_red", "check_wrong_id", "check_wrong_app", "check_wrong_suite",
        "job_deleted", "job_red", "job_wrong_id", "job_wrong_attempt", "step_red", "step_time", "cleanup_time",
        "workflow_disabled", "workflow_wrong_id", "workflow_wrong_path",
    )
] + [
    ("companion_pr", read, field)
    for read in ("merge", "run", "jobs", "check", "listing", "workflow")
    for field in ("head", "base", "head_ref", "base_ref", "merge", "state")
] + [
    ("reviewed_pr", read, field)
    for read, field in (
        ("merge", "base_sha"), ("run", "sha"), ("jobs", "head"),
        ("check", "base"), ("listing", "state"), ("last_pr", "merged"),
    )
])
def test_packet_final_provider_snapshot_detects_ci_drift_on_local_pr_read(
    packet_case, provider, monkeypatch, change, drift_read, drift_field,  # noqa: F811
):
    actual, ep, _, metadata = provider
    companion, _, _ = _companion_fixture(packet_case, monkeypatch)
    companion.update(head=HEAD, base=BASE)
    host = packet_case.args["codehost_port"]
    reviewed = packet_case.pr.sha
    ep[f"repos/{REPO}/contents/{PIN}?ref={HEAD}"] = blob(PIN, (reviewed + "\n").encode())
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"]).replace(PEER.encode(), b"fixture/repository")
    ep[key] = blob(WORKFLOW, workflow)
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = blob(WORKFLOW, workflow)
    original_log = actual._paired_qa_job_log
    logs = []
    def paired_log(repo, job):
        logs.append((repo, job))
        return original_log(repo, job).replace(REVIEWED.encode(), reviewed.encode())
    actual._paired_qa_job_log = paired_log
    host.observe_paired_qa = actual.observe_paired_qa
    host.verify_paired_qa_snapshot = actual.verify_paired_qa_snapshot
    original_local = host.get_pr
    remote_pr = copy.deepcopy(packet_case.pr)
    reviewed_pr_reads = []

    def local_pr(*args):
        original_local(*args)
        result = copy.deepcopy(remote_pr)
        reviewed_pr_reads.append(len(metadata))
        if len(logs) == 2 and len(metadata) == 30:
            check_key = f"repos/{REPO}/check-runs/40"
            jobs = ep[f"repos/{REPO}/actions/runs/20/attempts/1/jobs?per_page=100"]
            if change == "workflow_disabled":
                ep[f"repos/{REPO}/actions/workflows/ci.yml"]["state"] = "disabled_manually"
            elif change == "workflow_wrong_id":
                ep[f"repos/{REPO}/actions/workflows/ci.yml"]["id"] = 99
            elif change == "workflow_wrong_path":
                ep[f"repos/{REPO}/actions/workflows/ci.yml"]["path"] = ".github/workflows/other.yml"
            elif change == "check_deleted":
                del ep[check_key]
            elif change == "check_red":
                ep[check_key]["conclusion"] = "failure"
            elif change == "check_wrong_id":
                ep[check_key]["id"] = 99
            elif change == "check_wrong_app":
                ep[check_key]["app"]["slug"] = "other"
            elif change == "check_wrong_suite":
                ep[check_key]["check_suite"]["id"] = 99
            elif change == "job_deleted":
                jobs.update(total_count=0, jobs=[])
            elif change == "job_red":
                jobs["jobs"][0]["conclusion"] = "failure"
            elif change == "job_wrong_id":
                jobs["jobs"][0]["id"] = 99
            elif change == "job_wrong_attempt":
                jobs["jobs"][0]["run_attempt"] = 2
            elif change == "step_red":
                jobs["jobs"][0]["steps"][8]["conclusion"] = "failure"
            elif change == "step_time":
                jobs["jobs"][0]["steps"][8]["completed_at"] = "2026-12-23T08:18:02Z"
            elif change == "cleanup_time":
                # Still a valid adjacent successful step after QA, but no
                # longer the REST second of the observed log cleanup marker.
                jobs["jobs"][0]["steps"][9]["started_at"] = "2026-12-23T08:18:04Z"
            elif change not in {"none", "companion_pr", "reviewed_pr"}:
                _change_run_during_local_pr(ep, change)
        return result

    host.get_pr = local_pr
    final_reads = [
        f"repos/{REPO}/pulls/{PR}", f"repos/{REPO}/git/commits/{MERGE}",
        f"repos/{REPO}/actions/runs/20",
        f"repos/{REPO}/actions/runs/20/attempts/1/jobs?per_page=100",
        f"repos/{REPO}/check-runs/40",
        f"repos/{REPO}/actions/workflows/10/runs?head_sha={HEAD}&per_page=100",
        f"repos/{REPO}/actions/workflows/ci.yml",
        f"repos/{REPO}/pulls/{PR}",
    ]
    if change in {"companion_pr", "reviewed_pr"}:
        original_transport = actual._gh
        target_call = {"merge": 32, "run": 33, "jobs": 34, "check": 35,
                       "listing": 36, "workflow": 37, "last_pr": 38}[drift_read]

        def drift_transport(command, host_flag, hostname, endpoint):
            # Return the old exact immutable merge/run evidence before mutating
            # the current PR, during each of the six enclosed final GETs.
            response = original_transport(command, host_flag, hostname, endpoint)
            if len(metadata) == target_call:
                assert endpoint == final_reads[target_call - 31]
                pr = ep[final_reads[0]]
                if change == "reviewed_pr":
                    value = ("d" * 40 if drift_field in {"base_sha", "sha"} else
                             "closed" if drift_field == "state" else
                             True if drift_field == "merged" else "changed")
                    setattr(remote_pr, drift_field, value)
                elif drift_field in {"head", "base"}:
                    pr[drift_field]["sha"] = "d" * 40
                elif drift_field in {"head_ref", "base_ref"}:
                    pr[drift_field.split("_")[0]]["ref"] = "changed"
                elif drift_field == "merge":
                    pr["merge_commit_sha"] = "d" * 40
                else:
                    pr["state"] = "closed"
            return response

        actual._gh = drift_transport

    from foundry.review_packet import prepare_review_packet
    from foundry.routing import RoutingConfigError
    if change == "none":
        prepare_review_packet(**packet_case.args, companion=companion)
        packet = packet_case.args["output_dir"] / "companion-ci.json"
        assert json.loads(packet.read_text())["observation"]["run_id"] == 20
    else:
        error = "PR|base" if change == "reviewed_pr" else "companion QA snapshot changed"
        with pytest.raises(RoutingConfigError, match=error):
            prepare_review_packet(**packet_case.args, companion=companion)
        assert not packet_case.args["output_dir"].exists()
    # Up to 40 provider GETs, no third job log. A failing read may stop
    # earlier, but only the exact ordered final metadata prefix is allowed.
    counts = {
        "none": 8, "companion_pr": 8, "reviewed_pr": 8, "step_time": 8, "cleanup_time": 8,
        "workflow_disabled": 7, "workflow_wrong_id": 7, "workflow_wrong_path": 7,
        "rerun_pending": 3, "rerun_failure": 3, "rerun_success": 3,
        "job_deleted": 4, "job_red": 4, "job_wrong_attempt": 4,
        "check_deleted": 5, "check_red": 5, "check_wrong_id": 5,
        "check_wrong_app": 5, "check_wrong_suite": 5, "job_wrong_id": 5, "step_red": 5,
    }
    count = counts.get(change, 6)
    assert len(metadata) == 30 + count and len(logs) == 2
    assert metadata[-count:] == final_reads[:count]
    # The extra reviewed PR read is after the complete successful companion
    # snapshot, and never requires a further companion refresh.
    assert reviewed_pr_reads[-1] == (38 if change in {"none", "reviewed_pr"} else 30)


@pytest.mark.parametrize("failure", [
    "missing_merge", "head_as_merge", "wrong_commit_sha", "one_parent", "reversed_parents",
    "wrong_parent", "merge_source_differs", "merge_source_unreadable", "base_path",
    "ambiguous_path", "merge_path", "missing_association", "wrong_base_association",
    "same_sha_base_retarget", "missing_base_ref_association",
])
def test_executed_pull_request_workflow_must_match_exact_synthetic_merge(provider, failure):
    host, ep, args, _ = provider
    pr = ep[f"repos/{REPO}/pulls/{PR}"]
    commit = ep[f"repos/{REPO}/git/commits/{MERGE}"]
    run = ep[f"repos/{REPO}/actions/runs/20"]
    source_key = f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"
    if failure == "missing_merge":
        pr["merge_commit_sha"] = None
    elif failure == "head_as_merge":
        pr["merge_commit_sha"] = HEAD
    elif failure == "wrong_commit_sha":
        commit["sha"] = "f" * 40
    elif failure == "one_parent":
        commit["parents"] = commit["parents"][:1]
    elif failure == "reversed_parents":
        commit["parents"].reverse()
    elif failure == "wrong_parent":
        commit["parents"][0]["sha"] = "f" * 40
    elif failure == "merge_source_differs":
        original = base64.b64decode(ep[source_key]["content"])
        ep[source_key] = blob(WORKFLOW, original + b"\n# different executed workflow\n")
    elif failure == "merge_source_unreadable":
        ep[source_key] = {}
    elif failure == "base_path":
        run["path"] = WORKFLOW + "@refs/heads/main"
    elif failure == "ambiguous_path":
        run["path"] = WORKFLOW + "@branch"
    elif failure == "merge_path":
        run["path"] = WORKFLOW + f"@refs/pull/{PR}/merge"
    elif failure == "missing_association":
        run["pull_requests"] = []
    elif failure == "wrong_base_association":
        run["pull_requests"][0]["base"]["sha"] = "f" * 40
    elif failure == "same_sha_base_retarget":
        # Current PR and historical run have exactly the same base SHA, but
        # the PR has been retargeted to a different branch since that run.
        pr["base"]["ref"] = "other-branch"
    elif failure == "missing_base_ref_association":
        del run["pull_requests"][0]["base"]["ref"]
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("failure", ["merge_changed", "ancestry_changed"])
def test_final_snapshot_rejects_merge_identity_drift(provider, failure):
    host, ep, args, _ = provider
    evidence = host.observe_paired_qa(**args)
    if failure == "merge_changed":
        ep[f"repos/{REPO}/pulls/{PR}"]["merge_commit_sha"] = "f" * 40
    else:
        ep[f"repos/{REPO}/git/commits/{MERGE}"]["parents"][0]["sha"] = "f" * 40
    with pytest.raises(PairedQAError):
        host.verify_paired_qa_snapshot(
            **{key: args[key] for key in ("repo", "pr_number", "head", "base")},
            **{key: evidence[key] for key in ("merge_sha", "workflow_id", "run_id", "run_attempt", "job_id", "check_id", "step_number")},
        )


@pytest.mark.parametrize("failure", [
    "missing_steps", "wrong_name", "wrong_number", "duplicate_name", "duplicate_number",
    "missing_prior_step", "failed_qa", "skipped_qa", "queued_qa", "missing_start", "invalid_end", "reverse_interval",
    "failed_previous", "overlapping_previous", "missing_post", "wrong_post", "overlapping_post",
])
def test_named_successful_rest_step_is_required(provider, failure):
    host, ep, args, _ = provider
    job = ep[f"repos/{REPO}/actions/runs/20/attempts/1/jobs?per_page=100"]["jobs"][0]
    steps = job["steps"]
    qa = steps[8]
    if failure == "missing_steps":
        del job["steps"]
    elif failure == "wrong_name":
        qa["name"] = "Generic success"
    elif failure == "wrong_number":
        qa["number"] = 10
    elif failure == "duplicate_name":
        steps[7]["name"] = QA_STEP
    elif failure == "duplicate_number":
        steps[7]["number"] = qa["number"]
    elif failure == "missing_prior_step":
        steps.pop(2)
    elif failure in {"failed_qa", "skipped_qa"}:
        qa["conclusion"] = "failure" if failure == "failed_qa" else "skipped"
    elif failure == "queued_qa":
        qa["status"] = "queued"
        qa["conclusion"] = None
    elif failure == "missing_start":
        qa["started_at"] = None
    elif failure == "invalid_end":
        qa["completed_at"] = "2026-13-99T99:99:99Z"
    elif failure == "reverse_interval":
        qa["completed_at"] = "2026-12-23T08:17:59Z"
    elif failure == "failed_previous":
        steps[7]["conclusion"] = "failure"
    elif failure == "overlapping_previous":
        steps[7]["completed_at"] = "2026-12-23T08:18:01Z"
    elif failure == "missing_post":
        steps.pop()
    elif failure == "wrong_post":
        steps[9]["name"] = "Another shell"
    elif failure == "overlapping_post":
        steps[9]["started_at"] = "2026-12-23T08:18:02Z"
    # The job itself still reports success and its full log has valid markers.
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("failure", [
    "no_group", "wrong_heading", "duplicate_group", "missing_shared_command",
    "missing_distinct_command", "wrong_group_time", "missing_endgroup", "no_post",
    "wrong_post_time", "before_preamble", "after_post_same_second", "early_timestamp",
    "late_timestamp", "fraction_after_boundary", "intervening_step", "intervening_group",
    "untimestamped_command", "untimestamped_marker",
])
def test_markers_are_bound_to_actual_qa_runner_step(provider, failure):
    host, _, args, _ = provider
    original = host._paired_qa_job_log(REPO, 30)
    lines = original.splitlines(keepends=True)
    # Existing group preamble indices stay fixed; find marker/cleanup by label.
    shared = next(i for i, line in enumerate(lines) if b"QA_PAIR_VERIFIED mode=shared" in line)
    distinct = next(i for i, line in enumerate(lines) if b"QA_PAIR_VERIFIED mode=distinct" in line)
    post = next(i for i, line in enumerate(lines) if b"Post job cleanup." in line)
    if failure == "no_group":
        del lines[1]
    elif failure == "wrong_heading":
        lines[1] = lines[1].replace(QA_COMMANDS[0], b"echo success")
    elif failure == "duplicate_group":
        lines.insert(1, lines[1])
    elif failure == "missing_shared_command":
        del lines[2]
    elif failure == "missing_distinct_command":
        del lines[3]
    elif failure == "wrong_group_time":
        lines[1] = lines[1].replace(b"T08:18:00.", b"T08:17:59.")
    elif failure == "missing_endgroup":
        del lines[4]
    elif failure == "no_post":
        del lines[post]
    elif failure == "wrong_post_time":
        lines[post] = lines[post].replace(b"T08:18:03.", b"T08:18:04.")
    elif failure == "before_preamble":
        lines.insert(1, lines.pop(shared))
    elif failure == "after_post_same_second":
        lines.append(lines.pop(distinct))
    elif failure == "early_timestamp":
        lines[shared] = lines[shared].replace(b"T08:18:00.", b"T08:17:59.")
    elif failure == "late_timestamp":
        lines[distinct] = lines[distinct].replace(b"T08:18:03.", b"T08:18:04.")
    elif failure == "fraction_after_boundary":
        lines[distinct] = lines[distinct].replace(b".7043169Z", b".8000000Z")
    elif failure == "intervening_step":
        lines.insert(distinct, b"2026-12-23T08:18:02.0000000Z ##[group]Run other-step\n")
    elif failure == "intervening_group":
        lines.insert(distinct, b"2026-12-23T08:18:02.0000000Z ##[endgroup]\n")
    elif failure == "untimestamped_command":
        lines[2] = lines[2].split(b" ", 1)[1]
    else:
        lines[distinct] = lines[distinct].split(b" ", 1)[1]
    host._paired_qa_job_log = lambda *_a: b"".join(lines)
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("change", ["mutate_checkout", "move_checkout", "mutate_install",
                                   "workflow_defaults", "job_env", "qa_workdir", "qa_env",
                                   "unknown_step_prefix"])
def test_workflow_refuses_intermediate_checkout_mutation_or_redirect(provider, change):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    marker = b"      - uses: actions/setup-node@v4"
    qa = b"      - name: Native joint QA on common and distinct targets"
    if change == "mutate_checkout":
        workflow = workflow.replace(marker, b"      - run: git -C .qa-foundry checkout other\n" + marker)
    elif change == "move_checkout":
        begin = workflow.index(b"      - uses: actions/checkout@v4", workflow.index(b"      - id: pin"))
        end = workflow.index(marker)
        qa_start = workflow.index(qa)
        workflow = workflow[:begin] + workflow[end:qa_start] + workflow[begin:end] + workflow[qa_start:]
    elif change == "mutate_install":
        workflow = workflow.replace(b"pnpm install --frozen-lockfile",
                                    b"pnpm install --frozen-lockfile\n          git -C .qa-foundry checkout other")
    elif change == "workflow_defaults":
        workflow = workflow.replace(b"jobs:\n", b"defaults:\n  run:\n    working-directory: other\njobs:\n")
    elif change == "job_env":
        workflow = workflow.replace(b"    steps:\n", b"    env:\n      PATH: other\n    steps:\n")
    elif change == "qa_workdir":
        workflow = workflow.replace(qa + b"\n", qa + b"\n        working-directory: other\n")
    elif change == "qa_env":
        workflow = workflow.replace(b"          DEVHUB_QA_HEAD:", b"          PYTHONPATH: other\n          DEVHUB_QA_HEAD:")
    else:
        workflow = workflow.replace(b"    steps:\n", b"    steps:\n      unexpected: value\n")
    ep[key] = blob(WORKFLOW, workflow)
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = blob(WORKFLOW, workflow)
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("index,old,new", [
    (2, b'||git(foundry,["status","--porcelain","--untracked-files=no"])', b''),
    (2, b'||git(repo,["status","--porcelain","--untracked-files=no"])', b''),
    (2, b'assertSourceIdentity();\n   const result=spawnSync', b'const result=spawnSync'),
    (2, b'assertSourceIdentity();\n }\n console.log', b'}\n console.log'),
    (2, b'const source=join(foundry,', b'changeCheckout();const source=join(foundry,'),
    (1, b'scripts/run-tracker-qa-pair-ci.ts', b'scripts/elsewhere.ts'),
    (2, b'import {join,resolve} from "node:path";', b''),
    (2, b'import {join,resolve} from "node:path";', b'import {join,resolve} from "./fake";'),
    (2, b'const repo=resolve', b'const resolve=fake; const repo=resolve'),
    (2, b'const repo=resolve', rb'const j\u006fin=fake; const repo=resolve'),
    (2, b'const repo=resolve', rb'const res\u{6f}lve=fake; const repo=resolve'),
    (2, b'const repo=resolve', b'// hidden\rchangeCheckout();\nconst repo=resolve'),
    (2, b'const repo=resolve', "// hidden\u2028changeCheckout();\nconst repo=resolve".encode()),
    (2, b'const repo=resolve', "// hidden\u2029changeCheckout();\nconst repo=resolve".encode()),
])
def test_provider_source_guard_control_flow_must_be_recognized(provider, index, old, new):
    from foundry.codehosts.paired_qa_source import RUNNER_PATHS
    host, ep, args, _ = provider
    path = RUNNER_PATHS[index]
    key = f"repos/{REPO}/contents/{path}?ref={HEAD}"
    source = base64.b64decode(ep[key]["content"])
    assert old in source
    ep[key] = blob(path, source.replace(old, new, 1))
    with pytest.raises(PairedQAError, match="immutable runner source protocol not verified"):
        host.observe_paired_qa(**args)


def test_provider_runner_source_refuses_paths_nested_outside_child_environment(provider):
    from foundry.codehosts.paired_qa_source import RUNNER_PATHS
    host, ep, args, _ = provider
    path = RUNNER_PATHS[2]
    key = f"repos/{REPO}/contents/{path}?ref={HEAD}"
    source = base64.b64decode(ep[key]["content"])
    changed = source.replace(b'{...env,QA_PAIR_TEST:', b'{...env,irrelevant:{QA_PAIR_TEST:', 1)
    changed = changed.replace(b'join(source,"tests")].join(":")};',
                              b'join(source,"tests")].join(":")}};', 1)
    assert changed != source
    ep[key] = blob(path, changed)
    with pytest.raises(PairedQAError, match="immutable runner source protocol not verified"):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("change", ["marker_only", "all_skipped", "shared_skipped", "distinct_skipped",
                                    "missing_file", "missing_summary", "duplicate_summary",
                                    "summary_after_marker", "summary_outside_mode", "untimestamped_result", "wrong_file"])
def test_provider_requires_positive_result_for_each_mode(provider, change):
    host, _, args, _ = provider
    original = host._paired_qa_job_log(REPO, 30)
    lines = original.splitlines(keepends=True)
    shared = next(i for i, line in enumerate(lines) if b"QA_PAIR_VERIFIED mode=shared" in line)
    distinct = next(i for i, line in enumerate(lines) if b"QA_PAIR_VERIFIED mode=distinct" in line)
    if change == "marker_only":
        del lines[distinct-3:distinct]
        del lines[shared-3:shared]
    elif change in {"all_skipped", "shared_skipped", "distinct_skipped"}:
        # Keep job/run/check and both markers successful despite skipped tests.
        for marker in ([shared, distinct] if change == "all_skipped" else
                       [shared] if change == "shared_skipped" else [distinct]):
            lines[marker-3] = (lines[marker-3].split(b" ", 1)[0]
                               + " ↓ tests/foundry-named-recipe.integration.test.ts (1 test | 1 skipped)\n".encode())
            lines[marker-2] = lines[marker-2].split(b" ", 1)[0] + b" Test Files 1 skipped (1)\n"
            lines[marker-1] = lines[marker-1].split(b" ", 1)[0] + b" Tests 1 skipped (1)\n"
    elif change == "missing_file":
        del lines[shared-3]
    elif change == "missing_summary":
        del lines[distinct-1]
    elif change == "duplicate_summary":
        lines.insert(distinct-1, lines[distinct-1])
    elif change == "summary_after_marker":
        lines.insert(shared+1, lines.pop(shared-1))
    elif change == "summary_outside_mode":
        lines[distinct-1] = lines[distinct-1].replace(b"T08:18:03.", b"T08:18:00.")
        lines[distinct-1] = lines[distinct-1].replace(b".6820000Z", b".0120000Z")
    elif change == "untimestamped_result":
        lines[shared-1] = lines[shared-1].split(b" ", 1)[1]
    else:
        lines[shared-3] = lines[shared-3].replace(b"foundry-named-recipe.integration.test.ts", b"other.test.ts")
    host._paired_qa_job_log = lambda *_a: b"".join(lines)
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


@pytest.mark.parametrize("change", ["outside_jobs", "jobs_scalar", "root_multiline_quote", "sibling_multiline_quote",
                                    "sibling_spaced_quote", "sibling_multiline_flow",
                                    "nested_job", "duplicate_job", "duplicate_jobs", "sibling_block"])
def test_workflow_recipe_must_be_direct_child_of_true_jobs_mapping(provider, change):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    prefix, job = workflow.split(b"jobs:\n", 1)
    assert job.startswith(b"  tracker-qa-pair:\n")
    # GitHub's displayed job name and successful runtime results stay intact;
    # the exact committed recipe is absent from the real jobs mapping.
    other = b"  elsewhere:\n    name: tracker-qa-pair\n    steps:\n      - run: echo success\n"
    if change == "outside_jobs":
        modified = b"name: ci\non: pull_request\npermissions: |\n" + job + b"jobs:\n" + other
    elif change == "jobs_scalar":
        modified = prefix + b"jobs: |\n" + job
    elif change == "root_multiline_quote":
        modified = b'name: ci\non: pull_request\npermissions: "text\n' + job + b'  end"\njobs:\n' + other
    elif change in {"sibling_multiline_quote", "sibling_spaced_quote", "sibling_multiline_flow"}:
        opening = {"sibling_multiline_quote": b'    name: "text\n',
                   "sibling_spaced_quote": b'    name:   "text\n',
                   "sibling_multiline_flow": b'    name: [text,\n'}[change]
        closing = b'    end]\n' if change == "sibling_multiline_flow" else b'    end"\n'
        modified = prefix + b"jobs:\n  elsewhere:\n" + opening + job + closing
    elif change == "nested_job":
        modified = prefix + b"jobs:\n  elsewhere:\n" + b"".join(b"  " + line for line in job.splitlines(keepends=True))
    elif change == "duplicate_job":
        modified = workflow + job
    elif change == "duplicate_jobs":
        modified = workflow + b"jobs:\n" + other
    else:
        modified = prefix + b"jobs:\n  elsewhere:\n    steps:\n      - name: Other\n        run: |\n" + b"".join(
            b"        " + line for line in job.splitlines(keepends=True))
    ep[key] = blob(WORKFLOW, modified)
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = blob(WORKFLOW, modified)
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)


def test_workflow_direct_pair_job_can_follow_other_real_run_block(provider):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    previous_job = (
        b"jobs:\n  other:\n    steps:\n      - name: Other\n        run: |\n"
        b"          echo 'tracker-qa-pair:'\n          echo 'not a mapping'\n"
    )
    modified = workflow.replace(b"jobs:\n", previous_job, 1)
    ep[key] = blob(WORKFLOW, modified)
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = blob(WORKFLOW, modified)
    assert host.observe_paired_qa(**args)["verified_modes"] == ["shared", "distinct"]


@pytest.mark.parametrize("where", ["preamble", "after_distinct"])
@pytest.mark.parametrize("result", [
    "Test Files  1 passed (1)",
    "Tests  1 skipped (1)",
    "✓ tests/foundry-named-recipe.integration.test.ts (1 test) 12ms",
    "↓ tests/foundry-named-recipe.integration.test.ts (1 test | 1 skipped)",
    "× tests/other.test.ts (1 test | 1 failed)",
])
def test_provider_refuses_extra_test_results_outside_mode_intervals(provider, where, result):
    host, _, args, _ = provider
    original = host._paired_qa_job_log(REPO, 30)
    lines = original.splitlines(keepends=True)
    label = b"##[endgroup]" if where == "preamble" else b"Post job cleanup."
    insert = next(i for i, line in enumerate(lines) if label in line)
    timestamp = "2026-12-23T08:18:00.0121000Z" if where == "preamble" else "2026-12-23T08:18:03.7200000Z"
    lines.insert(insert, f"{timestamp} {result}\n".encode())
    host._paired_qa_job_log = lambda *_a: b"".join(lines)
    with pytest.raises(PairedQAError, match="test result outside either mode interval"):
        host.observe_paired_qa(**args)


def test_provider_ignores_test_results_in_unrelated_steps_outside_qa_step(provider):
    host, _, args, _ = provider
    original = host._paired_qa_job_log(REPO, 30)
    before = b"2026-12-23T08:17:59.5000000Z Tests  1 passed (1)\n"
    cleanup = b"2026-12-23T08:18:03.7200000Z normal process cleanup output\n"
    after = b"2026-12-23T08:18:04.0000000Z Tests  1 skipped (1)\n"
    original = original.replace(b"2026-12-23T08:18:03.7341102Z Post job cleanup.", cleanup +
                                b"2026-12-23T08:18:03.7341102Z Post job cleanup.")
    host._paired_qa_job_log = lambda *_a: before + original + after
    assert host.observe_paired_qa(**args)["verified_modes"] == ["shared", "distinct"]


def test_companion_adapter_pins_github_dot_com_even_with_enterprise_default(provider, monkeypatch):
    host, endpoints, args, _ = provider
    raw_log = host._paired_qa_job_log(REPO, 30)
    # Restore the real adapter's subprocess calls; fake only the transports.
    host._gh = GitHubCodeHost._gh.__get__(host)
    host._paired_qa_job_log = GitHubCodeHost._paired_qa_job_log.__get__(host)
    monkeypatch.setenv("GH_HOST", "enterprise.example.invalid")
    calls = []

    def fake_run(command, **_kwargs):
        assert os.environ["GH_HOST"] == "enterprise.example.invalid"
        assert command[:4] == ("gh", "api", "--hostname", "github.com")
        assert len(command) == 5
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(endpoints[command[4]]), stderr="")

    class FakeLogProcess:
        def __init__(self, command, **_kwargs):
            assert os.environ["GH_HOST"] == "enterprise.example.invalid"
            assert command == ("gh", "api", "--hostname", "github.com", "--allow-escape-sequences",
                               f"repos/{REPO}/actions/jobs/30/logs")
            calls.append(command)
            # Exercise the actual bounded pipe/selector reader without any
            # external process, network, or provider credentials.
            read_fd, write_fd = os.pipe()
            try:
                os.write(write_fd, raw_log)
            finally:
                os.close(write_fd)
            self.stdout = os.fdopen(read_fd, "rb")

        def wait(self, **_kwargs):
            return 0

        def poll(self):
            return 0

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", FakeLogProcess)
    evidence = host.observe_paired_qa(**args)
    assert evidence["repository"] == f"github.com/{REPO}"
    assert evidence["verified_modes"] == ["shared", "distinct"]
    host.verify_paired_qa_snapshot(
        **{key: args[key] for key in ("repo", "pr_number", "head", "base")},
        **{key: evidence[key] for key in ("merge_sha", "workflow_id", "run_id", "run_attempt",
                                          "job_id", "check_id", "step_number")},
    )
    assert len(calls) == 24  # 15 metadata + 1 job log + 8 final metadata
    assert sum("--allow-escape-sequences" in command for command in calls) == 1


@pytest.mark.parametrize("wrong_primary", [None, "enterprise", "wrong_repo", "drift"])
def test_full_paired_packet_pins_primary_and_companion_reads(
    packet_case, provider, monkeypatch, wrong_primary,  # noqa: F811
):
    """No GH_HOST dependency in any primary or companion packet REST read."""
    from foundry.review_packet import prepare_review_packet
    from foundry.routing import RoutingConfigError

    host, ep, _, _ = provider
    companion, _, _ = _companion_fixture(packet_case, monkeypatch)
    companion.update(head=HEAD, base=BASE)
    reviewed = packet_case.pr.sha
    ep[f"repos/{REPO}/contents/{PIN}?ref={HEAD}"] = blob(PIN, (reviewed + "\n").encode())
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"]).replace(PEER.encode(), b"fixture/repository")
    ep[key] = blob(WORKFLOW, workflow)
    ep[f"repos/{REPO}/contents/{WORKFLOW}?ref={MERGE}"] = blob(WORKFLOW, workflow)
    original_log = host._paired_qa_job_log
    host._paired_qa_job_log = lambda repo, job: original_log(repo, job).replace(
        REVIEWED.encode(), reviewed.encode(),
    )
    host._gh = GitHubCodeHost._gh.__get__(host)
    host.cwd = str(packet_case.root)
    packet_case.args["codehost_port"] = host
    monkeypatch.setenv("GH_HOST", "enterprise.example.invalid")
    calls = []
    real_run = subprocess.run
    primary_reads = 0

    def fake_run(command, **kwargs):
        nonlocal primary_reads
        if command[0] != "gh":
            return real_run(command, **kwargs)
        assert os.environ["GH_HOST"] == "enterprise.example.invalid"
        assert command[:4] == ("gh", "api", "--hostname", "github.com")
        endpoint = command[4]
        calls.append(endpoint)
        if endpoint == "repos/fixture/repository/pulls/1":
            assert command[5] == "--jq"
            primary_reads += 1
            url = packet_case.pr.url
            if wrong_primary == "enterprise":
                url = url.replace("github.com", "enterprise.example.invalid")
            elif wrong_primary == "wrong_repo" or (wrong_primary == "drift" and primary_reads == 3):
                url = url.replace("fixture/repository", "wrong/repository")
            body = {
                "number": 1, "html_url": url, "head": packet_case.pr.head,
                "base": packet_case.pr.base, "base_sha": packet_case.pr.base_sha,
                "sha": reviewed, "state": "open", "merged": False,
                "merge_sha": None, "body": "Primary PR from canonical host",
            }
        elif endpoint.startswith(f"repos/fixture/repository/commits/{reviewed}/"):
            assert command[5] == "--jq"
            body = {"total": 0, "batch": []}
        else:
            assert len(command) == 5
            body = ep[endpoint]
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(body), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    if wrong_primary:
        with pytest.raises(RoutingConfigError, match="paired primary PR URL"):
            prepare_review_packet(**packet_case.args, companion=companion)
        assert not packet_case.args["output_dir"].exists()
    else:
        result = prepare_review_packet(**packet_case.args, companion=companion)
        assert result["status"] == "prepared"
        assert primary_reads == 3
        assert sum(endpoint.startswith("repos/fixture/repository/commits/") for endpoint in calls) == 3
        assert len(calls) == 44  # 6 primary reads, 38 companion metadata reads; logs separately fixture-bound
        evidence = json.loads((packet_case.args["output_dir"] / "companion-ci.json").read_text())
        assert evidence["observation"]["verified_modes"] == ["shared", "distinct"]
    assert os.environ["GH_HOST"] == "enterprise.example.invalid"


def test_ordinary_pr_read_keeps_configured_host(monkeypatch):
    """The paired reader never changes generic Enterprise code-host behaviour."""
    host = GitHubCodeHost()
    monkeypatch.setenv("GH_HOST", "enterprise.example.invalid")
    seen = []

    def fake_run(command, **_kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps({
            "number": 1, "html_url": "https://enterprise.example.invalid/o/r/pull/1",
            "head": "branch", "base": "main", "base_sha": BASE, "sha": HEAD,
            "state": "open", "merged": False,
        }), stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert host.get_pr("o/r", 1).url.startswith("https://enterprise.example.invalid/")
    assert seen[0][:3] == ("gh", "api", "repos/o/r/pulls/1")
    assert "--hostname" not in seen[0]
