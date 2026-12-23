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
HEAD, BASE, REVIEWED, MERGE = "a" * 40, "b" * 40, "c" * 40, "9" * 40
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
    pr = {"number": PR, "state": "open", "merged": False, "merge_commit_sha": MERGE,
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
      - name: Native joint QA on common and distinct targets
        env:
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
    assert len(calls) == 12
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
    with pytest.raises(PairedQAError, match="order invalid"):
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


@pytest.mark.parametrize("change", ["none", "new_pending", "new_failure", "new_success",
                                  "rerun_pending", "rerun_failure", "rerun_success",
                                  "detail_red", "listing_red"])
def test_packet_final_provider_snapshot_detects_ci_drift_on_local_pr_read(
    packet_case, provider, monkeypatch, change,  # noqa: F811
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

    def local_pr(*args):
        result = original_local(*args)
        if len(logs) == 2:
            assert len(metadata) == 24
            if change != "none":
                _change_run_during_local_pr(ep, change)
        return result

    host.get_pr = local_pr
    from foundry.review_packet import prepare_review_packet
    from foundry.routing import RoutingConfigError
    if change == "none":
        prepare_review_packet(**packet_case.args, companion=companion)
        packet = packet_case.args["output_dir"] / "companion-ci.json"
        assert json.loads(packet.read_text())["observation"]["run_id"] == 20
    else:
        with pytest.raises(RoutingConfigError, match="companion QA snapshot changed"):
            prepare_review_packet(**packet_case.args, companion=companion)
        assert not packet_case.args["output_dir"].exists()
    assert len(metadata) == 28 and len(logs) == 2  # 30 provider GETs, no third log read
    assert metadata[-4:] == [
        f"repos/{REPO}/pulls/{PR}", f"repos/{REPO}/git/commits/{MERGE}",
        f"repos/{REPO}/actions/runs/20",
        f"repos/{REPO}/actions/workflows/10/runs?head_sha={HEAD}&per_page=100",
    ]


@pytest.mark.parametrize("failure", [
    "missing_merge", "head_as_merge", "wrong_commit_sha", "one_parent", "reversed_parents",
    "wrong_parent", "merge_source_differs", "merge_source_unreadable", "base_path",
    "ambiguous_path", "merge_path", "missing_association", "wrong_base_association",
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
            **{key: evidence[key] for key in ("merge_sha", "workflow_id", "run_id", "run_attempt")},
        )
