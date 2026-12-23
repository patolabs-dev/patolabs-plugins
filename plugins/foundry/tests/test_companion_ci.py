"""PLP-435: actual GitHub adapter boundaries (no external calls)."""
import base64
import copy
import hashlib
import json

import pytest

from foundry.codehosts.github import GitHubCodeHost
from foundry.codehosts.paired_qa import (
    JOB, PIN, WORKFLOW, PairedQAError, _verify_markers,
)

REPO, PEER = "example/dev-hub", "example/foundry"
HEAD, BASE, REVIEWED = "a" * 40, "b" * 40, "c" * 40
PR = 195


def blob(path, data):
    return {"path": path, "type": "file", "encoding": "base64",
            "size": len(data), "content": base64.b64encode(data).decode(),
            "sha": hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()}


@pytest.fixture
def provider():
    host = GitHubCodeHost()
    prefix = f"repos/{REPO}"
    repo = {"full_name": REPO}
    pr = {"number": PR, "state": "open", "merged": False,
          "head": {"sha": HEAD, "ref": "branch", "repo": repo},
          "base": {"sha": BASE, "ref": "main", "repo": repo}}
    run = {"id": 20, "run_number": 2, "run_attempt": 1,
           "workflow_id": 10, "path": WORKFLOW, "head_sha": HEAD,
           "head_branch": "branch", "repository": repo, "head_repository": repo,
           "status": "completed", "conclusion": "success", "event": "pull_request",
           "pull_requests": [{"number": PR, "head": {"sha": HEAD}, "base": {"sha": BASE}}],
           "check_suite_id": 90}
    job = {"id": 30, "run_id": 20, "run_attempt": 1, "head_sha": HEAD, "name": JOB,
           "status": "completed", "conclusion": "success",
           "check_run_url": f"https://api.github.com/repos/{REPO}/check-runs/40"}
    check = {"id": 40, "name": JOB, "head_sha": HEAD, "status": "completed",
             "conclusion": "success", "app": {"slug": "github-actions"},
             "check_suite": {"id": 90}}
    workflow_body = """jobs:
  tracker-qa-pair:
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha || github.sha }}
      - run: |
          sha=$(cat PIN_VALUE)
      - uses: actions/checkout@v4
        with:
          repository: PEER_VALUE
          ref: ${{ steps.pin.outputs.sha }}
      - run: |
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
    }
    calls = []
    def gh(command, endpoint):
        assert command == "api"
        calls.append(endpoint)
        return json.dumps(endpoints[endpoint])
    host._gh = gh
    host._paired_qa_job_log = lambda repo, jobid: (
        (f"secret raw text\n2026-12-23T08:18:00.123Z QA_PAIR_VERIFIED mode=shared devhub={HEAD} foundry={REVIEWED}\n"
         f"2026-12-23T08:18:03Z QA_PAIR_VERIFIED mode=distinct devhub={HEAD} foundry={REVIEWED}\n").encode()
    )
    args = {"repo": REPO, "pr_number": PR, "head": HEAD, "base": BASE,
            "reviewed_repo": PEER, "reviewed_head": REVIEWED}
    return host, endpoints, args, calls


def test_exact_provider_result(provider):
    host, _, args, calls = provider
    evidence = host.observe_paired_qa(**args)
    assert evidence["head"] == HEAD and evidence["reviewed_head"] == REVIEWED
    assert evidence["verified_modes"] == ["shared", "distinct"]
    assert evidence["workflow_id"] == 10 and evidence["run_id"] == 20
    assert evidence["job_id"] == 30 and evidence["check_id"] == 40
    assert "secret" not in json.dumps(evidence)
    assert len(calls) == 8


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
    keys = list(ep)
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
            _verify_markers(log, HEAD, REVIEWED)


def test_terminal_controls_are_never_part_of_a_verified_marker(provider):
    host, _, _, _ = provider
    good = host._paired_qa_job_log(REPO, 30)
    assert _verify_markers(b"\x1b[32munrelated\x1b[0m\n" + good, HEAD, REVIEWED) == ["shared", "distinct"]
    with pytest.raises(PairedQAError):
        _verify_markers(good.replace(b"mode=shared", b"mode=shared\x1b[0m"), HEAD, REVIEWED)


def test_provider_preserves_repo_case_in_check_url(provider):
    host, ep, args, _ = provider
    ep[f"repos/{REPO}/actions/runs/20/attempts/1/jobs?per_page=100"]["jobs"][0][
        "check_run_url"
    ] = "https://api.github.com/repos/Example/Dev-Hub/check-runs/40"
    assert host.observe_paired_qa(**args)["check_id"] == 40


@pytest.mark.parametrize("association", ["exact", "empty", "wrong"])
def test_dispatch_requires_exact_branch_and_no_conflicting_association(provider, association):
    host, ep, args, _ = provider
    run = ep[f"repos/{REPO}/actions/runs/20"]
    run["event"] = "workflow_dispatch"
    if association == "empty":
        run["pull_requests"] = []
    elif association == "wrong":
        run["pull_requests"][0]["number"] = 222
    if association == "wrong":
        with pytest.raises(PairedQAError):
            host.observe_paired_qa(**args)
    else:
        assert host.observe_paired_qa(**args)["check_id"] == 40


def test_protocol_text_in_comments_does_not_replace_paired_job(provider):
    host, ep, args, _ = provider
    key = f"repos/{REPO}/contents/{WORKFLOW}?ref={HEAD}"
    workflow = base64.b64decode(ep[key]["content"])
    forged = workflow.replace(b"DEVHUB_QA_PAIR_CASE=distinct", b"# DEVHUB_QA_PAIR_CASE=distinct")
    ep[key] = blob(WORKFLOW, forged)
    with pytest.raises(PairedQAError):
        host.observe_paired_qa(**args)
