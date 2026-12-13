# Foundry 2.14.0 — upgrade and rollback, 2026-12-13

**Guide for the PLP-411 source candidate, from 2.13.0.** See the
[release note](release-2.14.0.md) for scope and preparation status.
Tag, GitHub Release, host installation and listed / installed / loaded versions are not
established by this preparation.

## Prerequisites and data

Preserve `~/.config/foundry` (or the explicit `FOUNDRY_DATA` directory), including ledgers,
receipts and review history; the existing [data and rollback
rules](migration-1.0.0.md#overrides-and-rollback-scope) remain the reference. PLP-408 adds one
CLI verb (`routing escalation coordinator-request`), one option
(`routing escalation failure --review-verdict-file`) and no configuration key.

## What changes for a user

- **Review verdict that is not a failed attempt.**
  `routing escalation failure ... --review-verdict-file <PATH>` returns `action=not_counted`
  when every outcome is `pass` or `not_covered` and `quality` is `mergeable`
  (`review_verdict_is_failed_attempt`, [escalation.py](../tooling/foundry/escalation.py)). The
  verdict still blocks merge. Without the option, every blocking verdict is recorded as before.
  The file is trusted as given: see "Trust model of `--review-verdict-file`" in
  [model-routing.md](model-routing.md).
- **Coordinator tier request.** `routing escalation coordinator-request <ISSUE> implementer
  --current-tier <TIER> --reason "<...>"`: one tier, once per issue, counted in
  `MAX_ESCALATIONS_PER_ISSUE`, audited in the ledger under `coordinator_request_audit`. The
  refusals are listed in [model-routing.md](model-routing.md), "Coordinator tier request".
- **Campaign.** The campaign path of `not_counted` is wired but not reachable today (follow-up
  ticket PLP-410); see [model-routing.md](model-routing.md) for the observed reasons.
- **Compatibility of the ledger.** An escalation ledger that holds an accepted coordinator request
  is refused by Foundry 2.13.0 and earlier; a ledger without one stays readable
  (`_persisted_state` in [escalation.py](../tooling/foundry/escalation.py)). Update Claude Code
  and Codex together: both hosts share the ledger under the data directory. Deduced from the
  code; not run against a 2.13.0 installation.

## Official host procedures: references, not executed here

The strings below reference the existing
[official upgrade procedures](migration-1.0.0.md#official-installation-or-upgrade)
and [configuration/doctor guidance](migration-2.3.0.md#configuration-and-doctor-after-the-upgrade).
They are examples, not procedures run for 2.14.0 on either host. The host-update step is in the
[release skill](../skills/release/SKILL.md#8-stop--host-update).

| Host | Existing procedure strings |
| --- | --- |
| Claude Code | `/plugin marketplace update patolabs`; `/plugin update foundry@patolabs`; `/reload-plugins`; `/foundry:configure`; `/foundry:doctor` |
| Codex | `codex plugin marketplace upgrade patolabs`; `codex plugin remove foundry@patolabs`; `codex plugin add foundry@patolabs`; `$foundry:configure`; `$foundry:doctor` |

To verify the version after an authorized update, use the
[loaded-version evidence requirements](migration-1.0.0.md#verify-the-version-actually-loaded)
and [release readbacks](../skills/release/SKILL.md), steps 8–10, with `2.14.0` as the
expected version.

## Return to 2.13.0: not qualified

An official-manager downgrade to 2.13.0 has not been exercised here, and no reverse
migration is provided. A ticket whose escalation ledger holds an accepted coordinator request
fails to load under 2.13.0 (deduced, see the compatibility item above); a ledger without one
stays readable.
