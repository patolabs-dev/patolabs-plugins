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

    def abandon(self, *, project, command_id, payload):
        return self._request(project, command_id, "abandon", payload)

    def confirm_merge(self, *, project, command_id, payload):
        return self._request(project, command_id, "confirm-merge", payload)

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


@dataclass(frozen=True)
class SyntheticQAMergeChild:
    """Fixed in-process native boundary with explicit synthetic service adapters."""
    codehost: object
    tracker: object

    def __post_init__(self):
        if (getattr(self.codehost, "isolated_qa", False) is not True
                or getattr(self.tracker, "isolated_qa", False) is not True):
            raise ValueError("explicit synthetic child adapters required")

    def merge(self, *, review_effect_id, issue_id, number, descriptor, ci_effect_id):
        import os
        from types import SimpleNamespace
        from foundry import merge_boundary

        # Explicit invocation-local synthetic adapters; no global patch, generic
        # runner or configured-service fallback. The inherited socket and native
        # issue/CI/review/write checks remain intact.
        try:
            merge_boundary.main([
                review_effect_id, issue_id, number, str(os.dup(descriptor)), ci_effect_id,
            ], qa_adapters=(self.tracker, self.codehost))
        except SystemExit as exc:
            raise RuntimeError(str(exc)) from None
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def reconcile_merged(self, *, issue_id, exact, result_sha):
        from foundry import issue

        def refuse_dispatch(**_kwargs):
            raise CampaignRevalidationError("qa_promotion_recovery_dispatch_refused")

        try:
            issue.merge(issue_id, exact["number"],
                        before_codehost_write=refuse_dispatch,
                        qa_adapters=(self.tracker, self.codehost),
                        qa_reconcile_exact={**exact, "merge_sha": result_sha})
        except SystemExit as exc:
            raise CampaignRevalidationError("qa_promotion_tracker_reconciliation_unavailable") from exc
        observed = self.tracker.get_issue(issue_id)
        if observed.state != "done" or observed.pr_url != exact["url"]:
            raise CampaignRevalidationError("qa_promotion_tracker_reconciliation_unavailable")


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


@dataclass(frozen=True)
class QAPromotionFixture:
    """Programmatic synthetic harness only; no CLI or environment activation."""
    client: QAPromotionHttpClient
    command_bindings: tuple[tuple[str, str, str], ...]
    primitive_runner: object
    executor_factory: object
    fixture_codehost: object
    synthetic_child: SyntheticQAMergeChild | None = None
    isolated_qa: bool = False

    def __post_init__(self):
        if (self.isolated_qa is not True or type(self.client) is not QAPromotionHttpClient
                or not self.command_bindings or not callable(self.primitive_runner)
                or not callable(self.executor_factory)
                or type(self.synthetic_child) is not SyntheticQAMergeChild
                or self.synthetic_child.codehost is not self.fixture_codehost
                or getattr(self.fixture_codehost, "isolated_qa", False) is not True
                or any(not callable(getattr(self.fixture_codehost, method, None))
                       for method in ("get_pr", "merge_pr", "resolve_repo"))
                or any(project not in {"NRP", "NRS"} or not _ID.fullmatch(command)
                       or not re.fullmatch(r"[0-9a-f]{64}", binding)
                       for project, command, binding in self.command_bindings)):
            raise ValueError("explicit scoped synthetic QA fixture required")

    def permits(self, command, binding):
        return (command.project, command.id, binding) in self.command_bindings


def reconcile_status(response, record):
    """Read-only reconciliation grants no dispatch authority, including after TTL."""
    armed = record.get("armed")
    cas = record["cas"]
    if (record.get("phase") != "armed" or not isinstance(armed, dict)
            or not isinstance(response, dict)
            or response.get("dispatch_authority") is not False
            or response.get("stage") not in {"armed", "merged_waiting_proof", "verified"}
            or response.get("id") != cas["id"]
            or response.get("context_digest") != cas["context_digest"]
            or response.get("dispatch_id") != armed["dispatch_id"]
            or response.get("deadline_ms") != armed["deadline_ms"]
            or type(response.get("version")) is not int
            or response["version"] < armed["version"]):
        raise CampaignRevalidationError("qa_promotion_dispatch_unknown")
    return armed


