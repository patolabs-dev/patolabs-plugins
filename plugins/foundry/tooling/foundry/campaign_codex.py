"""Offline qualification for a proposal-only Codex campaign boundary.

No process launcher or campaign provider is exposed by this module. Fixtures
exercise the boundary without becoming authorization or host evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from uuid import UUID

PERMISSIONS = "read-only;network-disabled;no-approval-escalation"
REQUIRED_OBSERVATIONS = (
    "authentication", "permission_mode", "worktree_isolation",
    "credentials_isolation", "execution_limit", "quota_limit",
)
MAX_TRACE_BYTES = 64 * 1024
MAX_PROPOSAL_BYTES = 16 * 1024
_HEX_SHA = re.compile(r"[0-9a-f]{40}")


def _uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("non-finite JSON value")


def _decode(raw: bytes):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique,
                      parse_constant=_reject_constant)


def _binding(value):
    if (type(value) is not dict or set(value) != {"operation_id", "worktree_id", "base_sha"}
            or not _uuid(value["operation_id"])
            or not _uuid(value["worktree_id"])
            or type(value["base_sha"]) is not str
            or not _HEX_SHA.fullmatch(value["base_sha"])):
        raise ValueError("invalid work binding")
    # Snapshot validated scalar coordinates; a caller may reuse/mutate its fixture.
    return dict(value)


def _trace(raw: bytes, expected_id: str | None):
    if not raw or len(raw) > MAX_TRACE_BYTES or not raw.endswith(b"\n"):
        raise ValueError("incomplete or oversized trace")
    events = [_decode(line) for line in raw.split(b"\n")[:-1]]
    if any(type(event) is not dict for event in events) or len(events) != 4:
        raise ValueError("unexpected event stream")
    start, turn, item, done = events
    observed_id = start.get("thread_id")
    if (set(start) != {"type", "thread_id"} or start["type"] != "thread.started"
            or not _uuid(observed_id) or expected_id not in (None, observed_id)
            or turn != {"type": "turn.started"}
            or set(item) != {"type", "item"} or item["type"] != "item.completed"
            or type(item["item"]) is not dict
            or set(item["item"]) != {"id", "type", "text"}
            or item["item"]["type"] != "agent_message"
            or type(item["item"]["id"]) is not str
            or not item["item"]["id"]
            or set(done) != {"type", "usage"} or done["type"] != "turn.completed"):
        raise ValueError("unproven exact proposal-only turn")
    proposal = item["item"]["text"]
    if (type(proposal) is not str or not proposal.strip()
            or len(proposal.encode("utf-8")) > MAX_PROPOSAL_BYTES):
        raise ValueError("invalid proposal")
    usage = done["usage"]
    if (type(usage) is not dict
            or not {"input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                    "output_tokens"} <= usage.keys()
            or usage.keys() - {"input_tokens", "cached_input_tokens", "output_tokens",
                               "cache_write_input_tokens", "reasoning_output_tokens"}
            or any(type(v) is not int or v < 0 for v in usage.values())
            # A requested model turn with a nonempty proposal cannot report
            # an empty total input or output. Zero cache/reasoning is valid.
            or usage["input_tokens"] <= 0 or usage["output_tokens"] <= 0
            or usage["cached_input_tokens"] > usage["input_tokens"]
            or usage.get("reasoning_output_tokens", 0) >= usage["output_tokens"]):
        raise ValueError("usage unavailable")
    # Cache reads and reasoning are already included in the native totals.
    return observed_id, proposal, (
        usage["input_tokens"] + usage["cache_write_input_tokens"] + usage["output_tokens"]
    )


def qualify_fixture(fixture: object) -> dict:
    """Check synthetic observations; never grant a permission, retry or launch."""
    result = {"source": "fixture", "adapter_enabled": False,
              "fallback": None, "launch": False}
    if type(fixture) is not dict or set(fixture) != {
        "observations", "binding", "intent", "prior_receipt", "trace", "bounds",
    }:
        return {**result, "status": "blocked", "reason": "invalid_fixture"}
    intent = fixture["intent"]
    if type(intent) is not str or intent not in ("new", "resume"):
        return {**result, "status": "blocked", "reason": "invalid_intent"}
    evidence = fixture["observations"]
    if type(evidence) is not dict or evidence.keys() - set(REQUIRED_OBSERVATIONS):
        return {**result, "status": "blocked", "reason": "invalid_observation"}
    for check in REQUIRED_OBSERVATIONS:
        observation = evidence.get(check)
        expected = PERMISSIONS if check == "permission_mode" else "verified"
        if observation != expected:
            reason = "unavailable" if observation == "unavailable" else "unknown"
            return {**result, "status": "blocked", "reason": check + "_" + reason}
    bounds = fixture["bounds"]
    if (type(bounds) is not dict or set(bounds) != {
            "deadline_ms", "elapsed_ms", "token_ceiling", "exit_code",
    } or any(type(value) is not int for value in bounds.values())
            or bounds["deadline_ms"] <= 0 or bounds["token_ceiling"] <= 0
            or bounds["elapsed_ms"] < 0):
        return {**result, "status": "blocked", "reason": "limits_unproven"}
    if bounds["elapsed_ms"] >= bounds["deadline_ms"] or bounds["exit_code"] != 0:
        return {**result, "status": "blocked", "reason": "process_not_successful"}
    try:
        binding = _binding(fixture["binding"])
    except ValueError:
        return {**result, "status": "blocked", "reason": "invalid_work_binding"}
    receipt = fixture["prior_receipt"]
    expected_id = None
    if intent == "resume":
        if (type(receipt) is not dict or set(receipt) != {"binding", "session_id"}
                or receipt["binding"] != binding or not _uuid(receipt["session_id"])):
            return {**result, "status": "blocked", "reason": "resume_identity_unproven"}
        expected_id = receipt["session_id"]
    elif receipt is not None:
        return {**result, "status": "blocked", "reason": "unexpected_prior_receipt"}
    try:
        if type(fixture["trace"]) is not str:
            raise ValueError("missing trace")
        observed_id, proposal, token_count = _trace(fixture["trace"].encode("utf-8"), expected_id)
    except (ValueError, RecursionError):
        return {**result, "status": "blocked", "reason": "native_trace_unproven"}
    if token_count > bounds["token_ceiling"]:
        return {**result, "status": "blocked", "reason": "quota_exceeded"}
    return {
        **result, "status": "fixture_passed",
        "session_match": "exact" if expected_id else "new_fixture",
        "receipt": {"binding": binding, "session_id": observed_id},
        "proposal_sha256": hashlib.sha256(proposal.encode("utf-8")).hexdigest(),
        "runtime_evidence": "unknown",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, type=Path)
    args = parser.parse_args()
    try:
        with args.fixture.open("rb") as stream:
            raw = stream.read(2 * MAX_TRACE_BYTES + 1)
        if len(raw) > 2 * MAX_TRACE_BYTES:
            raise ValueError("oversized fixture")
        fixture = _decode(raw)
    except (OSError, ValueError, RecursionError):
        fixture = None
    result = qualify_fixture(fixture)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["status"] == "fixture_passed" else 2)


if __name__ == "__main__":
    main()
