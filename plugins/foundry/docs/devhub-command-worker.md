# DevHub command worker

Foundry consumes the `devhub-foundry-command.v1` protocol through an outbound,
bounded pull worker. DevHub remains the intention store: it never calls an incoming
Foundry endpoint and never receives shell commands, paths, credentials, runtime
arguments, gate overrides, or merge primitives.

The worker uses a dedicated `DEVHUB_COMMAND_TOKEN`. Its DevHub service actor must
have only:

- `foundry:command:claim` for listing, claiming and heartbeating commands;
- `foundry:command:event` for command resolution and append-only outcomes.

Publishing previews may use a separate credential with only
`foundry:command:preview`. None of these scopes implies Tracker reads/writes,
transitions, Git, runtime, review, CI, push, PR or merge authority. Do not reuse the
broader `DEVHUB_TRACKER_TOKEN` for the worker.

Store it without placing the secret in argv or a plaintext config file:

```bash
python3 tooling/foundry_cli.py configure credential --name DEVHUB_COMMAND_TOKEN
```

Before every new or resumed effect, Foundry re-observes the exact project, Epic,
planning Version, preview/snapshot/policy digests and approval windows. It also
requires the tests, independent-review and human-test gates. Effective cost and
concurrency caps are the minimum of the approved command caps and current local
caps/budget; the routing floor may only stay equal or rise.

The claim and every heartbeat may advance only lease/projection facts. The worker
compares every approved input (IDs, digests, scope, limits, schedule and creation
identity) exactly and rejects any rewrite. A heartbeat is usable only when its lease
and heartbeat both advance and the resulting lease is still live. Proxy timeouts and
HTTP 5xx responses to POST are unknown results, resolved through the command or event
identity without repeating the mutation.

Each claimed command is journaled in a private SQLite receipt store before launch.
The DevHub command ID is the provider effect identity. After a crash or ambiguous
transport result, the worker resolves that identity first. A proven running effect
is resumed, a proven terminal effect is reported, and an unresolved effect remains
`unknown`; it is never launched a second time merely because a request timed out.
A terminal receipt can only be replayed identically or enriched with previously-null
telemetry; it cannot become running/paused again and is never passed to `resume`.

### Late terminal fact after lease expiry (FOUNDRY-103 / DEVHUB-33)

Before trying to claim an expired command, the native campaign provider checks an
existing close intent against the original Tracker closure and both durable
acceptance/primitive journals. A committed close can complete its local primitive
proof after an interruption, but this path never enters the campaign executor.
Missing or contradictory originals defer publication; F91 and issue state alone
cannot replace that proof.

The dedicated `POST /commands/:id/late-terminal-publications` contract
(`devhub-foundry-late-terminal-publication.v1`) sends the exact original closure,
attempt, old lease, next sequence and nullable economics. DevHub atomically appends
the missing extended `completed` fact and terminal reconciliation. No lease is
claimed or renewed; no child, review, merge, close, routing decision or reservation
is dispatched. Ordinary claim/event gates remain unchanged. Stable IDs and original
closure issue time permit one byte-equivalent retry after an ambiguous response.
Response command/event/Epic/digest/economics bindings are checked before success.

If the local command already had its completed outcome, it is preserved. If the
process died before that local outcome was recorded, the remote terminal fact does
not fabricate local timing, cost, or a completed coordinator run: unknown economics
remain `null`, and existing conservative host reservations are not relaxed by this
publication-only operation. This is factual reconciliation, not campaign resumption.

The opt-in loopback smoke
`tests/integration/test_real_terminal_reconciliation_smoke.py` accepts
`DEVHUB_CLOSURE_SMOKE_LATE=1` to test real 15-second lease expiry, original receipt
recovery, atomic terminal publication and exact replay through public HTTP adapters.
Both modes require an explicitly disposable open Epic, 1 through 100 terminal direct
children, and one `requested` command bound to the open Epic version. Nominal mode
leaves the flag unset and requires complete or absent AC. Late mode requires exactly
one literal unchecked marker `- [ ] smoke acceptance`, with every other AC complete;
the command binding is the Epic version before that marker is synchronized. Zero or
multiple exact markers are rejected before the acceptance mutation. Neither mode
performs cloud/PR/merge work.

