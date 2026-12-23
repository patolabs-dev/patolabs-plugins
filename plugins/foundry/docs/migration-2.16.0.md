# Foundry 2.16.0 — upgrade and rollback, 2026-12-23

**Guide for the PLP-436 source candidate, from 2.15.1.** See the [release note](release-2.16.0.md). This guide records no tag, host update, or installed/loaded version.

## Before an authorized update

Preserve `~/.config/foundry` (or the explicit `FOUNDRY_DATA`) under the [data and rollback rules](migration-1.0.0.md#overrides-and-rollback-scope). Preserve project routing files and the existing native review evidence. Consult the [technical rearm protocol](model-routing.md#technical-reviewer-rearm-after-a-deterministic-escalation-plp-435) for existing blocked proofs and the explicitly bounded historical receipt migration. Packaging the release does not authorize a receipt migration, claim, runtime activation or merge. The [explicit Claude 5.6 pins](model-routing.md#claude-sonnet-56-and-opus-56-explicit-pins-plp-440) are opt-in project settings; the release does not select them as defaults.

## Official host procedure references

These are references to the [existing upgrade procedure](migration-1.0.0.md#official-installation-or-upgrade) and [release readbacks](../skills/release/SKILL.md#8-stop--host-update), not commands run for 2.16.0.

| Host | Existing procedure strings |
| --- | --- |
| Claude Code | `/plugin marketplace update patolabs`; `/plugin update foundry@patolabs`; `/reload-plugins`; `/foundry:configure`; `/foundry:doctor` |
| Codex | `codex plugin marketplace upgrade patolabs`; `codex plugin remove foundry@patolabs`; `codex plugin add foundry@patolabs`; `$foundry:configure`; `$foundry:doctor` |

After an authorized host update, verify `2.16.0` using [loaded-version evidence](migration-1.0.0.md#verify-the-version-actually-loaded). Follow the read-only verification step in the [release skill](../skills/release/SKILL.md#9-loaded-version); live worker wake, rearm and deployment actions are not read-only verification commands.

## Return to 2.15.1

Use the [rollback scope](migration-1.0.0.md#overrides-and-rollback-scope) with preserved data. Restore the prior project mapping as described in the explicit Claude 5.6 pins section if either opt-in was used. Compatibility of state written by the new rearm protocol with 2.15.1 is not established by this preparation; do not assume that downgrading the plugin rolls back authority or effects. Neither downgrade nor activation has been run here.
