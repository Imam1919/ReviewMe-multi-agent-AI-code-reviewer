"""Tests for the GitHub App server: webhooks -> database -> queue -> worker -> GitHub.

Everything runs offline: SQLite instead of Postgres, the inline queue instead of Redis,
MockLLM instead of a real model, and a fake GitHub API.
"""

from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from helpers import (
    INSTALL,
    REPO,
    SAMPLE_DIFF,
    SECRET,
    SHA_A,
    SHA_B,
    deliver,
    pr_payload,
    sign,
)
from sqlalchemy import func, select

from reviewbot.config import LLMSettings
from reviewbot.github_client import GitHubClient
from reviewbot.llm import MockLLM
from reviewbot.server.api import create_app
from reviewbot.server.db import Database, FindingRow, Installation, Repository, Review
from reviewbot.server.github_app import GitHubAppAuth
from reviewbot.server.jobs import JobContext, build_config, run_review_job
from reviewbot.server.queue import InlineQueue
from reviewbot.server.settings import ServerSettings, normalize_database_url
from reviewbot.server.webhooks import verify_signature


@pytest.fixture
async def env(tmp_path, private_key, fake_github):
    settings = ServerSettings(
        github_app_id="12345", github_private_key=private_key, webhook_secret=SECRET,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}", queue_backend="inline",
        max_diff_bytes=500_000,
    )
    db = Database(settings.database_url)
    await db.create_all()
    transport = httpx.MockTransport(fake_github.handler)
    auth = GitHubAppAuth("12345", private_key, transport=transport)
    ctx = JobContext(
        db=db, auth=auth, settings=settings,
        github_factory=lambda token: GitHubClient(token=token, transport=transport),
        llm_factory=lambda: MockLLM(LLMSettings()),
    )
    queue = InlineQueue(ctx, retry_delay=0)
    app = create_app(settings=settings, db=db, queue=queue)
    async with app.router.lifespan_context(app):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        yield {"client": client, "db": db, "queue": queue, "ctx": ctx, "github": fake_github,
               "settings": settings}
        await client.aclose()
    await auth.close()
    await db.dispose()


async def count(db, model):
    async with db.session() as s:
        return await s.scalar(select(func.count()).select_from(model))


async def only_review(db) -> Review:
    async with db.session() as s:
        return (await s.scalars(select(Review))).one()


# ---------- signature ----------

def test_verify_signature():
    body = b'{"a": 1}'
    assert verify_signature(body, sign(body), SECRET)
    assert not verify_signature(body, sign(b"tampered"), SECRET)
    assert not verify_signature(body, None, SECRET)
    assert not verify_signature(body, sign(body), None)  # never accept when no secret set
    assert not verify_signature(body, "sha1=abc", SECRET)


async def test_rejects_bad_signature(env):
    r = await deliver(env["client"], "ping", {"zen": "hi"}, signature="sha256=deadbeef")
    assert r.status_code == 401


async def test_ping_and_health(env):
    r = await deliver(env["client"], "ping", {"zen": "Keep it simple"})
    assert r.status_code == 202 and r.json()["status"] == "pong"
    h = await env["client"].get("/health")
    assert h.json() == {"status": "ok", "queued_reviews": 0}


# ---------- installations ----------

async def test_installation_lifecycle(env):
    c, db = env["client"], env["db"]
    r = await deliver(c, "installation", {"action": "created", "installation": INSTALL,
                                          "repositories": [REPO]})
    assert r.json()["status"] == "installation_created"
    assert await count(db, Installation) == 1 and await count(db, Repository) == 1

    other = {"id": 556, "full_name": "o/other", "private": True}
    r = await deliver(c, "installation_repositories", {
        "action": "added", "installation": INSTALL, "repositories_added": [other],
        "repositories_removed": [REPO]})
    async with db.session() as s:
        names = (await s.scalars(select(Repository.full_name))).all()
    assert names == ["o/other"]

    # Deleting the installation cascades to its repos (and their reviews/findings)
    r = await deliver(c, "installation", {"action": "deleted", "installation": INSTALL})
    assert await count(db, Installation) == 0 and await count(db, Repository) == 0


