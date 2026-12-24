# Foundry 2.16.0 — upgrade and rollback, 2026-12-23

**Guide for the PLP-436 source candidate, from 2.15.1.** See the [release note](release-2.16.0.md). This guide records no tag, host update, or installed/loaded version.

## Before an authorized update

Preserve `~/.config/foundry` (or the explicit `FOUNDRY_DATA`) under the [data and rollback rules](migration-1.0.0.md#overrides-and-rollback-scope). Preserve project routing files and the existing native review evidence. Consult the [technical rearm protocol](model-routing.md#technical-reviewer-rearm-after-a-deterministic-escalation-plp-435) for existing blocked proofs and the explicitly bounded historical receipt migration. Packaging the release does not authorize a receipt migration, claim, runtime activation or merge. The [explicit Claude 5.6 pins](model-routing.md#claude-sonnet-56-and-opus-56-explicit-pins-plp-440) are opt-in project settings; the release does not select them as defaults.

## DevHub compatibility before operating a 2.16.0 command worker

Foundry 2.16.0 includes the opt-in nominative DevHub recipe capability (PLP-413); it remains OFF unless separately qualified and activated. Follow the [DevHub recipe deployment order](devhub-command-worker.md#recette-devhub-nominative-opt-in): publish a DevHub that supports the immutable recipe-mode read first, keeping the nominative V2 flag OFF. Verify that a historical command still returns `local-v1` and that the unknown or missing mode (including HTTP 404 from an older DevHub) is refused. Then publish the Foundry worker. An unverified mode defers commands before a lease (`recipe_mode_unverified`), even for a local-v1 command or targeted wake; there is no fallback. Verify this compatibility before publishing or operating any 2.16.0 command worker; it is not authorization to deploy or activate V2. The release preparation has not established compatibility of any production DevHub.

## Official host procedure references

These are references to the [existing upgrade procedure](migration-1.0.0.md#official-installation-or-upgrade) and [release readbacks](../skills/release/SKILL.md#8-stop--host-update), not commands run for 2.16.0.

| Host | Existing procedure strings |
| --- | --- |
| Claude Code | `/plugin marketplace update patolabs`; `/plugin update foundry@patolabs`; `/reload-plugins`; `/foundry:configure`; `/foundry:doctor` |
| Codex | `codex plugin marketplace upgrade patolabs`; `codex plugin remove foundry@patolabs`; `codex plugin add foundry@patolabs`; `$foundry:configure`; `$foundry:doctor` |

Update Claude Code and Codex together when they share the Foundry data directory. The PLP-435 state format is additive: prior ledgers remain readable without rewriting them, but older binaries that do not accept the new receipt/audit keys fail closed on a ledger containing those keys. See the [technical rearm protocol](model-routing.md#technical-reviewer-rearm-after-a-deterministic-escalation-plp-435). This compatibility restriction is derived from the documented validation; a downgrade to 2.15.1 has not been exercised.

After an authorized host update, verify `2.16.0` using [loaded-version evidence](migration-1.0.0.md#verify-the-version-actually-loaded). Follow the read-only verification step in the [release skill](../skills/release/SKILL.md#9-loaded-version); live worker wake, rearm and deployment actions are not read-only verification commands.

## Return to 2.15.1

Do not downgrade a host sharing a ledger that contains the new PLP-435 receipt/audit keys: 2.15.1 does not accept them and fails closed (deduced from the validation documented above). No reverse migration is provided. If the data are still compatible, consult the [rollback scope](migration-1.0.0.md#overrides-and-rollback-scope) with preserved data and withdraw any opt-in `sonnet-5.6` or `opus-5.6` pin before returning to 2.15.1: restore each tier's prior override if there was one, otherwise remove only the added mapping, as documented in the [explicit pin withdrawal rules](model-routing.md#claude-sonnet-56-and-opus-56-explicit-pins-plp-440). Do not remove audit evidence or assume that downgrading the plugin rolls back authority or effects. An older Foundry worker cannot acquire or extend a nominative recipe lease; never downgrade an active nominative V2 worker. Follow the DevHub recipe deployment-order and lease constraints above. Neither downgrade nor activation has been run here.
