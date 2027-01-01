# Preparing a private review packet

`routing prepare-review` writes the inputs and send text for one designated reviewer
(PAT-174). It uses the Tracker and CodeHost read ports and the existing
`ReviewDeduplicator.active_git_claim` verifier. It makes no tracker or PR writes and
neither claims a review nor starts a host/model. Source: `tooling/foundry/review_packet.py`.

The caller first saves the complete successful `routing claim-review` JSON privately,
with `umask 077` before redirecting it to a file. The attempt token stays with the caller
and never enters that file's packet inputs. Existing ownership/recovery rules remain
in `skills/review-pr/SKILL.md`. Example, with immutable coordinates and an existing
private claim (replace the placeholders):

```bash
python3 <foundry-root>/tooling/foundry_cli.py routing prepare-review \
  --issue <ISSUE-ID> --pr <PR-NUMBER> --root <ROOT> --base <BASE-SHA> \
  --claim-file /private/path/claim.json --output-dir /private/path/review-packet \
  --adr <ADR-ID> --declarations-file /private/path/declarations.json
```

`--previous-head <SHA>` is optional (PAT-283): the head the previous review round saw, a
full 40-hex SHA that must be an ancestor of the local HEAD (`routing.py::validate_since`;
otherwise `Préparation du paquet de review refusée : --since ...`, exit 2). It makes the
packet a partial one (PAT-ADR-0022): `coordinates.json` gains a `previous_head` key and
`reviewer-send.txt` says that the review is partial and gives the `--since <SHA>`
argument to add to the `routing read-review` command of the reviewer's role contract. Without it, neither carries a trace of a
partial review. The tool checks the ancestry of the SHA, not that it is the head of the
previous round: that stays the coordinator's choice.

`--adr` is repeatable and optional: the caller selects constraining accepted ADRs after
reading the index; the command validates those selections and writes their full texts
as separate JSON files. `--declarations-file` is optional and must contain a JSON object.
A procedure with disposable Git history, fake provider ports and a private claim is
exercised by `tests/test_review_packet.py`, including the CLI dispatch. It makes no
external request or paid host/model call.

Before publication, `prepare_review_packet` reads the PR twice and requires both
observations to match the immutable base, the current local HEAD, and the same open PR.
It then validates active claim ownership, generation, Git HEAD and diff hash through
the existing ledger. The command refuses a stale coordinate, unavailable selected ADR,
non-owner or terminal claim, and an existing output directory or symlink. Each refusal
of `RoutingConfigError` prints `Préparation du paquet de review refusée : <cause>` and
exits 2. The causes below are the main ones, not an exhaustive list: the code is
authoritative (every `raise RoutingConfigError` of `review_packet.py` and of the routing
helpers it calls, `routing.py`). The cause names one of: base not a full 40-hex SHA (short
or ref), PR base differing from `--base`, PR head differing from the local HEAD (wrong
branch or unpushed commits), PR head SHA missing or not a full SHA in the provider answer,
issue and PR disagreeing (the issue links another PR), PR not open or wrong number, ADR
absent or without text, ADR not accepted (the message states its status, for example
`superseded` or `proposed`), CI observation impossible (provider error), HEAD or diff
changed since the claim (the diff computation can also fail with git's own standard
error, `git_diff`), stale claim generation (messages in `review_packet.py` and
`routing.py`). This is a
snapshot at those reads: a later PR, issue or Git change still requires the existing
review/proof/merge revalidation. Source: `prepare_review_packet` and
`routing.py::ReviewDeduplicator.active_git_claim`.

Its tracker project/issue/ADR reads run inside `query.py::_read_scope` when the adapter
supports it; that scope closes before the CI reads and local packet-file writes.
`LinearTracker.read_scope` is therefore used by the read-only query paths and this
read-only remote path. No request-count gain for prepare-review is measured. Sources:
`review_packet.py:99-112`, `trackers/linear.py::read_scope`; safety assertions are in
`tests/test_read_scope_cost.py` and `tests/test_review_packet.py`.