## Concrete bounded runtime

`BoundedExecutionPath` asks the execution provider for its worst-case tier, cost and
concurrency before any effect. It rejects an under-floor tier or an over-cap resource
request, then commits the cost ceiling and concurrency units to one host-shared SQLite
ledger with `BEGIN IMMEDIATE`. The same transaction includes the fresh externally
observed active-concurrency and remaining-budget signals plus every local active
reservation and every settled cost not yet reflected by that observation. The command
ID/provider effect ID is the durable key; a second process cannot double-own it or
overbook a host limit between the final check and provider launch.

The concrete runtime reloads its authority after that initial reservation and hands the
exact fresh observation back to the guard before spawning the provider process. A second
`BEGIN IMMEDIATE` transaction reconciles that observation with every ledger row and the
current reservation. Any tightened external capacity or malformed ledger row refuses the
effect; aggregates never coerce or skip unreadable state or numeric values.

A terminal result settles actual cost and releases concurrency. Missing terminal cost
charges the full reserved ceiling. Non-terminal or ambiguous results retain their
allocation; process death never expires capacity by itself. After the owner TTL, only a
proven receipt for that exact non-terminal effect permits takeover. Terminal resolution
after restart settles the old reservation. Thus an unresolved crash can reduce capacity
but can never create capacity or authorize a blind retry.

The production outbound entry point now invokes the trusted campaign coordinator. It
reserves the whole effective campaign cost and available concurrency before creating
per-issue worktrees. The coordinator alone invokes the existing `issue start`,
`openpr`, structured review proof, CI gate, explicit human-test receipt, `merge`, and
FOUNDRY-83 `close-epic` primitives. A missing review or human receipt suspends the
campaign under the same effect identity; it never becomes an inferred pass.

Suspension remains a distinct, resumable Foundry ledger state with its exact bounded
reason (approved blocker, review, human gate, host, ambiguous effect, CI gate, budget
or policy). DevHub receives only its existing non-terminal `paused` projection; no
Foundry-only status is added to DevHub's closed command schema. A later scan may only
resume the same proven command effect and must still satisfy the local reason's exact
recovery or human-authorization gate. Neither journal contains a prompt, command,
path, provider payload, credential or raw failure.

DevHub v1 has no human resume request. Consequently, a human-confirmed pause stays
paused: Foundry does not infer a restart. For a locally authorized recovery, Foundry
first revalidates the same effect without crossing an effect boundary, then projects
its proven `running` fact. Only a later scan, after DevHub has recorded that fact,
continues the effect. An unchanged paused result is not appended again because
`paused -> paused` is not a DevHub transition. If the proof is missing, ambiguous or
rejected, both ledgers remain paused.

For a paused review, CI or human gate, this revalidation is limited to the exact
durable gate identity: it may re-read its proof or status and record a completed
receipt, but cannot start a child, dispatch a merge or infer a human approval. A human
may explicitly renew an expired gate only for the same campaign binding, PR head,
review and CI digests; both approval receipts remain journaled. Conversely, a merge
already engaged at its irreversible boundary is reconciled from its exact PR receipt
before current approval/host facts are consulted. This can confirm a pause or cancel,
but can never dispatch another merge.

Blocker IDs approved in the preview remain immutable and visible. Before each
observation, including this first-phase recovery, Foundry re-reads every exact blocker
from the active tracker and records its state plus a tracker freshness coordinate.
Only `done` or `dropped` with an `updated` timestamp or version is resolution proof;
unknown, reopened, malformed or stale facts keep the campaign suspended before any
child effect.

After a human has tested the exact PR head, the operator records the bounded gate
against that campaign, issue, attempt, completed review and green CI receipts:

```bash
python3 tooling/foundry_cli.py campaign-gate command-123 DEVHUB-21 \
  --attempt 1 --actor operator-1 --valid-seconds 3600 \
  --state-dir /absolute/private/command-worker/DEVHUB/campaign-runtime
```

The command refuses missing or mismatched review/CI/head coordinates and only emits
their digest-bound receipt. It is the explicit human continuation required before
the trusted coordinator may revalidate every gate and invoke `merge`; there is no
automatic human approval or ungated merge.

