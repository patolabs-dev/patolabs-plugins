# Optional isolated QA promotion bridge

`FoundryPrimitiveRunner.qa_promotion` defaults to `None`; its constructor requires
`devhub_consent`, an explicit synthetic codehost and `SyntheticQAMergeChild` when
the port is injected. QA refuses the generic child runner and worktree commands;
its fixed in-process child binds synthetic tracker/codehost adapters before calling
the native socket boundary. See
`tooling/foundry/campaign_runtime.py::FoundryPrimitiveRunner.__init__`,
`FoundryPrimitiveRunner._issue_command` and
`tooling/foundry/qa_promotion.py::SyntheticQAMergeChild`.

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

`observe_stored_fixture_delivery` requires the target observation to be at or after
the actual independently read `merged_at_ms`, rounded **up** to the next UTC second
when fractional. Missing, malformed or earlier timestamps refuse before receipt
construction or submission. The v1 subject retains the server's rounded-down
`not_before` and exact digest input. See
`tooling/foundry/qa_promotion.py::observe_stored_fixture_delivery` and
`tests/test_qa_promotion.py::test_stored_delivery_refuses_noncausal_target_before_receipt`.

`tests/test_qa_promotion.py` exercises the native runner, inherited socket bridge and
real issue merge with synthetic tracker/codehost adapters. Its admission double is
not qualification of the paired server, production source mapping or deployment.
The HTTP test checks the wire and credential separation with an injected transport.

## Native composition and restart

The native `CampaignCommandEffectProvider` composes the optional
`QAPromotionFixture` only through explicitly supplied programmatic synthetic
fixture wiring: named V2, exact project/command/binding, NRP/NRS, loopback HTTP,
a synthetic executor, codehost and child. Launch and resume reuse this composition;
the provider rejects a factory returning the configured implementation executor.
See `tooling/foundry/campaign_runtime.py::CampaignCommandEffectProvider._composition`.

The existing private SQLite `CampaignEffectStore` persists the exact immutable
effect envelope, attempt, request, PR/gates, held CAS, arm intent and armed
dispatch ID/deadline. An interrupted merge is reconciled via **GET**, exact stored
identity and independently observed squash-result SHA; it is never dispatched
a second time. The first GET after dispatch and every subsequent recovery GET
pass the same exact PR/attempt/armed-dispatch gate before a squash result is
recorded. Only a closed, merged PR with the exact sealed coordinates and a valid
result distinct from its head and base can attest the squash. Open PRs (including
provisional SHAs or inconsistent merged/state observations) and a missing result
on a closed merged PR wait without recording a result, publishing a second
named pause or dispatching again. True identity or terminal result conflicts
fail closed. An absent, changed or ambiguous response does not release a lane.
The fixture-only `abandon_stored_unarmed_fixture` helper is an explicit
reconciliation action, not an automatic retry: it requires the locally held
phase and exact server status before the native unarmed CAS. It can read back a
previous completed abandon without another mutation; an arm intent, unknown
outcome or stale CAS blocks abandonment. No timeout or after-arm ambiguity
grants release. Separate observer processes read stored dispatch coordinates
and independent fixture facts, then submit actual PLP-415 receipt evidence.
The server owns evidence verification and per-target lane release. No deploy
is triggered by the bridge.

## Paired qualification

Use a **disposable** checkout of the companion DevHub #196, at the exact
revision whose `scripts/qa/plp434/foundry-revision.txt` pins this public Foundry
checkout. Do not use a live service or a regular application database. The
versioned runner uses fresh isolated `devhub_ci_*` PostgreSQL databases, actual
named-recipe HTTP handlers, `CommandWorker`, durable campaign/primitive journals
and independent synthetic observers. With Docker, Corepack and Python pytest:

```sh
# In the disposable DevHub checkout, pass the pinned Foundry monorepo checkout.
QA_PAIR_PYTHON=/absolute/path/to/python-with-pytest scripts/qa/plp434/run-local.sh /absolute/path/to/pinned/foundry-checkout
```

The DevHub CI `tracker-qa-pair` job runs both native shared/distinct cases
against the exact PR head and public Foundry pin; its canonical protocol remains
unchanged. The separate `paired-qa-legacy` workflow (job `tracker-qa-legacy`)
qualifies both legacy shared/distinct cases on that same exact pair, using
fresh owned databases and distinct proof markers. All four cases are required
by DEVHUB-239. The native worker harness is
`tooling/qa/plp434/paired_worker_native.py`; the legacy single-child matrix is
`tooling/qa/plp434/paired_worker.py`. Two Epics with two waves use synthetic
implementation and codehost facts; no provider/model or real deployment.
Both lost merge and lost exact worker confirmation responses are reconciled on
the original dispatch identity before the next named human gate. The historic
conditional overlay instructions remain available only at their old commit
`5e0730e9ff3bd622226e25f0761408778831a99d`, not on this HEAD.

