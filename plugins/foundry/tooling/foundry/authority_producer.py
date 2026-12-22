"""Opt-in bounded snapshot producer; adapters must be independently qualified."""
from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from foundry.command_worker import CommandWorkerError, _binding_digest, _canonical

PRODUCED_CONTRACT = "foundry-produced-authority.v1"
SENSOR_FIELDS = {
    "availability": {"host_available"},
    "capacity": {"active_concurrency", "max_concurrency"},
    "quota": {"provider_invocation_ceiling_cents"},
    "budget": {"budget_remaining_cents", "max_cost_cents"},
    "policy": {"minimum_tier"},
}


def _lease(command):
    if command.lease is None:
        raise CommandWorkerError("leased command required for authority production")
    return {"id": command.lease.id, "worker_id": command.lease.worker_id}


def unwrap_snapshot(raw, command, now, current_head):
    from foundry.command_runtime import MAX_OBSERVATION_AGE_MS

    keys = {"contract", "binding", "lease", "head", "observed_at", "valid_until", "sources", "document"}
    if not isinstance(raw, dict) or set(raw) != keys:
        raise CommandWorkerError("invalid produced authority envelope")
    if (raw["contract"] != PRODUCED_CONTRACT or raw["binding"] != _binding_digest(command)
            or raw["lease"] != _lease(command) or command.lease.expires_at <= now
            or current_head is None or raw["head"] != current_head()
            or not isinstance(raw["head"], str) or re.fullmatch(r"[a-f0-9]{40}", raw["head"]) is None):
        raise CommandWorkerError("produced authority scope, lease or HEAD mismatch")
    start, end = raw["observed_at"], raw["valid_until"]
    if (type(start) is not int or type(end) is not int
            or not start <= now < end <= min(start + MAX_OBSERVATION_AGE_MS, command.lease.expires_at)):
        raise CommandWorkerError("produced authority expired")
    sources = raw["sources"]
    if not isinstance(sources, dict) or set(sources) != set(SENSOR_FIELDS) | {"canonical"}:
        raise CommandWorkerError("independent authority source absent")
    for observation in sources.values():
        if (not isinstance(observation, dict)
                or set(observation) != {"provenance", "observed_at", "valid_until"}
                or not isinstance(observation["provenance"], str)
                or not observation["provenance"].strip()
                or type(observation["observed_at"]) is not int
                or type(observation["valid_until"]) is not int
                or not observation["observed_at"] <= start < end <= observation["valid_until"]
                or observation["valid_until"] > observation["observed_at"] + MAX_OBSERVATION_AGE_MS):
            raise CommandWorkerError("invalid authority provenance or observation lifetime")
    return raw["document"]


