"""Validate a freshly read DevHub recipe consent; never author or persist one."""
from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from foundry.merge_boundary import AuthorityDeadline, sample_authority_clock

SCHEMA = "devhub-foundry-recipe-consent.v2"
MODE_SCHEMA = "devhub-foundry-recipe-mode.v2"
PLAN_SCHEMA = "devhub-foundry-recipe-plan.v2"
ACTOR = re.compile(r"human:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
BINDING_KEYS = frozenset({
    "project", "command_id", "command_version", "campaign_id", "attempt_id", "attempt",
    "issue", "issue_version", "pause_sequence", "pr_url", "head_sha", "review_digest", "ci_digest",
    "effect_id", "binding_digest", "request_id", "requested_actor", "expires_at",
    "access_epoch", "governance_version",
})


def _binding_shape(binding: Mapping[str, object]) -> bool:
    return all(isinstance(value, str) and pattern.fullmatch(value) is not None
               for value, pattern in (
                   (binding["requested_actor"], ACTOR), (binding["head_sha"], SHA),
                   (binding["review_digest"], DIGEST), (binding["ci_digest"], DIGEST),
                   (binding["binding_digest"], DIGEST),
               ))


def verified_receipt_id(
    payload: object, *, authoritative: Mapping[str, Any], now_ms: int,
) -> str | None:
    """Return identity only for an exact, current, independently supplied binding.

    Callers must get payload from the authenticated no-cache endpoint while
    holding the corresponding lease, and construct authoritative from current
    pending request, governance and independently rechecked local evidence.
    An event, a stored old payload, or the payload's own binding is not that input.
    """
    if not isinstance(payload, dict) or set(payload) != {
        "schema_version", "receipt_id", "actor", "accepted_at", "binding",
    } or payload["schema_version"] != SCHEMA:
        return None
    binding = payload["binding"]
    if (not isinstance(binding, dict)
            or set(binding) != BINDING_KEYS or set(authoritative) != BINDING_KEYS
            or any(type(binding[k]) is not type(authoritative[k])
                   or binding[k] != authoritative[k] for k in BINDING_KEYS)):
        return None
    accepted = payload["accepted_at"]
    expires = binding["expires_at"]
    if (type(now_ms) is not int or type(accepted) is not int or type(expires) is not int
            or not 0 < accepted <= now_ms < expires):
        return None
    if not _binding_shape(binding) or payload["actor"] != binding["requested_actor"]:
        return None
    identity = payload["receipt_id"]
    return identity if isinstance(identity, str) and re.fullmatch(r"[a-zA-Z0-9._:-]{1,120}", identity) else None


@dataclass(frozen=True)
class VerifiedRecipeAuthority:
    receipt_id: str
    deadline_ms: int
    issue_version: int
    deadline: AuthorityDeadline | None = None


@dataclass(frozen=True)
class DevHubConsentPort:
    read_fresh: Callable[[Mapping[str, object]], tuple | None]

    def _checked(self, now_ms, local):
        current = self.read_fresh(local)
        if current is None:
            return None
        payload, authoritative = current[:2]
        if any(authoritative.get(k) != v for k, v in local.items()):
            return None
        identity = verified_receipt_id(payload, authoritative=authoritative, now_ms=now_ms)
        return (identity, authoritative, current[2:]) if identity is not None else None

    def read_authority(self, *, now_ms: int, **local: object) -> str | None:
        checked = self._checked(now_ms, local)
        return checked[0] if checked is not None else None

    def read_deadline(self, *, now_ms: int, **local: object) -> int | None:
        evidence = self.read_verified_authority(now_ms=now_ms, **local)
        return evidence.deadline_ms if evidence is not None else None

    def read_merge_authority(self, *, now_ms: int, **local: object) -> tuple[int, int] | None:
        evidence = self.read_verified_authority(now_ms=now_ms, **local)
        return (evidence.deadline_ms, evidence.issue_version) if evidence is not None else None

    def read_verified_authority(self, *, now_ms: int, **local: object) -> VerifiedRecipeAuthority | None:
        checked = self._checked(now_ms, local)
        if checked is None:
            return None
        receipt_id, binding, lease = checked
        if len(lease) != 1 or (not isinstance(lease[0], AuthorityDeadline) and type(lease[0]) is not int):
            return None
        version = binding["issue_version"]
        witness = lease[0] if isinstance(lease[0], AuthorityDeadline) else None
        end = witness.deadline_ms if witness is not None else lease[0]
        if type(version) is not int or version <= 0 or now_ms >= end:
            return None
        end = min(binding["expires_at"], end)
        return VerifiedRecipeAuthority(receipt_id, end, version,
                                       witness.restrict(end) if witness is not None else None)


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key in recipe consent response")
        result[key] = value
    return result


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RecipeConsentHttpReader:
    """QA HTTP transport with per-read lease; no cache or decision writes."""

    def __init__(self, base: str, token: str, *, timeout: float = 2):
        origin = urllib.parse.urlsplit(base)
        # This draft is intentionally unreachable from production.
        if (origin.scheme != "http" or origin.hostname != "127.0.0.1"
                or origin.port is None or origin.path not in ("", "/")
                or origin.username is not None or origin.query or origin.fragment):
            raise ValueError("recipe consent QA requires an isolated loopback origin")
        if not re.fullmatch(r"[a-zA-Z0-9._-]{24,120}", token):
            raise ValueError("invalid credential")
        self.base, self._token, self.timeout = base.rstrip("/"), token, timeout

    @classmethod
    def from_scoped_client(cls, client):
        """Reuse only the exact origin and service credential of the command client."""
        from foundry.trackers.devhub import validate_base_url

        validate_base_url(client.url)
        parsed = urllib.parse.urlsplit(client.url)
        if parsed.path not in ("", "/"):
            raise ValueError("recipe consent requires the configured DevHub origin")
        obj = cls.__new__(cls)
        obj.base, obj._token, obj.timeout = client.url.rstrip("/"), client.token, client.timeout
        return obj

    def _effect_path(self, project: str, command_id: str, effect_id: str) -> str:
        if any(not isinstance(s, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", s) is None
               for s in (project, command_id, effect_id)):
            raise ValueError("invalid recipe consent coordinates")
        return f"/api/tracker/v1/projects/{project}/commands/{command_id}"

    def _request(self, method: str, path: str, *, status: int, payload: object = None,
                 contract: str = SCHEMA, lease_id: str | None = None) -> object:
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json",
                   "Cache-Control": "no-store"}
        if lease_id is not None:
            if not isinstance(lease_id, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", lease_id) is None:
                return None
            headers["X-DevHub-Recipe-Lease"] = lease_id
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
        request = urllib.request.Request(self.base + path, headers=headers, data=body, method=method)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                if (response.status != status or response.headers.get_content_type() != "application/json"
                        or response.headers.get("X-DevHub-Contract") != contract):
                    return None
                raw = response.read(65_537)
                if len(raw) > 65_536:
                    return None
                return json.loads(raw, object_pairs_hook=_no_duplicate_keys)
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def get(self, *, project: str, command_id: str, request_id: str, lease_id: str) -> object:
        path = self._effect_path(project, command_id, request_id)
        return self._request("GET", f"{path}/recipe-consents/{request_id}", status=200, lease_id=lease_id) if lease_id else None

    def mode(self, *, command: Any) -> str | None:
        path = self._effect_path(command.project, command.id, command.preview_id)
        response = self._request("GET", f"{path}/recipe-mode", status=200, contract=MODE_SCHEMA)
        if (not isinstance(response, dict) or set(response) != {
            "schema_version", "project", "command_id", "preview_id", "recipe_mode",
        } or response["schema_version"] != MODE_SCHEMA
                or response["project"] != command.project or response["command_id"] != command.id
                or response["preview_id"] != command.preview_id
                or response["recipe_mode"] not in ("local-v1", "named-v2")):
            return None
        return response["recipe_mode"]

    def plan(self, *, project: str, command_id: str, preview_id: str) -> object:
        self._effect_path(project, command_id, preview_id)
        return self._request(
            "GET", f"/api/tracker/v1/projects/{project}/recipe-plans/{preview_id}",
            status=200, contract=PLAN_SCHEMA,
        )

    def assignment(self, *, project: str, command_id: str, issue: str) -> dict | None:
        path = self._effect_path(project, command_id, issue)
        response = self._request("GET", f"{path}/recipe-assignment/{issue}", status=200)
        if not isinstance(response, dict) or response.get("schema_version") != SCHEMA:
            return None
        return {("eligible_actor" if k == "requested_actor" else k): v
                for k, v in response.items() if k != "schema_version"}

    def pending(self, *, project: str, command_id: str, effect_id: str, lease_id: str) -> dict | None:
        path = self._effect_path(project, command_id, effect_id)
        if not lease_id:
            return None
        response = self._request("GET", f"{path}/recipe-requests/{effect_id}", status=200, lease_id=lease_id)
        if (not isinstance(response, dict) or set(response) != {"schema_version", "binding"}
                or response["schema_version"] != SCHEMA or not isinstance(response["binding"], dict)
                or set(response["binding"]) != BINDING_KEYS):
            return None
        return response["binding"]

    def publish(self, *, project: str, command_id: str, effect_id: str,
                binding: Mapping[str, object], lease_id: str) -> bool:
        path = self._effect_path(project, command_id, effect_id)
        if (not lease_id or set(binding) != BINDING_KEYS or binding["project"] != project
                or binding["command_id"] != command_id or binding["effect_id"] != effect_id
                or binding["request_id"] != effect_id):
            return False
        read = self._request(
            "POST", f"{path}/recipe-requests/{effect_id}", status=201,
            payload={"schema_version": SCHEMA, "binding": dict(binding)}, lease_id=lease_id,
        )
        return (isinstance(read, dict) and set(read) == {"schema_version", "request_id", "checked_at"}
                and read["schema_version"] == SCHEMA and read["request_id"] == effect_id
                and type(read["checked_at"]) is int and read["checked_at"] > 0)


@dataclass(frozen=True)
class BoundPending:
    binding: Mapping[str, Any]
    deadline: AuthorityDeadline


def leased_consent_port(
    *, project: str, command_id: str, lease_id: str, worker_id: str,
    now_ms: Callable[[], int], read_command: Callable[[str], Any],
    read_binding: Callable[[Mapping[str, object]], Mapping[str, Any] | BoundPending | None],
    read_receipt: Callable[..., object],
) -> DevHubConsentPort:
    """Bind QA port to an already-held lease and independent pending snapshot."""

    def guard(command, sample):
        lease = command.lease
        return (
            command.id == command_id and command.project == project
            and not command.projection_stale and command.state in {"paused", "running"}
            and lease is not None and lease.id == lease_id and lease.worker_id == worker_id
            and lease.expires_at * 1_000_000 > sample[1]
        )

    def fresh(local):
        opened = sample_authority_clock(now_ms)
        before = read_command(command_id)
        before_sample = sample_authority_clock(now_ms)
        if not guard(before, before_sample):
            return None
        read = read_binding(local)
        expected = read.binding if isinstance(read, BoundPending) else read
        if (expected is None or expected.get("project") != project
                or expected.get("command_id") != command_id
                or expected.get("request_id") != local.get("effect_id")
                or (before.state == "paused" and (
                    type(expected.get("command_version")) is not int
                    or type(expected.get("pause_sequence")) is not int
                    or before.version < expected["command_version"]
                    or before.next_event_sequence != expected["pause_sequence"]
                ))):
            return None
        expected = dict(expected)
        payload = read_receipt(
            project=project, command_id=command_id, request_id=expected["request_id"], lease_id=lease_id,
        )
        reread = read_binding(local)
        current_binding = reread.binding if isinstance(reread, BoundPending) else reread
        after = read_command(command_id)
        after_sample = sample_authority_clock(now_ms)
        if (current_binding != expected or not guard(after, after_sample) or before.version != after.version
                or before.state != after.state
                or before.next_event_sequence != after.next_event_sequence):
            return None
        final = sample_authority_clock(now_ms)
        if type(expected.get("expires_at")) is not int:
            return None
        end = min(before.lease.expires_at, after.lease.expires_at, expected["expires_at"])
        bounds = [AuthorityDeadline.sampled(end, opened, before_sample),
                  AuthorityDeadline.sampled(end, before_sample, after_sample),
                  AuthorityDeadline.sampled(end, after_sample, final)]
        if any(bound is None for bound in bounds):
            return None
        deadline = bounds[0].intersect(bounds[1]).intersect(bounds[2])
        if isinstance(read, BoundPending) or isinstance(reread, BoundPending):
            if (not isinstance(read, BoundPending) or not isinstance(reread, BoundPending)
                    or any(not isinstance(item.deadline, AuthorityDeadline) for item in (read, reread))):
                return None
            deadline = deadline.intersect(read.deadline).intersect(reread.deadline)
        now = final[1] // 1_000_000
        if not deadline.live(final) or verified_receipt_id(payload, authoritative=expected, now_ms=now) is None:
            return None
        return payload, expected, deadline

    return DevHubConsentPort(fresh)


def build_publication_binding(
    *, command: Any, local: Mapping[str, object], tester: str | None,
    metadata: object, worker_id: str, now_ms: int,
) -> dict | None:
    """Combine the approved plan, independent local proof and scoped server metadata.

    No caller-supplied actor can stand in for the test assignment from the
    immutable approved preview. Metadata must come from the scoped DevHub
    eligibility read, never from a recipe response or a local arbitrary file.
    """
    if (not isinstance(tester, str) or ACTOR.fullmatch(tester) is None
            or not isinstance(metadata, dict) or set(metadata) != {
                "access_epoch", "governance_version", "issue_version", "expires_at",
                "project", "command_id", "issue", "eligible_actor", "command_version",
                "pause_sequence",
            }):
        return None
    if (command.state != "paused" or command.projection_stale or command.lease is None
            or command.lease.worker_id != worker_id or command.lease.expires_at <= now_ms
            or metadata["project"] != command.project or metadata["command_id"] != command.id
            or metadata["issue"] != local.get("issue") or metadata["eligible_actor"] != tester
            or metadata["command_version"] != command.version
            or metadata["pause_sequence"] != command.next_event_sequence):
        return None
    if any(type(metadata[key]) is not int or metadata[key] < 1 for key in (
        "access_epoch", "governance_version", "issue_version", "expires_at",
        "command_version", "pause_sequence",
    )) or not now_ms < metadata["expires_at"] <= now_ms + 3_600_000:
        return None
    fields = {
        "project": command.project, "command_id": command.id,
        "command_version": command.version, "pause_sequence": command.next_event_sequence,
        "access_epoch": metadata["access_epoch"], "governance_version": metadata["governance_version"],
        "issue_version": metadata["issue_version"], "expires_at": metadata["expires_at"],
        "requested_actor": tester, "request_id": local.get("effect_id"),
    }
    if set(fields).intersection(local) or set(fields).union(local) != BINDING_KEYS:
        return None
    result = {**local, **fields}
    return result if _binding_shape(result) else None


def verified_recipe_plan(
    payload: object, *, command: Any, approved_digest: str, native_plan_digest: str,
    testers: Mapping[str, str], now_ms: int,
) -> Mapping[str, Any] | None:
    if (not isinstance(payload, dict) or set(payload) != {"schema_version", "approved"}
            or payload["schema_version"] != PLAN_SCHEMA):
        return None
    approved = payload["approved"]
    if (not isinstance(approved, dict)
            or set(approved) != {"digest", "approval_id", "approved_at", "binding"}
            or not isinstance(approved["approval_id"], str)
            or re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", approved["approval_id"]) is None
            or type(approved["approved_at"]) is not int or not 0 < approved["approved_at"] <= now_ms):
        return None
    bound = approved["binding"]
    if not isinstance(bound, dict) or set(bound) != {
        "schema_version", "project", "preview_id", "preview_version", "preview_digest",
        "snapshot_digest", "policy_digest", "plan_digest", "access_epoch", "governance_version",
        "approver", "expires_at", "recipe_testers",
    }:
        return None
    expected = {
        "schema_version": PLAN_SCHEMA, "project": command.project, "preview_id": command.preview_id,
        "preview_digest": command.preview_digest, "snapshot_digest": command.snapshot_digest,
        "policy_digest": command.policy_digest, "plan_digest": native_plan_digest,
        "recipe_testers": dict(testers),
    }
    if (any(bound[k] != v for k, v in expected.items()) or not testers
            or not isinstance(bound["approver"], str) or ACTOR.fullmatch(bound["approver"]) is None
            or any(type(bound[k]) is not int or bound[k] < 1 for k in (
                "preview_version", "access_epoch", "governance_version", "expires_at",
            )) or now_ms >= bound["expires_at"]):
        return None
    canonical = json.dumps(bound, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if approved["digest"] != approved_digest or hashlib.sha256(canonical.encode()).hexdigest() != approved_digest:
        return None
    return bound
