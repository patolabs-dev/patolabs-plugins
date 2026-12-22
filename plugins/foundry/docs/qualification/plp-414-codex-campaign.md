# PLP-414: proposal-only Codex qualification

Status: fixture qualification only. The campaign adapter stays inactive
(`tooling/foundry/campaign_codex.py::qualify_fixture`). The coordinator keeps
its existing authority and gates (FOUNDRY-ADR-0013; see
`tooling/foundry/campaign_coordinator.py`).

| Control | Fixture assertion | Native evidence |
| --- | --- | --- |
| Authentication | Missing or unavailable observation blocks. | `codex login status` reports a ChatGPT login; access to a campaign turn is unknown. |
| Permissions | Only the expected proposal-only permission label is accepted. | `codex exec --help` advertises `--sandbox read-only`; effective permissions and network/credential isolation for a campaign turn are unknown. |
| Worktree scope and resume | The fixture declares `intent: "new"` or `intent: "resume"`. A new turn requires a null prior receipt; a resume requires a matching receipt for the operation, worktree, base and observed session. The returned receipt snapshots validated scalar coordinates; reusing or editing the input fixture cannot mutate the previous receipt. Missing or changed resume evidence blocks, never becomes a new turn. | `codex exec resume --help` accepts a session UUID. No native launch or resume was attempted; worktree confinement on resume is unknown. |
| Execution and quota | Missing limits, exhausted deadline, failed exit or excess observed usage block. | `codex exec --help` exposes no spend ceiling. Post-turn token counts do not enforce a pre-effect quota. Native enforcement is unknown. |
| Output | Proposed text is represented by its digest; tool events, duplicate terminal events and ambiguous end of stream are rejected. | The fixture parser is deliberately narrower than the general JSONL stream and does not attest a runtime boundary. |

Fixture assertions refer to `tooling/foundry/campaign_codex.py::qualify_fixture`
and `::_trace`; the executable cases are in `tests/test_campaign_codex.py`.
For this synthetic quota only, `::_trace` adds input, explicitly reported cache
writes, and output. Cache reads and reasoning are already included in the native
input and output totals respectively. Every usage category must be explicitly
reported as a nonnegative integer. Contradictions block, including zero total
input/output for a nonempty turn, or no output outside reasoning for a nonempty
proposal. A reported zero cache write, cache read or reasoning subtotal is valid.

No paid invocation, provider fallback, tracker write, PR operation, deployment
or global setting is exposed by this qualifier (`::main` and
`::qualify_fixture`). A fixture pass is not approval to turn on an adapter.

## Scope of the fixture and native follow-up

The command is an offline classifier, not an executor or gate:

```sh
PYTHONPATH=plugins/foundry/tooling python3 -m foundry.campaign_codex --fixture /path/to/synthetic-fixture.json
```

It returns exit 0 only for an accepted synthetic bounded turn, 2 for a
blocked fixture, and never enables a model, starts a subprocess, opens a PR or
produces a tracker/deployment write. Repeat submissions and denied fixtures
produce deterministic results without a new launch or fallback. A proposal is
represented by a digest, not written to a worktree or promoted to an effect.
The existing command worker remains on its original execution factory.

A real host qualification must establish the actual Codex authentication,
effective worktree and credential isolation, scoped tool/permission boundary,
pre-effect quota and deadline enforcement, and same-thread resume with a
durable idempotency record. A child fixture cannot provide the authoritative
host snapshot or attest the orchestrator, receipt wake, or runtime on a
disposable qualified host (PLP-433).