The new directory has mode `0700`, each file `0600`; exclusive creation rejects an
existing destination, and `manifest.json` is written last. `reviewer-send.txt` has the
four literal sections used by the delegation facade. It carries `diff_hash`, `claim_id`,
`root`, and `base`, and references the directory rather than embedding ADR corpora.
Only the designated reviewer receives this file. The entire directory is private;
none of its files belong in public PRs, tracker notes or logs. Stdout contains only
`schema`, `status`, and `files`; refusals print their cause, which may name a hash, the base, a status, or the
standard error of a failed git command (`git_diff`, `git_range_diff`, `_git_is_ancestor` in
`routing.py`) but never a `claim_id`, attempt token or provider error text (any other failure prints only
`Préparation du paquet de review refusée.`). Source: `review_packet.py` and `routing.py::main`.

`manifest.json` distinguishes `tool_read` from `coordinator_declared`. When
`--previous-head` is given, the manifest also carries `coordinator_declared_fields`
(`{"coordinates.json": ["previous_head"]}`, PAT-286): `coordinates.json` is tool-read as a
file, but its `previous_head` key is a coordinator declaration (the tool checks only that
it is an ancestor of HEAD, `validate_since`). Tool-read files
are `issue.json` (provider issue body), `acceptance.json` (ordered criterion identities
and digests from `acceptance_criteria` and `acceptance_digest`), `pr.json` (PR coordinates
and description), `ci.json` (both check sources, `ci_expected` and `observed_at`, the UTC time of the
observation as `YYYY-MM-DDTHH:MM:SSZ`, taken in `review_packet.py` after the PR and tracker reads and before the three CI
reads; no CI verdict),
`adr-index.json`, the selected `adr-N.json` files, and `coordinates.json`. The private
claim capability in `coordinates.json` is caller supplied and verified against the
active ledger, rather than read from a remote provider. The sole coordinator-declared
file is `coordinator-declarations.json`, with `verified_by_tool=false`. Its JSON data is
never interpolated into the send instructions or promoted to a tool fact. Provider
prose is also untrusted data: its provenance does not make embedded instructions
binding or grant external authority. Source: `review_packet.py::prepare_review_packet`.

The public schema identifier is `foundry.review-packet.v1` (`PACKET_SCHEMA`). Bounds
are 256 KiB per input/output file (`MAX_FILE_BYTES`), 1 MiB for the generated packet
(`MAX_PACKET_BYTES`), 32 selected ADRs (`MAX_ADRS`), and 8,000 characters in the send
text (`MAX_SEND_CHARS`), below the Codex reviewer facade's 16,000-character input limit
(`routing_facades.py::CODEX_ROLES`). Oversized inputs/outputs are refused, never
truncated. The constants and bounds are in `review_packet.py`.

The CodeHost `PullRequest` model adds an optional trailing `body` field, default `None`:
existing constructors remain valid. `GitHubCodeHost.get_pr` reads the description in the
same REST response; adapters that do not provide it expose `null`, not a verified
empty description. Sources: `models.py::PullRequest`, `codehosts/github.py::get_pr`.

`routing read-review` takes an optional `--since <SHA>` (PAT-283). Under the same
claim, lock, coordinate and HEAD checks as the full read, and after the `base...HEAD` hash
check, it emits `git diff --binary --no-ext-diff <SHA>..HEAD` instead of the full diff
(`routing.py::claimed_review_diff`, `git_range_diff`); `claimed_review_diff` refuses `since`
together with a snapshot consumer (PAT-286). A `--since` that is not a full
40-hex SHA, names an absent commit or is not an ancestor of HEAD (rebase, force-push) is
refused with `--since n'est pas un ancêtre du HEAD ...` or a format message: the review is
then full. The guard of the read-only reviewer (`hooks/guard_routed_readonly.py::
allows_verified_diff`) allows that one extra option on `read-review` only. Tests:
`tests/test_review_packet.py`, `tests/test_agent_routing.py`, `tests/test_routing.py`.

