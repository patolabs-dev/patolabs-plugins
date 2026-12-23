"""Opt-in bounded snapshot producer; adapters must be independently qualified."""
from __future__ import annotations

import errno
import fcntl
import gc
import hashlib
import json
import os
import re
import select
import signal
import stat
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from foundry.command_worker import CommandRevalidationError, CommandWorkerError, _binding_digest, _canonical

ADAPTER_TIMEOUT_SECONDS = 2.0
WATCHDOG_REAP_GRACE_SECONDS = 0.1
MAX_QUARANTINED_WATCHDOGS = 16
# Only this process's own unreaped watchdogs; never signal a remembered PID.
_quarantined_watchdogs: dict[int, object] = {}
_watchdog_owner = os.getpid()
_watchdog_admission_lock = threading.Lock()
_active_watchdog_slots = 0


def _reset_watchdog_owner():
    global _watchdog_owner, _watchdog_admission_lock, _active_watchdog_slots
    if _watchdog_owner != os.getpid():
        # A fork child never owns its parent's watchdog PIDs or mutex.
        _watchdog_admission_lock = threading.Lock()
        _quarantined_watchdogs.clear()
        _active_watchdog_slots = 0
        _watchdog_owner = os.getpid()


def _reap_quarantined_watchdogs_locked():
    for pid in tuple(_quarantined_watchdogs):
        try:
            reaped, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            reaped = pid
        if reaped:
            _quarantined_watchdogs.pop(pid, None)


def _reap_quarantined_watchdogs():
    _reset_watchdog_owner()
    with _watchdog_admission_lock:
        _reap_quarantined_watchdogs_locked()


@contextmanager
def _watchdog_slot(scope):
    # Count pending/live watchdogs as well as unreaped ones. A timeout moves
    # the PID to quarantine before releasing its active slot; the overlap is
    # deliberately conservative. Never hold the mutex while forking/waiting.
    global _active_watchdog_slots
    _reset_watchdog_owner()
    with _watchdog_admission_lock:
        _reap_quarantined_watchdogs_locked()
        if (_active_watchdog_slots + len(_quarantined_watchdogs) >= MAX_QUARANTINED_WATCHDOGS
                or scope is not None and scope in tuple(_quarantined_watchdogs.values())):
            raise CommandWorkerError("authority adapter supervision unavailable: quarantined watchdog or capacity")
        _active_watchdog_slots += 1
    try:
        yield
    finally:
        with _watchdog_admission_lock:
            _active_watchdog_slots -= 1


def _finish_watchdog(pid: int, deadline: float, scope: object) -> None:
    # A kernel task in uninterruptible sleep may not exit on SIGKILL.
    # Bound waiting in the scan, retaining only an owned PID for nonblocking reap.
    finish_by = min(deadline + WATCHDOG_REAP_GRACE_SECONDS,
                    time.monotonic() + WATCHDOG_REAP_GRACE_SECONDS)
    while True:
        try:
            reaped, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return
        if reaped:
            return
        remaining = finish_by - time.monotonic()
        if remaining <= 0:
            with _watchdog_admission_lock:
                _quarantined_watchdogs[pid] = scope
            raise CommandWorkerError("authority adapter supervision timed out; watchdog quarantined")
        time.sleep(min(0.005, remaining))