If another ticket reaches the merge gate but has not yet written an intent at
campaign suspension, it has not crossed the dispatch boundary and does not
prevent revalidating the exact busy intent. Persisted intents must still be
unengaged, match their complete effect/work identities, and carry no receipt;
any interrupted dispatch is reconciled instead of retried.

### Qualification limits

The earlier paired evidence at `539cf057231d9e92743f7ad7b7d107cfa5b0d947`
called `merge_issue` directly and substituted an in-memory engagement marker.
It did not qualify full native execution or coordinator recovery; see that
revision's `tooling/qa/plp434/paired_worker.py`.

The native launch/restart fixture now persists the observed squash result in
the exact armed synthetic coordinate before the primitive merge receipt. The
parent acceptance verifier checks the effect, immutable binding, attempt, PR
head/base/number and result SHA before validating the child digest. Ordinary
non-QA receipts retain the existing PR-head digest contract. Native local
tests complete the parent steps after normal merge, busy/unengaged resume and
lost response/reconciliation, refuse conflicting result rewrites and a forged
HEAD digest, and leave the lost arm case paused. A terminal command is
resolved, never passed back to resume or dispatched again.

The remote promotion reserve/arm payload uses the exact DevHub command worker
lease, not the coordinator's independent local journal lease. The actual
native composition binds that lease and fails closed if absent. The
fixture's authority source retains the frozen preview's parent version;
live tracker parent changes are independently reconciled through native gates.

### Historical causal-boundary finding (superseded by current companion CI)

Observed by source inspection at the historically pinned DevHub revision: its
`src/tracker/foundry-qa-fixture.ts::qaReceiptFromObservation` floors
`merged_at_ms` and rejects only observations before that whole second;
`src/tracker/foundry-qa-promotion.ts::observeQaPromotionDelivery` recomputes this
same receipt. An observation at `12:00:00Z` for a merge at `12:00:00.900Z`
therefore remains admissible to that server validator. The local stored observer
now refuses this case before receipt construction; server validation remains
unqualified at the actual millisecond boundary. DevHub is not modified here.

An independent causal server correction was prepared and tested in a separate
disposable DevHub checkout (315858f plus a local patch): reject
`observed < merge.merged_at_ms`, while keeping the v1 canonical whole-second
subject/digest unchanged. 16 local tests, native PostgreSQL integration and
typecheck pass in that copy; the actual DevHub PR #195 was not changed because
its interrupted review still requires human recovery. Paired qualification
against this corrected copy is therefore conditional QA, not deployment or
proof of the unmodified remote branch.

### Joint native worker qualification with DEVHUB-235

The historical conditional single-child run below is **superseded for the joint
qualification** by the versioned native worker in this repository
`tooling/qa/plp434/paired_worker_native.py`, with `tests/qa_native_fixture.py` and
`tests/test_qa_native_wave_pair.py`; DevHub #195 supplies the HTTP/PG harness.
The maintainer clarified that only promotions on the same target must wait;
independent targets remain parallel. The fixture runs two native Epics, each
with two ordered waves, through `CommandWorker`, the real DevHub command HTTP
adapter, signed plan and named recipe requests, actual PostgreSQL journal
transitions, synthetic codehost/promotion adapters and independent observers.
It exercises a lost child merge response, recovery of the original dispatch,
a shared-target busy intent and a distinct-target completion while A is still
interrupted. Every child has its exact independent target receipt, and the
cockpit reads four verified receipts against the two completed native commands.
The reproducible runner lives in DevHub and pins this public Foundry checkout. Its dedicated CI job executes both native target cases on fresh owned PostgreSQL databases, without forwarding CI/DB credentials into the isolated synthetic worker or observer.