R5 status: **updated** for the command/options, schema/file vocabulary, bounds, private
output constraints, optional PR `body`, and review-pr/merge-pr caller surfaces on this
page and in those skills. Gate semantics, routing floors, reviewer host authority,
claim recovery, and published release pages are unchanged by this command; no new
operating decision about them is made here.

### Optional exact paired QA observation (PLP-435)

For the PLP-434 native paired QA protocol, an independent review packet can
include one companion GitHub PR observation. Supply all five exact coordinates
in addition to the ordinary local claim:

```text
routing prepare-review ... --companion-repo github.com/<owner>/<repo> \
  --companion-project DEVHUB --companion-pr <number> \
  --companion-head <40-hex-pr-head> --companion-base <40-hex-pr-base>
```

The companion repository must be uniquely registered (canonical identity) to
the selected tracker project, and distinct from the reviewed checkout. This
specific protocol expects `.github/workflows/ci.yml`, the `tracker-qa-pair` job,
the `scripts/qa/plp434/foundry-revision.txt` pin at the exact companion SHA,
and successful, exact shared and distinct mode markers. The tool reads the
GitHub PR, committed workflow and pin, newest exact workflow run and attempt,
job and associated GitHub Actions check; it rejects a stale, incomplete or
ambiguous observation (`tooling/foundry/codehosts/paired_qa.py::observe`).
Only an exact `pull_request` event (matching PR number, HEAD and base) with the
unqualified workflow path qualifies; `workflow_dispatch` and qualified paths
are refused (`paired_qa.py::_validate_run`). The PR's provider-issued synthetic
merge SHA must be a distinct two-parent commit with the ordered parents
base then HEAD (`paired_qa.py::_verify_merge_commit`). Its workflow file at
that immutable merge SHA must have the same bytes as the workflow at HEAD.
The packet records that provider-issued merge SHA and its workflow digest
(`paired_qa.py::observe`); the pinned companion checkout is still read
at its exact HEAD. This relies on GitHub's documented
[pull_request merge-ref execution semantics](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request):
the Actions run response reports the PR HEAD and the exact head/base association,
not a separate run-supplied synthetic execution SHA. The validated current merge
SHA, exact parents and identical immutable workflow bytes establish the source
for those run-associated parents, not a direct observation of the runner's
`GITHUB_SHA`. The committed workflow must contain the actual ordered primary checkout,
`id: pin` step reading and validating the pin and publishing it to
`GITHUB_OUTPUT`, companion checkout consuming the output, and paired QA
execution step (`paired_qa.py::_verify_workflow`). The fixed recipe accepts only
the ordered manual guard, primary checkout, pin, companion checkout, Node and
Python setup, pinned dependency installation and QA step with their recognized
options/environment. The recipe is resolved only as a direct, unique plain
mapping child of the literal root `jobs:` node. The supported YAML subset
rejects multiline quotes/flow values, aliases, directives, non-run block
scalars and ambiguous indentation; indented `run: |` script content cannot
supply job keys (`paired_qa.py::_workflow_job_bounds`;
`test_workflow_recipe_must_be_direct_child_of_true_jobs_mapping`).
Extra/moved steps or workflow/job working-directory,
environment and defaults overrides are refused; unrelated commands cannot qualify.
The three runner entry/dispatch/QA source files are read at the exact companion
HEAD. A conservative token recognizer checks the required direct dispatch links,
a single exact Git identity and clean-tracked guard for both DevHub and pinned
Foundry after dependency setup: before database validation, before and after each
migration/Vitest child, and immediately before the final mode marker. A
persistent tracked change or changed HEAD across any boundary prevents a
positive marker. This is a trusted execution boundary check, not an atomic
byte-level attestation during a child or proof against compromised runner,
dependencies, untracked state, or mutation-and-reversion between observations.
The recognizer checks the exact closure and call sites, source paths, mode setup, successful
test loop and final marker (`tooling/foundry/codehosts/paired_qa_source.py::verify_sources`).
The leaf runner's direct native named imports from `node:path` (`join`,
`resolve`), `node:fs` and `node:child_process` must be top-level, unaliased
and used only by the recognized expressions; omitted, replaced, shadowed
or rebound bindings fail closed (`paired_qa_source.py::_guard`). This bounded
source protocol does not support Unicode escape spellings: the raw `\u`
prefix is rejected before lexing, including in otherwise opaque template
interpolations and conservatively in comments and strings. Only LF line
terminators are supported (no CR or Unicode line/paragraph separators);
legacy HTML comment delimiters and hashbang syntax are refused. Slash
lexemes outside strings/comments must be the recognized simple anchored
regex form, and nested/ambiguous template interpolations are refused.
These lexical fences are not a general JavaScript/TypeScript parser or
semantic proof (`paired_qa_source.py::verify_sources`).
The three worker/observer/import path bindings must be unique direct properties
of the exact environment object passed to the test process. The two native
qualification flags `DEVHUB_NAMED_RECIPES_QUALIFICATION=1` and
`QA_PAIR_NATIVE_WORKER=1` are mandatory. Only its initial
inherited environment spread and the known protocol flags are allowed; nested,
computed, duplicate, overriding spread and path reassignments are refused
(`paired_qa_source.py::_safe_env_properties`, `_guard`).
The child loop is checked against that exact environment binding. Direct wrapper dispatch declarations, branches, spawn and await paths must have the recognized statement order with no extra direct statements (`paired_qa_source.py::_direct_statements`, `_entry`, `_dispatch`). The sole dispatch `spawn` must resolve to the unaliased native named import from `node:child_process`; absent, foreign, aliased, shadowed or rebound names fail closed (`_dispatch`; `test_dispatch_spawn_requires_unique_native_named_import`, `test_dispatch_spawn_cannot_be_shadowed_in_local_scope`).
It recognizes the known protocol, not arbitrary TypeScript semantics or general
runtime/dependency compromise, and does not attest untracked or mutable runner
filesystem state. The private evidence includes observed source SHA256 digests,
not source text and not hardcoded source digests.
The final declared workflow step must
be named `Native joint QA on common and distinct targets`. Its GitHub job
step number (including the implicit setup step), unique name, successful
completion, UTC start/end and adjacent successful-step bounds are verified
from the exact job's REST step metadata (`paired_qa.py::_verified_step`).
The two exact QA command lines must appear in the runner's command preamble
group inside that step. Only timestamped mode markers after the preamble's
`##[endgroup]` and before the first literal `Post job cleanup.` boundary
for the next post step qualify. Whole-second REST bounds, timestamp fractions
and log order distinguish a final QA marker from following cleanup within
the same second. Missing, ambiguous or intervening group boundaries and
markers outside the successful step fail closed. Exit zero and the existing
raw mode marker alone are insufficient: each mode must have the exact single
native integration test's positive Vitest file result and the two summaries
`Test Files 1 passed (1)` and `Tests 1 passed (1)`, timestamped in order
between its preceding mode boundary and its own marker. Missing, skipped,
duplicate, wrong-file or cross-mode results fail closed. No result-shaped
line may appear in the step's command preamble or after the distinct marker
before cleanup; output from other steps is not attributed to this QA step
(`paired_qa.py::_positive_mode_result`, `_verify_markers`; tests
`test_provider_requires_positive_result_for_each_mode`,
`test_named_successful_rest_step_is_required` and
`test_markers_are_bound_to_actual_qa_runner_step`). The packet carries the
verified step name, number, status, conclusion and all three UTC bounds
(QA start, QA completion, and next cleanup start)
(`paired_qa.py::observe`), not the raw preamble or log.
After the slow job-log read, the tool refreshes the newest workflow run and
the exact open PR, including branch identity (`paired_qa.py::observe`,
`verify_pr`).
After the second complete observation and the reviewed PR GET, the packet
producer reads the exact companion PR (including refs and merge identity),
validates its immutable merge ancestry again, reads the expected run detail,
revalidates the exact attempt's job and check (including successful named QA
step and exact step bounds, including cleanup start), reads the newest exact workflow run list,
revalidates the workflow's exact ID/path and active state, and re-reads the exact
open companion PR
(to reject HEAD/base/ref/merge/state drift during those metadata reads),
then re-reads the exact reviewed PR (including open state, HEAD/base SHAs and
refs) and checks the final local claim
(`tooling/foundry/review_packet.py::_verify_final_companion_snapshot`,
`prepare_review_packet`; `paired_qa.py::verify_snapshot`). A newer run or attempt,
or non-successful status/conclusion, invalidates the previously observed job
even if the branch and commit SHAs have not changed. Missing or changed job/check
identity, status/conclusion, or named step evidence also invalidate it, even when
the run summary stays green. A disabled or changed workflow also fails closed.
The final metadata snapshot
uses no further slow job-log/content reads. It is a bounded sequence of read-only
REST observations, not an atomic cross-provider lock; later remote changes
remain possible and this packet confers no merge authority.
The optional path performs at most fifteen metadata GETs and one bounded
job-log GET per observation, twice, plus the eight final metadata GETs
(40 companion GETs total; `tests/test_companion_ci.py::test_exact_provider_result`,
`test_packet_final_provider_snapshot_detects_ci_drift_on_local_pr_read`).
All primary PR reads and their associated CI reads for this paired path use
an explicit `--hostname github.com` read-only adapter. The canonical checkout
and each returned primary PR URL must agree. Neither the caller's `GH_HOST`
nor the ordinary non-paired code-host adapter is changed. The host binding
adds no REST reads.
The last reviewed PR GET adds one more read only on the companion path
(41 additional GETs, including its 40 companion GETs). This finite sequence
does not alternate reads until a presumed atomic cross-repository snapshot.
The ordinary packet incurs none of these additional GETs and the tracker read
scope is unchanged.
Only structured coordinates, identifiers, digests and mode outcomes are
written to the private `companion-ci.json` in the manifest's `tool_read` list.
The provider's raw log and source bytes, credentials and error messages do not
enter the packet or public review. Coordinator declarations stay unverified.

