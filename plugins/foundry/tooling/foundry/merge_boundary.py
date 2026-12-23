"""Private subprocess bridge for checking the named gate at the write boundary."""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from contextlib import suppress
from contextlib import contextmanager
from dataclasses import dataclass


class BoundaryRefused(SystemExit):
    """The trusted child stopped in its final read/check, before calling merge."""


class KnownMergeNotDispatched(RuntimeError):
    """Only raised by the bridge parent after an explicit pre-write report."""


def sample_authority_clock(now_ms=None):
    """Sample monotonic before wall time (conservative under scheduling delay)."""
    monotonic = time.monotonic_ns()
    wall = time.time_ns() if now_ms is None else now_ms() * 1_000_000 + 999_999
    return monotonic, wall


def bound_authority_clock(deadline_ms, before, after):
    """A remote read can only reduce the original monotonic authorization."""
    if type(deadline_ms) is not int:
        return None
    if after[0] < before[0] or after[1] < before[1]:
        return None
    return min(sample[0] + deadline_ms * 1_000_000 - sample[1] for sample in (before, after))


def authority_clock_live(deadline_ms, deadline_ns, checked, current):
    return (type(deadline_ns) is int and current[0] >= checked[0]
            and current[1] >= checked[1] and current[0] < deadline_ns
            and current[1] < deadline_ms * 1_000_000)



@dataclass(frozen=True)
class AuthorityDeadline:
    """Private in-process witness; lowering a wall expiry lowers its monotonic bound."""

    deadline_ms: int
    monotonic_ns: int

    def __post_init__(self):
        if type(self.deadline_ms) is not int or type(self.monotonic_ns) is not int:
            raise ValueError("invalid authority deadline")

    @classmethod
    def sampled(cls, deadline_ms, before, after):
        bound = bound_authority_clock(deadline_ms, before, after)
        return cls(deadline_ms, bound) if bound is not None else None

    def restrict(self, deadline_ms):
        deadline = min(self.deadline_ms, deadline_ms)
        return AuthorityDeadline(deadline, self.monotonic_ns - (self.deadline_ms - deadline) * 1_000_000)

    def intersect(self, other):
        deadline = min(self.deadline_ms, other.deadline_ms)
        return AuthorityDeadline(deadline, min(self.restrict(deadline).monotonic_ns,
                                               other.restrict(deadline).monotonic_ns))

    def live(self, current):
        return current[0] < self.monotonic_ns and current[1] < self.deadline_ms * 1_000_000


def _send(sock, value):
    sock.sendall(json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode() + b"\n")


def _read(sock):
    with sock.makefile("rb") as stream:
        raw = stream.readline(4097)
    if len(raw) > 4096 or not raw.endswith(b"\n"):
        raise ValueError("invalid merge boundary message")
    return json.loads(raw)


@contextmanager
def bridge(check):
    """Expose a one-shot, inherited socket, not an actor, token or verdict in argv."""
    parent, child = socket.socketpair()
    parent.settimeout(45)
    failure = []
    invoked = []
    not_dispatched = []
    opened = sample_authority_clock()

    def authorize():
        try:
            coordinates = _read(parent)
            before = sample_authority_clock()
            deadline, issue_version = check(coordinates)
            after = sample_authority_clock()
            if type(deadline) is not int or type(issue_version) is not int or issue_version <= 0:
                raise ValueError("named merge deadline elapsed")
            precheck = bound_authority_clock(deadline, opened, before)
            postcheck = bound_authority_clock(deadline, before, after)
            monotonic = min(precheck, postcheck) if precheck is not None and postcheck is not None else None
            invoked.append(True)
            _send(parent, {
                "deadline_ms": deadline,
                "issue_version": issue_version,
                # The persistent marker may already be set. A closed bound
                # makes the child emit its exact no-dispatch report, never a write.
                "monotonic_ns": monotonic if monotonic is not None else 0,
            })
        except Exception as exc:
            failure.append(exc)
            with suppress(OSError):
                _send(parent, False)
            return
        # The inherited peer alone can report a definite pre-write refusal. EOF,
        # timeout, invalid data and any post-write failure are ambiguous.
        with suppress(OSError, ValueError):
            if _read(parent) == {"merge_dispatch": "not_started"}:
                not_dispatched.append(True)

    thread = threading.Thread(target=authorize, daemon=True)
    thread.start()
    try:
        yield child.fileno(), invoked, failure, not_dispatched
    finally:
        child.close()
        thread.join(timeout=45)
        with suppress(OSError):
            parent.shutdown(socket.SHUT_RDWR)
        parent.close()


def require_live_deadline(approved, *, checked=None):
    current = sample_authority_clock()
    if (not isinstance(approved, dict) or set(approved) != {"deadline_ms", "monotonic_ns", "issue_version"}
            or any(type(value) is not int for value in approved.values())
            or approved["issue_version"] <= 0
            or current[1] >= approved["deadline_ms"] * 1_000_000
            or current[0] >= approved["monotonic_ns"]
            or (checked is not None and not authority_clock_live(
                approved["deadline_ms"], approved["monotonic_ns"], checked, current,
            ))):
        raise BoundaryRefused("named merge boundary deadline unavailable or elapsed")


def main(argv=None):
    """Called only by the campaign runner for a named merge."""
    from foundry import issue

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 5 or not args[3].isdigit() or int(args[3]) < 3:
        raise SystemExit("named merge boundary unavailable")
    with socket.socket(fileno=int(args[3])) as peer:
        peer.settimeout(45)

        admitted = False

        def before_write(**coordinates):
            nonlocal admitted
            try:
                _send(peer, coordinates)
                approved = _read(peer)
            except (OSError, ValueError):
                approved = None
            if (not isinstance(approved, dict)
                    or set(approved) != {"deadline_ms", "monotonic_ns", "issue_version"}
                    or any(type(value) is not int for value in approved.values())
            or approved["issue_version"] <= 0):
                raise SystemExit("named merge boundary refused")
            admitted = True
            return approved

        try:
            issue.merge(args[1], args[2], before_codehost_write=before_write,
                        ci_effect_id=args[4], review_effect_id=args[0])
        except BoundaryRefused:
            if admitted:
                with suppress(OSError):
                    _send(peer, {"merge_dispatch": "not_started"})
            raise


if __name__ == "__main__":
    # Executed by absolute path with -I -S from the installed tooling. Never
    # resolve Python code from the candidate cwd, environment, or site hooks.
    if not sys.flags.isolated or not sys.flags.no_site or __package__:
        raise SystemExit("isolated named merge boundary required")
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # Match the canonical exception type imported by foundry.issue.
    sys.modules["foundry.merge_boundary"] = sys.modules[__name__]
    main()
