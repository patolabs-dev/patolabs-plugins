"""PLP-435: narrow provider-read evidence protocol for native paired QA."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import selectors
import subprocess
import time

WORKFLOW = ".github/workflows/ci.yml"
JOB = "tracker-qa-pair"
PIN = "scripts/qa/plp434/foundry-revision.txt"
MODES = ("shared", "distinct")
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
    return json.loads(host._gh("api", endpoint))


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
        ("gh", "api", "--allow-escape-sequences", f"repos/{repo}/actions/jobs/{job_id}/logs"),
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


def _verify_markers(log, companion_head, reviewed_head):
    require(isinstance(log, bytes) and len(log) <= MAX_LOG, "paired QA log outside bound")
    # GitHub's raw step output starts with a UTC timestamp. Do not select substrings
    # or accept a marker appearing in a quoted shell command, env, or unrelated prose.
    marker = re.compile(
        rb"^(?:\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z )?"
        rb"QA_PAIR_VERIFIED mode=(shared|distinct) devhub=([0-9a-f]{40}) "
        rb"foundry=([0-9a-f]{40})$"
    )
    modes = []
    for line in log.splitlines():
        # A log line beginning with the protocol marker but malformed or mismatched
        # is conflicting evidence, not merely a missing marker.
        if re.match(rb"^(?:\d{4}-\d{2}-\d{2}T\S+ )?QA_PAIR_VERIFIED(?: |$)", line):
            match = marker.fullmatch(line)
            require(match is not None, "paired QA malformed marker")
            mode, head, peer = (value.decode("ascii") for value in match.groups())
            require(head == companion_head and peer == reviewed_head and mode not in modes,
                    "paired QA conflicting marker")
            modes.append(mode)
    require(tuple(modes) == MODES, "paired QA both target modes not verified")
    return list(MODES)


def _one_page(payload, key):
    rows = payload.get(key)
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
            and type(payload.get("total_count")) is int
            and 0 <= payload["total_count"] == len(rows) <= MAX_RUNS,
            "paired QA provider listing incomplete or outside bound")
    return rows


def observe(host, *, repo, pr_number, head, base, reviewed_repo, reviewed_head):
    """Exact same-repository PR run, committed workflow + pin, and both target modes."""
    require(_repo_valid(repo) and _repo_valid(reviewed_repo) and repo != reviewed_repo
            and _posint(pr_number) and all(isinstance(s, str) and SHA.fullmatch(s)
                                         for s in (head, base, reviewed_head)),
            "paired QA invalid coordinates")
    pr = _get(host, f"repos/{repo}/pulls/{pr_number}")
    require(pr.get("number") == pr_number and pr.get("state") == "open"
            and pr.get("merged") is False
            and pr.get("head", {}).get("sha") == head
            and pr.get("base", {}).get("sha") == base
            and isinstance(pr.get("head", {}).get("ref"), str) and pr["head"]["ref"]
            and isinstance(pr.get("base", {}).get("ref"), str) and pr["base"]["ref"]
            and pr.get("head", {}).get("repo", {}).get("full_name", "").lower() == repo
            and pr.get("base", {}).get("repo", {}).get("full_name", "").lower() == repo,
            "paired QA companion PR coordinates changed")
    pin = _content(host, repo, PIN, head)
    require(pin in {reviewed_head.encode(), (reviewed_head + "\n").encode()},
            "paired QA companion pin does not match reviewed head")
    workflow_source = _content(host, repo, WORKFLOW, head)
    # This is deliberately the PLP-434 protocol, not a way to qualify arbitrary CI.
    # Require the paired checkout, pin path, job and both modes in the committed
    # workflow. Workflow/run identity and provider marker evidence are still required.
    lines = workflow_source.splitlines()
    anchors = [index for index, line in enumerate(lines) if line == b"  tracker-qa-pair:"]
    require(len(anchors) == 1, "paired QA committed workflow job missing or ambiguous")
    start = anchors[0] + 1
    end = next((index for index in range(start, len(lines))
                if re.match(rb"^ {2}[^ \t#]", lines[index])
                or re.match(rb"^[^ \t#]", lines[index])), len(lines))
    job_lines = {line.strip() for line in lines[start:end] if not line.lstrip().startswith(b"#")}
    require(all(fragment in job_lines for fragment in (
        f"repository: {reviewed_repo}".encode(),
        b"ref: ${{ github.event.pull_request.head.sha || github.sha }}",
        b"ref: ${{ steps.pin.outputs.sha }}", f"sha=$(cat {PIN})".encode(),
        b"DEVHUB_QA_PAIR_CASE=shared pnpm exec tsx scripts/run-tracker-ci.ts",
        b"DEVHUB_QA_PAIR_CASE=distinct pnpm exec tsx scripts/run-tracker-ci.ts",
    )), "paired QA committed workflow protocol unavailable")
    workflow = _get(host, f"repos/{repo}/actions/workflows/ci.yml")
    workflow_id = workflow.get("id")
    require(_posint(workflow_id) and workflow.get("path") == WORKFLOW
            and workflow.get("state") == "active",
            "paired QA workflow not active")
    runs_endpoint = f"repos/{repo}/actions/workflows/{workflow_id}/runs?head_sha={head}&per_page=100"
    runs = _one_page(_get(host, runs_endpoint), "workflow_runs")
    require(bool(runs) and all(_posint(run.get("id")) and _posint(run.get("run_number"))
                              and _posint(run.get("run_attempt")) for run in runs),
            "paired QA no valid run")
    require(len({run["id"] for run in runs}) == len(runs)
            and len({run["run_number"] for run in runs}) == len(runs),
            "paired QA ambiguous workflow runs")
    # No cherry-picking an old success when a new run/attempt is pending or red.
    latest = max(runs, key=lambda run: run["run_number"])
    run = _get(host, f"repos/{repo}/actions/runs/{latest['id']}")
    valid_paths = {WORKFLOW}
    for ref in (pr["head"].get("ref"), pr["base"].get("ref"),
                f"refs/pull/{pr_number}/merge", f"refs/pull/{pr_number}/head"):
        if isinstance(ref, str):
            valid_paths.add(f"{WORKFLOW}@{ref}")
            if not ref.startswith("refs/"):
                valid_paths.add(f"{WORKFLOW}@refs/heads/{ref}")
    require(all(run.get(k) == latest.get(k) for k in ("id", "run_number", "run_attempt"))
            and run.get("workflow_id") == workflow_id and run.get("path") in valid_paths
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
    # Workflow dispatch is a valid exact qualification only when bound to the
    # same PR branch and SHA; a PR event additionally must name this exact PR.
    exact_association = (len(assoc) == 1 and assoc[0].get("number") == pr_number
                         and assoc[0].get("head", {}).get("sha") == head
                         and assoc[0].get("base", {}).get("sha") == base)
    require((run.get("event") == "pull_request" and exact_association)
            or (run.get("event") == "workflow_dispatch" and (not assoc or exact_association)),
            "paired QA workflow is not associated with companion PR")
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
    modes = _verify_markers(host._paired_qa_job_log(repo, job["id"]), head, reviewed_head)
    return {
        "provider": "github-actions", "repository": f"github.com/{repo}",
        "pr": pr_number, "head": head, "base": base,
        "reviewed_repository": f"github.com/{reviewed_repo}", "reviewed_head": reviewed_head,
        "pin_path": PIN, "pin_sha256": hashlib.sha256(pin).hexdigest(),
        "workflow_path": WORKFLOW, "workflow_sha256": hashlib.sha256(workflow_source).hexdigest(),
        "workflow_id": workflow_id, "run_id": run["id"], "run_attempt": run["run_attempt"],
        "job": JOB, "job_id": job["id"], "check_id": int(check_id),
        "status": "completed", "conclusion": "success", "verified_modes": modes,
    }
