# merge-pr — grouped deferral

Part of `foundry:merge-pr`; `<foundry-root>` is defined in `SKILL.md` next to this file.

### Grouped deferral of non-blocking remarks (rule R9 (b))
This is the behaviour of the Foundry skills in every repository where the plugin is
installed (maintainer decision of 2026-10-10); it is recorded as rule R9 in the Foundry
monorepo's `AGENTS.md` / `CLAUDE.md` and decided by its PAT-ADR-0018 and PAT-ADR-0029, and this skill's
text is what applies it. The `docs/…` paths in this section are relative to
`<foundry-root>`.
After a review round that is fully validated (`AC: PASS` and `QUALITY: OK to merge`),
non-blocking remarks are not corrected in the PR. The remarks deferred from the issues
of an Epic go to a companion Epic, named `Nits` followed by the identifier of the origin
Epic (`Nits <ORIGIN-EPIC-ID>`). The origin Epic of an issue is its direct parent Epic:
an issue under a sub-Epic uses that sub-Epic. Give the two Epics no tracker link: no
parent, no dependency, no relation. What relates them is that name and a mention in text,
nothing else. The remarks deferred from an issue with no origin Epic go to the companion
Epic of the project, named exactly `Nits` (PAT-ADR-0029, which amends the maintainer
decision of 2026-10-10 that gave such an issue no deferral); the rules of this section
apply to it unchanged. Inside the companion Epic, put the remarks in a single follow-up issue,
which gathers all the deferred remarks of the origin Epic (in `Nits`, which has no origin
Epic, those of every issue of the project with no origin Epic), and cite that issue in the PR
description before the merge. If that issue is already started or closed, create a new
follow-up issue: never add a remark to a started or closed issue (maintainer decision of
2026-10-11). A follow-up issue is also full once it holds 30 remarks or more (PLP-ADR-0065,
which amends PAT-ADR-0018): treat it like a started one and create a new follow-up issue in the
same companion Epic. A remark is one `- ` list item of a deferral comment, a deferral comment opens
with the line `Non-blocking review remarks deferred from <ISSUE-ID> (AGENTS.md#R9 (b)).`
(`DEFERRAL_HEADER`, `comment_text` in `tooling/foundry/campaign_defer.py`), and a manual deferral
uses that same header and `- ` items so that it is counted. A deferral is never split: if it would
cross 30, it still goes whole into an issue that is not yet full. A full issue stays open. These three cases are still corrected before the merge; the rest of this
section adds two more (the PR of an issue of a companion Epic, `Nits` included, and a
durable refusal of one of the writes), corrected the same way. The first three
cases are:

- a remark the reviewer marks "fix before merge" (see `foundry:review-pr`);
- a remark on a page frozen after publication (release note, migration guide, a
  CHANGELOG section of a published version);
- a missing or generic documentation status under FOUNDRY-ADR-0018 (rule R5 where the
  repository's contract carries it).

There is no second-level deferral: when the PR belongs to an issue of a companion Epic,
`Nits` included, correct its non-blocking remarks before the merge. On every pull request, the review that
follows the correction of the non-blocking remarks of a validated round (every criterion
`pass` and quality `mergeable`, even with remarks marked "fix before merge") covers what
changed since that round, not the whole diff (PAT-ADR-0022). It stays full after a
blocking round, when the change since the previous round goes beyond correcting the
remarks it carried, and when the reviewer asks for it with a reason. This holds for every
non-blocking remark, the three cases above included. The partial-review packet gives the
reviewer the previous round's verdict and remarks, the commit range since that round, and
the full diff through the shared verifier (`foundry:review-pr`); the reviewer checks that
each correction settles its remark without a new defect and that nothing else changed,
and returns a verdict on all criteria for the exact diff. The previous round's verdict
and remarks are declarations of the coordinator that the reviewer cannot confront with
any byte. The commit range is read from the bytes: pass `--previous-head <PREVIOUS-HEAD-SHA>`
to `routing prepare-review` (the head the previous round saw, 40 lowercase hex characters);
`reviewer-send.txt` then says that the review is partial and gives the `--since <PREVIOUS-HEAD-SHA>`
argument to add to the `routing read-review` command of the reviewer's role contract (`foundry:review-pr`). On every provider, whether AC are checked or not (step 1 of `SKILL.md`;
`valid_for_merge`, called once by `merge` in `<foundry-root>/tooling/foundry/issue.py`; under
the human override, any completed proof on the same coordinates, `current_for_sync`),
the merge gate asks for a review proof covering all criteria for the exact diff, so
after such a partial review that proof relies on the previous round for the unchanged
parts, and the PR description says so; no mechanical check distinguishes a partial from
a full review, and the merge gate and the proof format are not modified by this rule. After a
validated round the reviewer's mark "fix before merge" decides the first case and the
coordinator applies the two other cases (a frozen page, a missing or generic documentation
status): no reviewer re-reads that second
step before the merge, and no gate checks it. This is an accepted risk (maintainer
decision of 2026-10-11).

