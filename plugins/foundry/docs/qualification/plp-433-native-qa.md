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

## G3: independent Linux VM cold boot (22 December 2026)

The preceding container-only evidence is historical and does not qualify G3.
Following the bounded watchdog, crash-debris permissions and final clock/HEAD
corrections, two new receipts (`plp-433-native-vm-missing.json` and
`plp-433-native-vm-revoked.json`) were obtained against the exact merged DevHub
revision `50a82a3b1d7787ddb5e3705ec0d4e059554ada28`, with an independent Ubuntu
Linux ARM64 QEMU VM and an unchanged private overlay disk. Both receipts bind
the exact G3 Foundry producer/runtime/worker bytes and the same private harness
files. DevHub/Next/PostgreSQL and the test browser remained outside the VM.
Only a fixed-destination guest forwarding to the disposable loopback HTTP port
was permitted; no real provider, model, merge, or deployment ran.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,828 | 12,675 | 12,447 | 0 | 1 |
| Revoked approval | 41,775 | 12,660 | 12,591 | 0 | 1 |

In each case the reviewer can trace the original boot UUID, QEMU process exit,
QMP and SSH unreachability, offline consent, unchanged VM disk inode, natural
lease expiry with a stale projection, different Linux boot UUID and the new
systemd invocation reporting exit zero. The recovery service was installed and
armed *before* shutdown; the controller only booted the VM and read its report,
never started the recovery worker over SSH. The next native event retains the
same command, issue and attempt, uses a new lease and next sequence exactly once,
and leaves effect-receipt slots empty. The user-facing recipe survived reload
while the VM was powered off. The still-fresh rejected authority snapshot was
removed and no event was appended. Both refusals were tested before shutdown.

The timing uses authoritative host/DevHub timestamps. `worker_started_at_ms` is
legacy naming for the controller's recovery dispatch request, not observed
worker availability; `host_lifecycle.replacement_completed.recovery_requested_at_ms`
records the actual controller invocation immediately before boot. Guest wall-clock
values may differ from the host, so the G3 structural tests do not compare
independent clocks as though synchronized. The VM host is truly independent of
the Mac kernel, but this is explicitly a synthetic QA host, not certification
of the Mac/NAS production worker, quota source, launcher, or production target.
No activation is claimed. The initial benchmark and the failed harness trials
(transport reconnect, non-durable fixture configuration, stale fixture archive)
were not reused as passing receipts; the static harness preparation was made
durable before the measured power cut. The product worker's persistence was not
flushed artificially after that cut. The actual native flow supplies the proof.

## G4: final generation witness across the live DevHub read

Review of G3 accepted the independent host recovery and producer criteria,
but identified a composition gap: a live recipe-mode or plan read could outlive
an otherwise valid local snapshot. G4 carries a private in-memory witness for
that *same* produced generation and rechecks the HEAD, generation and applicable
clock deadline after the last DevHub call, including the approved plan's
shorter lifetime. No second publish or transport call occurs after the witness;
a disappearance, replacement or expiration is a typed revalidation refusal.
The existing V1/legacy path and named-recipe checks are retained. The nine new
regressions exercise HEAD drift, unlink, same-bytes replacement, expiry during
both mode and plan reads, and expiry of the shorter plan at the final witness.

The exact corrected runtime was requalified with the same DevHub merged
revision `50a82a3b1d7787ddb5e3705ec0d4e059554ada28` and same isolated VM harness.
The two G4 receipts, `plp-433-native-vm-g4-missing.json` and
`plp-433-native-vm-g4-revoked.json`, independently bind the new runtime hash;
the G3 receipts remain historical. Both passed actual QEMU shutdown and
unreachability, offline consent, natural old lease expiry, same disk and distinct
kernel boot ID, automatic systemd recovery, zero append on refusal, exactly one
native running event on the new lease and no campaign effect/provider execution.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,042 | 11,912 | 11,828 | 0 | 1 |
| Revoked approval | 41,657 | 12,559 | 12,371 | 0 | 1 |

As for G3, the fixture cannot certify real provider quota, deployment, or a
permanent production worker. No activation or deployment occurred.

## G5: producer/reader parity and final private-generation validation

