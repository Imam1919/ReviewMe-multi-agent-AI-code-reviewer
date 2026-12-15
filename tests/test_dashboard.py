"""Dashboard API tests: GitHub login, sessions, access control, feedback, settings, stats."""

import time
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from helpers import INSTALL, REPO, SECRET, SHA_B, FakeGitHub, deliver, pr_payload

from reviewbot.config import LLMSettings
from reviewbot.github_client import GitHubClient
from reviewbot.llm import MockLLM
from reviewbot.server.api import create_app
from reviewbot.server.auth import sign, unsign
from reviewbot.server.db import Database
from reviewbot.server.github_app import GitHubAppAuth
from reviewbot.server.jobs import JobContext
from reviewbot.server.queue import InlineQueue
from reviewbot.server.settings import ServerSettings

H = {"X-Requested-With": "reviewbot"}


def oauth_handler(installations):
    """Fake github.com OAuth + the two API calls made at login."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login/oauth/access_token":
            body = parse_qs(request.content.decode())
            if body.get("code") == ["good-code"] and body.get("client_secret") == ["cs"]:
                return httpx.Response(200, json={"access_token": "ghu_user"})
            return httpx.Response(200, json={"error": "bad_verification_code",
                                             "error_description": "The code is wrong"})
        assert request.headers["authorization"] == "Bearer ghu_user"
        if path == "/user":
            return httpx.Response(200, json={"login": "imam", "name": "Imam",
                                             "avatar_url": "https://avatars/x.png"})
        if path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": i} for i in installations]})
        return httpx.Response(404)

    return handler


async def _make(tmp_path, private_key, fake_github, auth_mode="github", installations=(777,),
                dist=None):
    settings = ServerSettings(
        github_app_id="12345", github_private_key=private_key, webhook_secret=SECRET,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'dash.db'}", session_secret="sess",
        github_client_id="cid", github_client_secret="cs", auth_mode=auth_mode,
        dashboard_dir=str(dist or tmp_path / "no-dist"),
    )
    db = Database(settings.database_url)
    await db.create_all()
    transport = httpx.MockTransport(fake_github.handler)
    auth = GitHubAppAuth("12345", private_key, transport=transport)
    ctx = JobContext(db=db, auth=auth, settings=settings,
                     github_factory=lambda t: GitHubClient(token=t, transport=transport),
                     llm_factory=lambda: MockLLM(LLMSettings()))
    queue = InlineQueue(ctx, retry_delay=0)
    app = create_app(settings=settings, db=db, queue=queue,
                     oauth_transport=httpx.MockTransport(oauth_handler(list(installations))))
    return app, db, queue, auth


@asynccontextmanager
async def running(app):
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


@pytest.fixture
async def dash(tmp_path, private_key, fake_github):
    app, db, queue, auth = await _make(tmp_path, private_key, fake_github)
    async with app.router.lifespan_context(app):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        yield {"client": client, "db": db, "queue": queue, "github": fake_github}
        await client.aclose()
    await auth.close()
    await db.dispose()


async def login(client) -> None:
    r = await client.get("/auth/login")
    assert r.status_code == 307
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    r = await client.get(f"/auth/callback?code=good-code&state={state}")
    assert r.status_code == 307 and r.headers["location"] == "/"


async def seed_review(d) -> int:
    await deliver(d["client"], "installation", {"action": "created", "installation": INSTALL,
                                                "repositories": [REPO]})
    await deliver(d["client"], "pull_request", pr_payload())
    await d["queue"].drain()
    return 1


# ---------- sessions ----------

def test_signed_cookie_rejects_tampering_and_expiry():
    token = sign({"login": "a", "exp": time.time() + 60}, "k")
    assert unsign(token, "k")["login"] == "a"
    assert unsign(token, "other-key") is None
    body, mac = token.split(".")
    assert unsign(body[:-2] + "xx." + mac, "k") is None
    assert unsign(sign({"login": "a", "exp": time.time() - 1}, "k"), "k") is None
    assert unsign(None, "k") is None and unsign("garbage", "k") is None


# ---------- login ----------

async def test_requires_login(dash):
    assert (await dash["client"].get("/api/repos")).status_code == 401
    assert (await dash["client"].get("/api/me")).status_code == 401


async def test_github_login_flow(dash):
    c = dash["client"]
    r = await c.get("/auth/login")
    url = urlparse(r.headers["location"])
    q = parse_qs(url.query)
    assert url.netloc == "github.com" and url.path == "/login/oauth/authorize"
    assert q["client_id"] == ["cid"] and q["redirect_uri"] == ["http://localhost:8000/auth/callback"]

    await login(c)
    me = (await c.get("/api/me")).json()
    assert me == {"login": "imam", "name": "Imam", "avatar_url": "https://avatars/x.png",
                  "all_access": False}

    r = await c.post("/auth/logout", headers=H)
    assert r.status_code == 303
    assert (await c.get("/api/me")).status_code == 401


async def test_callback_rejects_wrong_state_and_bad_code(dash):
    c = dash["client"]
    await c.get("/auth/login")
    assert (await c.get("/auth/callback?code=good-code&state=forged")).status_code == 400
    r = await c.get("/auth/login")
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    r = await c.get(f"/auth/callback?code=bad-code&state={state}")
    assert r.status_code == 400 and "The code is wrong" in r.json()["detail"]


async def test_auth_config_and_dev_login(tmp_path, private_key, fake_github):
    app, db, _, auth = await _make(tmp_path, private_key, fake_github, auth_mode="dev")
    async with running(app) as c:
        assert (await c.get("/api/auth/config")).json()["mode"] == "dev"
        assert (await c.get("/auth/dev-login")).status_code == 307
        assert (await c.get("/api/me")).json()["all_access"] is True
    await auth.close()
    await db.dispose()


async def test_dev_login_disabled_in_github_mode(dash):
    assert (await dash["client"].get("/auth/dev-login")).status_code == 404


# ---------- data ----------

async def test_repos_reviews_and_findings(dash):
    c = dash["client"]
    await seed_review(dash)
    await login(c)

    repos = (await c.get("/api/repos")).json()
    assert len(repos) == 1
    repo = repos[0]
    assert repo["full_name"] == "o/r" and repo["reviews"] == 1 and repo["findings"] >= 5
    assert repo["last_status"] == "done"
    assert repo["last_review_at"].endswith(("Z", "+00:00"))  # always UTC, even from SQLite

    page = (await c.get(f"/api/repos/{repo['id']}/reviews")).json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["pr_number"] == 1 and item["findings"] == repo["findings"]

    detail = (await c.get(f"/api/reviews/{item['id']}")).json()
    assert detail["summary"] and len(detail["findings_list"]) == repo["findings"]
    assert {f["severity"] for f in detail["findings_list"]} <= {"critical", "high", "medium", "low"}

    done = (await c.get(f"/api/repos/{repo['id']}/reviews?status=failed")).json()
    assert done["total"] == 0


async def test_feedback(dash):
    c = dash["client"]
    await seed_review(dash)
    await login(c)
    finding = (await c.get("/api/reviews/1")).json()["findings_list"][0]

    url = f"/api/findings/{finding['id']}/feedback"
    assert (await c.post(url, json={"value": 1})).status_code == 403  # no CSRF header
    assert (await c.post(url, json={"value": 5}, headers=H)).status_code == 422
    r = await c.post(url, json={"value": 1}, headers=H)
    assert r.json()["feedback"] == 1 and r.json()["feedback_by"] == "imam"

    stats = (await c.get("/api/stats")).json()
    assert stats["helpful"] == 1 and stats["not_helpful"] == 0
    assert stats["reviews"] == 1 and stats["findings"] == stats["helpful"] + stats["unrated"]
    assert sum(d["reviews"] for d in stats["per_day"]) == 1 and len(stats["per_day"]) == 30
    reviewer = next(r for r in stats["by_reviewer"] if r["reviewer"] in finding["reviewer"])
    assert reviewer["helpful"] == 1

    r = await c.post(url, json={"value": 0}, headers=H)
    assert r.json()["feedback"] == 0 and r.json()["feedback_by"] is None


async def test_settings(dash):
    c = dash["client"]
    await seed_review(dash)
    await login(c)
    url = "/api/repos/1/settings"
    bad = await c.put(url, json={"settings": {"min_severity": "extreme"}}, headers=H)
    assert bad.status_code == 422

    r = await c.put(url, json={"enabled": False,
                               "settings": {"min_severity": "high", "max_inline_comments": 5}},
                    headers=H)
    body = r.json()
    assert body["enabled"] is False
    assert body["overrides"] == {"min_severity": "high", "max_inline_comments": 5}
    assert body["settings"]["min_severity"] == "high" and body["settings"]["min_confidence"] == 0.5

    # Disabled repos are skipped by the webhook handler
    dash["github"].head_sha = SHA_B
    r = await deliver(c, "pull_request", pr_payload("synchronize", sha=SHA_B), "d-9")
    assert r.json()["reason"] == "repository disabled"


async def test_retry_failed_review(dash):
    c, gh = dash["client"], dash["github"]
    gh.pr_status = 404
    await seed_review(dash)
    await login(c)
    assert (await c.get("/api/reviews/1")).json()["status"] == "failed"

    gh.pr_status = 200
    r = await c.post("/api/reviews/1/retry", headers=H)
    assert r.json()["status"] == "queued"
    await dash["queue"].drain()
    assert (await c.get("/api/reviews/1")).json()["status"] == "done"
    assert (await c.post("/api/reviews/1/retry", headers=H)).status_code == 409


async def test_incomplete_review_can_be_reviewed_again(dash):
    from test_limits import FailingStyleLLM

    c, gh, queue = dash["client"], dash["github"], dash["queue"]
    good_llm = queue.ctx.llm_factory
    queue.ctx.llm_factory = lambda: FailingStyleLLM(LLMSettings())
    await seed_review(dash)
    await login(c)
    first = (await c.get("/api/reviews/1")).json()
    assert first["status"] == "done" and first["error"].startswith("Incomplete:")
    assert len(gh.posted) == 1

    queue.ctx.llm_factory = good_llm
    r = await c.post("/api/reviews/1/retry", headers=H)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    await queue.drain()
    again = (await c.get("/api/reviews/1")).json()
    assert again["status"] == "done" and again["error"] is None
    assert len(gh.posted) == 2  # a fresh, complete review was posted
    assert "Incomplete review" not in gh.posted[1]["body"]
    # Findings were replaced, not duplicated
    assert len(again["findings_list"]) == again["findings"]
    assert len({(f["path"], f["line"], f["title"]) for f in again["findings_list"]}) == len(
        again["findings_list"])
    # A complete review can't be retried
    assert (await c.post("/api/reviews/1/retry", headers=H)).status_code == 409


async def test_users_only_see_their_installations(tmp_path, private_key, fake_github):
    app, db, queue, auth = await _make(tmp_path, private_key, fake_github, installations=(999,))
    async with running(app) as c:
        await seed_review({"client": c, "queue": queue})
        await login(c)
        assert (await c.get("/api/repos")).json() == []
        assert (await c.get("/api/repos/1")).status_code == 404
        assert (await c.get("/api/reviews/1")).status_code == 404
        assert (await c.post("/api/findings/1/feedback", json={"value": 1},
                             headers=H)).status_code == 404
        assert (await c.get("/api/stats")).json()["reviews"] == 0
    await auth.close()
    await db.dispose()


# ---------- serving the built frontend ----------

async def test_serves_dashboard_and_spa_routes(tmp_path, private_key, fake_github):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=root></div>")
    (dist / "assets" / "app.js").write_text("console.log('hi')")
    (dist / "favicon.svg").write_text("<svg/>")
    app, db, _, auth = await _make(tmp_path, private_key, fake_github, dist=dist)
    async with running(app) as c:
        assert "root" in (await c.get("/")).text
        assert "root" in (await c.get("/reviews/12")).text  # client-side route
        assert "console.log" in (await c.get("/assets/app.js")).text
        assert (await c.get("/favicon.svg")).text == "<svg/>"
        assert (await c.get("/../secrets/x")).status_code in (200, 404)
        assert "root" in (await c.get("/%2e%2e/%2e%2e/etc/passwd")).text
        assert (await c.get("/api/nope")).status_code == 404
        assert (await c.get("/health")).json()["status"] == "ok"
    await auth.close()
    await db.dispose()


async def test_fake_github_shared_fixture_is_fresh(fake_github):
    assert isinstance(fake_github, FakeGitHub) and fake_github.posted == []
