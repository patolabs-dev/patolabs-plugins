---
name: merge-pr
description: >
  Merges a PR through the exit gates — code review, GREEN CI (enforced in code, not
  prose), human test — then squash-merges via REST, sets the issue done, and accepts the
  ADRs it framed. USE WHEN the user invokes /foundry:merge-pr, "merge la PR", or "on merge".
argument-hint: "<ISSUE-ID> <PR-NUMBER>"
allowed-tools: Bash(python3:*), Bash(git:*), Bash(gh:*)
---

# merge-pr — gated, in order

Claude Code replaces the exact `${CLAUDE_PLUGIN_ROOT}` token before this skill reaches
the agent. Codex exposes no plugin-root variable to skill commands. Each command selects
the replaced Claude path when present; otherwise it uses the Codex fallback. In Codex,
derive `<foundry-root>` from this skill's absolute path by removing
`/skills/merge-pr/SKILL.md`. Never pass the placeholder literally.

### 1. Acceptance criteria
Load the issue. The merge gate itself (`merge` in `<foundry-root>/tooling/foundry/issue.py`)
requires a current AC proof for the exact diff (PLP-ADR-0064), synchronises the unchecked boxes
where the tracker supports it, and refuses otherwise with its reason. What to know: the proof is
local (a review recorded on another machine or data directory is not seen); a tracker without
atomic acceptance sync (currently YouTrack) needs the boxes checked by hand; the only fallback,
an explicit human decision, is `--allow-incomplete-ac --ac-override-reason=<public-audit-code>`,
which still needs a completed review proof. If an issue merged under override later fails with
“done proof lacks matching acceptance”, re-run the same `issue merge` command with the same flags
(Linear only; DevHub has no such recovery, `docs/devhub-tracker.md`).
```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" query issue <ISSUE-ID>
```
The payload's `adrs` are only an index. Before review, load the full text of every cited
accepted ADR with `query adr <ADR-ID>`; a tracker-only ADR cannot be recovered by the
read-only Claude reviewer after it starts. If `adrs` is instead a
`{"status": "conflict", ...}` or `{"status": "adr_unavailable", ...}` object, the
embedded ADR index is in conflict or refers to an ADR absent from it — treat it
as unresolved, not as "no ADRs", and carry that into step 5. A broken ADR-to-issue
link is not shown in this payload; the ADR commands of a tracker that has such links
refuse it.

### 2. Code review (blank-context, two stages)
Before launching anything, use `routing prepare-review` below to produce the bounded
packet and its literal `Goal:`, `Inputs:`, `Constraints:`, and `Done when:` send text.
It references every AC, its digest, the PR description, CI observations and selected
accepted ADR files. The branch must already include the current base.

Resolve the PR through GitHub REST before claiming the review and retain `.base.sha` as
`<BASE-SHA>`. It must be exactly 40 lowercase hexadecimal characters. Use that immutable
SHA in every claim, verifier, proof, and merge-validation coordinate below; never use a
local branch name or mutable `origin/<base>` ref. Before the first claim, generate a
fresh secret `<CLAIM-ATTEMPT-TOKEN>` with `secrets.token_hex(32)` (exactly 64 lowercase
hex characters). Retain it privately until the claim command returns complete JSON;
never include it in a packet, log, or reviewer message.

