# PLP-433 — disposable native authority and recovery qualification

Scope: the paired local QA harness ran actual HTTP and PostgreSQL against a
fresh disposable database and a real worker process, using synthetic source
adapters and an inert effect provider. The two JSON receipts in this directory
are the allowlisted SQL/HTTP observations exported before fixture teardown.
They contain only fixture-generated identities, times and digests; no private
application source, account/session credentials, host paths or production data.
The exact local harness and Foundry source bytes are identified by their SHA-256
in each receipt. The private application fixture source remains in its owner’s
workspace; these receipts do not assert that a third party can reconstruct it
from this public repository.

## Observed results

Re-executed after the final-clock/HEAD, malformed-input and partial-pipe
setup corrections. The earlier process-only receipts remain in Git history
(698067a and b5721d8); they are not reused as evidence for these bytes.
The new fixture stops an entire dedicated Linux **worker executor container**,
inspects its stopped state (exit 137), then boots another container of the
same image with the retained synthetic journal and worker entrypoint.
DevHub and PostgreSQL stay outside the executor in the disposable QA harness
to exercise offline consent. This is not a standalone virtual-machine
kernel reboot, a physical Mac/NAS shutdown, or a full-stack cold boot.
The retained QA source was built on the declared base b98fd864 with the exact
DevHub R16 product patch (SHA-256
69f00b11829dc21d17ce477a693631b8b25518ec990c42992764452786990ed7,
commit 59fad9f), plus the private test-only overlay. The receipt's
`devhub_revision` reports the detached build base, not an installed release.

| Source rejected | Receipt → running (ms, including outage) | Expiry → running (ms) | Returned worker → running (ms) | Events appended during refusal | Running events after restoration |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 31,959 | 1,126 | 1,061 | 0 | 1 |
| Revoked approval | 32,061 | 1,244 | 1,123 | 0 | 1 |

Sources: `plp-433-native-qa-missing.json` and `plp-433-native-qa-revoked.json`.
The durations use `observations.running.received_at_ms` minus the corresponding
`consent.accepted_at_ms`, `expiry.expired_at_ms` and `running.worker_started_at_ms`.
The initial lease at process stop and the final expiry observation refer to the
same lease ID; the expiry time may be extended before the final observation.
The old executor is explicitly killed with SIGKILL (container exit 137),
the still-fresh snapshot is removed before the
refusal completes, SQL event IDs before and after the refusal are equal, and the
next running row uses the same command/issue/attempt, next sequence and a new
lease. Both running rows have empty receipt slots and an inert fixture provider.
`tests/test_plp433_qa_evidence.py` checks this evidence structure, arithmetic and
relationships; it does not assert that future source revisions were qualified.

## Reproduction boundary

The owner-side disposable QA fixture uses an exact built DevHub test revision,
loopback Next server, new PostgreSQL, separately authenticated synthetic worker
and test-user session, and calls the worker normally. It starts with a native
paused command, seals the named recipe, kills the entire dedicated worker container, confirms that it is stopped, records the
receipt, tries an absent or revoked adapter before expiry, observes zero new
native events, then waits for the actual lease expiry and boots the replacement
worker container against the same SQLite receipt store. The internal Docker
network exposes only a fixed-destination relay to the loopback QA HTTP server.
The controller records the original and replacement container identities,
image identity, state, exit codes and start/stop timestamps from Docker, not
from worker declarations. For an already claimed command the
fixture composes `LiveRecipeAuthoritySource.for_claimed_producer` with synthetic
read-only independent source adapters and a direct loopback HTTP canonical read.
The committed public tests in `tests/test_authority_producer.py` exercise the
producer’s hard watchdog, parallel commands, no stale-positive fallback and
worker process recovery; the paired receipts above add the real timestamped
transport and database observations. No provider, real model turn, merge or
deployment occurs in the QA fixture. No actual operating host quota, availability,
permanent worker, or pre-effect reservation has been qualified; activation is
blocked and remains a separate decision (`docs/devhub-command-worker.md`).