The G4 independent review accepted the live DevHub generation check and the
independent VM recovery. It identified two remaining reader parity gaps: the
last directory descriptor check did not revalidate owner-private permissions;
and a produced envelope could contain the historical standalone authority
contract without the per-invocation quota ceiling. G5 checks the final directory
owner and `0700` mode, the regular single-link file owner and `0600` mode, and
rejects a historical body inside a produced envelope. The standalone legacy
file path remains compatible. Produced source provenance identities must also
be distinct at the read boundary, as they already are at publication. Tests
cover loss of directory privacy during the last V1/V2 transport read and
legacy/duplicate-provenance envelope refusals.

The exact G5 producer and runtime were requalified with the same DevHub merged
revision `50a82a3b1d7787ddb5e3705ec0d4e059554ada28` and isolated VM harness.
`plp-433-native-vm-g5-missing.json` and `plp-433-native-vm-g5-revoked.json`
bind the revised producer and runtime SHA-256 values. The previous generations
are retained as historical evidence, not relabelled. Both cases again prove
actual QEMU shutdown and SSH/QMP unreachability, offline consent, natural old
lease expiry, distinct guest boot ID and same disk, automatic systemd recovery,
zero appends on refusal, exactly one native running event on the replacement
lease and no campaign effect/provider execution.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,194 | 12,090 | 11,934 | 0 | 1 |
| Revoked approval | 41,923 | 12,794 | 12,695 | 0 | 1 |

As before, these disposable fixtures do not qualify real production host
availability, provider quota, activation or deployment. No real effect was
executed.

## G6: fork descriptor isolation between concurrent commands

G5 review accepted the named recipe and independent VM recovery but identified
an inherited-file-descriptor issue: a watchdog fork in a concurrent refresh
could retain a different command's lock. G6 enumerates and closes unrelated
inherited descriptors before creating the adapter; only intended diagnostic
stdio, its own result/handshake writers and its own retained lock survive that
boundary. The adapter closes its copy of the retained watchdog lock. Failure to
enumerate or safely close descriptors prevents adapter execution. The regression
runs two lock holders in the same process, proving the unrelated command's lock
is acquirable after its parent closes it while the watchdog actually retains
its own lock until adapter exit. A separate refusal test proves that failed
enumeration never reaches the adapter. Existing crash/hang tests use newly
opened file markers rather than inherited adapter IPC. Python's warning about
forks from multithreaded processes is retained; watchdog waits remain bounded.

The exact G6 producer and runtime were requalified with the same DevHub merged
revision `50a82a3b1d7787ddb5e3705ec0d4e059554ada28` and isolated VM harness.
`plp-433-native-vm-g6-missing.json` and `plp-433-native-vm-g6-revoked.json`
bind the revised producer/runtime SHA-256 values. Prior generations remain
historical. Both cases again prove actual QEMU shutdown and SSH/QMP
unreachability, offline consent, natural old lease expiry, distinct guest boot
ID and same disk, automatic systemd recovery, zero append on refusal, exactly
one running event on the replacement lease and no campaign/provider effect.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,588 | 12,499 | 12,285 | 0 | 1 |
| Revoked approval | 41,582 | 12,426 | 12,351 | 0 | 1 |

No real production host, quota source, launcher, activation or deployment is
qualified by these fixtures.

## G7: exclusive diagnostic descriptors and atomic watchdog admission

G6's independent review accepted named consent/recovery and the two VM cases,
but identified two concurrency defects: a closed standard stream can be reused
for a different command lock, and the previous quarantine bound was checked
before concurrently admitted watchdogs became visible. G7 retains only the
watchdog's own control writers and command lock, relocates any owned low-numbered
handle and installs private null streams. The owner process reserves a slot
under a mutex before any fork; active/pending slots plus unreaped quarantined
watchdogs cannot exceed the cap, and quarantine is recorded before releasing
an active slot. The lock is not held across fork or wait. Three regressions
exercise descriptors 0, 1 and 2 as another command's lock; a fourth runs
concurrent live watchdogs at capacity, observes their quarantine, verifies no
third dispatch and verifies admission after nonblocking reap. The existing
Python multithreaded fork warning remains visible.

The exact G7 producer SHA-256 `4dd0a473a862bc1c177bb9b2177385c3b90b3ee3834472a348253237b23357ad`
and unchanged runtime were requalified against DevHub merged revision
`50a82a3b1d7787ddb5e3705ec0d4e059554ada28`. The two G7 JSON receipts bind
these hashes, retaining older generations as historical. Both prove actual
QEMU shutdown, absence of SSH and QMP, acceptance persisted while the VM was
stopped, natural old lease expiry, distinct boot IDs and the same disk,
automatic systemd recovery, zero append on refusal and exactly one running
native event under the replacement lease, without real effect or provider call.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,655 | 12,556 | 12,409 | 0 | 1 |
| Revoked approval | 41,611 | 12,535 | 12,337 | 0 | 1 |