On both hosts, atomically claim the exact `<BASE-SHA>...HEAD` diff in the shared
cross-host ledger:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing claim-review --host <HOST> --issue <ISSUE-ID> --git-diff --root <ROOT> --base <BASE-SHA> --claim-attempt-token <CLAIM-ATTEMPT-TOKEN> > /private/path/claim.json
```

Use `codex` or `claude` for `<HOST>`; before the claim on Codex, pass the same
explicit `--tier`, `--model`, `--effort`, repeated `--available-model` observations,
and value-free `--profile-model-active` / `--profile-effort-active` signals that
apply to the later `codex-plan` call (`routing.py::main`; `docs/model-routing.md`,
"Cross-host review deduplication").
The Codex preflight, historical omission of `--host`, and profile warning semantics
are documented in `docs/model-routing.md` at that same section.

If the claim command is interrupted without JSON, retain its exact original
coordinates and `<CLAIM-ATTEMPT-TOKEN>`. Before durable Git publication, retry the
normal command **without** `--replay-interrupted`; after the original publication
exists and only the response was lost, retry the same command with the replay flag.
The native verifier requires the original active publication and token; for the
PLP-435 escalated rearm, a `reserved` intent may not yet have a Git marker, whereas
an interrupted published or `committed` active claim can recover the same capability
under the exact intent. A normal duplicate remains capability-free. Never generate
a replacement token/diff for an ambiguous interruption, replay a complete result,
or relaunch an already recorded reviewer. See the crash-safe reservation section
of `docs/model-routing.md` (`routing.py::reserved_git_claim`,
`escalation.py::claim_fresh_reviewer_authorization`).

Build the packet with the read-only command after a successful claim. Keep the complete
claim JSON in a private file (use `umask 077` before redirecting claim output there).
Reuse a caller's existing packet only for these exact active coordinates. Select the
accepted ADRs that constrain the review with repeated `--adr`; their full texts become
separate files, rather than a large inline task packet. Optional
`--declarations-file /private/path/declarations.json` carries a JSON object of coordinator
assertions; it never becomes tool-read evidence or external authority.

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing prepare-review --issue <ISSUE-ID> --pr <PR-NUMBER> --root <ROOT> --base <BASE-SHA> --claim-file /private/path/claim.json --output-dir /private/path/review-packet --adr <ADR-ID>
```

The command checks the PR's immutable base/head SHAs and the active claim before writing
`coordinates.json` and `reviewer-send.txt`; its stdout contains only a capability-free
summary. Send `reviewer-send.txt` only to the designated reviewer. That file supplies
`diff_hash`, `claim_id`, `root`, and `base` and references the packet files. Keep the
whole directory private; never paste its contents into a public PR, tracker note or log.
The provenance, bounds, file permissions and error output are documented in
`docs/review-packet.md`. Packet generation makes no tracker or PR writes and grants no
authority to bypass the independent review or the merge gates.

When `should_run` is `false`, stop before preparing or launching a reviewer.

When `should_run` is `true`, execute the `foundry:review-pr` contract exactly once and
pass it the returned `diff_hash`, `generation`, and `claim_id`; invoke the logical
`foundry:maigret` agent exactly once; the routing hook enforces its frontier gate and
read-only profile. Precede its packet with
`FOUNDRY_ROUTE_REQUEST={"issue":"<ISSUE-ID>"}` so an escalated reviewer floor persists.

