# Foundry 2.14.0 — release note, 2026-12-13

**Source candidate prepared under PLP-411.** The [Claude Code manifest](../.claude-plugin/plugin.json)
and [Codex manifest](../.codex-plugin/plugin.json) declare `2.14.0`.
The minor-release requirements are `release_kind` and `release_requirements` in
[test_release_contract.py](../tests/test_release_contract.py); upgrade references are in
[migration-2.14.0.md](migration-2.14.0.md). This note covers the Claude Code and Codex hosts.

## Behaviour changes to read first

PLP-ADR-0068 decides both changes; the rules are in [model-routing.md](model-routing.md),
"Deterministic issue escalation" and "Coordinator tier request".

- `routing escalation failure --review-verdict-file <PATH>` returns `action=not_counted` for a
  review verdict made only of `pass` or `not_covered` outcomes with `quality` `mergeable`
  (`review_verdict_is_failed_attempt`, [escalation.py](../tooling/foundry/escalation.py)): no
  failure is recorded, no credit is consumed, and the verdict still blocks merge.
- New verb `routing escalation coordinator-request <ISSUE> implementer --current-tier <TIER>
  --reason "<...>"`: one tier, once per issue, counted in `MAX_ESCALATIONS_PER_ISSUE`, audited in
  the ledger under `coordinator_request_audit`.
- Known limit: the campaign path of `not_counted` is wired but not reachable today
  ([model-routing.md](model-routing.md) gives the observed reasons); the follow-up ticket is PLP-410.
- Compatibility: an escalation ledger that holds an accepted coordinator request is refused by
  Foundry 2.13.0 and earlier, and a ledger without one stays readable
  (`_persisted_state`, `_LEDGER_OPTIONAL_KEYS` in [escalation.py](../tooling/foundry/escalation.py)).
  Deduced from that code and from the 2.13.0 source, which does not list the key; no 2.13.0
  installation was run against such a ledger. Update Claude Code and Codex together; the
  consequence of a return to 2.13.0 is in [migration-2.14.0.md](migration-2.14.0.md).

## Scope and sources

The `2.14.0` section of the [CHANGELOG](../CHANGELOG.md) contains PLP-408 and PLP-407, assembled
by [`assemble`](../scripts/changelog_assemble.py); this preparation removes those two fragments and
leaves `Unreleased` empty. Only Foundry is released: the manifests of gauge, relay, witness and
blueprint are not changed.

## Publication status

Release merge, tag `foundry-v2.14.0`, GitHub Release, host installation, and listed /
installed / loaded version readbacks on Claude Code and Codex are not done or claimed by this
preparation; they are recorded on the release ticket PLP-411
([release skill](../skills/release/SKILL.md), steps 5–10). This page supplies no review verdict
or CI result.

The changelog section and these release pages are frozen by `freeze_entry` in
[test_release_contract.py](../tests/test_release_contract.py) and the `2.14.0` entry of
[release-history.json](../tests/fixtures/release-history.json).

## Documentation status (AGENTS.md#R5)

| Touched artifact | Status |
| --- | --- |
| Both manifest versions | Updated from `2.13.0` to `2.14.0`; no other manifest field changed |
| Dated changelog and the fragments | Updated: assembled into `2.14.0 — 2026-12-13` with a header paragraph; two fragments removed |
| Release note and migration guide | New: this page and [migration-2.14.0.md](migration-2.14.0.md) |
| Root and Foundry READMEs | Updated: source-candidate status, version, release/migration pointers and release-version list |
| `scripts/ci_plan.py` release-version comment | Updated: `2.13.0` marked published and tagged, `2.14.0` added; executable code unchanged |
| `tests/fixtures/release-history.json` | Updated: `2.14.0` entry added; earlier entries retained |
| CLI, configuration and behaviour implementation | No change in this preparation |
