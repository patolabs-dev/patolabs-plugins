# Optional isolated QA promotion bridge

`FoundryPrimitiveRunner.qa_promotion` defaults to `None`; its constructor requires
`devhub_consent` when the port is injected. No production startup composes this
port. See `tooling/foundry/campaign_runtime.py::FoundryPrimitiveRunner.__init__`.

The native `merge_issue.before_write` callback reserves the exact named human-gate
request and PR coordinates before `engage`. Its `final_authority` callback arms the
reservation after the fresh recipe read and before the existing dispatch journal
marker. The returned deadline reduces the existing receipt and lease bounds.
See `tooling/foundry/campaign_runtime.py::FoundryPrimitiveRunner.merge_issue` and
`tooling/foundry/campaign_coordinator.py::CampaignCoordinator._perform_step`.

The existing child rechecks issue version, review, CI and exact PR coordinates after
the callback and before its codehost write. See `tooling/foundry/issue.py::merge`.
`qa_promotion_busy` can resume the same unengaged merge intent after the coordinator's
normal authority revalidation; see
`tooling/foundry/campaign_coordinator.py::CampaignCoordinator.revalidate_paused_projection`.

`QAPromotionHttpClient` requires explicit `enabled=True`, `isolated_qa=True`, the
fixture project allowlist and a loopback origin. It sends the capability declared
by `CAPABILITY` and never retries a failed request. The server owns whole Epic
admission, scoped credential validation, durable reservation CAS, one-shot arm
responses and release after verified evidence. The client cannot establish those
server properties by itself. See `tooling/foundry/qa_promotion.py`.

`observe_fixture_merge` reads an independent source and submits the actual resulting
merge commit, artifact and observation time. `observe_fixture_delivery` evaluates
independently read target facts through
`tooling/foundry/delivery_contract.py::observe_native_delivery` before submitting
the native receipt. Callers supply separate scoped fixture observer clients; the
server authenticates their distinct identities. Neither helper triggers deployment.
See `tooling/foundry/qa_promotion.py`.

`tests/test_qa_promotion.py` exercises the native runner, inherited socket bridge and
real issue merge with synthetic tracker/codehost adapters. Its admission double is
not qualification of the paired server, production source mapping or deployment.
The HTTP test checks the wire and credential separation with an injected transport.

## Native composition and restart

The native `CampaignCommandEffectProvider` composes the optional
`QAPromotionFixture` only through explicitly supplied programmatic synthetic
fixture wiring: named V2, exact project/command/binding, NRP/NRS, loopback HTTP,
a fixture executor and fixture codehost. Start and resume reuse this same
composition. There is no production CLI, configuration toggle or installation
path for it. No provider is called.

The existing private SQLite `CampaignEffectStore` persists the exact immutable
effect envelope, attempt, request, PR/gates, held CAS, arm intent and armed
dispatch ID/deadline. An interrupted merge is reconciled via **GET**, exact stored
identity and independently observed squash-result SHA; it is never dispatched
a second time. An absent, changed or ambiguous response does not release a
lane. The fixture-only `abandon_stored_unarmed_fixture` helper is an explicit
reconciliation action, not an automatic retry: it requires the locally held
phase and exact server status before the native unarmed CAS. It can read back a
previous completed abandon without another mutation; an arm intent, unknown
outcome or stale CAS blocks abandonment. No timeout or after-arm ambiguity
grants release. Separate observer processes read stored dispatch coordinates
and independent fixture facts, then submit actual PLP-415 receipt evidence.
The server owns evidence verification and per-target lane release. No deploy
is triggered by the bridge.

## Paired qualification

Use a **disposable** checkout of DevHub at
`315858f5d11f1f48af58056bddc02d087f553b3a` (DEVHUB-235), not a live service
or your regular checkout. The adapter in `tooling/qa/plp434/` overlays its
native integration test to run the actual Foundry provider composition with
the durable store and independent observer subprocesses. Existing DevHub
routes, session/credential checks and SQL are not replaced. Prepare a
fresh migrated PostgreSQL database whose name begins `devhub_ci_`, a Python
with pytest, and DevHub dependencies, following DevHub's
`docs/qa/foundry-promotion-bridge.md`. Use no real tokens.

