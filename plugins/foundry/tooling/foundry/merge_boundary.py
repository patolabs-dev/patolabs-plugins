"""Private subprocess bridge for checking the named gate at the write boundary."""
from __future__ import annotations

import json
import socket
import sys
import threading
from contextlib import suppress
from contextlib import contextmanager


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

    def authorize():
        try:
            coordinates = _read(parent)
            check(coordinates)
            invoked.append(True)
            _send(parent, True)
        except Exception as exc:
            failure.append(exc)
            try:
                _send(parent, False)
            except OSError:
                pass

    thread = threading.Thread(target=authorize, daemon=True)
    thread.start()
    try:
        yield child.fileno(), invoked, failure
    finally:
        child.close()
        with suppress(OSError):
            parent.shutdown(socket.SHUT_RDWR)
        parent.close()
        thread.join(timeout=45)


def main(argv=None):
    """Called only by the campaign runner for a named merge."""
    from foundry import issue

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 4 or not args[2].isdigit() or int(args[2]) < 3:
        raise SystemExit("named merge boundary unavailable")
    with socket.socket(fileno=int(args[2])) as peer:
        peer.settimeout(45)

        def before_write(**coordinates):
            try:
                _send(peer, coordinates)
                approved = _read(peer)
            except (OSError, ValueError):
                approved = None
            if approved is not True:
                raise SystemExit("named merge boundary refused")

        issue.merge(args[0], args[1], before_codehost_write=before_write, ci_effect_id=args[3])


if __name__ == "__main__":
    main()