def abandon_stored_unarmed_fixture(client, *, read_coordinate, effect_id):
    """Explicit QA-only CAS; neither timeout nor an uncertain arm can release a lane."""
    record = read_coordinate(effect_id)
    if (not isinstance(record, dict) or record.get("phase") != "held"
            or record.get("armed") is not None
            or record["envelope"]["effect_id"] != effect_id):
        raise CampaignRevalidationError("qa_promotion_abandon_unknown")
    envelope, cas, payload = record["envelope"], record["cas"], record["payload"]
    coordinates = {"project": envelope["project"], "command_id": envelope["command_id"]}
    status = client.status(**coordinates, request_id=payload["request_id"], reservation_id=cas["id"])
    def matches(response, stage, version):
        return (isinstance(response, dict) and response.get("stage") == stage
                and response.get("dispatch_authority") is False
                and response.get("dispatch_id") is None and response.get("deadline_ms") is None
                and response.get("id") == cas["id"]
                and response.get("context_digest") == cas["context_digest"]
                and type(response.get("version")) is int and response["version"] == version)

    # A previous lost abandon response can be read back; no new write.
    if matches(status, "abandoned_before_dispatch", cas["version"] + 1):
        return status
    if not matches(status, "held", cas["version"]):
        raise CampaignRevalidationError("qa_promotion_abandon_unknown")
    result = client.abandon(**coordinates, payload={**payload, "cas": cas})
    if not matches(result, "abandoned_before_dispatch", cas["version"] + 1):
        raise CampaignRevalidationError("qa_promotion_abandon_unknown")
    return result


def _exact_stored_merge_observation(record, pr, observation):
    """Independent source and durable Foundry result must agree when known.

    Dispatch deadline is an authority fence, not a deadline for observing a
    previously armed effect. DevHub checks causal arm time and exact identity.
    """
    envelope = record["envelope"]
    result = record.get("merge_result_sha")
    if (not isinstance(observation, FixtureMergeObservation)
            or not _SHA.fullmatch(observation.merge_commit_sha)
            or observation.merge_commit_sha == pr["head_sha"]
            or type(observation.merged_at_ms) is not int or observation.merged_at_ms <= 0
            or observation.ticket_ids != (envelope["issue_id"],)
            or (result is not None and (not isinstance(result, str)
                or not _SHA.fullmatch(result) or observation.merge_commit_sha != result))):
        raise ValueError("exact independent fixture merge required; stored result must agree")
    return observation


def observe_stored_fixture_merge(client, *, read_coordinate, effect_id, read_source):
    """Read local dispatch identity separately from independent codehost facts."""
    record = read_coordinate(effect_id)
    if (not isinstance(record, dict) or record.get("phase") != "armed"
            or record["envelope"]["effect_id"] != effect_id
            or not isinstance(record.get("armed"), dict)):
        raise ValueError("durable armed fixture coordinate required")
    envelope, armed = record["envelope"], record["armed"]
    pr = {k: v for k, v in record["payload"]["pr"].items()
          if k not in {"ci_digest", "review_digest"}}
    return observe_fixture_merge(
        client, read_source=lambda exact: _exact_stored_merge_observation(record, exact, read_source(exact)),
        project=envelope["project"], command_id=envelope["command_id"], reservation_id=record["cas"]["id"],
        dispatch_id=armed["dispatch_id"], pr=pr,
    )


def observe_stored_fixture_delivery(client, *, read_coordinate, effect_id,
                                    read_merge_source, read_target_source, contract, evaluated_at):
    """Use stored identities and independently read codehost/target facts for PLP-415."""
    from datetime import datetime, timezone

    record = read_coordinate(effect_id)
    if (not isinstance(record, dict) or record.get("phase") != "armed"
            or record["envelope"]["effect_id"] != effect_id
            or not isinstance(record.get("armed"), dict)):
        raise ValueError("durable armed fixture coordinate required")
    envelope, armed = record["envelope"], record["armed"]
    pr = {k: v for k, v in record["payload"]["pr"].items()
          if k not in {"ci_digest", "review_digest"}}
    merged = _exact_stored_merge_observation(record, pr, read_merge_source(pr))
    # The server's v1 subject/digest uses whole seconds rounded down. Preserve
    # that wire subject, but require a causally valid independent target read
    # before constructing any receipt. The earliest UTC-second observation is
    # the next second when the actual merge timestamp has a fractional part.
    not_before = datetime.fromtimestamp(merged.merged_at_ms // 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    earliest = datetime.fromtimestamp((merged.merged_at_ms + 999) // 1000, timezone.utc)
    facts = read_target_source()
    observed_at = facts.get("observed_at") if isinstance(facts, dict) else None
    try:
        observed = datetime.strptime(observed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if observed.strftime("%Y-%m-%dT%H:%M:%SZ") != observed_at or observed < earliest:
            raise ValueError("noncausal target observation")
    except (TypeError, ValueError):
        raise ValueError("target observation must follow the actual fixture merge") from None
    return observe_fixture_delivery(
        client, read_source=lambda: facts, project=envelope["project"],
        command_id=envelope["command_id"], reservation_id=record["cas"]["id"],
        dispatch_id=armed["dispatch_id"], contract=contract, commit=merged.merge_commit_sha,
        artifact_id=merged.artifact_id, ticket_ids=merged.ticket_ids,
        not_before=not_before, evaluated_at=evaluated_at,
    )
