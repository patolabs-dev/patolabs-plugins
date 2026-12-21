# Foundry 2.15.0 — release note, 2026-12-21

**Source candidate, PLP-427.** Both manifests declare `2.15.0`: [Claude Code](../.claude-plugin/plugin.json) and [Codex](../.codex-plugin/plugin.json). Upgrade references: [migration guide](migration-2.15.0.md). The tag, GitHub Release, host updates and loaded-version evidence are not established by this preparation.

## Scope

- **PLP-418 / PLP-ADR-0071.** See [Project opt-in: Codex reviewer Sol 6.2 only](model-routing.md#project-opt-in-codex-reviewer-sol-62-only-plp-418) for the `codex_reviewer_pin` key, observed availability requirement and absence of fallback. No setting is enabled by packaging the release.
- **PLP-426.** `RoutingPolicy.preview` and `RoutingPolicy.resolve` are separate entry points ([routing.py](../tooling/foundry/routing.py)). The availability markers and their meaning are documented in the same opt-in section.
- The [changelog](../CHANGELOG.md) is the source for the two included changes. Other model qualifications and rollout of the opt-in are outside scope.