def _await_pipe(fd: int, deadline: float) -> bool:
    """Wait for data/EOF without select's descriptor-number limit."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return False
    poller = select.poll()
    poller.register(fd, select.POLLIN | select.POLLHUP)
    ready = poller.poll(max(1, int(remaining * 1000)))
    if any(flags & (select.POLLERR | select.POLLNVAL) for _, flags in ready):
        raise CommandWorkerError("authority adapter supervision failed")
    return any(flags & (select.POLLIN | select.POLLHUP) for _, flags in ready)


def _close_inherited_child_fds(keep: set[int]) -> None:
    """In the single-threaded fork child, close actual unowned descriptors.

    Fork inherits locks from *all* refresh threads, not just this command.
    Enumerate after fork, before the adapter exists; the parent's descriptors
    are unaffected. A proc/dev-fd directory's ephemeral fd may already be
    closed when listdir returns. If enumeration fails, never run the adapter.
    """
    for directory in ("/proc/self/fd", "/dev/fd"):
        try:
            entries = os.listdir(directory)
            break
        except OSError:
            continue
    else:
        raise CommandWorkerError("authority child descriptor isolation unavailable")
    for entry in entries:
        if not entry.isascii() or not entry.isdigit():
            continue
        fd = int(entry)
        if fd not in keep:
            try:
                os.close(fd)
            except OSError as exc:
                if exc.errno != errno.EBADF:
                    raise CommandWorkerError("authority child descriptor isolation failed") from exc


def _bounded_read(callback, *, close_fds=(), retain_fds=(), scope=None):
    """Run fork-safe, trusted read-only callbacks with a disposable watchdog.

    Callbacks must not start background work or use inherited open handles:
    the child closes unrelated descriptors before invoking an adapter. Only
    JSON crosses the pipe; publication stays exclusively in the parent. The
    watchdog never calls adapters.
    """
    from foundry.command_runtime import MAX_AUTHORITY_BYTES

    if not set(retain_fds).issubset(close_fds):
        raise CommandWorkerError("invalid watchdog descriptor ownership")
    with _watchdog_slot(scope):
        return _bounded_read_admitted(callback, retain_fds, scope, MAX_AUTHORITY_BYTES)


def _bounded_read_admitted(callback, retain_fds, scope, MAX_AUTHORITY_BYTES):
    owned = []
    try:
        receive, send = os.pipe()
        owned.extend((receive, send))
        watch_receive, watch_send = os.pipe()
        owned.extend((watch_receive, watch_send))
        pid = os.fork()
    except BaseException as exc:
        for fd in owned:
            os.close(fd)
        if isinstance(exc, (OSError, ValueError)):
            raise CommandWorkerError("authority adapter supervision setup failed") from exc
        raise
    if pid == 0:
        adapter = None
        try:
            # os.close below deliberately severs the inherited OS handles,
            # not their Python wrappers. Freeze inherited cyclic objects in
            # this disposable child before any descriptor can be reused: a
            # stale socket finalizer would otherwise close a new adapter fd.
            # Neither process runs normal Python teardown (os._exit), and
            # even an explicit gc.collect in a trusted callback cannot
            # collect those inherited cycles. The worker's GC is untouched.
            gc.disable()
            gc.freeze()
            # Standard descriptor numbers may belong to another command's
            # lock if the parent closed a stream. Preserve only owned handles;
            # relocate a legitimately owned low fd, then install private null
            # streams so Python/native diagnostics cannot write into our pipes.
            mapping = {fd: fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3) if fd < 3 else fd
                       for fd in {send, watch_send, *retain_fds}}
            send, watch_send = mapping[send], mapping[watch_send]
            retain_fds = tuple(mapping[fd] for fd in retain_fds)
            _close_inherited_child_fds({send, watch_send, *retain_fds})
            null = os.open(os.devnull, os.O_RDWR)
            try:
                for fd in (0, 1, 2):
                    if fd != null:
                        os.dup2(null, fd)
            finally:
                if null > 2:
                    os.close(null)
            adapter = os.fork()
            if adapter == 0:
                os.close(watch_send)
                # The watchdog, not the adapter, retains the per-command lock
                # until the adapter has truly exited, even if the worker dies.
                for fd in retain_fds:
                    os.close(fd)
                try:
                    payload = json.dumps(callback()).encode("utf-8")
                    if len(payload) > MAX_AUTHORITY_BYTES:
                        os._exit(1)
                    while payload:
                        payload = payload[os.write(send, payload):]
                    os._exit(0)
                except BaseException:
                    os._exit(1)
            os.close(send)
            os.write(watch_send, str(adapter).encode("ascii"))
            os.close(watch_send)
            deadline = time.monotonic() + ADAPTER_TIMEOUT_SECONDS
            # Survives worker death; no adapter can override this watchdog.
            while time.monotonic() < deadline:
                if os.waitpid(adapter, os.WNOHANG)[0]:
                    os._exit(0)
                time.sleep(0.005)
            try:
                os.kill(adapter, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(adapter, 0)
        finally:
            # Worker death may break the startup pipe before supervision starts.
            if adapter:
                try:
                    if not os.waitpid(adapter, os.WNOHANG)[0]:
                        os.kill(adapter, signal.SIGKILL)
                        os.waitpid(adapter, 0)
                except (ChildProcessError, ProcessLookupError):
                    pass
            os._exit(0)
    os.close(send)
    os.close(watch_send)
    deadline = time.monotonic() + ADAPTER_TIMEOUT_SECONDS
    data = bytearray()
    try:
        if not _await_pipe(watch_receive, deadline):
            raise CommandWorkerError("authority adapter startup timed out")
        identity = os.read(watch_receive, 64)
        if not identity.isdigit():
            raise CommandWorkerError("authority adapter startup failed")
        while True:
            if not _await_pipe(receive, deadline):
                raise CommandWorkerError("authority adapter timed out")
            chunk = os.read(receive, MAX_AUTHORITY_BYTES + 1 - len(data))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_AUTHORITY_BYTES:
                raise CommandWorkerError("authority adapter response too large")
        try:
            return json.loads(data)
        except (ValueError, UnicodeError):
            raise CommandWorkerError("authority adapter failed or timed out") from None
    except (OSError, ValueError) as exc:
        raise CommandWorkerError("authority adapter supervision failed") from exc
    finally:
        os.close(receive)
        os.close(watch_receive)
        # Never block the scan waiting for the watchdog or signal a possibly
        # reaped/reused adapter PID from this parent.
        _finish_watchdog(pid, deadline, scope)


PRODUCED_CONTRACT = "foundry-produced-authority.v1"
SENSOR_FIELDS = {
    "availability": {"host_available"},
    "capacity": {"active_concurrency", "max_concurrency"},
    "quota": {"provider_invocation_ceiling_cents"},
    "budget": {"budget_remaining_cents", "max_cost_cents"},
    "policy": {"minimum_tier"},
}


class _AuthorityClock:
    """One wall-derived monotonic upper bound for a single authority read.

    Anchor each raw clock sample at the beginning of its (possibly slow)
    callback. Subsequent samples can only tighten the bound; a civil-clock
    rollback cannot reset work already elapsed. Deadlines stay in their
    original epoch milliseconds, so a shorter deadline learned later is
    compared to the same projection. Keep the witness private and in memory.
    """

    def __init__(self):
        self._offset_ns: int | None = None

    def record(self, wall_ms: int, started_ns: int) -> int:
        if type(wall_ms) is not int:
            raise CommandRevalidationError("invalid authority clock")
        offset = wall_ms * 1_000_000 - started_ns
        self._offset_ns = offset if self._offset_ns is None else max(self._offset_ns, offset)
        return wall_ms

    def sample(self, reader: Callable[[], int]) -> int:
        started = time.monotonic_ns()
        return self.record(reader(), started)

    def deadline(self, deadline_ms):
        from foundry.merge_boundary import AuthorityDeadline

        if self._offset_ns is None:
            raise CommandRevalidationError("invalid authority clock")
        # Match the projected-now ceil rounding; this immutable witness carries
        # the same conservative bound without resampling the civil clock.
        return AuthorityDeadline(deadline_ms, deadline_ms * 1_000_000 - self._offset_ns - 999_999)

    def projected_now(self) -> int:
        if self._offset_ns is None:
            raise CommandRevalidationError("invalid authority clock")
        return (self._offset_ns + time.monotonic_ns() + 999_999) // 1_000_000


def _lease(command):
    if command.lease is None:
        raise CommandWorkerError("leased command required for authority production")
    return {"id": command.lease.id, "worker_id": command.lease.worker_id}


def unwrap_snapshot(raw, command, now, current_head):
    from foundry.command_runtime import MAX_OBSERVATION_AGE_MS

    keys = {"contract", "binding", "lease", "head", "observed_at", "valid_until", "sources", "document"}
    if not isinstance(raw, dict) or set(raw) != keys:
        raise CommandWorkerError("invalid produced authority envelope")
    if (type(now) is not int or raw["contract"] != PRODUCED_CONTRACT or raw["binding"] != _binding_digest(command)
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
    provenance_ids = set()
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
        if observation["provenance"] in provenance_ids:
            raise CommandWorkerError("independent authority source identities must be distinct")
        provenance_ids.add(observation["provenance"])
    return raw["document"]


def snapshot_generation(directory, file, payload: bytes):
    """Private identity of the descriptor-bound directory and published file."""
    return (directory.st_dev, directory.st_ino, directory.st_uid, directory.st_mode,
            file.st_dev, file.st_ino, file.st_ctime_ns, file.st_mode, file.st_uid,
            file.st_nlink, file.st_size, hashlib.sha256(payload).hexdigest())


class AuthorityProducer:
    """No default adapters: unknown host or quota authority prevents publication."""

    def __init__(self, directory, *, canonical: Callable, sensors: dict,
                 current_head: Callable, now_ms: Callable, source_ids: dict, enabled=False):
        self.directory = Path(directory).expanduser().absolute()
        self.canonical = canonical
        self.sensors = sensors
        self.current_head = current_head
        self.now_ms = now_ms
        # Administrator/injected adapter identities, not claims from payloads.
        # These labels are routing evidence only, not host qualification.
        self.source_ids = dict(source_ids)
        self.enabled = enabled

    @staticmethod
    def _repair_private_entry(fd: int, name: str, *, directory: bool) -> None:
        """Recover an owner-private mode restricted by umask after a crash."""
        try:
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        expected = 0o700 if directory else 0o600
        valid_type = stat.S_ISDIR(before.st_mode) if directory else stat.S_ISREG(before.st_mode)
        if (not valid_type or before.st_uid != os.getuid()
                or stat.S_IMODE(before.st_mode) & ~expected
                or not directory and before.st_nlink != 1):
            raise CommandWorkerError("authority crash debris is not private")
        if stat.S_IMODE(before.st_mode) != expected:
            # The parent directory is owner-private and the name is fixed.
            # Repair the existing inode, never unlink/recreate a held lock.
            os.chmod(name, expected, dir_fd=fd, follow_symlinks=False)
            after = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise CommandWorkerError("authority crash debris generation changed")

    @contextmanager
    def _locked_snapshot(self, name):
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            directory = os.fstat(fd)
            if directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700:
                raise CommandWorkerError("authority directory must be private and owner controlled")
            lockname = f".{name}.lock"
            self._repair_private_entry(fd, lockname, directory=False)
            flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                lock = os.open(lockname, flags, 0o600, dir_fd=fd)
            except PermissionError:
                # A concurrent creator under restrictive umask may have
                # created the inode after the initial stat. Never replace it.
                self._repair_private_entry(fd, lockname, directory=False)
                lock = os.open(lockname, flags, 0o600, dir_fd=fd)
            try:
                meta = os.fstat(lock)
                if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                    raise CommandWorkerError("authority producer lock is not private")
                os.fchmod(lock, 0o600)
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise CommandWorkerError("authority command refresh already in progress") from None
                # Revoke the old positive before any adapter can fail or block.
                try:
                    os.unlink(name, dir_fd=fd)
                except FileNotFoundError:
                    pass
                os.fsync(fd)
                # Fixed private staging names bound crash debris to this command.
                staging = f".{name}.staging"
                self._repair_private_entry(fd, staging, directory=True)
                try:
                    staging_fd = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except FileNotFoundError:
                    pass
                else:
                    try:
                        try:
                            os.unlink(name, dir_fd=staging_fd)
                        except FileNotFoundError:
                            pass
                    finally:
                        os.close(staging_fd)
                    os.rmdir(staging, dir_fd=fd)
                try:
                    os.unlink(f".{name}.pending", dir_fd=fd)
                except FileNotFoundError:
                    pass
                os.fsync(fd)
                yield fd, lock
            finally:
                os.close(lock)
        finally:
            os.close(fd)

    def publish(self, command, *, with_generation=False, _clock=None):
        from foundry.command_runtime import _IDENTIFIER

        if not isinstance(command.id, str) or _IDENTIFIER.fullmatch(command.id) is None:
            raise CommandWorkerError("invalid command identity")
        if not self.enabled:
            raise CommandWorkerError("authority producer disabled")
        name = f"{command.id}.json"
        try:
            with self._locked_snapshot(name) as (directory_fd, lock_fd):
                path, generation = self._publish(command, name, directory_fd, lock_fd, _clock or _AuthorityClock())
                return (path, generation) if with_generation else path
        except OSError as exc:
            raise CommandWorkerError("private authority publication unavailable") from exc

    def _assert_configured_directory(self, directory_fd):
        # The configured path must still name the locked directory. Only read
        # through the path; all mutations remain anchored to directory_fd.
        directory = os.fstat(directory_fd)
        try:
            configured = os.stat(self.directory, follow_symlinks=False)
        except OSError:
            raise CommandWorkerError("published authority generation changed") from None
        if ((configured.st_dev, configured.st_ino) != (directory.st_dev, directory.st_ino)
                or not stat.S_ISDIR(configured.st_mode)
                or configured.st_uid != os.getuid() or stat.S_IMODE(configured.st_mode) != 0o700):
            raise CommandWorkerError("published authority generation changed")

    def _publish(self, command, filename, directory_fd, lock_fd, clock):
        from foundry.command_runtime import (
            FileAuthoritySource, MAX_AUTHORITY_BYTES, AUTHORITY_CONTRACT,
            RECIPE_AUTHORITY_CONTRACT,
        )

        if set(self.sensors) != set(SENSOR_FIELDS) or any(not callable(s) for s in self.sensors.values()):
            raise CommandWorkerError("independent authority source absent")
        binding, lease = _binding_digest(command), _lease(command)

        def read(callback):
            return _bounded_read(callback, close_fds=(directory_fd, lock_fd),
                                 retain_fds=(lock_fd,), scope=(str(self.directory), command.id))

        def current_head():
            return read(self.current_head)

        def raw_now_ms():
            return read(self.now_ms)
        # Start before the first potentially slow authority observation. In
        # particular staging validation, temporary fsync, rename and directory
        # fsync all share the same witness through the final configured name.
        started = time.monotonic_ns()
        first_now, head, canonical, readings = read(lambda: (
            self.now_ms(), self.current_head(), self.canonical(command),
            {name: sensor(command) for name, sensor in self.sensors.items()},
        ))
        clock.record(first_now, started)
        sources = {"canonical": canonical, **readings}
        if (set(self.source_ids) != set(sources)
                or any(not isinstance(value, str) or not value.strip() for value in self.source_ids.values())
                or len(set(self.source_ids.values())) != len(sources)):
            raise CommandWorkerError("independent authority source identities unavailable")
        for name, reading in sources.items():
            if (not isinstance(reading, dict)
                    or set(reading) != {"value", "provenance", "observed_at", "valid_until"}
                    or reading["provenance"] != self.source_ids[name]):
                raise CommandWorkerError("invalid independent authority observation")
        # Copy JSON data; caller mutation must not affect publication.
        document = json.loads(json.dumps(canonical["value"]))
        if (not isinstance(document, dict) or "local" in document
                or not isinstance(document.get("contract"), str)
                or document["contract"] not in {AUTHORITY_CONTRACT, RECIPE_AUTHORITY_CONTRACT}):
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
        now = clock.sample(raw_now_ms)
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
        unwrap_snapshot(envelope, command, now, current_head)
        if clock.projected_now() >= expiry:
            raise CommandWorkerError("produced authority expired")
        encoded = _canonical(envelope)
        if len(encoded) > MAX_AUTHORITY_BYTES:
            raise CommandWorkerError("authority snapshot too large")
        # Validate with the same reader before the only externally visible rename.
        staging = f".{filename}.staging"
        os.mkdir(staging, mode=0o700, dir_fd=directory_fd)
        staging_fd = None
        try:
            # The command's lock belongs to directory_fd. Every stage path is
            # relative to that same inode, even if a parent alias moves.
            self._repair_private_entry(directory_fd, staging, directory=True)
            staging_fd = os.open(staging, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            descriptor = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=staging_fd)
            with os.fdopen(descriptor, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
                stream.flush()
                staged_generation = snapshot_generation(os.fstat(staging_fd), os.fstat(stream.fileno()), encoded)
            FileAuthoritySource._validate_staging(
                staging_fd, command, now_ms=raw_now_ms, current_head=current_head,
                expected_generation=staged_generation, _clock=clock,
            )
        finally:
            if staging_fd is not None:
                try:
                    try:
                        os.unlink(filename, dir_fd=staging_fd)
                    except FileNotFoundError:
                        pass
                finally:
                    os.close(staging_fd)
            os.rmdir(staging, dir_fd=directory_fd)
        if binding != _binding_digest(command) or lease != _lease(command):
            raise CommandWorkerError("authority command changed during production")
        unwrap_snapshot(envelope, command, clock.sample(raw_now_ms), current_head)
        if clock.projected_now() >= expiry:
            raise CommandWorkerError("produced authority expired")
        temporary = f".{filename}.pending"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory_fd)
        renamed = False
        try:
            with os.fdopen(descriptor, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
                pending = os.fstat(stream.fileno())
            self._assert_configured_directory(directory_fd)
            publication_started = time.monotonic_ns()
            publication_sample, publication_head = read(lambda: (self.now_ms(), self.current_head()))
            clock.record(publication_sample, publication_started)
            if binding != _binding_digest(command) or lease != _lease(command):
                raise CommandWorkerError("authority command changed during production")
            unwrap_snapshot(envelope, command, publication_sample, lambda: publication_head)
            if clock.projected_now() >= expiry:
                raise CommandWorkerError("produced authority expired")
            os.replace(temporary, filename, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            renamed = True
            try:
                os.fsync(directory_fd)
                # Revalidate after the potentially slow rename/fsync, using
                # the same bounded sources. Account for all remaining time
                # through the final configured-name witness.
                confirmed_started = time.monotonic_ns()
                confirmed_now, confirmed_head = read(lambda: (self.now_ms(), self.current_head()))
                clock.record(confirmed_now, confirmed_started)
                if confirmed_now < now:
                    raise CommandWorkerError("invalid authority publication clock")
                # Prove generation under the owned descriptor, then witness
                # the configured filename at the last observation.
                directory = os.fstat(directory_fd)
                published = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
                if ((published.st_dev, published.st_ino) != (pending.st_dev, pending.st_ino)
                        or not stat.S_ISREG(published.st_mode) or published.st_nlink != 1
                        or published.st_uid != os.getuid() or stat.S_IMODE(published.st_mode) != 0o600
                        or directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700):
                    raise CommandWorkerError("published authority generation changed")
                self._assert_configured_directory(directory_fd)
                named = os.stat(self.directory / filename, follow_symlinks=False)
                generation = snapshot_generation(directory, published, encoded)
                if snapshot_generation(directory, named, encoded) != generation:
                    raise CommandWorkerError("published authority generation changed")
                if binding != _binding_digest(command) or lease != _lease(command):
                    raise CommandWorkerError("authority command changed during production")
                unwrap_snapshot(envelope, command, confirmed_now, lambda: confirmed_head)
                if clock.projected_now() >= expiry:
                    raise CommandWorkerError("produced authority expired")
            except (OSError, CommandWorkerError):
                # Any post-rename failure revokes only the name in our locked
                # directory. Never use the potentially moved configured path.
                try:
                    os.unlink(filename, dir_fd=directory_fd)
                except FileNotFoundError:
                    pass
                os.fsync(directory_fd)
                raise
            return self.directory / filename, generation
        finally:
            if not renamed:
                os.unlink(temporary, dir_fd=directory_fd)


class RefreshingAuthoritySource:
    """Injected worker source: no cached positive fallback when an adapter fails."""

    def __init__(self, producer: AuthorityProducer):
        from foundry.command_runtime import FileAuthoritySource

        self.producer = producer
        self.now_ms = lambda: self._read(producer.now_ms)
        self.reader = FileAuthoritySource(
            producer.directory, now_ms=self.now_ms, current_head=lambda: self._read(producer.current_head),
            _track_configured_directory=True,
        )

    @staticmethod
    def _read(callback):
        try:
            return _bounded_read(callback)
        except CommandWorkerError as exc:
            raise CommandRevalidationError(str(exc)) from exc

    def load(self, command):
        try:
            clock = _AuthorityClock()
            _, generation = self.producer.publish(command, with_generation=True, _clock=clock)
            return self.reader.load(command, expected_generation=generation, _clock=clock)
        except CommandWorkerError as exc:
            # Worker scans report this command refused and continue independently.
            raise CommandRevalidationError(str(exc)) from exc