An implementation that explicitly returns `blocked` remains suspended under its
settled work identity. After resolving the blocker, an operator may authorize exactly
one distinct next attempt by binding the existing `manual_retry_approved` signal to
that campaign, issue, attempt and blocked proof:

```bash
python3 tooling/foundry_cli.py campaign-retry command-123 DEVHUB-21 \
  --attempt 1 --actor operator-1 \
  --state-dir /absolute/private/command-worker/DEVHUB/campaign-runtime
```

The command refuses a non-blocked, ambiguous, already-engaged or mismatched effect.
Without this append-only local authorization, repeated outbound scans only observe the
same blocker and never launch another implementation identity.

A separate authorization exists exclusively for the first `review` receipt whose
status is `blocked`. It cannot authorize an implementation blocker, a waiting review,
or a later `review_blocking_after_fix` signal:

```bash
python3 tooling/foundry_cli.py campaign-review-remediation command-123 DEVHUB-21 \
  --attempt 1 --actor operator-1 --valid-seconds 3600 \
  --state-dir /absolute/private/command-worker/DEVHUB/campaign-runtime \
  --root /absolute/project/repository
```

The command derives the exact review effect, blocked proof, campaign binding and
current implementation tier from `campaign.sqlite3`; none of the PR HEAD, base, diff
or proof coordinates can be supplied by the operator. Before its local transaction can
insert the grant or resume the campaign, the trusted primitive independently re-reads
the one current open PR, its branch HEAD, base SHA, exact binary diff, issue AC and
canonical blocked review proof. Those facts must reproduce both the exact
`primitive-receipts.sqlite3` row (including PR number, HEAD and base) and the exact
campaign effect. A changed HEAD, diff, base, PR identity/state, missing or changed
proof, ambiguous provider response, or mismatched role/effect fails closed with no
authorization insert and no campaign transition.

The campaign ledger stays write-locked across that bounded authoritative read and the
local compare-and-set. Two consecutive authoritative observations must reproduce the
same stored coordinates: a concurrent local effect update cannot race the grant, and
a provider change observed during the bounded read fails closed. The TTL must be
between 60 and 86400 seconds and must fit inside the campaign approval window. An
identical, unexpired replay performs the same fresh revalidation and returns the same
authorization; changed, expired, already-remediated or cross-effect coordinates fail
closed.

This command records only the content-free authorization and changes the campaign from
`suspended` to `running` in one local transaction. It launches no implementation,
provider call, PR, review, CI, human gate or merge. A later normal command-worker scan
consumes the one-shot receipt and, through the unchanged pipeline, may create attempt
`N+1` at the same or a higher tier. Any review that blocks after that correction uses
the existing `review_blocking_after_fix` policy and receives no implicit authorization.
The F89R2 AC7 operational qualification remains explicitly deferred until this change
has merged and the resulting plugin has been installed; this local command and its
tests do not attest a real campaign execution.

Claude Code is used only for one bounded implementation proposal at a time because its
`--max-budget-usd` flag enforces the attempt ceiling in the host. That child runs with
`Read,Edit,Write,Grep,Glob` only, with safe mode, no shell, plugin, MCP server, session
persistence or Foundry configuration. Its environment is rebuilt from the fixed,
non-secret allow-list `HOME`, `LANG`, `LC_ALL`, `PATH` and `TMPDIR`, plus the fixed
isolation marker. No other ambient variable is inherited, including unknown future
code-host, tracker, DevHub or provider credentials. It cannot start an issue, open or
merge a PR, approve a gate, or close the parent.

The host reservation ledger lives once under
`command-worker/host-reservations.sqlite3`, shared by every project worker; project
receipts, primitive receipts, implementation proposal digests and campaign ledgers
remain isolated in their project subdirectories.

The runtime re-reads a short-lived local authority document named
`<command-id>.json`. That document has contract `foundry-command-authority.v3`; it
contains the exact command references, the full approved preview plan, identifiable
approval state/window, digest-bound policy, host availability, fresh local limits and
an explicit `provider_invocation_ceiling_cents` distinct from the aggregate campaign
budget. Foundry recomputes the preview and policy digests and refuses stale, revoked,
expired or unavailable observations. A v2 or missing-cap authority is recognized only
to suspend before effects; Foundry never derives the missing ceiling from the campaign
budget. No DevHub-supplied command, path, model or runtime flag exists.

