"""Concrete outbound runtime for approved DevHub command effects.

The production entry point composes the trusted campaign coordinator with Foundry's
existing issue primitives. ``ClaudeCommandEffectProvider`` remains as a compatibility
fixture for the single-process FOUNDRY-86 contract; it is no longer the production
campaign path.
"""
from __future__ import annotations

import argparse
import errno
import json
import math
import os
import re
import stat
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Protocol, Sequence

if TYPE_CHECKING:
    from foundry.authority_producer import AuthorityProducer, _AuthorityClock

from foundry import config, registry
from foundry.devhub_recipe_consent import ACTOR, RecipeConsentHttpReader, verified_recipe_plan
from foundry.campaign_coordinator import LEGACY_F89_CAMPAIGN_ID
from foundry.campaign_runtime import CampaignCommandEffectProvider
from foundry.command_worker import (
    MAX_RECEIPT_BYTES,
    RECEIPT_CONTRACT,
    REQUIRED_GATES,
    CommandWorker,
    CommandWorkerError,
    CommandRevalidationError,
    EffectReceipt,
    ExecutionAuthorization,
    ExecutionProfile,
    HostReservationStore,
    PreEffectCapacityError,
    ReceiptStore,
    RevalidationObservation,
    WorkerOutcome,
    _binding_digest,
    _canonical,
    _digest,
    CommandJournalEventTransport,
    revalidate_command,
)
from foundry.devhub_events import PassiveEventPublisher
from foundry.devhub_commands import DevHubCommand, DevHubCommandClient
from foundry.execution_receipts import (
    ATTEMPT_ID_ENV,
    RECEIPT_DIRECTORY_ENV,
    ExecutionReceiptStore,
)
from foundry.routing import LEVELS
from foundry.routing_facades import (
    _load_claude_policy, claude_effort_parameters,
    claude_headless_host_version_requirement, claude_invocation_model,
)


AUTHORITY_CONTRACT = "foundry-command-authority.v3"
RECIPE_AUTHORITY_CONTRACT = "foundry-command-authority.v4"
LEGACY_AUTHORITY_CONTRACT = "foundry-command-authority.v2"
MAX_AUTHORITY_BYTES = 64 * 1024
MAX_RUNTIME_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_OBSERVATION_AGE_MS = 5 * 60 * 1000
MAX_EXECUTION_SECONDS = 6 * 60 * 60
_ISSUE_ID = re.compile(r"^[A-Z][A-Z0-9]{1,15}-\d+$")
_IDENTIFIER = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,119}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_CLAUDE_CHILD_ENV_ALLOWLIST = (
    "HOME", "LANG", "LC_ALL", "LOGNAME", "PATH", "TMPDIR", "USER",
)


def _claude_child_environment() -> dict[str, str]:
    """Build the complete non-secret environment accepted by the Claude child."""
    environment = {
        name: os.environ[name]
        for name in _CLAUDE_CHILD_ENV_ALLOWLIST
        if name in os.environ
    }
    environment[config.RUNTIME_CONFIG_ISOLATION_ENV] = "1"
    return environment


@dataclass(frozen=True)
class RuntimeAuthority:
    observation: RevalidationObservation
    waves: tuple[tuple[str, ...], ...]
    blockers: tuple[str, ...]
    acceptance_mapping: tuple[tuple[str, str, str], ...] = ()
    recipe_testers: tuple[tuple[str, str], ...] | None = None
    recipe_plan_digest: str | None = None
    native_plan_digest: str | None = None
    # Private in-memory witness for the exact produced file read. It is not
    # stored, serialized, an authority token, or part of value equality.
    _verify_generation: Callable[[int | None], None] | None = field(default=None, compare=False, repr=False)
    _clock: _AuthorityClock | None = field(default=None, compare=False, repr=False)

    def verify_generation(self, deadline_ms: int | None = None) -> None:
        if self._verify_generation is not None:
            self._verify_generation(deadline_ms)


def _exact(value: object, keys: set[str], where: str) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise CommandWorkerError(f"autorité locale {where} invalide")
    return value


