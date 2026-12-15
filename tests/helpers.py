"""Shared test helpers: a fake GitHub API and webhook utilities."""

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

SECRET = "test-webhook-secret"
SAMPLE_DIFF = (Path(__file__).parent / "fixtures" / "sample.diff").read_text()
SHA_A = "a" * 40
SHA_B = "b" * 40




class FakeGitHub:
    """Just enough of the GitHub API for the worker."""

    def __init__(self):
        self.head_sha = SHA_A
        self.state = "open"
        self.diff = SAMPLE_DIFF
        self.config_yaml: str | None = None
        self.fail_diff_times = 0  # return 502 this many times before succeeding
        self.pr_status = 200
        self.posted: list[dict] = []
        self.token_requests = 0
        # For catch-up: what the App can see
        self.installations = [{"id": 777, "account": {"login": "o", "type": "User"}}]
        self.repos = [{"id": 555, "full_name": "o/r", "private": False,
                       "owner": {"login": "o", "type": "User"}}]
        self.open_pulls: list[dict] = []
        self.diff_status = 200  # 406 = "diff too large", like GitHub for PRs over 300 files
        self.pr_files: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/access_tokens"):
            self.token_requests += 1
            assert request.headers["authorization"].startswith("Bearer ")
            expires = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            return httpx.Response(201, json={"token": "ghs_test", "expires_at": expires})
        if request.method == "GET" and path == "/app":
            return httpx.Response(200, json={"name": "reviewbot-test"})
        if request.method == "GET" and path == "/app/installations":
            return httpx.Response(200, json=self.installations)
        if request.method == "GET" and path == "/installation/repositories":
            return httpx.Response(200, json={"total_count": len(self.repos),
                                             "repositories": self.repos})
        if request.method == "GET" and path.endswith("/pulls") and path.startswith("/repos/"):
            return httpx.Response(200, json=self.open_pulls)
        if path.endswith("/contents/.reviewbot.yml"):
            if self.config_yaml is None:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, text=self.config_yaml)
        if request.method == "POST" and path.endswith("/reviews"):
            assert request.headers["authorization"] == "Bearer ghs_test"
            self.posted.append(json.loads(request.content))
            return httpx.Response(200, json={"id": 1000 + len(self.posted),
                                             "html_url": "https://github.com/o/r/pull/1#review"})
        if request.method == "GET" and "/pulls/" in path:
            if self.pr_status != 200:
                return httpx.Response(self.pr_status, json={"message": "nope"})
            if path.endswith("/files"):
                return httpx.Response(200, json=self.pr_files if request.url.params.get("page") == "1" else [])
            if request.headers.get("accept") == "application/vnd.github.v3.diff":
                if self.diff_status != 200:
                    return httpx.Response(self.diff_status, json={"message": "diff too large"})
                if self.fail_diff_times > 0:
                    self.fail_diff_times -= 1
                    return httpx.Response(502, text="Bad Gateway")
                return httpx.Response(200, text=self.diff)
            return httpx.Response(200, json={"state": self.state, "head": {"sha": self.head_sha},
                                             "title": "Test PR", "user": {"login": "dev"}})
        return httpx.Response(404, json={"message": f"unexpected {request.method} {path}"})




# ---------- helpers ----------

def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


async def deliver(client, event: str, payload: dict, delivery: str = "d-1", signature=None):
    body = json.dumps(payload).encode()
    return await client.post(
        "/webhooks/github",
        content=body,
        headers={
            "X-GitHub-Event": event,
            "X-GitHub-Delivery": delivery,
            "X-Hub-Signature-256": signature if signature is not None else sign(body),
            "Content-Type": "application/json",
        },
    )


REPO = {"id": 555, "full_name": "o/r", "private": False,
        "owner": {"login": "o", "type": "User"}}
INSTALL = {"id": 777, "account": {"login": "o", "type": "User"}}


def pr_payload(action="opened", sha=SHA_A, draft=False, number=1):
    return {
        "action": action,
        "number": number,
        "pull_request": {"number": number, "head": {"sha": sha}, "title": "Add stuff",
                         "user": {"login": "dev"}, "draft": draft},
        "repository": REPO,
        "installation": INSTALL,
    }


def open_pull(number: int, sha: str, days_ago: float = 0, draft: bool = False) -> dict:
    updated = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()
    return {"number": number, "head": {"sha": sha}, "title": f"PR {number}",
            "user": {"login": "dev"}, "draft": draft, "updated_at": updated}
