---
name: resume-issue
description: >
  Resumes work on an issue mid-flight without a human re-briefing: reloads the issue
  (AC state, ADR constraints, progress notes), the git state (branch, log, diff), and
  the PR if one exists, then continues from where the last session stopped. USE WHEN
  the user invokes /foundry:resume-issue,
  "reprends FOUNDRY-42", "où on en était", or a session restarts mid-issue.
argument-hint: "<ISSUE-ID>"
allowed-tools: Bash(python3:*), Bash(git:*), Bash(gh:*)
---

# resume-issue — reprendre sans re-briefing

Claude Code replaces the exact `${CLAUDE_PLUGIN_ROOT}` token before this skill reaches
the agent. Codex exposes no plugin-root variable to skill commands. Each command selects
the replaced Claude path when present, otherwise the Codex fallback. For Codex,
derive
`<foundry-root>` from this skill's absolute path by removing `/skills/resume-issue/SKILL.md`. Never pass
the placeholder literally.

## 1. Reload the tracker context
```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" query issue <ISSUE-ID>
```
The payload carries the AC (`- [ ]` vs `- [x]`), the linked issues (lean — bodies via
`query issue <ID>` if needed), the ADR index (constraints — `query adr <ADR-ID>` for
the text of the cited ones, honor them; if `adrs` is instead a
`{"status": "conflict", ...}` or `{"status": "adr_unavailable", ...}` object, treat
constraints as unknown, not as none, and do not accept or skip any ADR-gated step on
the strength of this projection; a broken ADR-to-issue link is not shown in this
payload, the ADR commands of a tracker that has such links refuse it), the PR URL if
one was opened, and the last progress notes (`comments`) — the memory of what the
previous session did and decided.

## 2. Reload the working state
```bash
git rev-parse --abbrev-ref HEAD
git log --oneline -10
git status --short && git diff --stat
```
Cross-check: does the branch match the issue (`<type>/<id>-<slug>`)? Are there commits
beyond origin? Uncommitted work? If the issue has a `pr_url`, check the PR's state and
CI before touching anything.

## 3. Inspect the human stop before any delegation

Before reconstructing or continuing, inspect the shared escalation state:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing escalation show <ISSUE-ID>
```

When the output shows no halt, no `technical_blocked` and no `remediation_authorization`, go on
with step 4. Otherwise (`human_required=true`, `technical_blocked=true` and its
`resume-technical` diagnostic, or a remediation window, active or exhausted), read `escalation.md`
next to this file (`<foundry-root>/skills/resume-issue/escalation.md`) before any other command.
Never resume or delegate on inference.

## 4. Reconstruct, announce, continue
State in 2-3 sentences: what's done (AC checked, commits), what's in flight (uncommitted
diff, unchecked AC), and the single next action. Then CONTINUE the work — that's the
point of this skill. Ask only if the reconstruction contradicts itself (e.g. branch
missing, notes say done but AC unchecked).

Optional coordinator request (PLP-ADR-0068, `docs/model-routing.md` "Coordinator tier request"),
for Claude Code and Codex alike: before the next spawn of the implementer, when the
issue's own content shows a difficulty the `balanced` tier is unlikely to handle (for example
a change across several modules or a large estimate), the coordinator may raise the implementer
by one tier, never more, with a written one-line reason and no secret:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing escalation coordinator-request <ISSUE-ID> implementer --current-tier <SELECTED-TIER> --reason "<WRITTEN-REASON>"
```

It is never required and is made at most once per issue, by this skill or by the other one. It
counts in the two-escalation ceiling of the issue; a decision with `action=refused` (request
already made, ceiling reached, apex, or a remediation state other than none) changes nothing and does not stop the ticket: launch at the
current tier. Use the returned floor for the spawn.