This is optional, read-only evidence for an independent reviewer, not a general
cross-project CI gate or a merge authority. The ordinary local CI, claim,
review and acceptance checks are unchanged. No companion source or job log
needs to be readable by the reviewer itself; no new credential or write
permission is requested. An unavailable observation fails preparation rather
than manufacturing a proof.

## Launching a headless Claude reviewer

For a coordinator that is not a Claude Code session (Codex, for example) and starts `claude`
itself to invoke `foundry:maigret`. Run it from `<ROOT>` with absolute paths. `<foundry-root>`
is the installed plugin that the host loads; the prompt file is the coordinator's own, kept private.

```bash
CLI=<foundry-root>/tooling/foundry_cli.py
claude --print --permission-mode dontAsk \
  --add-dir <packet directory> --add-dir <foundry-root> \
  --allowedTools \
  "Bash(python3 $CLI routing read-review *)" "Bash(python3 \"$CLI\" routing read-review *)" \
  "Bash(python3 $CLI routing search-review *)" "Bash(python3 \"$CLI\" routing search-review *)" \
  "Bash(python3 $CLI routing list-review *)" "Bash(python3 \"$CLI\" routing list-review *)" \
  < /private/path/launch-prompt.txt
```

Observed: on 2026-12-30 and 2026-12-31, headless reviewers were refused on `SKILL.md`, on the
packet files and on `search-review`. Cause (deduced): these options were missing. Keep both
spellings of each rule (observed on Claude Code 2.1.358): a rule without quotes does not match the command with a
quoted path, the form that `agents/maigret.md` gives. `Agent`, and `Read` inside the added
directories, need no rule (same observation). The campaign reviewer has its own launch:
`campaign-effects.md`, "The reviewer session and its limit".