# ---------- the main flow ----------

async def test_pr_opened_is_reviewed_end_to_end(env):
    c, db, gh = env["client"], env["db"], env["github"]
    r = await deliver(c, "pull_request", pr_payload())
    assert r.status_code == 202 and r.json()["status"] == "queued"
    await env["queue"].drain()

    review = await only_review(db)
    assert review.status == "done", review.error
    assert review.github_review_id == 1001
    assert review.llm_calls > 0 and review.duration_ms is not None
    assert review.pr_title == "Add stuff" and review.delivery_id == "d-1"

    # Posted once, on the right commit, with inline comments on real lines
    assert len(gh.posted) == 1
    posted = gh.posted[0]
    assert posted["commit_id"] == SHA_A and posted["event"] == "COMMENT"
    assert len(posted["comments"]) >= 5
    assert all(cm["side"] == "RIGHT" for cm in posted["comments"])

    # Findings stored for the dashboard
    async with db.session() as s:
        cats = set((await s.scalars(select(FindingRow.category))).all())
    assert {"sql-injection", "hardcoded-secret", "command-injection"} <= cats


async def test_installation_name_filled_from_repo_owner(env):
    """pull_request payloads carry no account; if the installation event was missed,
    the repo owner's name is used instead of leaving it blank."""
    payload = pr_payload()
    payload["installation"] = {"id": 777}  # what GitHub really sends in pull_request events
    await deliver(env["client"], "pull_request", payload)
    async with env["db"].session() as s:
        inst = (await s.scalars(select(Installation))).one()
    assert inst.account_login == "o"


def test_bad_numbers_in_settings_give_a_clear_error(monkeypatch):
    monkeypatch.setenv("MAX_DIFF_BYTES", "lots")
    with pytest.raises(ValueError, match="MAX_DIFF_BYTES"):
        ServerSettings.from_env()
    monkeypatch.setenv("MAX_DIFF_BYTES", "")
    assert ServerSettings.from_env().max_diff_bytes == 500_000


def test_empty_github_api_url_uses_default(monkeypatch):
    from reviewbot.github_client import api_url

    monkeypatch.setenv("GITHUB_API_URL", "")
    assert api_url() == "https://api.github.com"


def test_redact_url():
    from reviewbot.server.settings import redact_url

    assert redact_url("postgresql+asyncpg://u:secret@db:5432/x") == "postgresql+asyncpg://u:***@db:5432/x"
    assert "secret" not in redact_url("redis://:secret@host:6379")


async def test_duplicate_delivery_is_ignored(env):
    c, gh = env["client"], env["github"]
    first = await deliver(c, "pull_request", pr_payload(), delivery="d-1")
    again = await deliver(c, "pull_request", pr_payload(), delivery="d-1")
    reopened = await deliver(c, "pull_request", pr_payload("reopened"), delivery="d-2")
    await env["queue"].drain()
    assert first.json()["status"] == "queued"
    assert again.json()["status"] == "duplicate" and reopened.json()["status"] == "duplicate"
    assert await count(env["db"], Review) == 1
    assert len(gh.posted) == 1


async def test_new_commit_creates_new_review(env):
    c = env["client"]
    await deliver(c, "pull_request", pr_payload(sha=SHA_A))
    await env["queue"].drain()
    env["github"].head_sha = SHA_B
    r = await deliver(c, "pull_request", pr_payload("synchronize", sha=SHA_B), delivery="d-2")
    await env["queue"].drain()
    assert r.json()["status"] == "queued"
    assert await count(env["db"], Review) == 2
    assert [p["commit_id"] for p in env["github"].posted] == [SHA_A, SHA_B]


async def test_stale_commit_is_superseded(env):
    gh = env["github"]
    gh.head_sha = SHA_B  # someone pushed again before the worker got to SHA_A
    await deliver(env["client"], "pull_request", pr_payload(sha=SHA_A))
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "superseded"
    assert gh.posted == []


@pytest.mark.parametrize("payload", [
    pr_payload(draft=True),
    pr_payload("closed"),
    pr_payload("labeled"),
])
async def test_ignored_pr_events(env, payload):
    r = await deliver(env["client"], "pull_request", payload)
    assert r.json()["status"] == "ignored"
    assert await count(env["db"], Review) == 0