Under Codex, pass the generated send file and the existing claim to the façade, which
validates that owner and resolves the actual frontier-or-higher invocation:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing codex-plan reviewer --issue <ISSUE-ID> --packet-file /private/path/review-packet/reviewer-send.txt --git-diff --root <ROOT> --base <BASE-SHA> --diff-hash <DIFF-HASH> --claim-id <CLAIM-ID>
```

Append `--profile-model-active` / `--profile-effort-active` when host-supplied effective
profile metadata reports those keys; the façade warns without receiving their values.

Repeat on `codex-plan` the same `--tier`, `--model`, `--effort` and `--available-model` given to
`claim-review`: the two commands read the route separately. A refusal by `codex-plan` after the
reservation leaves the claim active (deduced from `routing_facades.py::codex_review_plan`, which runs
`codex_review_preflight` before `active_git_claim`; not run): fix the route inputs and rerun with the
kept `--claim-id`.

For `mode=subagent`, pass every `spawn` field unchanged to the host subagent tool and
instruct it to load `<foundry-root>/skills/review-pr/SKILL.md`; the explicit
`fork_turns=none`, `model`, and `reasoning_effort` are gate inputs. Detect host subagent
availability before this command. If no tool exists, include `--no-subagent` in this
first and only claim/plan call, display the returned disclosure of lost blank-context
independence, and follow `current_context_instructions` strictly read-only. Never run the
command once without that flag and then retry: the first call already owns the diff hash.

Immediately after the reviewer returns, complete passive observation before acting on
its verdict. A Codex `current_context` fallback has no distinct host-return boundary and
no completion capability. For `mode=subagent`, classify only the structured host return:

- normal return: `--status completed --failure-class none`;
- explicit host failure: `--status failed --failure-class host`;
- explicit timeout: `--status failed --failure-class timeout`;
- explicit cancellation: `--status cancelled --failure-class cancelled`;
- absent or ambiguous trustworthy classification: `--status unknown --failure-class unknown`.

Consume an optional plan `telemetry.completion_capability`
once through the resolved CLI path using `telemetry complete --capability <CAPABILITY>`
plus that exact mandatory pair. Partial output followed by an exception uses its
structured class, or `unknown/unknown` when ambiguous; telemetry never converts it to
success or masks it. Retain a returned private `outcome_capability`. Once closed
review/test counters are known, consume it once using
`telemetry outcome --capability <OUTCOME-CAPABILITY>` plus controlled aggregate flags only. Tokens
never enter the reviewer packet.

Claude's post-tool hook emits no output/context/bearer. It privately records
`PostToolUse` as `completed/none` (`unknown/unknown` for a background launch, `docs/model-routing.md` "Local invocation record") and `PostToolUseFailure` as `failed/host`; the callback
does not expose trustworthy timeout/cancellation detail, and aggregate outcomes cannot
be correlated without interfering with model context, so both remain unavailable.
Missing state, IO failure, replay, or `observed=false`
cannot affect review ownership, verdict, escalation, CI/human gates, or merge result.

On either host, if the common verdict is `should_run=false` / `mode=deduplicated`, **do
not run another reviewer**. Reuse the preserved verdict from the caller/session that owns
the claim; if no verdict is available, STOP and ask the human how to recover rather than
silently duplicating the gate.

There is no automatic expiry. With explicit human confirmation that the current owner
was abandoned, collect a non-empty, non-secret audit reason and CAS the exact generation
through the shared host-neutral CLI:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing recover-review --diff-hash <DIFF-HASH> --generation <GENERATION> --claim-id <ACTIVE-CLAIM-ID> --root <ROOT> --base <BASE-SHA> --reason "<HUMAN-REASON>"
```

Only continue with the new `claim_id` returned by a successful recovery. A concurrent
recovery of the same generation, a canonical proof left before terminalization, and
recovery of a completed review are refused.
Under Codex, rerun the reviewer plan with the returned capability:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing codex-plan reviewer --issue <ISSUE-ID> --packet-file /path/to/review-packet.txt --git-diff --root <ROOT> --base <BASE-SHA> --diff-hash <DIFF-HASH> --claim-id <NEW-CLAIM-ID>
```

This path rechecks the current Git diff and active ownership before emitting a spawn;
the reviewer must still read through `read-review` before returning its verdict.
Stage 1 checks each AC against the diff; stage 2 is the quality pass. A complete verdict
must also return the exact structured JSON required by `foundry:review-pr`: ordered
`outcomes` bound to every supplied AC id/digest, plus `quality`. Save only that object in
a private scratch file. While the claim is still active, atomically materialize and bind
the proof before acting on pass/block; an old `claim_id` cannot bind a recovered
generation:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing record-review-proof --root <ROOT> --base <BASE-SHA> --issue <ISSUE-ID> --diff-hash <DIFF-HASH> --claim-id <CLAIM-ID> --outcomes-file /private/path/review-proof.json
```