Run one bounded outbound scan with explicit local paths:

```bash
python3 tooling/foundry_cli.py command-worker DEVHUB \
  --worker-id foundry-worker-1 \
  --root /absolute/trusted/project/root \
  --authority-dir /absolute/private/authority-snapshots
```

The spawned implementation process inherits only the fixed environment allow-list;
it does not inherit `DEVHUB_COMMAND_TOKEN`, any known provider token, or any
unrecognized ambient credential. Only the pull worker can claim/heartbeat and append
command events. The outer campaign identity is atomically journaled before any child
effect, and every trusted primitive or proposal is journaled under deterministic
campaign/issue/attempt/work coordinates.

## Réveiller une seule commande après recette

Sur le poste authentifié du développeur (AGENTS.md R6), après le reçu explicite
de `campaign-gate`, la planification locale peut lancer :

```bash
python3 tooling/foundry_cli.py command-worker DEVHUB \
  --worker-id foundry-worker-1 \
  --root /absolute/trusted/project/root \
  --authority-dir /absolute/private/authority-snapshots \
  --resume-command command-123
```

L’option est un indice de réveil, pas une approbation. `CommandWorker.resume_command`
ne choisit ni la commande par défaut, ni un ticket, ni une branche : il exige l’ID
exact du projet et le reçu local `effect-proven` lié à son empreinte approuvée.
Le worker réutilise `CommandWorker._execute` et les garde-fous du fournisseur ; ni
le corps d’un signal, ni une projection étrangère, ni la seule présence d’un
identifiant ne peuvent enregistrer une validation humaine. La recette reste liée
aux preuves de revue et CI et au HEAD courant (`FoundryPrimitiveRunner.human_gate`,
`FoundryPrimitiveRunner.merge_issue`).

Le réveil fait au plus deux passes pour cet effet : une passe sur `paused`, qui peut
publier le fait `running`, puis une seconde seulement si un nouveau GET confirme
`running` sur la même commande. Timeout du readback, pause, résultat ambigu ou bail
tenu par un autre worker n’autorisent pas une seconde passe. Un rejeu terminal
observe seulement la clôture. Sans l’option, le scan borné intact
(`CommandWorker.run_once`) reste le filet en cas de perte du signal.

La sortie JSON ciblée comporte `wake_started_at`, `wake_observed_at` (millisecondes
UTC) et `outcomes` (`command_runtime.main`). Le délai de reprise se mesure entre
l’événement du reçu humain et le fait `running` du journal DevHub ; ne pas mesurer
le délai à partir de la seule fin du processus, qui peut inclure la CI ou d’autres
étapes. La commande ne fournit ni service de notification ni hôte permanent. Si
le Mac est indisponible, la preuve et la commande restent en attente jusqu’au
retour du worker qualifié, ou d’un autre hôte explicitement qualifié pour cet
exécuteur ; un objectif de deux minutes hors CI doit être validé sur ce dernier
trajet, pas déduit du test local.

Essai synthétique de l’entrée de commande et du redémarrage du worker :
`tests/test_devhub_command_worker.py::test_command_worker_cli_wake_uses_unchanged_ledger_and_timestamps`
et `::test_targeted_wake_after_restart_confirms_running_before_next_effect`.
Aucun runner réel ni déploiement n’est invoqué par ces essais.

### Recette DevHub nominative (opt-in)

La reprise DevHub nominative exige soit `foundry-command-authority.v4`, soit un
snapshot hôte v3 déjà valide enrichi en mémoire via le sidecar DevHub canonique
actif ; aucun fichier v4 n'est fabriqué ni réécrit. Les deux digests (aperçu
natif et sidecar) sont recoupés et le sidecar doit porter la carte approuvée
`recipe_testers` explicite `human:<uuid>` pour chaque ticket. Sans cette
autorité, aucune reprise nominative ni recours au gate local. Le workflow local et les plans antérieurs
ne changent pas. Le mode natif immuable est relu avant le bail, indépendamment
de la validité courante du sidecar. Un worker ancien ne peut pas acquérir ou
étendre un bail nommé. Un mode inconnu, ou un v3 que le sidecar actif ne
permet pas d'enrichir, bloque avant le bail. Une ancienne identité collective ne permet aucune conversion. Le choix ou la confirmation du destinataire doit
être visible avant approbation ; le worker ne choisit jamais le testeur.

