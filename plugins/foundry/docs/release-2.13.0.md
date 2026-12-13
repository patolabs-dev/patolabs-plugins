# Foundry 2.13.0 — release note, 2026-12-13

**Source candidate prepared under PLP-406.** The [Claude Code manifest](../.claude-plugin/plugin.json)
and [Codex manifest](../.codex-plugin/plugin.json) declare `2.13.0`.
The minor-release requirements are `release_kind` and `release_requirements` in
[test_release_contract.py](../tests/test_release_contract.py); upgrade references are in
[migration-2.13.0.md](migration-2.13.0.md). This note covers the Claude Code and Codex hosts.

## Behaviour change to read first

A declared Claude pin with no shipped profile (for example `fable-5.1`) fails closed at launch.
The shipped set is `CLAUDE_SHIPPED_PINS` and `CLAUDE_ROLLBACK_PROFILES` in
[routing_facades.py](../tooling/foundry/routing_facades.py). The other changes are in
[migration-2.13.0.md](migration-2.13.0.md#what-changes-for-a-user).

## Scope and sources

The `2.13.0` section of the [CHANGELOG](../CHANGELOG.md) contains PLP-405, assembled by
[`assemble`](../scripts/changelog_assemble.py); this preparation removes that fragment and
leaves `Unreleased` empty. The same release PR publishes the source of gauge 0.3.0, relay 0.2.2,
witness 0.2.2 and blueprint 0.3.2; their changes are in the `CHANGELOG.md` of each plugin.

## Publication status

Release merge, tag `foundry-v2.13.0`, GitHub Release, host installation, and listed /
installed / loaded version readbacks on Claude Code and Codex are not done or claimed by this
preparation; they are recorded on the release ticket PLP-406
([release skill](../skills/release/SKILL.md), steps 5–10). This page supplies no review verdict
or CI result.

The changelog section and these release pages are frozen by `freeze_entry` in
[test_release_contract.py](../tests/test_release_contract.py) and the `2.13.0` entry of
[release-history.json](../tests/fixtures/release-history.json).

## Documentation status (AGENTS.md#R5)

| Touched artifact | Status |
| --- | --- |
| Both manifest versions | Updated from `2.12.1` to `2.13.0`; no other manifest field changed |
| Dated changelog and the fragment | Updated: assembled into `2.13.0 — 2026-12-13` with a header paragraph; fragment removed |
| Release note and migration guide | New: this page and [migration-2.13.0.md](migration-2.13.0.md) |
| Root and Foundry READMEs | Updated: source-candidate status, version, release/migration pointers and release-version list |
| `scripts/ci_plan.py` release-version comment | Updated: `2.12.1` marked published and tagged, `2.13.0` added; executable code unchanged |
| `tests/fixtures/release-history.json` | Updated: `2.13.0` entry added; earlier entries retained |
| CLI, configuration and behaviour implementation | No change in this preparation |
