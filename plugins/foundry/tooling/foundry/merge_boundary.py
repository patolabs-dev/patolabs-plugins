"""Private subprocess bridge for checking the named gate at the write boundary."""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from contextlib import suppress
from contextlib import contextmanager


class BoundaryRefused(SystemExit):
    """The trusted child stopped in its final read/check, before calling merge."""


class KnownMergeNotDispatched(RuntimeError):
    """Only raised by the bridge parent after an explicit pre-write report."""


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

    def authorize():
        try:
            coordinates = _read(parent)
            deadline = check(coordinates)
            monotonic = time.monotonic_ns()
            wall_ns = time.time_ns()
            if type(deadline) is not int:
                raise ValueError("named merge deadline elapsed")
            invoked.append(True)
            _send(parent, {
                "deadline_ms": deadline,
                "monotonic_ns": monotonic + deadline * 1_000_000 - wall_ns,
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


def require_live_deadline(approved):
    if (not isinstance(approved, dict) or set(approved) != {"deadline_ms", "monotonic_ns"}
            or any(type(value) is not int for value in approved.values())
            or time.time_ns() // 1_000_000 >= approved["deadline_ms"]
            or time.monotonic_ns() >= approved["monotonic_ns"]):
        raise BoundaryRefused("named merge boundary deadline unavailable or elapsed")


def main(argv=None):
    """Called only by the campaign runner for a named merge."""
    from foundry import issue

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 4 or not args[2].isdigit() or int(args[2]) < 3:
        raise SystemExit("named merge boundary unavailable")
    with socket.socket(fileno=int(args[2])) as peer:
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
                    or set(approved) != {"deadline_ms", "monotonic_ns"}
                    or any(type(value) is not int for value in approved.values())):
                raise SystemExit("named merge boundary refused")
            admitted = True
            return approved

        try:
            issue.merge(args[0], args[1], before_codehost_write=before_write, ci_effect_id=args[3])
        except BoundaryRefused:
            if admitted:
                with suppress(OSError):
                    _send(peer, {"merge_dispatch": "not_started"})
            raise


if __name__ == "__main__":
    main()
