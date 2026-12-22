# Delivery-proof contract prototype

The original `foundry.delivery_contract` pilot observes one existing project-native
proof after merge. It is deliberately closed to the public
repository `patobiskoto/patolabs-plugins` and GitHub's check-runs REST endpoint. It has
no CLI, hook, command execution, credential parameter, GitHub write, tracker
transition, merge, deployment, smoke trigger, rollback, or remote receipt store.

## Closed pilot contract

`github_check_runs_pilot_contract()` returns a detached copy of the only supported
`foundry-delivery-contract.v1` declaration. The project, contract version, source id,
adapter id/version, provenance, requirement id, and required fact are closed literals:

- project: `patobiskoto/patolabs-plugins`;
- source: `github_check_runs`;
- adapter/version: `github_check_runs_readonly` / `v1`;
- provenance: `github_rest_check_runs`;
- requirement/fact: `github_checks` / `check_runs_success`.

The validator requires exactly that single source and requirement. Arbitrary
identifier-shaped substitutions, including credential-shaped source, adapter, version,
or provenance strings, are rejected. Unknown fields are also rejected, so commands,
hooks, credentials, and deployment instructions cannot enter the contract. The digest
is SHA-256 over its validated canonical JSON. Project identity is a canonical lowercase
GitHub `owner/repository`, then constrained to the literal pilot repository; every
observed revision is an exact 40-character lowercase SHA.

## Concrete read-only observation

`GitHubCheckRunsAdapter` is the sole supported adapter. Its production transport sends
only this unauthenticated request, with a fixed GitHub API host and fixed headers:

```text
GET https://api.github.com/repos/patobiskoto/patolabs-plugins/commits/<sha>/check-runs?per_page=100
```

There is no URL, HTTP method, header, token, credential, or transport argument. Redirects
are not followed, and environment proxy configuration is disabled so proxy credentials
cannot be inherited. The response is size-bounded. Tests patch the module-private GET
function rather than injecting a transport into the adapter, so the production adapter
has no caller-supplied execution or observation seam. Provider payloads, names, URLs,
messages, and errors are never copied into a proof or receipt.

The adapter checks every returned `head_sha` against the requested SHA and maps only the
following closed cases:

- at least one completed `success`, no failure, and optional `neutral`/`skipped` gives
  `success`;
- any known non-completed run gives `pending`;
- an empty response, or only `neutral`/`skipped`, gives `missing-proof`;
- a known failing conclusion gives `failed-proof` when no run is pending;
- a returned different valid `head_sha` gives `wrong-sha`;
- malformed, partial, oversized, invalid-JSON, or future provider shapes give
  `unsupported-schema`;
- HTTP, network, timeout, or fixed-source availability failures give `inaccessible`.

Every returned run is validated before a valid-but-different SHA is classified, so a
malformed or future run always yields `unsupported-schema` regardless of provider row
order. Excessively nested JSON is likewise treated as an unsupported source shape.

This check-runs observation is not the CI merge gate. In particular, it does not read
the legacy commit-status API and cannot satisfy, bypass, weaken, or retroactively
change the two-source CI semantics of FOUNDRY-ADR-0002. It proves only what this one
declared source reported for the exact SHA.

## Canonical generation and journal

`delivery_receipt_from_adapter`, `claude_delivery_receipt`, and
`codex_delivery_receipt` accept only the closed contract, exact SHA, and concrete
adapter. They do not accept a receipt identifier, project/source overrides,
caller-built observations, or an observation timestamp. After the adapter read, the
shared core generates an opaque `receipt_<32 lowercase hex>` identifier, captures
canonical UTC time internally (`YYYY-MM-DDTHH:MM:SSZ`), and derives the receipt. Tests
replace only the private randomness and clock. Claude and Codex therefore use the same
canonical core; only their generated receipt identifiers and independently captured
timestamps may differ.

`DeliveryReceiptJournal.append(...)` likewise accepts no receipt mapping. Its public
path performs a fresh adapter observation, derives the receipt, validates it against
the exact pilot contract and closed receipt schema, then appends it once to a bounded
local JSONL file. Every existing row is revalidated before an append and on every
read; an unsupported field, identity, digest, vocabulary value, provenance shape, or
verdict/outcome combination fails closed. Returned values are detached copies.
When the concrete source was reached but returned no proving run or an unsupported
shape, the receipt retains the adapter's fixed declared provenance; a wholly absent or
invalid proof may omit it, while a provenance mismatch must omit the untrusted value.
Appending also refuses a pre-existing non-empty journal whose final record lacks its
newline delimiter, leaving the file unchanged instead of concatenating JSON objects.

The journal is local append-only behavior, not signed or remote durable storage. An
actor that can replace the file with another fully schema-valid row is outside the
prototype's trust boundary; the receipt makes no cryptographic authenticity claim.
Filesystem protection remains the operator's responsibility.

The receipt binds the literal project, requested SHA, contract schema/version/digest,
adapter/version, source/provenance, internally captured observation time, and closed
outcome. A required null/absent fact yields `unavailable`, never true or false. The
prototype remains distinct from merge, tracker `done`, routing, model calls, and every
delivery authority governed by FOUNDRY-ADR-0011, FOUNDRY-ADR-0002,
FOUNDRY-ADR-0005, and FOUNDRY-ADR-0008.

## Native delivery evidence evaluator

The native schema is separate from the closed check-runs pilot.
`delivery_contract.validate_native_delivery_contract()` accepts a project, exact
target and source identities, adapter version, and a bounded evidence age.
`delivery_contract._NATIVE_ADAPTERS` declares two profiles: OCI runtime evidence
requires health and smoke results; installed-build evidence requires installation and
smoke results.

`delivery_contract.observe_native_delivery()` combines this declaration with a
ticket list, commit, immutable artifact identity, verification window and normalized
observation. It does not read providers or append to the pilot journal. A wake event
cannot substitute for observations read independently from the declared trusted source.
The evaluator does not authenticate that source; the native read path owns collection
and provenance. `delivery_contract._native_outcome()` keeps stale, wrong-target,
unknown or failed checks distinct from a verified delivery. A merge without an
observation stays `merged`.

The evaluator is not connected to a CLI or a tracker state change. It does not perform
build, promotion or rollback, and does not change Done or the merge gate. Native
collection, persistence and an end-to-end live pilot are separate integration work.