async def test_ready_for_review_on_draft_is_reviewed(env):
    r = await deliver(env["client"], "pull_request", pr_payload("ready_for_review", draft=True))
    assert r.json()["status"] == "queued"


async def test_disabled_repo_is_ignored(env):
    await deliver(env["client"], "installation", {"action": "created", "installation": INSTALL,
                                                  "repositories": [REPO]})
    async with env["db"].session() as s:
        repo = (await s.scalars(select(Repository))).one()
        repo.enabled = False
        await s.commit()
    r = await deliver(env["client"], "pull_request", pr_payload())
    assert r.json() == {"status": "ignored", "reason": "repository disabled"}


# ---------- failures and retries ----------

async def test_transient_github_error_is_retried(env):
    env["github"].fail_diff_times = 1
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "done" and review.attempts == 2
    assert len(env["github"].posted) == 1


async def test_permanent_error_marks_failed(env):
    env["github"].pr_status = 404
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "failed" and "404" in review.error and review.attempts == 1


async def test_too_large_and_docs_only_are_skipped(env):
    env["settings"].max_diff_bytes = 100
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "skipped" and "larger" in review.error

    env["settings"].max_diff_bytes = 500_000
    env["github"].diff = (
        "diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n"
        "@@ -1 +1,2 @@\n # Title\n+More docs\n"
    )
    env["github"].head_sha = SHA_B
    await deliver(env["client"], "pull_request", pr_payload("synchronize", sha=SHA_B), "d-2")
    await env["queue"].drain()
    async with env["db"].session() as s:
        latest = (await s.scalars(select(Review).order_by(Review.id.desc()))).first()
    assert latest.status == "skipped" and env["github"].posted == []


async def test_rerunning_a_finished_job_does_nothing(env):
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert await run_review_job(env["ctx"], review.id) == "done"
    assert len(env["github"].posted) == 1


async def test_repo_config_file_is_used(env):
    env["github"].config_yaml = "reviewers:\n  security: true\n  style: false\n"
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    async with env["db"].session() as s:
        reviewers = set((await s.scalars(select(FindingRow.reviewer))).all())
    assert reviewers == {"security"}


# ---------- GitHub App auth ----------

async def test_app_jwt_and_token_cache(private_key, fake_github):
    auth = GitHubAppAuth("12345", private_key, transport=httpx.MockTransport(fake_github.handler))
    token = auth.app_jwt()
    public = serialization.load_pem_private_key(private_key.encode(), None).public_key()
    claims = jwt.decode(token, public, algorithms=["RS256"])
    assert claims["iss"] == "12345" and claims["exp"] - claims["iat"] <= 600

    assert await auth.installation_token(777) == "ghs_test"
    assert await auth.installation_token(777) == "ghs_test"
    assert fake_github.token_requests == 1  # second call served from cache
    await auth.close()


# ---------- small helpers ----------

def test_build_config_repo_file_overrides_dashboard():
    cfg = build_config({"min_severity": "high", "max_inline_comments": 5}, "min_severity: medium\n")
    assert cfg.min_severity.value == "medium" and cfg.max_inline_comments == 5
    assert build_config(None, ":: not yaml ::").min_severity.value == "low"  # bad file -> defaults
    assert build_config({"max_inline_comments": 3}, "- a\n- list\n").max_inline_comments == 3
    assert build_config(None, "just a string").min_severity.value == "low"


