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

The paired fixture is maintained in the DevHub DEVHUB-235 checkout at
`docs/qa/foundry-promotion-bridge.md` and `scripts/qa/plp434/`. It addresses
both native projects, computes actual Foundry gate digests, calls the real
native merge boundary against synthetic codehost adapters, communicates over
loopback HTTP with DevHub's native route and disposable PostgreSQL, and
compares the real Python PLP-415 receipt with DevHub's independent
recomputation. Production sources remain unqualified and startup remains OFF.

If another ticket reaches the merge gate but has not yet written an intent at
campaign suspension, it has not crossed the dispatch boundary and does not
prevent revalidating the exact busy intent. Persisted intents must still be
unengaged, match their complete effect/work identities, and carry no receipt;
any interrupted dispatch is reconciled instead of retried.
