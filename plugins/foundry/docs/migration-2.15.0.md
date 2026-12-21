# Foundry 2.15.0 — upgrade and rollback, 2026-12-21

**Guide for the PLP-427 source candidate, from 2.14.0.** See the [release note](release-2.15.0.md). This guide records no tag, host update, or installed/loaded version.

## Before an authorized update

Preserve `~/.config/foundry` (or the explicit `FOUNDRY_DATA`) under the [data and rollback rules](migration-1.0.0.md#overrides-and-rollback-scope). Keep the project routing file unchanged during this upgrade. The [project opt-in](model-routing.md#project-opt-in-codex-reviewer-sol-62-only-plp-418) is a separate operator decision; this release does not approve it.

## Official host procedure references

These are references to the [existing upgrade procedure](migration-1.0.0.md#official-installation-or-upgrade) and [release readbacks](../skills/release/SKILL.md#8-stop--host-update), not commands run for 2.15.0.

| Host | Existing procedure strings |
| --- | --- |
| Claude Code | `/plugin marketplace update patolabs`; `/plugin update foundry@patolabs`; `/reload-plugins`; `/foundry:configure`; `/foundry:doctor` |
| Codex | `codex plugin marketplace upgrade patolabs`; `codex plugin remove foundry@patolabs`; `codex plugin add foundry@patolabs`; `$foundry:configure`; `$foundry:doctor` |

After an authorized host update, verify the expected `2.15.0` using [loaded-version evidence](migration-1.0.0.md#verify-the-version-actually-loaded). An installation readback is not a routing readback.

## Return to 2.14.0

A 2.14.0 resolver does not accept a project file containing `codex_reviewer_pin` (deduced from the [2.14.0 validation source](https://github.com/patolabs-dev/patolabs-plugins/blob/foundry-v2.14.0/plugins/foundry/tooling/foundry/routing.py)). If a separately authorized deployment introduced that key, remove only that opt-in before a downgrade and verify the restored policy without launching any model. No host downgrade or activation was run here.