def test_normalize_database_url():
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    assert normalize_database_url("postgresql://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    assert normalize_database_url("sqlite+aiosqlite:///x.db") == "sqlite+aiosqlite:///x.db"


def test_settings_read_private_key_from_file(tmp_path, monkeypatch, private_key):
    key_file = tmp_path / "app.pem"
    key_file.write_text(private_key)
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", str(key_file))
    monkeypatch.delenv("GITHUB_APP_PRIVATE_KEY", raising=False)
    monkeypatch.setenv("GITHUB_APP_ID", "1")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s")
    s = ServerSettings.from_env()
    assert s.github_private_key.startswith("-----BEGIN") and s.missing_app_settings() == []


# ---------- worker + migrations ----------

async def test_worker_turns_transient_errors_into_arq_retries(monkeypatch):
    from arq.worker import Retry

    from reviewbot.server import worker
    from reviewbot.server.jobs import TransientError

    async def boom(ctx, review_id, attempt=1):
        raise TransientError("502")

    monkeypatch.setattr(worker, "run_review_job", boom)
    with pytest.raises(Retry):
        await worker.review_job({"job_ctx": object(), "job_try": 1}, 1)


def test_migrations_match_models(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from alembic.util.exc import AutogenerateDiffsDetected

    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'mig.db'}")
    root = Path(__file__).parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(cfg, "head")
    try:
        command.check(cfg)  # fails if db.py changed without a new migration
    except AutogenerateDiffsDetected as e:  # pragma: no cover
        pytest.fail(f"Models and migrations differ - run alembic revision --autogenerate: {e}")
    command.downgrade(cfg, "base")


# ---------- big pull requests (generated folders committed to git) ----------

def _new_file(path: str, lines: list[str]) -> str:
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines))


async def test_ignored_generated_files_do_not_count_towards_the_size_limit(env):
    """node_modules/ and dist/ are skipped by default, so they can't make a PR 'too large'."""
    huge = [f"var x{i} = {i};" for i in range(40_000)]  # ~600 KB of generated code
    env["github"].diff = (_new_file("node_modules/lib/index.js", huge)
                          + _new_file("dist/app.js", huge) + SAMPLE_DIFF)
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "done", review.error
    async with env["db"].session() as s:
        paths = set((await s.scalars(select(FindingRow.path))).all())
    assert paths and not any(p.startswith(("node_modules/", "dist/")) for p in paths)


async def test_too_much_real_code_is_still_skipped_with_a_helpful_message(env):
    env["github"].diff = _new_file("src/huge.py", [f"x{i} = {i}" for i in range(80_000)])
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "skipped"
    assert "larger than the 500 KB limit" in review.error and ".reviewbot.yml" in review.error


async def test_huge_pr_falls_back_to_the_file_list(env):
    """GitHub answers 406 for a .diff of a PR with over 300 files."""
    gh = env["github"]
    gh.diff_status = 406
    gh.pr_files = [
        {"filename": "app/plugins.py", "status": "added",
         "patch": "@@ -0,0 +1,3 @@\n+def load(code):\n+    return eval(code)\n+"},
        {"filename": "app/old.py", "status": "removed", "patch": "@@ -1 +0,0 @@\n-x = 1"},
        {"filename": "logo.png", "status": "added"},  # binary: no patch
        {"filename": "app/new_name.py", "previous_filename": "app/old_name.py",
         "status": "renamed", "patch": "@@ -1,1 +1,2 @@\n import os\n+os.system(cmd)"},
    ]
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "done", review.error
    comments = {(c["path"], c["line"]) for c in gh.posted[0]["comments"]}
    assert ("app/plugins.py", 2) in comments  # eval, on the right line
    assert ("app/new_name.py", 2) in comments  # os.system in the renamed file


# ---------- AI limits ----------

async def test_used_up_ai_quota_fails_without_posting(env):
    from test_limits import UsedUpLLM

    env["ctx"].llm_factory = lambda: UsedUpLLM(LLMSettings())
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "failed" and review.attempts == 1  # no pointless retries
    assert "daily request limit is used up" in review.error
    assert "nothing was posted" in review.error
    assert env["github"].posted == []


async def test_partial_review_is_posted_and_marked_incomplete(env):
    from test_limits import FailingStyleLLM

    env["ctx"].llm_factory = lambda: FailingStyleLLM(LLMSettings())
    await deliver(env["client"], "pull_request", pr_payload())
    await env["queue"].drain()
    review = await only_review(env["db"])
    assert review.status == "done"
    assert review.error.startswith("Incomplete:")
    assert review.stats["unreviewed_files"]
    body = env["github"].posted[0]["body"]
    assert "Incomplete review" in body and "no issues worth flagging" not in body