These synthetic sources do not qualify production host, provider quota,
installation, activation or deployment.

## G8: bind the refresh read to its exact publication

G7 independent review accepted named consent/recovery and the two VM cases,
but identified a path identity gap: a changed parent alias could make the
producer publish in a different directory while the cached resolved reader
still read a previous valid file. The refresh now uses the directory and
published file generation, including the SHA-256 of the bytes actually
encoded for publication, captured under the producer lock after rename and
fsync. The new file must match the pending descriptor's inode and private
metadata. The reader matches its own open descriptors and bytes to this
witness before validating authority; the existing final generation witness
still runs after the last live DevHub read. Standalone historical readers
keep their original contract. Tests reproduce a moved parent alias with a
still-valid old snapshot, replacement by identical bytes, and fail-closed
refusal before any live named transport read. No provider authority changes.

The exact G8 producer and runtime (hashes in the two new `g8` JSON receipts)
were requalified on DevHub merged revision
`50a82a3b1d7787ddb5e3705ec0d4e059554ada28`. Both cases prove actual QEMU
shutdown and absence of SSH/QMP, persisted consent while offline, natural old
lease expiry, distinct boot identities with the same disk, automatic systemd
recovery, zero refusal appends and one running native event under a new lease.
All sources are synthetic and no actual campaign or provider effect ran.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,561 | 12,466 | 12,334 | 0 | 1 |
| Revoked approval | 41,755 | 12,681 | 12,592 | 0 | 1 |

No production authority, host source, installation, activation or deployment
is qualified by these fixtures.

## G9: anchor staging to the locked directory

The independent G8 review identified that staging could still resolve a changed
parent alias during validation. G9 creates, opens, validates and removes the
staging file relative to the locked directory descriptor. Validation borrows
that exact staging descriptor rather than resolving a pathname; the existing
publication and post-live-read generation witnesses remain in force. Regressions
switch the alias during successful and refused validation, and ensure the
independently locked directory B's same-name staging file is untouched.
233 focused tests passed; the Python multithreaded fork warning remains visible.

The exact G9 producer and runtime hashes in the two new receipts were tested
against DevHub revision 50a82a3b1d7787ddb5e3705ec0d4e059554ada28.
After an interrupted fixture left its disposable disk in emergency mode, a new
isolated disk was initialized from the verified Ubuntu image; both cases below
used that same new disk throughout their respective cold-restart observations.
Both prove absent SSH/QMP, persisted consent while offline, natural expiry of
the old lease, distinct boot identities on the same disk, automatic systemd
recovery, zero refusal appends and one running event under a new lease.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,588 | 12,463 | 12,380 | 0 | 1 |
| Revoked approval | 41,696 | 12,581 | 12,477 | 0 | 1 |

All sources remain synthetic. Neither real campaign effects nor production
authority, quota, installation, activation or deployment were tested.

## G10: revalidate the configured directory

G9's independent review found a parent alias could move after staging
validation so the locked directory was no longer the configured destination.
G10 compares the configured directory to the owned descriptor immediately
before and after publication; on a failed post-rename check revokes the
publication under that same lock. The refreshing reader also compares the
initial pinned and currently configured directories on both initial and final
generation checks, including after the live DevHub read. No operation on the
other independently locked directory is added. Standalone historical readers
remain unchanged. Regressions switch the path during staging, at rename, after
publication, and before the final witness. 235 focused tests and separately
the additional rename regression passed; three Python fork warnings remain.
The previous G9 table's controller-request durations have been corrected from
the receipts (not the worker-availability timestamp).

Both G10 receipts match the exact sources and merged DevHub revision
50a82a3b1d7787ddb5e3705ec0d4e059554ada28. The real isolated QEMU Linux guest
was stopped, SSH and QMP gone, consent retained outside the guest, old lease
naturally expired, disk retained, boot identity changed, systemd recovered
automatically, zero refusal appends and exactly one running event under the
replacement lease.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,893 | 12,786 | 12,726 | 0 | 1 |
| Revoked approval | 40,935 | 11,851 | 11,664 | 0 | 1 |

All input sources and effects are synthetic. No production host, quota,
provider, rollout, deployment or campaign mutation was qualified.

## G11: final configured-name witness and complete revocation