Sous bail courant, le worker peut publier une demande pour l'unique gate
humain en attente, après vérification indépendante des preuves de revue et CI
de la PR exacte, du HEAD et de l'ancien effet suspendu. L'affectation
authentifiée scoped DevHub doit confirmer les coordonnées déjà approuvées,
notamment la version de commande et la séquence de pause. La publication ne
constitue pas une approbation. Un signal ne transporte ni verdict ni acteur
et peut être perdu : le scan borné reste valable. Une lecture séparée de la
demande et du reçu canonique, sous le même bail et avec revalidation des
preuves, est exigée pour reconnaître running, consommer le gate ou fusionner.
Le reçu n'est jamais importé dans le registre d'approbations locales V1.

Le fonctionnement nécessite le contrat et l'activation DevHub correspondants,
un aperçu v4 nominatif réellement approuvé et des preuves de test du parcours.
Les tests QA jetables utilisent une composition aval inerte ; ne pas assimiler
ces résultats à l'activation ou à une recette de production.

Ordre de déploiement : publier d'abord un DevHub compatible avec la lecture
du mode et conserver le flag nominatif à OFF. Vérifier qu'une commande
historique est toujours `local-v1` et qu'un mode inconnu ou un ancien DevHub
qui répond 404 bloque les nouveaux workers (sans fallback). Publier ensuite
Foundry. N'activer le mode V2 qu'après validation explicite du parcours,
y compris rejet de claim, heartbeat et écriture par un runtime ancien.

For named V2 merges, the CI approval digest uses `foundry-named-ci.v1`.
It binds the native Check Run and legacy Commit Status identities and states
observed by the merge gate, grouped by source and sorted by provider ID.
Missing native identity evidence cannot authorize a named merge. Before dispatch
the native gate observes those same sources again; different identities are a
different proof even when both verdicts are green. The named human gate rechecks
those proofs, PR coordinates and the receipt’s exact issue version after receipt
lookup. The review proof and version come from the same native issue read
(`campaign_runtime.py::_review_observation`). The targeted wake uses that same
check before returning consent provenance; the merge child independently compares
the version with its final tracker read (`issue.py::merge`). It retains the verified
receipt deadline and checks wall and monotonic time immediately before writing
and before committing the local receipt (`campaign_runtime.py::human_gate`,
`CampaignEffectStore.record`). This does not make remote revocation and local
SQLite commit atomic. After the authorization callback
the worker re-reads the exact PR URL, HEAD, base and state before the write.
GitHub's expected-SHA merge request is atomic for HEAD only: GitHub does not expose
an expected-base CAS parameter, so a change after the final read is inherently not
covered by that separate check. Local V1 digests and approval paths are unchanged.

The parent hands the named merge subprocess the immutable receipt
`issue_version` and the earliest verified expiry
of the host observation, native preview, local approval, named plan, immutable
recipe receipt and active lease bounds, plus a monotonic bound, over its
private one-shot socket. The child compares that version with its final tracker
read even if the body and HEAD are unchanged (`issue.py::merge`). It checks
both clocks immediately after the final
PR read and will not request a merge if either deadline has elapsed or is unknown.
Only an explicit pre-write refusal from that same inherited peer may move the
exact in-flight intent back to a safe pre-dispatch state in the durable ledger.
Restart can revalidate that same intent; no success or continued authorization
is inferred. A missing report, crash before the durable transition or any
uncertain codehost response retains the dispatch marker for observation only.
This bounds the local decision to send the request; it cannot make revocation,
GitHub base changes, or GitHub processing atomic across services.

A named human-gate pause emits native event provenance for the child issue
and the already persisted command attempt, with empty receipt slots. It reads
the exact waiting proof in both local journals
(`campaign_runtime.py::_named_waiting_checkpoint`); a missing or ambiguous
checkpoint cannot supply that provenance, and a candidate request is not its
source. Generic and V1 pauses do not add named provenance.