class AuthorityProducer:
    """No default adapters: unknown host or quota authority prevents publication."""

    def __init__(self, directory, *, canonical: Callable, sensors: dict,
                 current_head: Callable, now_ms: Callable, source_ids: dict, enabled=False):
        self.directory = Path(directory)
        self.canonical = canonical
        self.sensors = sensors
        self.current_head = current_head
        self.now_ms = now_ms
        # Administrator/injected adapter identities, not claims from payloads.
        # These labels are routing evidence only, not host qualification.
        self.source_ids = dict(source_ids)
        self.enabled = enabled

    @contextmanager
    def _locked_snapshot(self, name):
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            directory = os.fstat(fd)
            if directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700:
                raise CommandWorkerError("authority directory must be private and owner controlled")
            lock = os.open(".producer-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                           0o600, dir_fd=fd)
            try:
                meta = os.fstat(lock)
                if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                    raise CommandWorkerError("authority producer lock is not private")
                os.fchmod(lock, 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX)
                # Revoke the old positive before any adapter can fail or block.
                try:
                    os.unlink(name, dir_fd=fd)
                except FileNotFoundError:
                    pass
                os.fsync(fd)
                yield fd
            finally:
                os.close(lock)
        finally:
            os.close(fd)

    def publish(self, command):
        from foundry.command_runtime import _IDENTIFIER

        if not isinstance(command.id, str) or _IDENTIFIER.fullmatch(command.id) is None:
            raise CommandWorkerError("invalid command identity")
        if not self.enabled:
            raise CommandWorkerError("authority producer disabled")
        name = f"{command.id}.json"
        try:
            with self._locked_snapshot(name) as directory_fd:
                return self._publish(command, name, directory_fd)
        except OSError as exc:
            raise CommandWorkerError("private authority publication unavailable") from exc

    def _publish(self, command, filename, directory_fd):
        from foundry.command_runtime import (
            FileAuthoritySource, MAX_AUTHORITY_BYTES, AUTHORITY_CONTRACT,
            RECIPE_AUTHORITY_CONTRACT,
        )

        if set(self.sensors) != set(SENSOR_FIELDS) or any(not callable(s) for s in self.sensors.values()):
            raise CommandWorkerError("independent authority source absent")
        binding, lease, head = _binding_digest(command), _lease(command), self.current_head()
        canonical = self.canonical(command)
        readings = {name: sensor(command) for name, sensor in self.sensors.items()}
        sources = {"canonical": canonical, **readings}
        if set(self.source_ids) != set(sources) or len(set(self.source_ids.values())) != len(sources):
            raise CommandWorkerError("independent authority source identities unavailable")
        for name, reading in sources.items():
            if (not isinstance(reading, dict)
                    or set(reading) != {"value", "provenance", "observed_at", "valid_until"}
                    or reading["provenance"] != self.source_ids[name]):
                raise CommandWorkerError("invalid independent authority observation")
        # Copy JSON data; caller mutation must not affect publication.
        document = json.loads(json.dumps(canonical["value"]))
        if (not isinstance(document, dict) or "local" in document
                or document.get("contract") not in {AUTHORITY_CONTRACT, RECIPE_AUTHORITY_CONTRACT}):
            raise CommandWorkerError("canonical authority must not supply host observations")
        local = {}
        for name, fields in SENSOR_FIELDS.items():
            value = readings[name]["value"]
            if not isinstance(value, dict) or set(value) != fields:
                raise CommandWorkerError("unknown or incomplete independent authority")
            local.update(value)
        approval = document.get("approval")
        if not isinstance(approval, dict) or approval.get("state") != "approved" or local["host_available"] is not True:
            raise CommandWorkerError("authority missing, revoked or host unavailable")
        now = self.now_ms()
        try:
            expiry = min(command.lease.expires_at, approval["expires_at"], document["preview"]["expires_at"],
                         *(reading["valid_until"] for reading in sources.values()))
        except (KeyError, TypeError, ValueError):
            raise CommandWorkerError("invalid observation expiry") from None
        document["local"] = {**local, "observed_at": now, "valid_until": expiry}
        envelope = {
            "contract": PRODUCED_CONTRACT, "binding": binding, "lease": lease, "head": head,
            "observed_at": now, "valid_until": expiry,
            "sources": {name: {k: v for k, v in reading.items() if k != "value"}
                        for name, reading in sources.items()}, "document": document,
        }
        unwrap_snapshot(envelope, command, now, self.current_head)
        encoded = _canonical(envelope)
        if len(encoded) > MAX_AUTHORITY_BYTES:
            raise CommandWorkerError("authority snapshot too large")
        # Validate with the same reader before the only externally visible rename.
        with tempfile.TemporaryDirectory(dir=self.directory) as staging:
            Path(staging).chmod(0o700)
            with Path(staging, filename).open("xb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
            FileAuthoritySource(staging, now_ms=self.now_ms, current_head=self.current_head).load(command)
        if binding != _binding_digest(command) or lease != _lease(command):
            raise CommandWorkerError("authority command changed during production")
        unwrap_snapshot(envelope, command, self.now_ms(), self.current_head)
        temporary = ".authority-" + os.urandom(16).hex()
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory_fd)
        renamed = False
        try:
            with os.fdopen(descriptor, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            unwrap_snapshot(envelope, command, self.now_ms(), self.current_head)
            os.replace(temporary, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            renamed = True
            try:
                os.fsync(directory_fd)
            except OSError:
                os.unlink(filename, dir_fd=directory_fd)
                raise
            return self.directory / filename
        finally:
            if not renamed:
                os.unlink(temporary, dir_fd=directory_fd)


class RefreshingAuthoritySource:
    """Injected worker source: no cached positive fallback when an adapter fails."""

    def __init__(self, producer: AuthorityProducer):
        from foundry.command_runtime import FileAuthoritySource

        self.producer = producer
        self.now_ms = producer.now_ms
        self.reader = FileAuthoritySource(
            producer.directory, now_ms=self.now_ms, current_head=producer.current_head,
        )

    def load(self, command):
        self.producer.publish(command)
        return self.reader.load(command)