Four writes are authorized in advance by this skill's rule, without human confirmation,
inside and outside an Epic campaign (FOUNDRY-ADR-0013, FOUNDRY-ADR-0016), in every
repository where the plugin is installed, as an exception to the confirmation
`foundry:intake` requires before a write (they apply to `Nits` as to any companion Epic):

1. create the companion Epic, the first time: look for an existing one first (see
   "Commands to look and to read back" below), then `edit create-issue` (command in
   `foundry:intake`, section 3) with the title `Nits <ORIGIN-EPIC-ID>` (`Nits` for an issue
   with no origin Epic), the field
   `"Type": "Epic"` and no `parent`;
2. create a follow-up issue in it: `edit create-issue` with `parent` set to the
   companion Epic;
3. add deferred remarks to such an issue: `edit comment` (command in `foundry:open-pr`);
4. attach to the companion Epic a follow-up issue whose creation succeeded but whose
   parent link was not set: `edit link <FOLLOW-UP-ID> subtask-of <COMPANION-EPIC-ID>`.

If `edit create-issue` (writes 1 and 2) exits nonzero with a partial-effect error on stderr, do
not rerun it: read the effect with `edit reconcile-create` (procedure in `foundry:intake` and
`docs/linear-tracker.md`, "Issue creation validation and explicit reconciliation") before any
retry.

Perform them without asking and report them in the PR description: the companion Epic
when this PR created it, the follow-up issue ID and the number of deferred remarks.
Nothing else is pre-authorized: the companion Epic and its issues are neither
prioritized nor started without the maintainer (a human verdict under FOUNDRY-ADR-0014),
and every other intake write keeps its confirmation.

Commands to look and to read back. To find an existing `Nits <ORIGIN-EPIC-ID>` (or `Nits`) Epic,
run `query backlog` (the lean list of the project's issues, with `id`, `title`, `type`
and `state`) and look for an issue whose `type` is `Epic` and whose `title` is exactly
that name. To read the tracker back after a write, run `query issue <ISSUE-ID>`: its
`issue` object carries `comments` and `links` (an adapter may return only the most
recent comments). No command searches by title. No `query` command compares a posted comment
with the text that was sent: the comparison is made by reading the outputs of
`query backlog` and `query issue`. (The write `edit comment` may check its own comment,
depending on the adapter.)

The rule names no tracker. Its writes are operations of the portable contract
`docs/tracker-contract.md`, whose table "Core journey" marks the three rows below `supported`
in each of its provider columns:

- row "Frame/intake/groom: create, comment" (`create_issue`, `add_comment`) carries
  writes 1 and 3;
- row "Epics/enfants/dépendances: child creation, relations" (`create_issue(parent=…)`,
  `link(depends-on|blocks|relates)`) carries write 2;
- row "Epics/enfants/dépendances: reparent an existing issue" (`link(subtask-of|parent-of)`)
  carries write 4.

When one of the four writes does not go through, tell two cases apart:

- durable refusal (the project cannot carry the write, for example it has no `Epic`
  type): make no substitute write: correct the remarks of that round before the merge,
  re-review as stated above, and report the refusal in the PR description;
- transient failure (request quota exhausted, network failure): wait and retry the write
  before the merge; the merge waits for it. Do not correct the remarks instead and do not
  merge first. When the failure leaves the effect of the write unknown (a network
  failure), first read the tracker to see whether the write happened, and retry only if
  it did not, so that a retry creates no duplicate. If the adapter itself refuses the
  retry (it cannot replay the write safely), treat the case as a durable refusal:
  correct the remarks of that round before the merge, re-review as stated above, and report the
  refusal in the PR description.

An issue that has no origin Epic defers to `Nits` as stated above; that includes an issue
whose direct parent is not an Epic, the chain of parents not being walked up (maintainer
decision of 2026-10-11).
Inside an Epic campaign run by the Foundry cadencer, the cadencer makes these four writes
itself after a validated review, so do not repeat them by hand (for an issue with no origin
Epic it defers to `Nits`, `docs/campaign-effects.md`): it keeps the reviewer's
remarks in a local receipt that the merge gate never reads, defers the ones that are not
marked "fix before merge", cites the follow-up issue in the PR description, and has the
others corrected by its correction loop (`docs/review-rounds.md`, "What is not mechanical
and how a campaign carries the remarks", and `docs/campaign-effects.md`).
