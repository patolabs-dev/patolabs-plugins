"""PLP-414: fixture results never enable a campaign provider."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

TOOLING = Path(__file__).resolve().parents[1] / "tooling"
sys.path.insert(0, str(TOOLING))

from foundry.campaign_codex import (  # noqa: E402
    MAX_PROPOSAL_BYTES,
    PERMISSIONS,
    REQUIRED_OBSERVATIONS,
    qualify_fixture,
)

SESSION_ID = "00000000-0000-4000-8000-000000000001"
OPERATION_ID = "00000000-0000-4000-8000-000000000002"
WORKTREE_ID = "00000000-0000-4000-8000-000000000003"


def trace(proposal="synthetic result", session_id=SESSION_ID):
    return "".join(json.dumps(event) + "\n" for event in (
        {"type": "thread.started", "thread_id": session_id},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {
            "id": "item_0", "type": "agent_message", "text": proposal,
        }},
        {"type": "turn.completed", "usage": {
            "input_tokens": 9, "cached_input_tokens": 4, "cache_write_input_tokens": 0,
            "output_tokens": 3, "reasoning_output_tokens": 0,
        }},
    ))


def fixture():
    binding = {"operation_id": OPERATION_ID, "worktree_id": WORKTREE_ID, "base_sha": "a" * 40}
    return {
        "observations": {**dict.fromkeys(REQUIRED_OBSERVATIONS, "verified"),
                         "permission_mode": PERMISSIONS},
        "binding": binding,
        "intent": "resume",
        "prior_receipt": {"binding": copy.deepcopy(binding), "session_id": SESSION_ID},
        "trace": trace(),
        "bounds": {"deadline_ms": 1000, "elapsed_ms": 200, "token_ceiling": 12, "exit_code": 0},
    }


class CampaignCodexTests(unittest.TestCase):
    def assert_no_effect(self, result):
        self.assertIs(result["adapter_enabled"], False)
        self.assertIs(result["launch"], False)
        self.assertIsNone(result["fallback"])
        self.assertNotIn("synthetic result", json.dumps(result))

    def test_exact_session_proposal_only_and_no_enablement(self):
        raw = fixture()
        result = qualify_fixture(raw)
        self.assert_no_effect(result)
        self.assertEqual(result["status"], "fixture_passed")
        self.assertEqual(result["runtime_evidence"], "unknown")
        self.assertEqual(result["session_match"], "exact")
        self.assertEqual(result["receipt"], raw["prior_receipt"])

    def test_initial_session_is_only_a_fixture(self):
        raw = fixture()
        raw["intent"] = "new"
        raw["prior_receipt"] = None
        result = qualify_fixture(raw)
        self.assert_no_effect(result)
        self.assertEqual(result["session_match"], "new_fixture")

    def test_issued_receipt_is_independent_of_reused_input_binding(self):
        for field, altered in (
            ("worktree_id", "00000000-0000-4000-8000-000000000099"),
            ("operation_id", "00000000-0000-4000-8000-000000000098"),
            ("base_sha", "b" * 40),
        ):
            with self.subTest(field=field):
                raw = fixture()
                raw["intent"] = "new"
                raw["prior_receipt"] = None
                initial = qualify_fixture(raw)
                self.assertEqual(initial["status"], "fixture_passed")
                original = raw["binding"][field]
                raw["intent"] = "resume"
                raw["prior_receipt"] = initial["receipt"]
                self.assertEqual(qualify_fixture(raw)["session_match"], "exact")
                raw["binding"][field] = altered
                self.assertEqual(initial["receipt"]["binding"][field], original)
                result = qualify_fixture(raw)
                self.assert_no_effect(result)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason"], "resume_identity_unproven")

    def test_intent_is_explicit_and_receipt_cannot_change_it(self):
        for intent, remove_receipt, expected in (
            ("resume", True, "resume_identity_unproven"),
            ("new", False, "unexpected_prior_receipt"),
            ("missing", True, "invalid_fixture"),
            ("retry", True, "invalid_intent"),
            (None, True, "invalid_intent"),
            (True, True, "invalid_intent"),
        ):
            with self.subTest(intent=intent, remove_receipt=remove_receipt):
                raw = fixture()
                if remove_receipt:
                    raw["prior_receipt"] = None
                if intent == "missing":
                    del raw["intent"]
                else:
                    raw["intent"] = intent
                result = qualify_fixture(raw)
                self.assert_no_effect(result)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason"], expected)

    def test_each_unknown_or_unavailable_observation_blocks(self):
        for check in REQUIRED_OBSERVATIONS:
            for value in (None, "unavailable"):
                with self.subTest(check=check, value=value):
                    raw = fixture()
                    raw["observations"][check] = value
                    result = qualify_fixture(raw)
                    self.assert_no_effect(result)
                    self.assertEqual(result["status"], "blocked")
                    self.assertEqual(result["reason"], check + (
                        "_unavailable" if value == "unavailable" else "_unknown"
                    ))

    def test_different_session_worktree_base_operation_or_last_cannot_resume(self):
        for field in ("session_id", "worktree_id", "base_sha", "operation_id"):
            raw = fixture()
            target = raw["prior_receipt"]
            if field == "session_id":
                target[field] = "--last"
            else:
                target["binding"][field] = "different"
            result = qualify_fixture(raw)
            self.assert_no_effect(result)
            self.assertEqual(result["reason"], "resume_identity_unproven")
        raw = fixture()
        raw["trace"] = trace(session_id=WORKTREE_ID)
        self.assertEqual(qualify_fixture(raw)["reason"], "native_trace_unproven")

    def test_no_tool_side_effect_or_ambiguous_eof_is_accepted(self):
        for bad in (
            lambda s: s.replace('"agent_message"', '"command_execution"'),
            lambda s: s.rstrip(),
            lambda s: s + s.splitlines(keepends=True)[-1],
            lambda s: s.replace('"turn.completed"', '"turn.failed"'),
            lambda s: s.replace('"input_tokens": 9', '"input_tokens": true'),
            lambda s: s.replace('"input_tokens": 9', '"input_tokens": 8, "input_tokens": 9'),
            lambda s: s.replace('"cached_input_tokens": 4', '"cached_input_tokens": 99'),
            lambda s: trace("a" * (MAX_PROPOSAL_BYTES + 1)),
        ):
            raw = fixture()
            raw["trace"] = bad(raw["trace"])
            result = qualify_fixture(raw)
            self.assert_no_effect(result)
            self.assertEqual(result["reason"], "native_trace_unproven")

    def test_reasoning_tokens_must_leave_positive_proposal_output(self):
        for reasoning in (0, 2, 3, 99):
            with self.subTest(reasoning=reasoning):
                raw = fixture()
                events = [json.loads(line) for line in raw["trace"].splitlines()]
                events[-1]["usage"]["reasoning_output_tokens"] = reasoning
                raw["trace"] = "".join(json.dumps(event) + "\n" for event in events)
                result = qualify_fixture(raw)
                self.assert_no_effect(result)
                if reasoning >= 3:
                    self.assertEqual(result["status"], "blocked")
                    self.assertEqual(result["reason"], "native_trace_unproven")
                else:
                    self.assertEqual(result["status"], "fixture_passed")

    def test_every_usage_category_must_be_explicit_and_integer(self):
        for field in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                      "output_tokens", "reasoning_output_tokens"):
            for invalid in ("missing", None, False, -1, "unavailable"):
                with self.subTest(field=field, invalid=invalid):
                    raw = fixture()
                    events = [json.loads(line) for line in raw["trace"].splitlines()]
                    usage = events[-1]["usage"]
                    if invalid == "missing":
                        del usage[field]
                    else:
                        usage[field] = invalid
                    raw["trace"] = "".join(json.dumps(event) + "\n" for event in events)
                    result = qualify_fixture(raw)
                    self.assert_no_effect(result)
                    self.assertEqual(result["status"], "blocked")
                    self.assertEqual(result["reason"], "native_trace_unproven")

    def test_nonempty_turn_requires_positive_input_and_output_totals(self):
        for field in ("input_tokens", "output_tokens"):
            with self.subTest(field=field):
                raw = fixture()
                events = [json.loads(line) for line in raw["trace"].splitlines()]
                usage = events[-1]["usage"]
                usage["cached_input_tokens"] = 0
                usage["reasoning_output_tokens"] = 0
                usage[field] = 0
                raw["trace"] = "".join(json.dumps(event) + "\n" for event in events)
                result = qualify_fixture(raw)
                self.assert_no_effect(result)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason"], "native_trace_unproven")

    def test_quota_includes_known_cache_writes_without_double_counting(self):
        for writes, ceiling, expected in (
            (0, 12, "fixture_passed"),
            (3, 15, "fixture_passed"),
            (4, 15, "quota_exceeded"),
            (99, 12, "quota_exceeded"),
            ("missing", 15, "native_trace_unproven"),
            (None, 15, "native_trace_unproven"),
            ("unavailable", 15, "native_trace_unproven"),
            (False, 15, "native_trace_unproven"),
            (-1, 15, "native_trace_unproven"),
        ):
            with self.subTest(writes=writes, ceiling=ceiling):
                raw = fixture()
                raw["bounds"]["token_ceiling"] = ceiling
                events = [json.loads(line) for line in raw["trace"].splitlines()]
                usage = events[-1]["usage"]
                usage["reasoning_output_tokens"] = 2
                if writes == "missing":
                    del usage["cache_write_input_tokens"]
                else:
                    usage["cache_write_input_tokens"] = writes
                raw["trace"] = "".join(json.dumps(event) + "\n" for event in events)
                result = qualify_fixture(raw)
                self.assert_no_effect(result)
                self.assertEqual(result.get("reason", result["status"]), expected)

    def test_timeout_failed_exit_and_missing_or_exceeded_quota_never_retry(self):
        for key, value, reason in (
            ("elapsed_ms", 1000, "process_not_successful"),
            ("exit_code", 1, "process_not_successful"),
            ("token_ceiling", False, "limits_unproven"),
            ("token_ceiling", 11, "quota_exceeded"),
        ):
            with self.subTest(key=key):
                raw = fixture()
                raw["bounds"][key] = value
                result = qualify_fixture(raw)
                self.assert_no_effect(result)
                self.assertEqual(result["reason"], reason)

    def test_duplicate_and_denied_fixtures_do_not_create_effects(self):
        raw = fixture()
        frozen = copy.deepcopy(raw)
        baseline = qualify_fixture(raw)
        self.assertEqual(qualify_fixture(raw), baseline)
        self.assertEqual(raw, frozen)

        for observation in ("authentication", "permission_mode", "quota_limit"):
            denied = copy.deepcopy(raw)
            denied["observations"][observation] = "unavailable"
            first, repeated = qualify_fixture(denied), qualify_fixture(denied)
            self.assertEqual(first, repeated)
            self.assert_no_effect(repeated)
            self.assertNotIn("receipt", repeated)
            self.assertNotIn("proposal_sha256", repeated)

    def test_default_command_provider_does_not_dispatch_codex_fixture(self):
        from foundry.command_runtime import CampaignCommandEffectProvider
        from foundry.campaign_runtime import IsolatedClaudeIssueExecutor

        defaults = CampaignCommandEffectProvider.__init__.__kwdefaults__
        self.assertIs(defaults["executor_factory"], IsolatedClaudeIssueExecutor)

    def test_entrypoint_reports_exit_status_without_external_effects(self):
        for available in (True, False):
            with self.subTest(available=available), TemporaryDirectory() as root:
                file = Path(root) / "fixture.json"
                raw = fixture()
                if not available:
                    raw["observations"]["quota_limit"] = "unavailable"
                file.write_text(json.dumps(raw), encoding="utf-8")
                run = subprocess.run(
                    [sys.executable, "-m", "foundry.campaign_codex", "--fixture", str(file)],
                    cwd=TOOLING, capture_output=True, check=False,
                )
                self.assertEqual(run.returncode, 0 if available else 2, run.stderr)
                result = json.loads(run.stdout)
                self.assert_no_effect(result)
                self.assertEqual(result["status"], "fixture_passed" if available else "blocked")


if __name__ == "__main__":
    unittest.main()