Do not call `complete-review` afterwards: it is a deprecated compatibility command that
fails closed without mutating the ledger. `record-review-proof` is the only successful
terminal path because it binds evidence to that generation. A pass is all AC `pass`
with `quality=mergeable`; `AC: BLOCK` or a blocking finding records its exact failing
outcomes with `quality=blocked`, then STOP. An explicit host failure, timeout,
cancellation, or unknown return has no trustworthy complete verdict: retain its terminal
failure classification, do not fabricate a proof or mark the claim completed, and use
the human recovery protocol if work later resumes. Do not run a second reviewer workflow
on the same diff.

A terminal `blocked` proof keeps the same diff deduplicated. A new round needs a correction that
changes the diff; a block that needs no diff change is described in `docs/review-rounds.md`
("A blocked diff stays deduplicated").

### 2b. After integrating the main branch into the PR (PAT-173)

If the only change since a terminal `mergeable` review is an integration (merge) of the
main branch, do not start a new review round yet: try to carry the proof, with the
base SHA and diff hash of the review being carried. `<NEW-BASE-SHA>` is the PR's base
SHA as read on the code host (`PullRequest.base_sha`, the SHA `issue merge` uses via
`_require_pr_base_sha` in `<foundry-root>/tooling/foundry/issue.py`), not the local
branch tip.

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing carry-review-proof --root <ROOT> --issue <ISSUE-ID> --base <NEW-BASE-SHA> --from-base <OLD-BASE-SHA> --from-diff-hash <OLD-DIFF-HASH>
```

The command checks mechanically, and refuses unless all hold, the conditions listed in
`docs/review-rounds.md` ("Carrying a terminal proof across an integration of main",
PAT-ADR-0021). On a refusal, a full review of the new diff stays required: claim and
review it as above. A conflict resolution or any other edit of the reviewed content is
never carried. A rebase onto the new base whose tree equals the tree of the clean merge of the reviewed head with the new base is carried too
(`test_a_rebase_onto_the_new_base_with_the_same_tree_is_carried`). On success it prints the new proof identifier; `merge` then finds a proof
for the exact diff as usual.

### 3. Human test — recommended
For any UI/runtime surface: derive a 3-5 step test procedure from the diff, rebuild/
deploy, and STOP for explicit validation. Exception: pure refactor (justify in the merge).

### Grouped deferral of non-blocking remarks (rule R9 (b))
When the review returned a non-blocking remark, or the PR belongs to an issue of a companion
Epic, read `deferral.md` next to this file (`<foundry-root>/skills/merge-pr/deferral.md`) before
going on: what is corrected before the merge, what is deferred, the four pre-authorized writes and
the partial review. Otherwise skip it.

The PR description carries one line per review round, kept current through
`foundry:open-pr` (that skill describes how a supplied summary replaces the PR body):

```text
round <N>; <validated|blocked>; follows <first|blocking|remarks>; review <full|partial>; <K> remarks deferred, follow-up <ISSUE-ID|none>
```

`review` says whether the round was a full or a partial review (PAT-ADR-0022). Lines
written before this field existed have none: read it as unknown.

Baseline, observation window and return triggers: `docs/review-rounds.md`.

### 4. Merge (CI gate enforced in code)
In a repository that keeps `changelog.d/`, check before merging that a PR other than a
release PR carries its fragment `changelog.d/<ISSUE-ID>.md` and did not edit
`## Unreleased` (PAT-210; `plugins/foundry/changelog.d/README.md`).

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" issue merge <ISSUE-ID> <PR-NUMBER>
```
`issue merge` enforces the CI gate in code (`write.ci_gate`, ADR-0002), squash-merges pinned to
the gated sha, sets the issue `done` and cleans up; on an already merged PR it repairs only the
tracker transition. A refusal names its reason. Zero checks right after a push means the CI is
queued: wait with the read-only `issue wait-ci` (exit 0 green, 2 red or not provably green,
3 timeout; `docs/ci-wait.md`). `--allow-no-ci` is only for a repository with no CI at all, and only
after asking the human.
```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" issue wait-ci <PR-NUMBER> [--timeout=S] [--interval=S]
```
The `issue merge` exit code 3 (`EXIT_LOCAL_CLEANUP_FAILED`, `tooling/foundry/issue.py`, PAT-272;
not the `issue wait-ci` "3 timeout") means the merge and the `done` transition are durable and
announced (`✅ PR #<n> mergée …`, or `✅ Reprise PR #<n> … déjà done` on the resume path of an
already merged PR, on standard output), but the local checkout of the default branch or its
`git pull --ff-only` failed. Do not re-run
the merge: run the command printed on standard error (`git checkout <default> && git pull
--ff-only && git branch -D <branch>`) once the checkout is clean. A refused merge exits 1 with
its reason as the message; in a linked worktree the cleanup is left to the host and this code
is not used.

