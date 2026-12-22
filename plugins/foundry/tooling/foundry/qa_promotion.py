"""Opt-in, loopback-only QA admission at the native named merge boundary."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Protocol

from foundry.campaign_coordinator import CampaignRevalidationError
from foundry.devhub_recipe_consent import _NoRedirect, _no_duplicate_keys

CAPABILITY = "devhub-foundry-qa-promotion.v1"
_SHA = re.compile(r"[0-9a-f]{40}")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")


class QAPromotionPort(Protocol):
    def reserve(self, *, project: str, command_id: str, payload: dict) -> object: ...
    def arm(self, *, project: str, command_id: str, payload: dict) -> object: ...


class QAPromotionHttpClient:
    """Explicit isolated-fixture transport; never composed by production startup."""

    def __init__(self, base: str, token: str, *, enabled: bool = False,
                 isolated_qa: bool = False, projects: tuple[str, ...] = (), timeout: float = 2):
        origin = urllib.parse.urlsplit(base)
        if (enabled is not True or isolated_qa is not True or set(projects) != {"NRP", "NRS"}
                or origin.scheme != "http" or origin.hostname != "127.0.0.1"
                or origin.port is None or origin.path not in ("", "/")
                or origin.username is not None or origin.password is not None
                or origin.query or origin.fragment):
            raise ValueError("explicit isolated promotion fixture required")
        if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{24,120}", token):
            raise ValueError("invalid fixture credential")
        self.base, self._token, self.projects, self.timeout = base.rstrip("/"), token, projects, timeout

    def _request(self, project, command_id, action, payload=None):
        if project not in self.projects or not isinstance(command_id, str) or not _ID.fullmatch(command_id):
            raise ValueError("invalid promotion scope")
        path = f"/api/tracker/v1/projects/{project}/commands/{command_id}/qa-promotion/{action}"
        headers = {"Authorization": "Bearer " + self._token,
                   "x-foundry-qa-promotion-capability": CAPABILITY,
                   "Accept": "application/json", "Cache-Control": "no-store"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
        req = urllib.request.Request(self.base + path, headers=headers, data=body,
                                     method="GET" if payload is None else "POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(req, timeout=self.timeout) as response:
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    return None
                raw = response.read(65_537)
                if len(raw) > 65_536:
                    return None
                return json.loads(raw, object_pairs_hook=_no_duplicate_keys)
        except (urllib.error.URLError, OSError, ValueError):
            # Never retry: a lost arm reply may already have consumed authority.
            return None

    def reserve(self, *, project, command_id, payload):
        return self._request(project, command_id, "reserve", payload)

    def arm(self, *, project, command_id, payload):
        return self._request(project, command_id, "arm", payload)

    def status(self, *, project, command_id, request_id, reservation_id):
        query = urllib.parse.urlencode({"request_id": request_id, "reservation_id": reservation_id})
        return self._request(project, command_id, "status?" + query)

    def observe_merge(self, *, project, command_id, payload):
        return self._request(project, command_id, "observe-merge", payload)

    def observe_delivery(self, *, project, command_id, payload):
        return self._request(project, command_id, "observe-delivery", payload)


def held_cas(response):
    if isinstance(response, dict) and response.get("stage") == "busy" and response.get("dispatch_authority") is False:
        raise CampaignRevalidationError("qa_promotion_busy")
    if (not isinstance(response, dict) or response.get("stage") != "held"
            or response.get("dispatch_authority") is not False
            or not isinstance(response.get("id"), str) or not _ID.fullmatch(response["id"])
            or type(response.get("version")) is not int or response["version"] < 1
            or not isinstance(response.get("context_digest"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", response["context_digest"])):
        raise CampaignRevalidationError("qa_promotion_reservation_unknown")
    return {key: response[key] for key in ("id", "version", "context_digest")}


def armed_deadline(response, cas, *, now_ms):
    if (not isinstance(response, dict) or response.get("stage") != "armed"
            or response.get("dispatch_authority") is not True
            or any(response.get(key) != cas[key] for key in ("id", "context_digest"))
            or type(response.get("version")) is not int or response["version"] <= cas["version"]
            or not isinstance(response.get("dispatch_id"), str) or not _ID.fullmatch(response["dispatch_id"])
            or type(response.get("deadline_ms")) is not int or response["deadline_ms"] <= now_ms):
        raise CampaignRevalidationError("qa_promotion_arm_unknown")
    return response["deadline_ms"]


@dataclass(frozen=True)
class FixtureMergeObservation:
    """Read-only source result, supplied by a separately authenticated observer."""
    merge_commit_sha: str
    merged_at_ms: int
    artifact_id: str
    ticket_ids: tuple[str, ...]


def observe_fixture_merge(client, *, read_source, project, command_id, reservation_id,
                          dispatch_id, pr):
    """Read exact fixture PR result; worker dispatch data is never source evidence."""
    observation = read_source(dict(pr))
    if (not isinstance(observation, FixtureMergeObservation)
            or not _SHA.fullmatch(observation.merge_commit_sha)
            or type(observation.merged_at_ms) is not int or observation.merged_at_ms <= 0
            or not observation.artifact_id or not observation.ticket_ids):
        raise ValueError("fixture merge source unavailable")
    return client.observe_merge(project=project, command_id=command_id, payload={
        "reservation_id": reservation_id, "dispatch_id": dispatch_id, "pr": dict(pr),
        "merge_commit_sha": observation.merge_commit_sha, "merged_at_ms": observation.merged_at_ms,
        "artifact_id": observation.artifact_id, "ticket_ids": list(observation.ticket_ids),
    })


def observe_fixture_delivery(client, *, read_source, project, command_id, reservation_id,
                             dispatch_id, contract, commit, artifact_id, ticket_ids,
                             not_before, evaluated_at):
    """The target observer owns its credential and reads its declared fixture source."""
    from foundry.delivery_contract import observe_native_delivery

    receipt = observe_native_delivery(
        contract, commit=commit, artifact_id=artifact_id, ticket_ids=ticket_ids,
        not_before=not_before, evaluated_at=evaluated_at, observation=read_source(),
    )
    return client.observe_delivery(project=project, command_id=command_id, payload={
        "reservation_id": reservation_id, "dispatch_id": dispatch_id, "receipt": receipt,
    })
