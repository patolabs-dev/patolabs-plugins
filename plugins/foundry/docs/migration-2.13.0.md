# Foundry 2.13.0 — upgrade and rollback, 2026-12-13

**Guide for the PLP-406 source candidate, from 2.12.1.** See the
[release note](release-2.13.0.md) for scope and preparation status.
Tag, GitHub Release, host installation and listed / installed / loaded versions are not
established by this preparation.

## Prerequisites and data

Preserve `~/.config/foundry` (or the explicit `FOUNDRY_DATA` directory), including ledgers,
receipts and review history; the existing [data and rollback
rules](migration-1.0.0.md#overrides-and-rollback-scope) remain the reference. PLP-405 adds no
CLI verb, option or configuration key.

## What changes for a user

- **Shipped Claude profiles.** `agents/` ships the profiles of `CLAUDE_SHIPPED_PINS` and
  `CLAUDE_ROLLBACK_PROFILES`
  ([routing_facades.py](../tooling/foundry/routing_facades.py)). A project that pins another
  declared version gets "profil Claude épinglé préchargé absent" at launch; see
  [model-routing.md](model-routing.md), "Agent profiles and why each family is kept".
- **User-invoked skills.** `blockers`, `local-scout`, `configure` and `new-project` carry
  `disable-model-invocation: true`: type `/foundry:<skill>`. Their effect under Codex was not run.
- **Session start.** The hook message is `_CONTRACT` in
  [session_start.py](../hooks/session_start.py).
- **Skill files.** The grouped deferral of `merge-pr` is in
  [deferral.md](../skills/merge-pr/deferral.md) and the stop recovery of `resume-issue` in
  [escalation.md](../skills/resume-issue/escalation.md).

## Official host procedures: references, not executed here

The strings below reference the existing
[official upgrade procedures](migration-1.0.0.md#official-installation-or-upgrade)
and [configuration/doctor guidance](migration-2.3.0.md#configuration-and-doctor-after-the-upgrade).
They are examples, not procedures run for 2.13.0 on either host. The host-update step is in the
[release skill](../skills/release/SKILL.md#8-stop--host-update).

| Host | Existing procedure strings |
| --- | --- |
| Claude Code | `/plugin marketplace update patolabs`; `/plugin update foundry@patolabs`; `/reload-plugins`; `/foundry:configure`; `/foundry:doctor` |
| Codex | `codex plugin marketplace upgrade patolabs`; `codex plugin remove foundry@patolabs`; `codex plugin add foundry@patolabs`; `$foundry:configure`; `$foundry:doctor` |

To verify the version after an authorized update, use the
[loaded-version evidence requirements](migration-1.0.0.md#verify-the-version-actually-loaded)
and [release readbacks](../skills/release/SKILL.md), steps 8–10, with `2.13.0` as the
expected version.

## Return to 2.12.1: not qualified

An official-manager downgrade to 2.12.1 has not been exercised here, and no reverse
migration is provided.