The scoped service publication and reads of named requests/receipts send
`X-DevHub-Recipe-Lease` with the exact current opaque lease identifier. It is not
a bearer credential and does not replace the independently authenticated scoped
service. V1, mode, sidecar and assignment reads do not send this header.
If DevHub has already projected a new pause generation, a receipt from the
old sequence is not reusable. The case is safely resumable only after fresh
canonical verification for the exact current candidate and pause.

Clock bounds for named decisions are sampled before and after authority reads;
the earliest wall-derived monotonic deadline wins, and an observed clock
rewind refuses dispatch. Resume proof retains command, attempt, issue, exact
lease and pause sequence plus the earliest verified expiry. After re-reading
project authority, Foundry checks the same proof under the lease lock and
again at transport dispatch for the `running` event. In case of expiry or
drift, it emits no event and preserves the exact waiting journal; DevHub
independently checks the current receipt when accepting an event.

## Host authority producer (PLP-433)

`authority_producer.py::AuthorityProducer` is an opt-in library, not a running
host service. A trusted caller supplies independent canonical, availability,
capacity, quota, budget and policy adapters (`SENSOR_FIELDS`) plus the current
HEAD reader. Source identifiers pin the configured adapter names; a string is
not proof that an adapter is independent or operationally qualified. An unknown
or mismatched adapter, unavailable host, or revoked approval aborts publication.

`authority_producer.py::_bounded_read` runs trusted, fork-safe, read-only adapters
in disposable child processes under a separate watchdog; callbacks must not start
background work. `ADAPTER_TIMEOUT_SECONDS` sets a two-second deadline per read batch,
including HEAD and clock reads; the watchdog kills and reaps a stalled adapter
independently of adapter cooperation, including after worker death. Only JSON
observations reach the parent, which alone publishes snapshots. A failed refresh
returns a command-level revalidation refusal so `CommandWorker.run_once` can
continue scanning other commands (`RefreshingAuthoritySource.load`). Per-command
nonblocking locks reject concurrent refreshes of the same command while allowing
other commands to progress (`AuthorityProducer._locked_snapshot`). Fixed staging
and pending paths are cleaned on exceptions or the next refresh after a crash
(`AuthorityProducer._locked_snapshot`, `AuthorityProducer._publish`). Lock files
remain as stable coordination inodes; the adapter processes inherit no producer
lock or directory descriptor (`_bounded_read`). The watchdog freezes inherited
Python cyclic objects in its disposable child before closing inherited OS
descriptors. Otherwise a stale inherited socket finalizer could close a new
adapter socket that reused the same descriptor number (EBADF). Even explicit
collection in the adapter does not collect the frozen inherited cycles; the
worker's garbage collector and the watchdog deadline remain unchanged.

For an already claimed command, trusted code can use
`command_runtime.py::LiveRecipeAuthoritySource.for_claimed_producer`. Its
`RefreshingAuthoritySource.load` first invalidates any old positive and requires
a new publication; there is no fallback to cached authority. The snapshot binds
the command, active lease and independently supplied HEAD, and expires no later
than the lease, preview, approval or any input observation. The reader ties
validation to the file descriptor and checks the named generation before
returning (`FileAuthoritySource.load`). A simultaneous external revocation
after that final read is not atomic with a remote write. Named V2 still uses
the existing live DevHub sidecar and exact receipt checks; this source creates
no approval or effect authorization.

`command_runtime.py::main` does not instantiate the producer or select host
adapters. Its normal file-source and V1 path are unchanged. `CommandWorker.run_once`
is a bounded scan, not a scheduled or permanent runner. Disposable tests exercise
process recovery and invalidation with synthetic adapter inputs
(`tests/test_authority_producer.py`). The paired native HTTP and disposable
PostgreSQL receipts are in [PLP-433 qualification](qualification/plp-433-native-qa.md);
neither demonstrates an unattended operating host or a real quota observation. No qualified host availability or pre-effect quota
source is configured here.

Rollout remains separate from qualification: first DevHub compatible with named
mode and V2 OFF, then Foundry without producer activation. Commissioning remains
blocked until independently obtained host availability, capacity, quota, budget
and canonical authority are demonstrated on the actual operating host, and
activation is explicitly approved. Do not rely on a process listing or fixture
values as a substitute.

