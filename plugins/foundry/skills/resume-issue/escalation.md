# resume-issue — human stop, technical block, remediation window

Part of `foundry:resume-issue`; `<foundry-root>` is the plugin root that the commands of `SKILL.md`
next to this file resolve to. Start from the `routing escalation show <ISSUE-ID>` output.

If `human_required=true`, stop and require an explicit human authorization and one of the
public audit codes `remediation_reviewed`, `risk_accepted`, or `manual_retry_approved`.
This path is valid only for a typed strategy/product decision or an attested durable
ambiguity. Do not infer it from `halted=true`, a retry limit, review prose, or a failed
test. Take the exact `halt_generation` returned by `show`; it binds this authorization
to the observed human stop. Only the controlled code is stored—never include a secret,
prompt, environment value, provider output, or other sensitive data.

```bash
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation resume <ISSUE-ID> --reason remediation_reviewed --halt-generation <HALT-GENERATION-FROM-SHOW> --remediation-credits <1..3>
```

The optional `--remediation-credits` is an explicit human-authorized window of 1..3
post-fix blocking reviews. It is bound by CAS to this issue, exact generation, and the
one correction role recorded in the machine-readable ledger; if that role is absent or
ambiguous, the command fails closed. Continue automatically only when the later
`routing escalation failure` JSON says `action=remediation_continued` and its
`remediation_authorization.state` remains valid. Never infer permission from a reviewer
paragraph. `resume` never renews escalation budget, lowers a role floor, or adds tools,
network, tracker, or merge authority.

To cancel an active window, use only the original authorization generation from `show`:

```bash
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation cancel-remediation <ISSUE-ID> --halt-generation <HALT-GENERATION-FROM-SHOW>
```

If `technical_blocked=true`, do not use `resume` or ask for a human verdict merely
because of that mechanical stop. Keep all
campaign effects stopped, perform one bounded local diagnostic, derive its non-secret
digest, then resume only that local diagnostic turn with the exact generation:

```bash
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation resume-technical <ISSUE-ID> --halt-generation <HALT-GENERATION-FROM-SHOW> --diagnostic-digest <64-HEX-DIGEST>
```

This is one recorded diagnostic for the exact stop generation, creates no provider or
campaign grant, and its replay is idempotent. It does not reopen ordinary delegation.
Build a correction route only after atomically claiming the exact stopped role and
generation once:
`routing escalation claim-technical-route <ISSUE-ID> <RECORDED-ROLE>
--halt-generation <HALT-GENERATION-FROM-SHOW> --route-id <STABLE-LOCAL-ROUTE-ID>`.
The replay reuses that exact ID; another role or ID is refused. Then Codex uses
`routing codex-plan ... --issue <ISSUE-ID> --technical-remediation
--technical-remediation-id <STABLE-LOCAL-ROUTE-ID>`; Claude sets
`FOUNDRY_ROUTE_REQUEST={"issue":"<ISSUE-ID>","technical_remediation":true,
"technical_remediation_id":"<STABLE-LOCAL-ROUTE-ID>"}` as the first prompt line.
Codex returns a local plan with no spawn; the Claude Agent hook refuses this envelope,
because the remediation receipt is never an authority to call a provider. A reviewer
route can only unlock its separately claimed fresh review; a provider invocation,
including review, must independently acquire fresh capacity and revalidate its campaign
authority, budget, snapshot, and gates. Do not rebuild an ordinary route from this
response, except for the narrow credited correction recognized from the same role,
generation, bound **terminal blocked** review, and durable `review_blocking_after_fix`
consumption audit. Record that failure only through `routing escalation failure` with
the immutable `--root` and `--base`: Foundry recomputes the diff and authenticates the
issue/diff/root/base/claim/generation/proof binding from its review store. Do not pass a
proof ID or digest as authority. The resulting ordinary Codex correction plan is
single-use: the first plan CAS-claims it, while replay or a concurrent second plan is
refused. The claim boundary revalidates the canonical proof against the exact current
worktree root, immutable base, reviewed HEAD, and current diff bytes while holding the
issue lock; a sibling worktree or stale HEAD cannot consume it. Codex task-name and
Claude Agent role/turn-bound validations complete before that CAS, so an invalid launch
request leaves the sole plan available for one corrected retry. That exception never
reopens the technical route or grants provider/campaign authority.