A native named human pause is distinct from a technical QA promotion wait.
While the exact consumed named resume is still active, a scoped QA worker
with a durable unengaged busy merge intent or an armed interrupted merge
retains that already published running boundary; it never creates another
resume event or grants new dispatch authority. Local state is suspended and
the authenticated DevHub lot projects a shared-target or unresolved-proof
blocker. During recovery of an already-dispatched, exactly matched armed PR,
an unavailable codehost read, a stale open PR or a merged PR without its squash
SHA is an observation-only wait. The exact local arm and durable coordinator
dispatch must still match the original command, attempt and effect. No result,
tracker completion or worker confirmation is written from an incomplete read.
Once the distinct squash SHA is observed it is persisted before the first
DevHub status read, and the original linked child closes before worker
confirmation. A missing status or confirmation cannot erase the consumed
native boundary. Remote status and confirmation still gate completion; no
inconclusive observation grants a retry, release or change of identity. An
unconfirmed first arm and contradictory coordinates cannot use this rule. A real human
pause/cancel and the next named human gate still use the ordinary lifecycle gates. This composition is explicitly isolated QA only;
no provider/model, real codehost, production target or deployment is qualified.

The native synthetic merge adapter is per-call rather than process-global;
independent observation and the worker’s durably recorded squash result both
must agree before the DevHub gate can release a lane. The worker confirmation is
a dispatch-bound fact only, including after deadline; if contact is lost it can
reconcile the same exact PR and submit the same fact, never dispatch again.
An expired armed reservation without an independent observation is displayed as
unknown and still holds its lane. The maintainer chose audited same-service key
rotation recovery only for reservations with certain server-proven absence of
dispatch, never for armed or ambiguous reservations. A late observation reconciles an already-armed immutable fact,
never a new dispatch; the DevHub lot reports late reconciliation as partial.

### Historical conditional single-child evidence (archived, not current qualification)

23 December 2026 CET: both final paired integration runs passed the complete
DevHub named recipe test, including real native `provider.launch/resume`,
two complete synthetic Epic graphs and independent proof. A's native merge
response is lost, the coordinator's durable intent and dispatch marker survive,
a separate worker reconciles without dispatching again, and the parent
acceptance/closure completes with the exact squash-result proof. On a shared
target B remains unengaged and resumable through all invalid receipts until
exact release; A and B each dispatch once. On distinct targets the independent
DevHub lane case admits B while A remains armed. Completed replay is read-only
and delivery receipt replay uses the identical original evaluation timestamp.
The paired test uses actual native Next handlers, credentials and PostgreSQL on
a disposable copy of DevHub 315858f with the included causal correction patch
applied locally; no actual DevHub branch or production is updated. The shared
case qualifies the explicit shared-target behavior, while the independent lane
case remains separate pending clarification of PLP-434 AC2's wording.
Synthetic codehost, tracker, CI, executor and target facts are used; no actual
provider/model, merge to a real repository, activation or deployment occurred.

| Case | Outcome | Duration | Log SHA-256 |
| --- | --- | ---: | --- |
| Shared target, exact full native recovery, invalid proofs and verified release | 1/1 | 31.72 s | 9bf523dab66ac5934d18c23f6c9e6eeceb91491873b36006b61dbf4bf65f3033 |
| Distinct targets, separate lane case, exact full native recovery and receipt | 1/1 | 25.96 s | 56976ae40c62d9b8a1d61985f6f7497c7efc6a19b13fb5fa2d1fae0938ab572e |

Sources (SHA-256):
- DevHub causal fixture patch: 9979d7f76a45ffa60d7fb8960b6397bf2b3d3f1a5f7aab5aaf88df273812b0a7; patched server fixture validator: e3202d2a195c49caacde80ebc5b2dc20ba361df7fc570c4d945fc938a3e3cb5d
- `campaign_runtime.py`: bc7109ad7f51770127f602dcb0921d5c65035101f1ca8d45bffe258414895ecb
- `qa_promotion.py`: ab83e23025ee7a3ab233e82d48c6c0d88dbec9132cd3078412128d21ba9514d0
- `qa_native_fixture.py`: 5de3e9917bf2ecccf78f987abc1de2c5f2d0561f4de461f471ee624d8bbef60d
- `devhub_overlay.py`: 141265f81f87aa02aacf615cdd439a99a53197ee85871c99546ab9220a8a5cba
- `observer.py`: 76e7e60b8286baff0ac036c6c867ede29fcde4e3e7cf16f516a0901baca4e788
- `paired_worker.py`: b67f3f841a751f06e32e37ce4b30af6671995118fbe98aa30b737e30ed58081f

633 focused tests and 67 subtests passed, Ruff and diff check passed. The
disposable integration test timeout is 90 seconds to accommodate the native
child/observer matrix; no production lease, expiration or gate changed.