The injected refreshing reader consumes only the exact published generation:
the producer captures directory identity/private metadata and the fresh file
inode, metadata and byte digest under the publication lock after rename and
fsync. The reader matches those coordinates to its own open descriptors and
actual bytes, not a separately resolved pathname, before accepting the
observation. Before and after rename, the configured path must still identify
the locked directory. The refreshing reader also compares its initially pinned
directory with the current configured path at initial and final generation
checks, including after the last live DevHub read. The final file observation
uses the configured filename itself, rather than a descriptor that might
outlive a parent alias change between filesystem checks. Any post-rename
metadata/stat failure revokes only the publication under the held directory
descriptor. One private in-memory wall/monotonic projection
(`authority_producer.py::_AuthorityClock`) starts before the first source
observation and spans staging validation, temporary-file fsync, rename,
directory fsync and the final filename witness. Each raw wall sample is
anchored before its callback and can only tighten that projection. The
producer samples fresh bounded clock and HEAD after rename and fsync; neither
a clock rollback nor a slow observation can extend the original validity bound.
The refreshing reader retains the same projection across the exact file read
and all live DevHub reads (`RefreshingAuthoritySource.load`,
`FileAuthoritySource.load`, `LiveRecipeAuthoritySource.load`). The named V2
plan's potentially shorter expiry uses that same projection, including the
time spent waiting for the mode and plan responses; the final generation
witness still checks the exact configured name and HEAD. The independent
second named-plan read by the native campaign provider retains the projection
through the plan check and pending binding or resume decision
(`campaign_runtime.py::_verified_recipe_plan`, `_recipe_clock_deadline`).
When that decision subsequently refreshes the pending binding, the earlier
lifetime still bounds the result but its deliberately superseded snapshot
is not reused as the fresh observation. The private in-process
`AuthorityDeadline` carries both the civil expiry and its monotonic bound from
the producer into each `BoundPending` read. Both reads, the receipt/lease,
runner's final native proof observation, earlier plan and independent host
observation can only shorten the witness. Restricting to an earlier civil expiry
also subtracts the difference from the monotonic deadline; it never creates
fresh lifetime by sampling a rolled-back wall clock. `RecipeResumeAuthority`
requires the full witness; the worker intersects it with its own samples and
checks it at the final `running` request dispatch callback. A stale or missing
witness cannot emit that event. This private witness is not persisted, included
in HTTP payloads or used in the V1 local recipe contract. A changed binding,
HEAD or expired authority revokes the publication when detected by the producer
and refuses the refresh at the reader. A detected parent path
change or same-content file replacement refuses the refresh; standalone
historical readers retain their original contract.
Staging creation, file read/validation and cleanup use only directory
descriptors anchored to the command lock; a parent alias change during
validation cannot redirect a temporary write/deletion to a different lock
holder. Staging validation borrows an open descriptor and never returns
an authority that outlives that descriptor.

For a produced snapshot composed with live DevHub recipe mode/plan, the final
HEAD, inode/generation and expiry witness belongs to the original local read.
It executes after the last DevHub response, also bounding the shorter approved
recipe-plan lifetime. Replacement, disappearance, HEAD drift or expiry fails
closed; no second publication is used to mask the change. The same final
witness also enforces owner-private directory and file metadata. Produced
snapshots require a current quota-bearing authority contract and distinct
source provenance; standalone legacy V1 handling is unaffected. The watchdog
closes unrelated inherited descriptors before the adapter fork, preserving only
its own control pipes and command lock. Owned handles occupying descriptor
numbers 0–2 are relocated; the child gets private null streams instead of
retaining parent descriptor numbers that may belong to another command.
Adapters open their trusted read-only sources themselves; inherited open handles
are not supported. Descriptor isolation failure refuses the refresh. Admission is
serialized in the parent and counts pending/live watchdog slots plus quarantined
unreaped watchdogs, with capacity reserved before fork; a timed-out watchdog
remains counted until reaped. The default total cap is 16. The admission lock
is never held across a fork or a wait. This is a conservative process-local
bound, not a production concurrency or quota authority.