When the consumed diagnostic has a canonical terminal review with `quality=mergeable`
and only `pass`/`not_covered` AC, use the explicit `complete-technical` procedure in
[`model-routing.md`](../../docs/model-routing.md#complete-a-reviewed-technical-diagnostic-before-remaining-qualification)
before preparing the remaining qualification (`EscalationStore.complete_technical_remediation`).
It authenticates the current Git and native AC bindings, preserves the non-passing AC
and closes only that diagnostic; its receipt supplies no provider/campaign authority
(`ReviewDeduplicator.validated_technical_completion`, `complete_technical_remediation`).

For a released v1 stop
without a terminal classification, first run
`reclassify-legacy-terminal` with the exact generation. It accepts either an exact
failure receipt, or a receipt-free v1 ledger frozen into a causal snapshot digest; mixed
or incomplete evidence returns `authority_ambiguous` and remains fail-closed. Request a
human verdict only if the facts actually establish durable ambiguity or a strategy/product
decision.

If a human independently makes an explicit `strategy_decision` after inspecting the
technical evidence, record that verdict against the same stopped issue and generation;
only then may the human authorize one bounded retry window. For PAT-22 at generation 4,
with its three preserved technical-diagnostic audit records, the recovery is:

```bash
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation verdict PAT-22 implementer --current-tier apex --category strategy_decision
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation resume PAT-22 --reason manual_retry_approved --halt-generation 4 --remediation-credits 1
```

This is a human strategy authorization, not a fourth technical route: it preserves the
technical audit and apex floor, remains bound to PAT-22/generation 4, and creates no
provider, campaign, PR, CI, or merge effect. A stale generation, different issue, replay,
or exhausted one-credit window remains fail-closed.

If that one credit is consumed and a later review creates a fresh technical stop,
use the exact new generation with `resume-technical` only for its one local diagnostic.
The exhausted human window remains exhausted; the validator requires a contiguous
technical audit suffix and never turns the local receipt into a provider, campaign,
PR, CI, or merge permission. A separate ordinary gate is still required for shipping.

Cancellation re-halts the issue technically. Exhaustion, another role, another signal,
stale state, or an incompatible generation stay fail-closed and do not by themselves
create a human verdict.

If `show` reports `halted=false` and
`remediation_authorization.state=exhausted`, ordinary `resume` is deliberately invalid:
the issue is not halted. After a human explicitly authorizes a new bounded window, rearm
only that exact exhausted authorization with its recorded role and original generation:

```bash
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation rearm-remediation <ISSUE-ID> <RECORDED-ROLE> --reason manual_retry_approved --halt-generation <AUTHORIZATION-GENERATION-FROM-SHOW> --remediation-credits <1..3>
```

Success is `action=remediation_rearmed`, never `resumed`. The CAS transition accepts only
the just-exhausted, non-halted window at that exact issue, role, and generation. Active,
cancelled, invalidated, malformed, stale, differently attributed, or already re-halted
state is refused atomically. `remediation_rearm_audit` records only the controlled reason,
UTC date, role, generation, granted credits, and the prior exhausted window link. The
issue-level consumption audit remains append-only. Rearming does not reset counters,
renew escalation limits, lower a floor, or expand any capability or authority.

If that exhausted authorization at generation `G` was followed by a technical halt and a
recorded `resume-technical` diagnostic at the current generation `H`, preserve that
independent diagnostic rather than trying ordinary `resume`. A human may grant a fresh
bounded window only with both CAS anchors:

```bash
python3 "<foundry-root>/tooling/foundry_cli.py" routing escalation rearm-remediation <ISSUE-ID> <RECORDED-ROLE> --reason manual_retry_approved --halt-generation <EXHAUSTED-G> --current-halt-generation <DIAGNOSTIC-H> --remediation-credits <1..3>
```

The most recent local diagnostic and its claimed route must be for `H` and the same role. A missing, stale,
concurrent, mismatched, or re-halted anchor is refused atomically. The successful audit
keeps `H` as the active generation and records `exhausted_halt_generation=G`; it grants
no provider, campaign, review, CI, PR, merge, or strategy verdict.