If implementation remains, Claude Code invokes `foundry:eiffel` exactly once with
a bounded packet containing the literal `Goal:`, `Inputs:`, `Constraints:`, and
`Done when:` sections, preceded by
`FOUNDRY_ROUTE_REQUEST={"issue":"<ISSUE-ID>"}`. Include only the remaining AC, relevant diff/paths, cited ADRs,
and the next validation — never the full conversation. Its `Constraints:` section must
carry this six-point checklist (AGENTS.md#R9 in a repository that carries it) for every
documentation sentence added or changed: (1) a sentence about what a tool launches,
loads, calls or writes cites its constant, file or page, or points to that page without
summarising; (2) a cause is stated as observed, deduced or unknown; (3) a rule,
threshold or quantity is copied from the code or source, then searched for across the
repository to correct statements it made false; (4) a comparison names the compared sets
and checks they are equal; (5) a documented procedure has been run once, on a copy;
(6) no proper name or user name in any file, tests included. It must also require, in its
report, for each such sentence under points 1 to 5, its source (constant, file:line, or
page). Wait for it and do not duplicate
its implementation in the coordinator; inspect the returned diff and perform final
repository-level validation afterwards.
When the remaining work is the correction of a review finding, R9 (a) and (c) of a
repository that carries AGENTS.md#R9 apply to that correction, including a local one
written by the coordinator: change as few sentences as possible and re-check each new
sentence against the code before handing it back. For a delegated correction, the
`Constraints:` section of the packet carries rule (c) next to the six-point checklist:
a correction changes as few sentences as possible, and every new sentence is re-checked
against the code before the work is handed back.

Under Codex, in every case above, write the same packet to a scratch file and run:

```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" routing codex-plan implementer --issue <ISSUE-ID> --packet-file /path/to/task-packet.txt
```

Append the value-free `--profile-model-active` / `--profile-effort-active` signals when
those keys are present in host-supplied effective profile metadata.

For `mode=subagent`, pass the returned `spawn` object unchanged to the host subagent
tool and wait. Never omit its explicit `model`, `reasoning_effort`, or
`fork_turns=none`. If no subagent tool exists, rerun with `--no-subagent`, display the
returned loss-of-independence `disclosure`, and follow `current_context_instructions`.

Passive observation is required only after the invocation returns. A Codex
`current_context` fallback has no distinct host-return boundary and no completion
capability. For `mode=subagent`, classify the actual structured host return, never prose:

- normal return: `--status completed --failure-class none`;
- explicit host failure: `--status failed --failure-class host`;
- explicit timeout: `--status failed --failure-class timeout`;
- explicit cancellation: `--status cancelled --failure-class cancelled`;
- absent or ambiguous trustworthy classification: `--status unknown --failure-class unknown`.

Consume an optional plan `telemetry.completion_capability`
exactly once through the resolved CLI path with `telemetry complete --capability
<CAPABILITY>` plus that exact mandatory pair. Partial output followed by an exception
uses its structured class, or `unknown/unknown` when ambiguous; telemetry never converts
the host result to success or masks it. Retain a returned `outcome_capability` privately.
Once aggregate test/review state is known, consume it once through `telemetry outcome
--capability <OUTCOME-CAPABILITY>` with controlled flags only.

Claude's post-tool hook emits no output or context. Privately it records `PostToolUse` as
`completed/none` (`unknown/unknown` for a background launch, `docs/model-routing.md` "Local invocation record") and `PostToolUseFailure` as `failed/host`; the host boundary exposes no
trustworthy timeout/cancellation detail and the silent hook cannot return an aggregate
outcome bearer, so those Claude values remain unavailable. Tokens never enter task packets;
absence, IO failure, replay, or `observed=false` cannot change retry, escalation, gates,
or results.

Preserve any role floor already recorded. Only `test_red`, `review_blocking`, or
`review_blocking_after_fix` may be added with `routing escalation failure` and a stable
idempotency key for that exact observed failure; agent doubt,
timeouts, prose judgments, or an incomplete task do not count. A
`human_required=true` decision halts only for the three valid human categories:
strategy decision, product decision, or attested durable ambiguity. A
`technical_blocked` decision follows the bounded local-diagnostic path of `escalation.md` and never
grants a campaign effect. Never exceed the returned parallel limit or broaden a role's
tools/external authority when its model tier rises.

## 5. Leave a trail for the next session
At every natural pause (blocking question, end of session, before open-pr), write the
progress note to a scratch file and post it:
```bash
python3 "$(test -n "${CLAUDE_PLUGIN_ROOT}" && printf %s "${CLAUDE_PLUGIN_ROOT}" || printf %s "<foundry-root>")/tooling/foundry_cli.py" edit comment <ISSUE-ID> < /path/to/note.md
```
A good note: what was done, what was decided (and why), the exact next step.