def _integer(value: object, where: str, *, minimum: int = 0, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise CommandWorkerError(f"autorité locale {where} invalide")
    return value


def _tier(value: object, where: str, *, nullable: bool = False) -> str | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or value not in LEVELS:
        raise CommandWorkerError(f"autorité locale {where} invalide")
    return value


class FileAuthoritySource:
    """Re-read one bounded, digest-bound local observation on every check."""

    def __init__(
        self, directory: str | os.PathLike | None, *, now_ms: Callable[[], int] | None = None,
        current_head: Callable[[], str] | None = None, _staging_fd: int | None = None,
        _track_configured_directory: bool = False,
    ):
        self.current_head = current_head
        self._staging_fd = _staging_fd
        if (directory is None) == (_staging_fd is None):
            raise ValueError("one authority directory identity required")
        self.directory = Path(directory).expanduser().resolve() if directory is not None else None
        self._configured_directory = (Path(directory).expanduser().absolute()
                                      if _track_configured_directory and directory is not None else None)
        if self.directory is not None and not self.directory.is_dir():
            raise ValueError("répertoire d'autorité Foundry absent")
        self.now_ms = now_ms or (lambda: int(time.time() * 1000))

    def _open_directory(self):
        if self._staging_fd is not None:
            # Producer owns the lifetime of this fd; only staging validation
            # uses it. No path resolution or path-derived fallback is allowed.
            return os.dup(self._staging_fd)
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if self._configured_directory is not None:
                pinned = os.fstat(fd)
                configured = os.stat(self._configured_directory, follow_symlinks=False)
                if ((configured.st_dev, configured.st_ino) != (pinned.st_dev, pinned.st_ino)
                        or not stat.S_ISDIR(configured.st_mode)
                        or configured.st_uid != os.getuid() or stat.S_IMODE(configured.st_mode) != 0o700):
                    raise CommandRevalidationError("published authority generation changed")
        except (OSError, CommandRevalidationError):
            os.close(fd)
            raise
        return fd

    @classmethod
    def _validate_staging(cls, directory_fd, command, *, now_ms, current_head, expected_generation, _clock=None):
        # Do not return an authority/witness whose borrowed descriptor may be
        # closed after this private staging validation completes.
        cls(None, now_ms=now_ms, current_head=current_head, _staging_fd=directory_fd).load(
            command, expected_generation=expected_generation, _clock=_clock,
        )

    def load(self, command: DevHubCommand, *, expected_generation=None, _clock=None) -> RuntimeAuthority:
        if _IDENTIFIER.fullmatch(command.id) is None:
            raise CommandWorkerError("identité d'autorité Foundry invalide")
        name = f"{command.id}.json"
        try:
            directory_fd = self._open_directory()
            try:
                directory = os.fstat(directory_fd)
                descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
                with os.fdopen(descriptor, "rb") as stream:
                    metadata = os.fstat(stream.fileno())
                    if not stat.S_ISREG(metadata.st_mode):
                        raise ValueError
                    raw_bytes = stream.read(MAX_AUTHORITY_BYTES + 1)
            finally:
                os.close(directory_fd)
            if len(raw_bytes) > MAX_AUTHORITY_BYTES:
                raise ValueError
            raw = json.loads(raw_bytes.decode("utf-8"))
        except OSError as exc:
            detail = "absente" if exc.errno in {errno.ENOENT, errno.ELOOP} else "invalide"
            raise CommandWorkerError(f"observation d'autorité Foundry {detail}") from None
        except (UnicodeError, json.JSONDecodeError, ValueError):
            raise CommandWorkerError("observation d'autorité Foundry invalide") from None
        from foundry.authority_producer import PRODUCED_CONTRACT, _AuthorityClock, snapshot_generation, unwrap_snapshot
        clock = _clock or _AuthorityClock()
        produced = isinstance(raw, dict) and raw.get("contract") == PRODUCED_CONTRACT
        if expected_generation is not None and (not produced
                or snapshot_generation(directory, metadata, raw_bytes) != expected_generation):
            raise CommandRevalidationError("published authority generation changed")
        if produced:
            if (directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700
                    or metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o600
                    or metadata.st_nlink != 1):
                raise CommandWorkerError("produced authority file must be private")
            produced_head = raw.get("head")
            produced_lifetime = (raw.get("observed_at"), raw.get("valid_until"))
            raw = unwrap_snapshot(raw, command, clock.sample(self.now_ms), self.current_head)
        recipe_authority = isinstance(raw, dict) and raw.get("contract") == RECIPE_AUTHORITY_CONTRACT
        fields = {"contract", "command", "preview", "approval", "policy", "local"}
        if recipe_authority:
            fields.add("recipe_plan")
        document = _exact(raw, fields, "racine")
        if not isinstance(document["contract"], str) or document["contract"] not in {
            AUTHORITY_CONTRACT, LEGACY_AUTHORITY_CONTRACT, RECIPE_AUTHORITY_CONTRACT,
        }:
            raise CommandWorkerError("contrat d'autorité Foundry inconnu")
        legacy_authority = document["contract"] == LEGACY_AUTHORITY_CONTRACT
        if produced and legacy_authority:
            # The producer never emits historical authority lacking the quota
            # ceiling. Only standalone legacy files retain compatibility.
            raise CommandRevalidationError("produced authority requires a non-legacy contract")
        bound = _exact(document["command"], {
            "id", "project", "preview_id", "approval_id", "epic_id",
            "planning_version_id", "snapshot_digest", "policy_digest",
            "scheduled_for", "created_at",
        }, "command")
        expected = {
            "id": command.id, "project": command.project,
            "preview_id": command.preview_id, "approval_id": command.approval_id,
            "epic_id": command.epic_id,
            "planning_version_id": command.planning_version_id,
            "snapshot_digest": command.snapshot_digest,
            "policy_digest": command.policy_digest,
            "scheduled_for": command.scheduled_for, "created_at": command.created_at,
        }
        if bound != expected:
            raise CommandWorkerError("binding d'autorité locale modifié")

        preview = _exact(document["preview"], {
            "actor", "epic_version", "expires_at", "limits", "plan",
        }, "preview")
        if (not isinstance(preview["actor"], str) or not 1 <= len(preview["actor"]) <= 120
                or type(preview["epic_version"]) is not int
                or preview["epic_version"] < 1):
            raise CommandWorkerError("autorité locale preview invalide")
        limits = _exact(preview["limits"], {"max_cost_cents", "max_concurrency"}, "limits")
        approved_cost = _integer(
            limits["max_cost_cents"], "limits.max_cost_cents", minimum=1, maximum=1_000_000,
        )
        approved_concurrency = _integer(
            limits["max_concurrency"], "limits.max_concurrency", minimum=1, maximum=16,
        )
        if (approved_cost != command.max_cost_cents
                or approved_concurrency != command.max_concurrency):
            raise CommandWorkerError("limites approuvées locales modifiées")
        raw_plan = preview["plan"]
        legacy_plan_keys = {"waves", "blockers", "required_gates"}
        mapped_plan_keys = legacy_plan_keys | {"acceptance_mapping"}
        if (not isinstance(raw_plan, dict)
                or frozenset(raw_plan) not in {frozenset(legacy_plan_keys), frozenset(mapped_plan_keys)}
                or (frozenset(raw_plan) == frozenset(legacy_plan_keys)
                    and command.id != LEGACY_F89_CAMPAIGN_ID)):
            raise CommandWorkerError("autorité locale plan invalide")
        plan = raw_plan
        if (not isinstance(plan["waves"], list) or not 1 <= len(plan["waves"]) <= 50
                or not isinstance(plan["blockers"], list) or len(plan["blockers"]) > 200
                or any(not isinstance(item, str) or _ISSUE_ID.fullmatch(item) is None
                       for item in plan["blockers"])):
            raise CommandWorkerError("plan d'autorité Foundry invalide")
        waves = []
        seen: set[str] = set()
        for raw_wave in plan["waves"]:
            wave = _exact(raw_wave, {"issue_ids"}, "wave")
            ids = wave["issue_ids"]
            if (not isinstance(ids, list) or not 1 <= len(ids) <= 50
                    or any(not isinstance(item, str) or _ISSUE_ID.fullmatch(item) is None
                           for item in ids)
                    or seen.intersection(ids)):
                raise CommandWorkerError("wave d'autorité Foundry invalide")
            seen.update(ids)
            waves.append(tuple(ids))
        gates = plan["required_gates"]
        if (not isinstance(gates, list) or any(not isinstance(item, str) for item in gates)
                or len(gates) != len(set(gates))):
            raise CommandWorkerError("gates d'autorité Foundry invalides")
        required_gates = frozenset(gates)
        if required_gates != REQUIRED_GATES:
            raise CommandWorkerError("gates d'autorité Foundry non canoniques")
        raw_mapping = plan.get("acceptance_mapping", [])
        if (not isinstance(raw_mapping, list) or len(raw_mapping) > 50
                or ("acceptance_mapping" in plan and not raw_mapping)):
            raise CommandWorkerError("mapping AC approuvé invalide")
        acceptance_mapping = []
        criterion_ids: set[str] = set()
        mapped_children: set[str] = set()
        for index, raw_item in enumerate(raw_mapping):
            item = _exact(
                raw_item, {"criterion_id", "criterion_digest", "issue_id"},
                f"acceptance_mapping[{index}]",
            )
            criterion_id = item["criterion_id"]
            criterion_digest = item["criterion_digest"]
            issue_id = item["issue_id"]
            if (not isinstance(criterion_id, str) or _IDENTIFIER.fullmatch(criterion_id) is None
                    or not isinstance(criterion_digest, str)
                    or re.fullmatch(r"[0-9a-f]{64}", criterion_digest) is None
                    or not isinstance(issue_id, str) or _ISSUE_ID.fullmatch(issue_id) is None
                    or criterion_id in criterion_ids or issue_id in mapped_children):
                raise CommandWorkerError("mapping AC approuvé invalide")
            criterion_ids.add(criterion_id)
            mapped_children.add(issue_id)
            acceptance_mapping.append((criterion_id, criterion_digest, issue_id))
        if acceptance_mapping and mapped_children != seen:
            raise CommandWorkerError("mapping AC approuvé hors graphe")
        recipe_testers = None
        recipe_plan_digest = None
        if recipe_authority:
            recipe = _exact(document["recipe_plan"], {"digest", "recipe_testers"}, "recipe_plan")
            recipe_plan_digest = recipe["digest"]
            if not isinstance(recipe_plan_digest, str) or re.fullmatch(r"[a-f0-9]{64}", recipe_plan_digest) is None:
                raise CommandWorkerError("digest du plan nominatif invalide")
            assignments = recipe["recipe_testers"]
            if (not isinstance(assignments, dict) or set(assignments) != seen
                    or any(not isinstance(actor, str) or ACTOR.fullmatch(actor) is None
                           for actor in assignments.values())):
                raise CommandWorkerError("affectation nominative de recette invalide")
            recipe_testers = tuple(sorted(assignments.items()))


        preview_expires = _integer(
            preview["expires_at"], "preview.expires_at", maximum=4_102_444_800_000,
        )
        preview_material = {
            "contract": "devhub-foundry-command.v1",
            "project": command.project,
            "actor": preview["actor"],
            "intent": {"type": "execute-epic"},
            "epic_id": command.epic_id,
            "epic_version": preview["epic_version"],
            "planning_version_id": command.planning_version_id,
            "snapshot_digest": command.snapshot_digest,
            "policy_digest": command.policy_digest,
            "expires_at": preview_expires,
            "limits": limits,
            "plan": plan,
        }
        if _digest(preview_material) != command.preview_digest:
            raise CommandWorkerError("digest preview d'autorité locale modifié")

        approval = _exact(
            document["approval"], {"id", "preview_id", "state", "expires_at"}, "approval",
        )
        if approval["id"] != command.approval_id or approval["preview_id"] != command.preview_id:
            raise CommandWorkerError("binding approval d'autorité locale modifié")
        if not isinstance(approval["state"], str) or approval["state"] not in {"approved", "revoked", "expired"}:
            raise CommandWorkerError("état approval d'autorité locale invalide")
        approval_expires = _integer(
            approval["expires_at"], "approval.expires_at", maximum=4_102_444_800_000,
        )
        policy = _exact(
            document["policy"], {"implementer_minimum_tier", "source"}, "policy",
        )
        approved_floor = _tier(
            policy["implementer_minimum_tier"], "policy.floor", nullable=True,
        )
        if (not isinstance(policy["source"], str) or not policy["source"]
                or len(policy["source"]) > 80 or _digest(policy) != command.policy_digest):
            raise CommandWorkerError("digest policy d'autorité locale modifié")

        local_keys = {
            "observed_at", "valid_until", "minimum_tier", "max_cost_cents",
            "max_concurrency", "budget_remaining_cents", "active_concurrency",
            "host_available",
        }
        raw_local = document["local"]
        expected_local_keys = (
            local_keys if legacy_authority
            else local_keys | {"provider_invocation_ceiling_cents"}
        )
        if (not isinstance(raw_local, dict)
                or set(raw_local) != expected_local_keys):
            if (isinstance(raw_local, dict)
                    and set(raw_local) == local_keys):
                raise PreEffectCapacityError(
                    "plafond par invocation provider absent de l'autorité",
                )
            raise CommandWorkerError("autorité locale local invalide")
        local = raw_local
        invocation_ceiling = None
        if not legacy_authority:
            invocation_ceiling = local["provider_invocation_ceiling_cents"]
            if (type(invocation_ceiling) is not int
                    or not 1 <= invocation_ceiling <= 1_000_000):
                raise PreEffectCapacityError(
                    "plafond par invocation provider invalide dans l'autorité",
                )
        observed = _integer(local["observed_at"], "local.observed_at", maximum=4_102_444_800_000)
        valid_until = _integer(
            local["valid_until"], "local.valid_until", maximum=4_102_444_800_000,
        )
        now = clock.sample(self.now_ms)
        if type(now) is not int or not observed <= now < valid_until <= observed + MAX_OBSERVATION_AGE_MS:
            raise CommandWorkerError("observation d'autorité Foundry expirée")
        observation = RevalidationObservation(
            command_id=command.id, project=command.project,
            preview_id=command.preview_id, approval_id=command.approval_id,
            approval_state=approval["state"],
            epic_id=command.epic_id, epic_version=preview["epic_version"],
            planning_version_id=command.planning_version_id,
            preview_digest=command.preview_digest, snapshot_digest=command.snapshot_digest,
            policy_digest=command.policy_digest, preview_expires_at=preview_expires,
            approval_expires_at=approval_expires,
            approved_minimum_tier=approved_floor,
            current_minimum_tier=_tier(
                local["minimum_tier"], "local.minimum_tier", nullable=True,
            ),
            local_max_cost_cents=_integer(
                local["max_cost_cents"], "local.max_cost_cents",
                minimum=1, maximum=1_000_000,
            ),
            local_max_concurrency=_integer(
                local["max_concurrency"], "local.max_concurrency",
                minimum=1, maximum=16,
            ),
            budget_remaining_cents=_integer(
                local["budget_remaining_cents"], "local.budget_remaining_cents",
                minimum=0, maximum=1_000_000,
            ),
            active_concurrency=_integer(
                local["active_concurrency"], "local.active_concurrency", maximum=1_000_000,
            ),
            observed_at=observed,
            valid_until=valid_until,
            host_available=local["host_available"],
            required_gates=required_gates,
            provider_invocation_ceiling_cents=invocation_ceiling,
        )
        if type(observation.host_available) is not bool:
            raise CommandWorkerError("disponibilité hôte Foundry invalide")
        result = RuntimeAuthority(
            observation, tuple(waves), tuple(plan["blockers"]), tuple(acceptance_mapping),
            recipe_testers, recipe_plan_digest, _digest(plan) if not legacy_authority else None, _clock=clock,
        )
        if produced:
            if produced_lifetime != (observed, valid_until) or valid_until > min(preview_expires, approval_expires):
                raise CommandWorkerError("produced authority lifetime binding changed")
            def verify_generation(deadline_ms: int | None) -> None:
                deadline = min(valid_until, deadline_ms) if deadline_ms is not None else valid_until
                # The same projection survives earlier reads and all live
                # transport calls. Sampling can tighten but never reset it.
                checked_now = clock.sample(self.now_ms)
                if checked_now < observed or clock.projected_now() >= deadline:
                    raise CommandRevalidationError("produced authority generation changed")
                if self.current_head is None or self.current_head() != produced_head:
                    raise CommandRevalidationError("produced authority HEAD mismatch")
                # An open descriptor can outlive unlink. No external callbacks
                # after this generation witness.
                try:
                    current_fd = self._open_directory()
                    try:
                        current_dir = os.fstat(current_fd)
                        if self._configured_directory is not None:
                            # Last filesystem observation must follow the
                            # configured name, not a descriptor that can outlive
                            # a parent alias change between the checks.
                            current = os.stat(self._configured_directory / name, follow_symlinks=False)
                        else:
                            current = os.stat(name, dir_fd=current_fd, follow_symlinks=False)
                    finally:
                        os.close(current_fd)
                except OSError:
                    raise CommandRevalidationError("produced authority generation disappeared") from None
                if ((current_dir.st_dev, current_dir.st_ino) != (directory.st_dev, directory.st_ino)
                        or current_dir.st_uid != os.getuid() or stat.S_IMODE(current_dir.st_mode) != 0o700
                        or not stat.S_ISREG(current.st_mode) or current.st_uid != os.getuid()
                        or stat.S_IMODE(current.st_mode) != 0o600 or current.st_nlink != 1
                        or (current.st_dev, current.st_ino, current.st_ctime_ns, current.st_mode)
                        != (metadata.st_dev, metadata.st_ino, metadata.st_ctime_ns, metadata.st_mode)
                        or clock.projected_now() >= deadline):
                    raise CommandRevalidationError("produced authority generation changed")
            result = replace(result, _verify_generation=verify_generation)
            result.verify_generation()
        return result


class _AuthoritySource(Protocol):
    now_ms: Callable[[], int]

    def load(self, command: DevHubCommand) -> RuntimeAuthority: ...


class LiveRecipeAuthoritySource:
    """Enrich an existing validated host snapshot with independently live DevHub authority."""

    def __init__(self, base: _AuthoritySource, transport: Callable[[], RecipeConsentHttpReader]):
        self.base = base
        self.transport = transport
        self.now_ms = base.now_ms

    @classmethod
    def for_claimed_producer(
        cls, producer: AuthorityProducer, transport: Callable[[], RecipeConsentHttpReader],
    ) -> LiveRecipeAuthoritySource:
        """Post-claim composition only; never supply implicit preclaim authority."""
        from foundry.authority_producer import RefreshingAuthoritySource

        return cls(RefreshingAuthoritySource(producer), transport)

    def load(self, command: DevHubCommand) -> RuntimeAuthority:
        authority = self.base.load(command)
        from foundry.authority_producer import _AuthorityClock
        clock = authority._clock or _AuthorityClock()
        if authority._clock is None:
            clock.sample(self.now_ms)
        transport = self.transport()
        mode = transport.mode(command=command)
        if mode == "local-v1" and authority.recipe_testers is None:
            # Even the mode lookup can invalidate the original produced file.
            authority.verify_generation()
            return authority
        if mode != "named-v2" or authority.native_plan_digest is None:
            raise CommandWorkerError("mode de recette incompatible ou inconnu")
        now = clock.sample(self.now_ms)
        observation = authority.observation
        deadline = min(observation.valid_until, observation.preview_expires_at, observation.approval_expires_at)
        if (type(now) is not int or observation.approval_state != "approved"
                or not observation.observed_at <= now < observation.valid_until
                or clock.projected_now() >= deadline
                or observation.provider_invocation_ceiling_cents is None):
            raise CommandWorkerError("autorité locale expirée ou insuffisante")
        live = transport.plan(
            project=command.project, command_id=command.id, preview_id=command.preview_id,
        )
        # Keep the pre-network bound even if the wall clock rolls back while
        # DevHub replies; the raw sample is still required for the lower bound.
        now = clock.sample(self.now_ms)
        if (type(now) is not int or not observation.observed_at <= now < observation.valid_until
                or clock.projected_now() >= deadline):
            raise CommandRevalidationError("autorité locale expirée pendant la lecture DevHub")
        if not isinstance(live, dict) or not isinstance(live.get("approved"), dict):
            raise CommandWorkerError("plan de recette DevHub approuvé absent")
        approved = live["approved"]
        binding = approved.get("binding")
        if not isinstance(binding, dict) or not isinstance(binding.get("recipe_testers"), dict):
            raise CommandWorkerError("plan de recette DevHub invalide")
        testers = binding["recipe_testers"]
        digest = approved.get("digest")
        children = {issue for wave in authority.waves for issue in wave}
        if (set(testers) != children or any(
                not isinstance(actor, str) or ACTOR.fullmatch(actor) is None for actor in testers.values()
            ) or not isinstance(digest, str)
                or authority.recipe_testers is not None and dict(authority.recipe_testers) != testers
                or authority.recipe_plan_digest is not None and authority.recipe_plan_digest != digest
                or verified_recipe_plan(
                    live, command=command, approved_digest=digest,
                    native_plan_digest=authority.native_plan_digest, testers=testers, now_ms=now,
                ) is None):
            raise CommandWorkerError("plan de recette DevHub incompatible avec l'autorité locale")
        result = replace(
            authority, recipe_testers=tuple(sorted(testers.items())), recipe_plan_digest=digest,
        )
        # The witness belongs to the SAME local read, rather than a new publish.
        # No transport calls, clock callbacks or other external reads after it.
        deadline = min(deadline, binding["expires_at"])
        if clock.projected_now() >= deadline:
            raise CommandRevalidationError("plan de recette DevHub expiré pendant la lecture")
        result.verify_generation(deadline)
        if clock.projected_now() >= deadline:
            raise CommandRevalidationError("plan de recette DevHub expiré pendant la lecture")
        return result


class ClaudeCommandEffectProvider:
    """Concrete effect provider with a hard pre-effect Claude budget flag."""

    def __init__(
        self, source: FileAuthoritySource, *, root: str | os.PathLike,
        effect_directory: str | os.PathLike,
        runner: Callable[..., object] = subprocess.run,
    ):
        self.source = source
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError("racine d'exécution Foundry absente")
        # Resolve every Claude host translation before preparing any effect state.
        self.routing = _load_claude_policy(self.root)
        self.effect_directory = Path(effect_directory).expanduser().resolve()
        self.effect_directory.mkdir(parents=True, exist_ok=True)
        self.effect_directory.chmod(0o700)
        self.runner = runner
        self.plugin_root = Path(__file__).resolve().parents[2]

    def observe(self, command: DevHubCommand) -> RevalidationObservation:
        return self.source.load(command).observation

    def _route_and_cost(self, command: DevHubCommand):
        authority = self.source.load(command)
        observation = authority.observation
        effective = revalidate_command(
            command, observation, now_ms=self.source.now_ms(),
        )
        floors = [item for item in (
            observation.approved_minimum_tier, observation.current_minimum_tier,
        ) if item is not None]
        floor = max(floors, key=LEVELS.index) if floors else None
        route = self.routing.resolve(
            "implementer", "claude", minimum_tier=floor,
            minimum_source="devhub-command" if floor else None,
        )
        return authority, route, effective

    def execution_profile(
        self, command: DevHubCommand, _receipt: EffectReceipt | None,
    ) -> ExecutionProfile:
        _authority, route, effective = self._route_and_cost(command)
        return ExecutionProfile(route.selected_tier, effective.max_cost_cents, 1)

    def _receipt_path(self, command_id: str) -> Path:
        if _IDENTIFIER.fullmatch(command_id) is None:
            raise CommandWorkerError("identité d'effet runtime invalide")
        return self.effect_directory / f"{command_id}.json"

    def resolve(self, command_id: str, binding_digest: str) -> EffectReceipt | None:
        path = self._receipt_path(command_id)
        if not path.exists():
            return None
        try:
            raw_bytes = path.read_bytes()
            if len(raw_bytes) > MAX_RECEIPT_BYTES:
                raise ValueError
            raw = _exact(
                json.loads(raw_bytes.decode("utf-8")),
                {"contract", "binding_digest", "effect"}, "runtime receipt",
            )
            effect = raw["effect"]
            legacy_keys = {
                "effect_id", "status", "proof_digest", "cost_cents", "duration_ms",
            }
            extended_keys = legacy_keys | {"attempt_id", "attempt_started_at"}
            if (not isinstance(effect, dict)
                    or frozenset(effect) not in {frozenset(legacy_keys), frozenset(extended_keys)}):
                raise ValueError
            if (raw["contract"] != RECEIPT_CONTRACT
                    or raw["binding_digest"] != binding_digest):
                raise ValueError
            return EffectReceipt(
                effect["effect_id"], effect["status"], effect["proof_digest"],
                effect["cost_cents"], effect["duration_ms"],
                effect.get("attempt_id"), effect.get("attempt_started_at"),
            )
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            raise CommandWorkerError("reçu runtime Foundry invalide") from None

    def _store(self, binding_digest: str, effect: EffectReceipt) -> None:
        path = self._receipt_path(effect.effect_id)
        payload = {
            "contract": RECEIPT_CONTRACT, "binding_digest": binding_digest,
            "effect": {
                "effect_id": effect.effect_id, "status": effect.status,
                "proof_digest": effect.proof_digest, "cost_cents": effect.cost_cents,
                "duration_ms": effect.duration_ms,
                "attempt_id": effect.attempt_id,
                "attempt_started_at": effect.attempt_started_at,
            },
        }
        encoded = _canonical(payload)
        if len(encoded) > MAX_RECEIPT_BYTES:
            raise CommandWorkerError("reçu runtime Foundry hors borne")
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{effect.effect_id}-", suffix=".tmp", dir=self.effect_directory,
        )
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _session_id(command_id: str, binding_digest: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"foundry:{command_id}:{binding_digest}"))

    @staticmethod
    def _prompt(command: DevHubCommand, authority: RuntimeAuthority, *, resume: bool) -> str:
        waves = "\n".join(
            f"Wave {index}: {', '.join(items)}"
            for index, items in enumerate(authority.waves, start=1)
        )
        action = "Resume" if resume else "Execute"
        return (
            "FOUNDRY_DEVHUB_COMMAND_V1\n"
            f"{action} the exact locally revalidated Foundry campaign.\n"
            f"Command: {command.id}\nProject: {command.project}\n"
            f"Epic: {command.epic_id}\nPlanning Version: {command.planning_version_id}\n"
            f"Preview: {command.preview_id} ({command.preview_digest})\n"
            f"Snapshot: {command.snapshot_digest}\nPolicy: {command.policy_digest}\n"
            f"Approved waves:\n{waves}\n"
            "Use the normal Foundry start/resume issue loop for only these issues and in "
            "this dependency order. Preserve tests, independent review and human-test "
            "gates. Do not infer merge, push, PR or tracker authority from this command."
        )

    def _invoke(
        self, command: DevHubCommand, authorization: ExecutionAuthorization, *,
        resume: bool,
        reconcile_capacity: Callable[[RevalidationObservation], None],
    ) -> EffectReceipt:
        authority, route, effective = self._route_and_cost(command)
        if (authorization.command_id != command.id
                or authorization.binding_digest != _binding_digest(command)
                or authorization.selected_tier != route.selected_tier
                or authorization.cost_ceiling_cents != effective.max_cost_cents):
            raise CommandWorkerError("autorisation runtime Foundry contradictoire")
        if (authorization.provider_invocation_ceiling_cents
                > effective.provider_invocation_ceiling_cents):
            raise PreEffectCapacityError(
                "plafond par invocation provider resserré avant effet",
            )
        reconcile_capacity(authority.observation)
        session_id = self._session_id(command.id, authorization.binding_digest)
        attempt_started_at = self.source.now_ms()
        invocation_model = claude_invocation_model(
            route.model, project_models=getattr(self.routing, "claude_models", {}),
        )
        effort = claude_effort_parameters(route, invocation_model=invocation_model)["transmitted"]
        environment = _claude_child_environment()
        # PAT-ADR-0016: a pin with a minimum host version fails closed below it, here too.
        claude_headless_host_version_requirement(
            invocation_model, "claude", runner=self.runner, env=environment, cwd=self.root,
        )
        argv = [
            "claude", "--print", "--output-format", "json",
            "--model", invocation_model,
            "--max-budget-usd",
            f"{authorization.provider_invocation_ceiling_cents / 100:.2f}",
            "--permission-mode", "auto", "--plugin-dir", str(self.plugin_root),
            "--name", f"foundry-{command.id}",
        ]
        if effort is not None:
            argv.extend(["--effort", effort])
        argv.extend(["--resume", session_id] if resume else ["--session-id", session_id])
        # This deterministic session identity is also the immutable receipt binding.
        # The child may only append passive structured receipts under that identity;
        # it receives no DevHub transport credential or publisher authority.
        environment[ATTEMPT_ID_ENV] = session_id
        environment[RECEIPT_DIRECTORY_ENV] = str(
            self.effect_directory.parent / "execution-receipts"
        )
        try:
            completed = self.runner(
                argv, cwd=self.root, input=self._prompt(command, authority, resume=resume),
                capture_output=True, text=True, timeout=MAX_EXECUTION_SECONDS,
                env=environment, check=False,
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError("runtime Foundry expiré") from None
        except OSError:
            raise
        stdout = getattr(completed, "stdout", None)
        returncode = getattr(completed, "returncode", None)
        if (not isinstance(stdout, str) or len(stdout.encode("utf-8")) > MAX_RUNTIME_OUTPUT_BYTES
                or type(returncode) is not int):
            raise OSError("résultat runtime Foundry ambigu")
        try:
            result = json.loads(stdout)
        except json.JSONDecodeError:
            raise OSError("résultat runtime Foundry ambigu") from None
        if not isinstance(result, dict) or result.get("session_id") != session_id:
            raise OSError("résultat runtime Foundry ambigu")
        total_cost = result.get("total_cost_usd")
        if not isinstance(total_cost, (int, float)) or isinstance(total_cost, bool):
            raise OSError("coût runtime Foundry ambigu")
        cost_cents = math.ceil(float(total_cost) * 100)
        if not 0 <= cost_cents <= authorization.provider_invocation_ceiling_cents:
            raise CommandWorkerError("runtime Foundry a dépassé son plafond")
        duration = result.get("duration_ms")
        if type(duration) is not int or not 0 <= duration <= 604_800_000:
            raise OSError("durée runtime Foundry ambiguë")
        status = (
            "completed"
            if returncode == 0 and result.get("is_error") is False
            else "failed"
        )
        effect = EffectReceipt(
            command.id, status, _digest({
                "session_id": session_id, "result": result,
                "returncode": returncode,
            }), cost_cents, duration, session_id, attempt_started_at,
        )
        self._store(authorization.binding_digest, effect)
        return effect

    def launch(
        self, command: DevHubCommand, authorization: ExecutionAuthorization, *,
        effect_id: str, heartbeat: Callable[[], None],
        reconcile_capacity: Callable[[RevalidationObservation], None],
    ) -> EffectReceipt:
        if effect_id != command.id:
            raise CommandWorkerError("identité de launch runtime contradictoire")
        return self._invoke(
            command, authorization, resume=False,
            reconcile_capacity=reconcile_capacity,
        )

    def resume(
        self, command: DevHubCommand, receipt: EffectReceipt,
        authorization: ExecutionAuthorization, *, heartbeat: Callable[[], None],
        reconcile_capacity: Callable[[RevalidationObservation], None],
    ) -> EffectReceipt:
        if receipt.effect_id != command.id or receipt.status in {"completed", "failed", "cancelled"}:
            raise CommandWorkerError("reçu runtime non reprenable")
        return self._invoke(
            command, authorization, resume=True,
            reconcile_capacity=reconcile_capacity,
        )


def _outcomes_json(outcomes: Sequence[WorkerOutcome]) -> str:
    return json.dumps([
        {"command_id": item.command_id, "status": item.status, "detail": item.detail}
        for item in outcomes
    ], sort_keys=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Worker sortant des commandes DevHub")
    parser.add_argument("project")
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--authority-dir", required=True)
    parser.add_argument("--state-dir")
    parser.add_argument("--lease-seconds", type=int, default=60)
    parser.add_argument("--page-size", type=int, default=50)
    parser.add_argument("--max-pages", type=int, default=10)
    parser.add_argument("--max-commands", type=int, default=16)
    parser.add_argument(
        "--resume-command", metavar="ID",
        help="réveiller un seul effet déjà prouvé ; ne transmet aucune approbation",
    )
    args = parser.parse_args(argv)
    if args.resume_command is not None and (
        re.fullmatch(r"[A-Z][A-Z0-9]{1,15}", args.project) is None
        or _IDENTIFIER.fullmatch(args.resume_command) is None
    ):
        parser.error("coordonnées de commande ciblée invalides")
    host_state = Path(args.state_dir or registry.data_dir()) / "command-worker"
    state = host_state / args.project
    state.mkdir(parents=True, exist_ok=True)
    host_state.chmod(0o700)
    state.chmod(0o700)
    command_client = DevHubCommandClient()
    source = LiveRecipeAuthoritySource(
        FileAuthoritySource(args.authority_dir),
        lambda: RecipeConsentHttpReader.from_scoped_client(command_client),
    )
    execution_receipts = ExecutionReceiptStore(state / "execution-receipts")
    provider = CampaignCommandEffectProvider(
        source, root=args.root, state_directory=state / "campaign-runtime",
        owner_id=args.worker_id,
        execution_receipts=execution_receipts, recipe_client=command_client,
    )
    worker = CommandWorker(
        command_client, ReceiptStore(state / "receipts.sqlite3"), provider,
        worker_id=args.worker_id, lease_seconds=args.lease_seconds,
        page_size=args.page_size, max_pages=args.max_pages,
        max_commands=args.max_commands,
        reservation_store=HostReservationStore(host_state / "host-reservations.sqlite3"),
        event_publisher=PassiveEventPublisher(
            state / "passive-events", CommandJournalEventTransport(command_client),
        ),
        execution_receipts=execution_receipts,
    )
    if args.resume_command is None:
        print(_outcomes_json(worker.run_once(args.project)))
    else:
        started_at = int(time.time() * 1000)
        outcomes = worker.resume_command(args.project, args.resume_command)
        print(json.dumps({
            "wake_started_at": started_at,
            "wake_observed_at": int(time.time() * 1000),
            "outcomes": json.loads(_outcomes_json(outcomes)),
        }, sort_keys=True))


if __name__ == "__main__":
    main()
