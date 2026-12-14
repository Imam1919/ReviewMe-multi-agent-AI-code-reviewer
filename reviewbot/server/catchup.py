"""Catch up on anything missed while the server was asleep or down.

Free hosting puts the server to sleep when it's idle. A webhook that arrives then may time
out on GitHub's side, and a review that was running when the server stopped never
finishes. So at startup (and from the dashboard's "Check for missed pull requests"):

1. `requeue_stuck`: reviews left 'queued' or 'running' by a previous process go back on the
   queue. (Only for the inline queue - with Redis, arq keeps and retries its own jobs.)
2. `catch_up`: ask GitHub, as the App, for every installation, its repositories and their
   open pull requests. Any recently updated PR whose head commit has no review yet gets one.
   Because reviews are unique per (repo, PR, commit), this can run any number of times.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from .db import Database, Review, ReviewStatus, utcnow
from .jobs import JobContext
from .webhooks import JobQueue, create_review, upsert_installation, upsert_repository

log = logging.getLogger(__name__)


async def requeue_stuck(db: Database, queue: JobQueue) -> int:
    async with db.session() as s:
        ids = (await s.scalars(select(Review.id).where(
            Review.status.in_([ReviewStatus.QUEUED, ReviewStatus.RUNNING])
        ))).all()
        if ids:
            await s.execute(update(Review).where(Review.id.in_(ids))
                            .values(status=ReviewStatus.QUEUED, started_at=None))
            await s.commit()
    for review_id in ids:
        await queue.enqueue_review(review_id)
    if ids:
        log.info("Re-queued %d review(s) left unfinished by the last run", len(ids))
    return len(ids)


def _recent(pr: dict, since: datetime) -> bool:
    updated = pr.get("updated_at")
    if not updated:
        return True
    return datetime.fromisoformat(updated.replace("Z", "+00:00")) >= since


async def catch_up(
    ctx: JobContext,
    queue: JobQueue,
    days: int = 3,
    installation_ids: list[int] | None = None,
) -> dict:
    """Sync installations/repos from GitHub and queue reviews for missed PR commits.

    `installation_ids` limits it to some installations (a dashboard user's own).
    """
    since = utcnow() - timedelta(days=days)
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    stats = {"installations": 0, "repositories": 0, "pull_requests": 0, "queued": 0}
    installs = await ctx.auth.list_installations()
    for inst in installs:
        if installation_ids is not None and inst["id"] not in installation_ids:
            continue
        if inst.get("suspended_at"):
            continue
        stats["installations"] += 1
        token = await ctx.auth.installation_token(inst["id"])

        def fetch_repos(token=token) -> list[dict]:
            with ctx.github_factory(token) as gh:
                return gh.list_installation_repos()

        repos = await asyncio.to_thread(fetch_repos)
        targets: list[tuple[int, str]] = []
        async with ctx.db.session() as s:
            row = await upsert_installation(s, inst)
            for repo in repos:
                r = await upsert_repository(s, row, repo)
                if r.enabled:
                    targets.append((r.id, r.full_name))
            await s.commit()
        stats["repositories"] += len(targets)

        for repo_id, full_name in targets:
            owner, name = full_name.split("/", 1)

            def fetch_pulls(token=token, owner=owner, name=name) -> list[dict]:
                with ctx.github_factory(token) as gh:
                    return gh.list_open_pulls(owner, name)

            try:
                pulls = await asyncio.to_thread(fetch_pulls)
            except Exception as e:  # noqa: BLE001 - one repo failing shouldn't stop the rest
                log.warning("Could not list pull requests for %s: %s", full_name, e)
                continue
            for pr in pulls:
                if pr.get("draft") or not _recent(pr, since):
                    continue
                stats["pull_requests"] += 1
                review_id = await create_review(ctx.db, repo_id, pr, delivery_id="catch-up")
                if review_id is not None:
                    await queue.enqueue_review(review_id)
                    stats["queued"] += 1
                    log.info("Catch-up: queued %s#%s @ %s", full_name, pr["number"],
                             pr["head"]["sha"][:7])
    return stats


async def startup_catch_up(ctx: JobContext, queue: JobQueue, requeue: bool) -> None:
    """Run in the background after startup; never crash the server."""
    try:
        if requeue:
            await requeue_stuck(ctx.db, queue)
        stats = await catch_up(ctx, queue)
        log.info("Startup catch-up: %s", stats)
    except Exception as e:  # noqa: BLE001
        log.warning("Startup catch-up failed: %s", e)