```sh
# FOUNDRY_QA_ROOT is the absolute Foundry plugin folder, not the monorepo root.
python3 "$FOUNDRY_QA_ROOT/tooling/qa/plp434/devhub_overlay.py" tests/foundry-named-recipe.integration.test.ts
export DEVHUB_TRACKER_INTEGRATION=1 DEVHUB_NAMED_RECIPES_QUALIFICATION=1
export QA_PAIR_TEST="$FOUNDRY_QA_ROOT/tooling/qa/plp434/paired_worker.py"
export QA_PAIR_PYTHON=/absolute/path/to/python-with-pytest
export PYTHONPATH="$FOUNDRY_QA_ROOT/tooling:$FOUNDRY_QA_ROOT/tests"
corepack pnpm exec vitest run tests/foundry-named-recipe.integration.test.ts
# For distinct target lanes, use a second fresh migrated disposable database:
QA_PAIR_DISTINCT=1 corepack pnpm exec vitest run tests/foundry-named-recipe.integration.test.ts
```

The test seeds two whole Epics (NRP and NRS), real named-recipe consent,
loopback native Next HTTP handlers and PostgreSQL. The fake codehost produces
a synthetic merge with lost reply, then the native worker reopens its SQLite
store and reconciles the exact dispatch without another merge. For one shared
target, B remains busy before/after A's merge until the independent observer
submits the verified exact destination proof; for distinct targets B can arm
while A is armed. Separate fixture observer credentials and target facts
supply an independently recomputed native receipt. The source agents,
codehost, CI, execution, target facts and provider are synthetic: this proves
the cross-project QA contract, not real project deployment, production target
mapping, production authority, or end-to-end live model execution. Installation
and activation remain OFF.

If another ticket reaches the merge gate but has not yet written an intent at
campaign suspension, it has not crossed the dispatch boundary and does not
prevent revalidating the exact busy intent. Persisted intents must still be
unengaged, match their complete effect/work identities, and carry no receipt;
any interrupted dispatch is reconciled instead of retried.

### Executed paired evidence

On 23 December 2026 (CET), both exact overlay cases passed on fresh disposable
PostgreSQL databases, actual native Next handlers and Python provider
composition. Test output hashes (SHA-256):

| Case | Outcome | Duration | Log SHA-256 |
| --- | --- | ---: | --- |
| Shared target, lost merge response, recovery, proof then next Epic | 1/1 | 23.65 s | aee15950d8792df87562310a463bfa79bb46eb6fe07efd5c9b715a443c35e6ba |
| Distinct targets, second while first armed, exact independent proofs | 1/1 | 23.44 s | ecff40448ac04935d7a9839e7795c4c99ec15c6abbcb1bce2a0bc7e116fe1f8a |

Exact source hashes for the runs:

- `campaign_runtime.py`: ef89e2d0642e3f1e910ead78a813cb7dc434d0427dc820840b7b1478d3b03291
- `qa_promotion.py`: 3eb4fd13d62ab5e376669461c460367f81612826fb7724b54c08676db546c63e
- `devhub_overlay.py`: 636f515f26a8ee48a6156ce45c2cc0a33175eef8607c23785ad42ce61ecc2010
- `paired_worker.py`: 604f72846bd9f7cd8fcdb6cbb07fb5034d61831526a95b05c66548505913c3c3
- `observer.py`: 61e4071552fce592db42095e1a6d7f4f455b537cdccc2425d8bc496e204988e6

389 focused local tests passed, including campaign reconciliation, effect
journals, native merge and explicit unarmed fixture abandon; Ruff and
diff check passed. The unarmed abandon helper is covered by local tests
and DevHub's native server CAS tests, not by the two merge scenarios above.
No production endpoint, codehost effect, model or deploy was invoked.
