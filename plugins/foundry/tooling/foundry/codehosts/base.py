"""The CodeHost port — the only surface the pipeline knows about a code host.

Everything the execution loop needs from GitHub / GitLab / … lives here, in
normalized terms (PullRequest, Check). The CI merge-gate invariant is enforced by
the write tier on top of `check_runs()` + `commit_statuses()` (its two verdict
sources) and `ci_expected()` (the waiver guard) — implement all three faithfully
or the gate silently loses coverage on your host.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from foundry.models import Check, PullRequest


class CodeHost(ABC):
    name: str = "abstract"

    @abstractmethod
    def resolve_repo(self, cwd: str | None = None) -> str:
        """owner/name for the repo at cwd (from its git remote)."""

    @abstractmethod
    def open_pr(self, repo: str, head: str, base: str,
                title: str, body: str) -> PullRequest:
        ...

    @abstractmethod
    def list_prs(self, repo: str, head: str) -> list[PullRequest]:
        """All PRs for one exact head branch, including closed candidates."""

    @abstractmethod
    def update_pr(self, repo: str, number: int, title: str,
                  body: str) -> PullRequest:
        """Update an existing PR without changing its head or base."""

    @abstractmethod
    def get_pr(self, repo: str, number: int) -> PullRequest:
        ...

    @abstractmethod
    def check_runs(self, repo: str, sha: str) -> list[Check]:
        """Check-runs for a commit — one of the CI merge gate's two sources."""

    @abstractmethod
    def commit_statuses(self, repo: str, sha: str) -> list[Check]:
        """Legacy commit-status results for a commit, normalized to Check — some CIs
        (Jenkins, CircleCI…) report ONLY here. The merge gate reads both sources."""

    @abstractmethod
    def ci_expected(self, repo: str, sha: str) -> bool:
        """Whether CI plausibly exists for this commit even with zero runs/statuses
        visible yet (e.g. a queued check-suite right after a push). Guards the no-CI
        waiver: --allow-no-ci must not slip through the post-push window."""

    def paired_review_primary_reader(self):
        """Read-only primary PR/CI port for the canonical paired-QA host."""
        raise NotImplementedError("paired primary reader unavailable")

    def observe_paired_qa(self, *, repo: str, pr_number: int, head: str,
                          base: str, reviewed_repo: str, reviewed_head: str) -> dict:
        """Read one bounded native paired-QA observation, never infer a merge verdict."""
        raise NotImplementedError("paired QA observation unavailable")

    def verify_paired_qa_snapshot(self, *, repo: str, pr_number: int, head: str,
                                  base: str, merge_sha: str, workflow_id: int,
                                  run_id: int, run_attempt: int, job_id: int,
                                  check_id: int, step_number: int) -> dict:
        """Revalidate the open PR, run, job, check and QA step after slower reads."""
        raise NotImplementedError("paired QA snapshot verification unavailable")

    @abstractmethod
    def merge_pr(self, repo: str, number: int, method: str = "squash",
                 sha: str | None = None) -> PullRequest:
        """Merge. When `sha` is given, the host MUST refuse if the head has moved past
        it — this closes the race between the CI gate and the merge."""

    @abstractmethod
    def delete_branch(self, repo: str, branch: str) -> None:
        ...
