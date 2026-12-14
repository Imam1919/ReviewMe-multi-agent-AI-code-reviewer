"""Catching up on webhooks missed while the server slept, and reviews it never finished."""

import asyncio

import httpx
import pytest
from helpers import SHA_A, SHA_B, open_pull
from sqlalchemy import select

from reviewbot.config import LLMSettings
from reviewbot.github_client import GitHubClient
from reviewbot.llm import MockLLM
from reviewbot.server.api import create_app
from reviewbot.server.catchup import catch_up, requeue_stuck
from reviewbot.server.db import Database, Installation, Repository, Review
from reviewbot.server.github_app import GitHubAppAuth
from reviewbot.server.jobs import JobContext
from reviewbot.server.queue import InlineQueue
from reviewbot.server.settings import ServerSettings, engine_options


@pytest.fixture
async def ctx(tmp_path, private_key, fake_github):
    settings = ServerSettings(github_app_id="1", github_private_key=private_key,
                              webhook_secret="s", session_secret="x",
                              database_url=f"sqlite+aiosqlite:///{tmp_path / 'c.db'}")
    db = Database(settings.database_url)
    await db.create_all()
    transport = httpx.MockTransport(fake_github.handler)
    auth = GitHubAppAuth("1", private_key, transport=transport)
    c = JobContext(db=db, auth=auth, settings=settings,
                   github_factory=lambda t: GitHubClient(token=t, transport=transport),
                   llm_factory=lambda: MockLLM(LLMSettings()))
    yield c
    await auth.close()
    await db.dispose()


async def reviews(db):
    async with db.session() as s:
        return (await s.scalars(select(Review).order_by(Review.id))).all()


async def test_catch_up_queues_missed_pull_requests(ctx, fake_github):
    fake_github.head_sha = SHA_A
    fake_github.open_pulls = [
        open_pull(1, SHA_A),                 # missed while asleep -> review it
        open_pull(2, SHA_B, draft=True),     # draft -> skip
        open_pull(3, "c" * 40, days_ago=10),  # untouched for 10 days -> skip
    ]
    queue = InlineQueue(ctx, retry_delay=0)
    stats = await catch_up(ctx, queue)
    await queue.drain()
    assert stats == {"installations": 1, "repositories": 1, "pull_requests": 1, "queued": 1}
    rows = await reviews(ctx.db)
    assert [(r.pr_number, r.status, r.delivery_id) for r in rows] == [(1, "done", "catch-up")]
    async with ctx.db.session() as s:
        inst = (await s.scalars(select(Installation))).one()
        assert inst.account_login == "o"
        assert (await s.scalars(select(Repository.full_name))).all() == ["o/r"]

    # Running it again finds nothing new: reviews are unique per commit
    again = await catch_up(ctx, queue)
    assert again["queued"] == 0 and len(await reviews(ctx.db)) == 1


async def test_catch_up_respects_installation_filter_and_disabled_repos(ctx, fake_github):
    fake_github.open_pulls = [open_pull(1, SHA_A)]
    queue = InlineQueue(ctx, retry_delay=0)
    assert (await catch_up(ctx, queue, installation_ids=[999]))["installations"] == 0
    await catch_up(ctx, queue)  # creates the repo row
    await queue.drain()
    async with ctx.db.session() as s:
        repo = (await s.scalars(select(Repository))).one()
        repo.enabled = False
        await s.commit()
    fake_github.open_pulls = [open_pull(1, SHA_B)]
    assert (await catch_up(ctx, queue))["queued"] == 0


async def test_unfinished_reviews_are_requeued(ctx, fake_github):
    fake_github.head_sha = SHA_A
    async with ctx.db.session() as s:
        inst = Installation(github_id=777, account_login="o")
        s.add(inst)
        await s.flush()
        repo = Repository(github_id=555, installation_id=inst.id, full_name="o/r", settings={})
        s.add(repo)
        await s.flush()
        s.add(Review(repository_id=repo.id, pr_number=1, head_sha=SHA_A, status="running"))
        await s.commit()
    queue = InlineQueue(ctx, retry_delay=0)
    assert await requeue_stuck(ctx.db, queue) == 1
    await queue.drain()
    assert (await reviews(ctx.db))[0].status == "done"


async def test_startup_runs_catch_up_and_dashboard_can_trigger_it(tmp_path, private_key, fake_github):
    fake_github.head_sha = SHA_A
    fake_github.open_pulls = [open_pull(7, SHA_A)]
    settings = ServerSettings(github_app_id="1", github_private_key=private_key,
                              webhook_secret="s", session_secret="x", auth_mode="dev",
                              catch_up_on_startup=True,
                              database_url=f"sqlite+aiosqlite:///{tmp_path / 's.db'}",
                              dashboard_dir=str(tmp_path / "none"))
    db = Database(settings.database_url)
    await db.create_all()
    transport = httpx.MockTransport(fake_github.handler)
    auth = GitHubAppAuth("1", private_key, transport=transport)
    queue = InlineQueue(JobContext(db=db, auth=auth, settings=settings,
                                   github_factory=lambda t: GitHubClient(token=t, transport=transport),
                                   llm_factory=lambda: MockLLM(LLMSettings())), retry_delay=0)
    app = create_app(settings=settings, db=db, queue=queue)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        for _ in range(50):  # the startup catch-up runs in the background
            if await reviews(db):
                break
            await asyncio.sleep(0.02)
        await queue.drain()
        assert [(r.pr_number, r.status) for r in await reviews(db)] == [(7, "done")]

        await c.get("/auth/dev-login")
        assert (await c.post("/api/catch-up")).status_code == 403  # CSRF header required
        fake_github.open_pulls = [open_pull(8, SHA_A)]
        r = await c.post("/api/catch-up", headers={"X-Requested-With": "reviewbot"})
        assert r.json()["queued"] == 1
        await queue.drain()
    await auth.close()
    await db.dispose()


def test_engine_options_for_hosted_postgres():
    url, args = engine_options("postgresql+asyncpg://u:p@ep-x.aws.neon.tech/db"
                               "?sslmode=require&channel_binding=require")
    assert url == "postgresql+asyncpg://u:p@ep-x.aws.neon.tech/db"
    assert "ssl" in args and "statement_cache_size" not in args
    url, args = engine_options("postgresql+asyncpg://u:p@ep-x-pooler.aws.neon.tech/db?sslmode=require")
    assert "prepared_statement_cache_size=0" in url and args["statement_cache_size"] == 0
    url, args = engine_options("postgresql+asyncpg://u:p@localhost/db?sslmode=disable")
    assert url.endswith("/db") and args == {}
    assert engine_options("sqlite+aiosqlite:///x.db") == ("sqlite+aiosqlite:///x.db", {})