G10's independent review found a parent alias could move after the directory
identity check but before the final descriptor-relative file stat. The final
refreshing reader witness now stats the configured filename itself and verifies
its exact generation. The producer likewise checks the configured filename
against the generation witnessed under the lock, and any post-rename
filesystem/metadata/identity failure revokes only the name in the owned locked
directory. No outside-directory mutation or historical V1 reader change.
Regressions switch the alias between directory verification and final stat,
with an identical-bytes file in B, and trigger post-rename stat/mode failure.
239 focused tests passed, with three existing Python fork warnings.

G11 receipts match the exact sources and DevHub revision
50a82a3b1d7787ddb5e3705ec0d4e059554ada28. Both prove actual QEMU guest stop,
SSH/QMP unavailable, consent persisted offline, natural expiry, same disk with
distinct boot identity, automatic systemd recovery, zero refusal appends and
exactly one running event under the replacement lease.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,079 | 11,994 | 11,790 | 0 | 1 |
| Revoked approval | 41,399 | 12,324 | 12,111 | 0 | 1 |

All input sources and effects remain synthetic. No production host, quota,
provider, rollout, deployment or campaign mutation was qualified.

## G12: post-publication freshness and HEAD

G11's independent review found a delay during rename/fsync could leave a
publication reported as successful after expiry or HEAD drift. G12 samples
bounded clock and HEAD after rename/fsync and accounts for elapsed monotonic
time through the last configured-name stat. On expiry, changed binding or
HEAD, revokes the published name under the owned lock. Five regressions
advance clock or HEAD during rename/fsync, or delay the final stat.
244 focused tests passed, with three existing Python fork warnings.

G12 ran on a freshly recreated, independently identified isolated Linux QEMU
disk after the old fixture disk failed its boot mount (failed trace retained
locally, no receipt). Each successful case used the same disk within the run,
actual shutdown, absent SSH/QMP, persisted external consent, naturally
expired old lease, changed boot identity, automatic systemd recovery, zero
refusal appends and one running event under a new lease. Exact source
hashes and merged DevHub revision 50a82a3b1d7787ddb5e3705ec0d4e059554ada28
are in the two receipts.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,438 | 12,359 | 12,182 | 0 | 1 |
| Revoked approval | 41,796 | 12,692 | 12,550 | 0 | 1 |

All input sources and effects remain synthetic; no production host, quota,
provider, rollout, deployment or campaign mutation was qualified.

## G13: continuous monotonic expiry across publication

G12's independent review found a wall-clock rollback during rename/fsync
could mask expiry if the later sample was still above the initial production
clock. G13 takes the maximum of the conservative elapsed monotonic time from
both the pre-rename and post-fsync clock samples through the final configured
filename witness. A later rolled-back sample cannot extend expiry. A
regression rolls the wall clock back during a slow fsync, while keeping it
above the initial sample; the monotonic deadline expires and the owned
publication is revoked. 245 focused tests passed, with three existing Python
fork warnings.

Both G13 receipts match the exact sources and merged DevHub
50a82a3b1d7787ddb5e3705ec0d4e059554ada28; actual QEMU shutdown and SSH/QMP
unavailability, consent persisted outside the VM, natural old lease expiry,
same disk/different boot identities, automatic systemd recovery, zero refusal
appends and one running event under the replacement lease.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,772 | 12,668 | 12,475 | 0 | 1 |
| Revoked approval | 41,475 | 12,404 | 12,185 | 0 | 1 |

All input sources and effects remain synthetic; no production host, quota,
provider, rollout, deployment or campaign mutation was qualified.

## G14-R1: continuous deadline and inherited socket finalizers

G13's review identified two residual expiry windows: a clock rollback during
publication before the final name witness, and a second named V2 live plan read
that could forget the shorter original deadline. G14-R1 carries one conservative
wall-derived monotonic projection from the first source observation across
staging, fsync, rename, final configured-name stat, refreshing-reader validation,
and both live plan reads. The earlier deadline still bounds a pending/resume
decision after a fresh binding supersedes the original generation. V1 and
historical standalone authority schemas are unchanged.

