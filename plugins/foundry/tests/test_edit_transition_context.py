"""PLP-397: a transition context the state does not admit is a one-line refusal, not a traceback."""
import contextlib

import pytest

from foundry import edit, write
from foundry.trackers.devhub import DevHubTracker


def _stub_tracker(monkeypatch):
    calls = []
    tracker = object.__new__(DevHubTracker)
    monkeypatch.setattr(edit.foundry, "tracker", lambda: tracker)
    monkeypatch.setattr(write, "issue_binding", lambda *_a, **_k: None)
    monkeypatch.setattr(
        DevHubTracker, "_require_issue_binding", lambda *_a, **_k: calls.append("bound") or "P")
    monkeypatch.setattr(
        DevHubTracker, "_bound_issue_raw", lambda *_a, **_k: calls.append("read") or {"state": "backlog", "version": 3})
    return calls


def test_expected_state_on_ready_is_a_one_line_refusal(monkeypatch):
    calls = _stub_tracker(monkeypatch)
    with pytest.raises(SystemExit) as refused:
        edit.main(["transition", "A-1", "ready", "backlog"])
    message = str(refused.value)
    assert "contexte de transition inattendu pour l'état 'ready'" in message
    assert "\n" not in message and "rien n'a été écrit" in message
    assert calls == []


def test_bare_ready_reaches_the_state_write(monkeypatch, capsys):
    """The documented form passes the context check and sends the state write."""
    _stub_tracker(monkeypatch)
    sent = []
    monkeypatch.setattr(
        DevHubTracker, "_application_req",
        lambda self, method, path, body=None, **kw: sent.append((method, path, body)) or {},
        raising=False)
    monkeypatch.setattr(DevHubTracker, "_governance_guard",
                        lambda *_a, **_k: contextlib.nullcontext(), raising=False)
    assert edit.main(["transition", "A-1", "ready"]) == 0
    assert sent == [("POST", "/issues/A-1/state", {"state": "ready"})]
    assert "A-1 → ready" in capsys.readouterr().out


def test_unrelated_value_error_is_not_caught(monkeypatch):
    _stub_tracker(monkeypatch)
    monkeypatch.setattr(
        DevHubTracker, "set_state", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("autre refus")))
    with pytest.raises(ValueError, match="autre refus"):
        edit.main(["transition", "A-1", "ready"])


def test_roadmap_skill_documents_the_bare_ready_command():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "skills" / "roadmap" / "SKILL.md").read_text(encoding="utf-8")
    commands = [line for line in text.splitlines() if " edit transition " in line]
    assert commands and all(line.rstrip().endswith("edit transition <ID> ready") for line in commands)
