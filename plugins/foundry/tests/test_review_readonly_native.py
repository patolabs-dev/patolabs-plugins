"""Opt-in native sandbox smoke; uses only a disposable Git repository and ledger."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from foundry.routing import (
    ReviewDeduplicator,
    git_diff,
    repository_identity,
    review_diff_hash,
)


@pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("FOUNDRY_NATIVE_CODEX_SMOKE") != "1",
    reason="opt-in smoke with the native Codex macOS sandbox",
)
def test_native_codex_readonly_review_queries(tmp_path):
    codex = shutil.which("codex")
    assert codex, "FOUNDRY_NATIVE_CODEX_SMOKE requires the Codex CLI"
    root, state, home = tmp_path / "repo", tmp_path / "ledger", tmp_path / "codex"
    for path in (root, home):
        path.mkdir()
    env = {
        **os.environ,
        "FOUNDRY_DATA": str(state),
        "CODEX_HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    }

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Review Fixture", "-c",
             "user.email=review@example.invalid", *args], cwd=root, env=env,
        ).decode().strip()

    git("init", "--quiet")
    git("remote", "add", "origin", "https://github.com/example/review-fixture.git")
    marker = root / "example.txt"
    marker.write_text("before\n", encoding="utf-8")
    git("add", "example.txt")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    marker.write_text("synthetic_read_evidence\n", encoding="utf-8")
    git("commit", "-qam", "candidate")

    expected = git_diff(root, base)
    diff_hash = review_diff_hash(expected)
    ledger = ReviewDeduplicator(repository_identity(root), state)
    claim = ledger.claim_git(
        diff_hash, coordinates={"root": str(root.resolve()), "base": base},
        claim_attempt_token="a" * 64,
    )
    cli = Path(__file__).resolve().parents[1] / "tooling" / "foundry_cli.py"

    def snapshot():
        return {p.relative_to(state): p.read_bytes() for p in state.rglob("*")
                if p.is_file()}

    def query(command, claim_id, *args):
        return subprocess.run(
            [codex, "-s", "read-only", "sandbox", "--", sys.executable, str(cli),
             "routing", command, "--root", str(root.resolve()), "--base", base,
             "--diff-hash", diff_hash, "--claim-id", claim_id, *args],
            cwd=root, env=env, capture_output=True, timeout=30, check=False,
        )

    before = snapshot()
    read = query("read-review", claim.claim_id)
    assert read.returncode == 0, read.stderr.decode()
    assert read.stdout == expected
    for command, args in (
        ("search-review", ("--text", "synthetic_read_evidence")),
        ("list-review", ()),
    ):
        result = query(command, claim.claim_id, *args)
        assert result.returncode == 0, result.stderr.decode()
        assert b"example.txt" in result.stdout
    refused = query("read-review", "b" * 64)
    assert refused.returncode != 0
    assert not refused.stdout
    assert snapshot() == before

    record = ledger.directory / diff_hash
    record.write_text(json.dumps({"diff_hash": diff_hash}), encoding="utf-8")
    before = snapshot()
    legacy = query("read-review", claim.claim_id)
    assert legacy.returncode != 0
    assert not legacy.stdout
    assert b"ledger de review invalide" in legacy.stderr
    assert snapshot() == before