The initial G14 native attempt failed closed without a receipt. A targeted
Linux diagnostic exposed `EBADF` from closing the canonical HTTP socket after
an inherited cyclic socket became collectible and finalized the same numeric
file descriptor. A minimal real double-fork/watchdog regression reproduced the
failure on macOS and disposable Linux, and the corrected code passed on both.
The disposable watchdog child freezes inherited cyclic Python objects before
closing inherited OS descriptors, so even explicit collection cannot finalize
those stale wrappers against newly reused descriptors. The parent GC, descriptor
isolation, watchdog timeouts and deadline checks are unchanged. The initial QA
bootstrap also encountered an old guest disk boot-mount failure and a fresh guest
whose cloud-init final stage finished after the initial readiness window. Those
failed observations are retained privately, with no receipt; fresh overlays and a
90-second *initial bootstrap readiness* bound were used for the successful runs.
This does not extend an authority deadline, a lease or the cold-recovery window.

Both G14-R1 receipts use the merged DevHub revision
`50a82a3b1d7787ddb5e3705ec0d4e059554ada28` and identify the exact producer,
command runtime, campaign runtime, worker and six private harness files by
SHA-256. Each used its own fresh isolated Ubuntu Linux QEMU overlay; within each
case the original and recovery boot used the same disk. The receipt binds actual
shutdown, unavailable QMP/SSH, absence/revocation of a still-fresh snapshot,
offline consent and reload, natural expiry, changed boot identity, automatic
systemd recovery, zero refusal appends and exactly one native running event under
a fresh lease. The controller verified both VMs stopped after their receipts.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,113 | 11,993 | 11,849 | 0 | 1 |
| Revoked approval | 41,128 | 12,023 | 11,946 | 0 | 1 |

Sources: `plp-433-native-vm-g14-r1-missing.json` (SHA-256
`5f4548faa3ce9bc590715cd99a73baac7253858120ea482993ad74173ad00736`) and
`plp-433-native-vm-g14-r1-revoked.json` (SHA-256
`43d4addf5c1b1a7a48ba830b8dc699c8067b153e31455eb181fb4530d83ba67f`).
The structural regression verifies the exact receipt and source hashes,
durations and cold-boot relationships. These are synthetic inputs and an inert
provider only. No actual operating host, quota, paid model, production worker,
rollout, deployment or campaign mutation was qualified. The G13 receipts are
historical and unchanged.


## G15: named running dispatch witness and exact native QA

G14-R1's independent review found a remaining cross-layer expiry window: the
provider's internal monotonic deadline could be lost when a civil expiry alone
crossed the pending/receipt/provenance boundary. G15 retains an immutable
in-process civil/monotonic deadline and intersects all earlier witnesses at the
worker's final native `running` before-send check. Regressions exercise the real
provider's two pending reads, receipt port, native-proof runner, and worker
append callback: either pending read may see a later internal clock sample
that rolls back before the caller observes it. No event is appended if its
shorter monotonic lifetime expires before dispatch. A fresh witness still emits
one event. A shorter receipt deadline reduces the monotonic bound accordingly.
The V1 local path is unchanged. The G14-R1 receipts above remain historical;
the changed G15 source bytes were separately replayed on two fresh, isolated
Ubuntu Linux QEMU overlays against merged DevHub revision
`50a82a3b1d7787ddb5e3705ec0d4e059554ada28`. The synthetic fixture passes the
complete verified deadline to the real command worker. Each case proves the
actual QEMU shutdown, absence of SSH and QMP, natural lease expiry, named
consent persisted while the guest is offline, unchanged disk and distinct boot
identities, automatic systemd recovery, zero refusal appends and exactly one
native running event under a new lease. Both guests were stopped after their
receipts. The public receipts hash all six involved Foundry sources and six
private harness files; their structure and exact SHA-256 are tested.

| Source rejected | Consent → native running (ms, includes outage) | Old lease expiry → running (ms) | Controller recovery request → running (ms) | Events appended on refusal | New running events |
| --- | ---: | ---: | ---: | ---: | ---: |
| Missing quota | 41,466 | 12,399 | 12,278 | 0 | 1 |
| Revoked approval | 41,511 | 12,421 | 12,300 | 0 | 1 |

Sources: `plp-433-native-vm-g15-missing.json` (SHA-256
`82bc8854bfd7020215d3324ca071950683b91927f2e323d96e525abdb2a0b58b`) and
`plp-433-native-vm-g15-revoked.json` (SHA-256
`873d4af5b7d4d292c9eebca4f3627cf9a61851ca4f09f7f02f9509096fd58ab4`).
These are synthetic source adapters and an inert effect provider, not an actual
operating host, quota, paid model, production worker, rollout, deployment or
campaign mutation qualification. The private fixture and raw harness logs are
not included in the repository.
