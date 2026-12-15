"""Small GitHub REST client: fetch a PR's diff and post a review with inline comments."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import httpx

from .models import ReviewResult

API = "https://api.github.com"


def api_url() -> str:
    """GITHUB_API_URL lets you point at GitHub Enterprise Server or a local fake for testing."""
    return (os.getenv("GITHUB_API_URL") or API).rstrip("/")  # empty value -> default

PR_URL_RE = re.compile(r"github\.com/([^/\s]+)/([^/\s]+)/pull/(\d+)")
PR_SHORT_RE = re.compile(r"^([^/\s]+)/([^/#\s]+)#(\d+)$")


class GitHubAPIError(RuntimeError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code

    @property
    def is_transient(self) -> bool:
        """Worth retrying: GitHub hiccups and secondary rate limits."""
        return self.status_code >= 500 or self.status_code == 429


@dataclass
class PRRef:
    owner: str
    repo: str
    number: int

    def __str__(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"


def parse_pr_ref(value: str) -> PRRef:
    """Accept 'https://github.com/owner/repo/pull/12' or 'owner/repo#12'."""
    m = PR_URL_RE.search(value) or PR_SHORT_RE.match(value.strip())
    if not m:
        raise ValueError(f"Not a PR reference: {value!r}. Use a PR URL or owner/repo#123.")
    return PRRef(m.group(1), m.group(2), int(m.group(3)))


class GitHubClient:
    def __init__(
        self,
        token: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ):
        token = token or os.getenv("GITHUB_TOKEN")
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "reviewbot",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.has_token = bool(token)
        self._client = httpx.Client(
            base_url=api_url(), headers=headers, timeout=timeout, transport=transport
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _check(self, r: httpx.Response) -> httpx.Response:
        if r.status_code >= 400:
            hint = ""
            if r.status_code in (401, 403, 404) and not self.has_token:
                hint = " (set GITHUB_TOKEN for private repos and higher rate limits)"
            raise GitHubAPIError(r.status_code, f"GitHub API {r.status_code}: {r.text[:300]}{hint}")
        return r

    def get_pr(self, pr: PRRef) -> dict:
        return self._check(self._client.get(f"/repos/{pr.owner}/{pr.repo}/pulls/{pr.number}")).json()

    def get_pr_diff(self, pr: PRRef) -> str:
        r = self._client.get(
            f"/repos/{pr.owner}/{pr.repo}/pulls/{pr.number}",
            headers={"Accept": "application/vnd.github.v3.diff"},
        )
        return self._check(r).text

    def get_pr_diff_from_files(self, pr: PRRef, max_files: int = 3000) -> str:
        """Build the diff from the PR's file list. GitHub refuses to send a .diff for very
        large PRs (over 300 files), but lists up to 3000 files with their patches."""
        parts: list[str] = []
        page = 1
        while page * 100 <= max_files + 99:
            r = self._check(self._client.get(
                f"/repos/{pr.owner}/{pr.repo}/pulls/{pr.number}/files",
                params={"per_page": 100, "page": page},
            ))
            batch = r.json()
            for f in batch:
                patch = f.get("patch")
                if not patch:  # binary, or too big for GitHub to show
                    continue
                name, old = f["filename"], f.get("previous_filename") or f["filename"]
                status = f.get("status")
                header = [f"diff --git a/{old} b/{name}"]
                if status == "added":
                    header += ["new file mode 100644", "--- /dev/null", f"+++ b/{name}"]
                elif status == "removed":
                    header += ["deleted file mode 100644", f"--- a/{old}", "+++ /dev/null"]
                else:
                    if status == "renamed":
                        header += [f"rename from {old}", f"rename to {name}"]
                    header += [f"--- a/{old}", f"+++ b/{name}"]
                parts.append("\n".join(header) + "\n" + patch.rstrip("\n") + "\n")
            if len(batch) < 100:
                break
            page += 1
        return "".join(parts)

    def get_pr_diff_safe(self, pr: PRRef) -> str:
        """The PR's diff; falls back to the file list when GitHub says it's too large."""
        try:
            return self.get_pr_diff(pr)
        except GitHubAPIError as e:
            if e.status_code in (406, 422):
                return self.get_pr_diff_from_files(pr)
            raise

    def get_file(self, pr: PRRef, path: str, ref: str) -> str | None:
        """Fetch a file's raw content at a ref (e.g. to read .reviewbot.yml from the PR branch)."""
        r = self._client.get(
            f"/repos/{pr.owner}/{pr.repo}/contents/{path}",
            params={"ref": ref},
            headers={"Accept": "application/vnd.github.raw+json"},
        )
        if r.status_code == 404:
            return None
        return self._check(r).text

    def list_installation_repos(self, limit: int = 300) -> list[dict]:
        """Repos the current installation token can access (GitHub App tokens only)."""
        repos: list[dict] = []
        page = 1
        while len(repos) < limit:
            r = self._check(self._client.get("/installation/repositories",
                                             params={"per_page": 100, "page": page}))
            batch = r.json().get("repositories", [])
            repos += batch
            if len(batch) < 100:
                break
            page += 1
        return repos[:limit]

    def list_open_pulls(self, owner: str, repo: str, limit: int = 50) -> list[dict]:
        """Open PRs, most recently updated first."""
        r = self._client.get(
            f"/repos/{owner}/{repo}/pulls",
            params={"state": "open", "sort": "updated", "direction": "desc", "per_page": limit},
        )
        return self._check(r).json()

    def post_review(self, pr: PRRef, commit_sha: str, result: ReviewResult, body: str) -> dict:
        """Post one review: a summary body plus inline comments on exact lines."""
        comments = [
            {
                "path": f.path,
                "line": f.line,
                "side": "RIGHT",
                "body": format_inline_comment(f),
            }
            for f in result.inline
        ]
        payload = {"commit_id": commit_sha, "body": body, "event": "COMMENT", "comments": comments}
        r = self._client.post(f"/repos/{pr.owner}/{pr.repo}/pulls/{pr.number}/reviews", json=payload)
        if r.status_code == 422 and comments:
            # A comment pointed at a line GitHub won't accept. Fall back to summary-only
            # so the review still lands, and list the findings in the body instead.
            payload["comments"] = []
            payload["body"] = body + "\n\n_(Inline comments could not be attached; see list above.)_"
            r = self._client.post(
                f"/repos/{pr.owner}/{pr.repo}/pulls/{pr.number}/reviews", json=payload
            )
        return self._check(r).json()


SEVERITY_EMOJI = {"critical": "🛑", "high": "🔴", "medium": "🟠", "low": "🔵"}


def format_inline_comment(f) -> str:
    sev = f.severity.value
    text = f"{SEVERITY_EMOJI.get(sev, '')} **{sev.upper()} · {f.title}** _({f.reviewer})_\n\n{f.message}"
    if f.suggestion:
        text += f"\n\n**Suggested fix:**\n{f.suggestion}"
    return text