After the `done` transition, `issue merge` also publishes the KPI records of the merged issue to the tracker
that declares `kpi_publication_supported` (PLP-343, PLP-ADR-0063; `kpi_merge.py`, `docs/kpi-export.md`,
"Publication at merge"). It is never a gate: it prints one summary line (`kpi: created=… revised=… replayed=…
refused=… not_sent=…`) on standard output, or one warning line on standard error when it could not publish,
and the merge output and exit code are the same either way. After a warning, catch up by hand with
`routing kpi-export` then `routing kpi-publish`; do not re-run the merge.

### If a gate blocks
🔴 review finding or failed human test → put the issue back in the loop, fix, retry:
```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" edit transition <ISSUE-ID> in-progress review
```
Record the blocking verdict for the role that must correct it (normally implementer)
with `routing escalation failure ... --kind review_blocking --idempotency-key <STABLE-REVIEW-EFFECT-ID>`
(with `--review-verdict-file <PATH>` as in `foundry:review-pr`: a verdict of only `pass`/`not_covered` criteria and `quality` = `mergeable` is not counted).
Reuse the identifier only for a replay of that exact observed review. If the correction is
reviewed and blocked again, use the deterministic
`review_blocking_after_fix` signal with `--root <ROOT> --base <BASE-SHA>` from the
terminal blocked review proof; the CLI revalidates those immutable coordinates before
consuming a remediation credit. Use the selected tier
reported by that role's last route as `--current-tier`. If the decision reports
`human_required=true`, STOP rather than starting a third correction loop. A
`technical_blocked` result instead requires its bounded local diagnostic and never grants
campaign, merge, release, edit, or external-write authority. Review escalation changes
model/effort only.

### Correction commits
Rule R9 (a) checklist and (c) minimal-change rule, of a repository that carries them,
apply to every correction commit, including one written by the coordinator itself:
change as few sentences as possible and re-check each new sentence against the code
before the next review. This is judged by the reviewer; no check enforces it.

### 5. Accept the framed ADRs
After the merge, promote only each `proposed` ADR that the exact delivery issue frames
with its unique `**Cadre (ADR) :** <ADR-ID>[, ...]` line. The `query issue` payload's
`adrs` field is a project retrieval index, never an issue-to-ADR relation; it cannot
authorize promotion. Use the bounded automated path, which verifies the issue body
before any ADR provider mutation:
```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" adr accept <ADR-ID> --framed-by <ISSUE-ID>
```
If there is no single unambiguous frame citation for the exact ADR, STOP: do not infer
one from a native relation or from the index. `adr accept <ADR-ID>` without
`--framed-by` remains the separate explicit human decision path. If the `query issue`
payload's `adrs` is a `{"status": "conflict", ...}` or
`{"status": "adr_unavailable", ...}` object rather than a list, do not conclude "no
proposed ADR to accept" — the index is unreadable, not empty. Acceptance stays blocked
until the conflict or unavailable ADR is resolved (`query adr`/`query adrs` still fail
closed on either); say so explicitly rather than silently skipping this step.

## Anti-rules
- Wait for CI with `issue wait-ci`, not `gh pr checks` or `gh run watch` (no hook denies them).
- Do not set the issue `done` by hand: `issue merge` does it after the merge (only some trackers
  refuse it in code, `write.transition`).
