"""Fill a SEPARATE database with realistic demo reviews, for screenshots and trying the dashboard.

    python scripts/seed_demo_data.py --database sqlite+aiosqlite:///./demo.db

Then run the server against it with AUTH_MODE=dev:

    $env:DATABASE_URL="sqlite+aiosqlite:///./demo.db"; $env:AUTH_MODE="dev"
    uvicorn reviewbot.server.api:app

Never point this at your real database: it refuses if the database already has reviews.
"""

from __future__ import annotations

import argparse
import asyncio
import random
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select

from reviewbot.config import LLMSettings, ReviewConfig
from reviewbot.llm import MockLLM
from reviewbot.pipeline import run_review
from reviewbot.server.db import Database, FindingRow, Installation, Repository, Review, utcnow

SAMPLE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "sample.diff"

PRS = [
    ("Add user export endpoint", "imam1919"),
    ("Cache GitHub installation tokens", "imam1919"),
    ("Fix N+1 query on orders page", "sara-dev"),
    ("Upgrade FastAPI and SQLAlchemy", "dependabot"),
    ("Add retry button for failed reviews", "imam1919"),
    ("Validate webhook payload size", "sara-dev"),
    ("Docs: GitHub App setup on Windows", "imam1919"),
    ("Refactor diff parser for renames", "omar-k"),
    ("Load plugins from config folder", "omar-k"),
    ("Add dashboard login with GitHub", "imam1919"),
    ("Speed up stats endpoint", "sara-dev"),
    ("Handle closed PRs in worker", "imam1919"),
    ("Store feedback author", "imam1919"),
    ("Tune security reviewer prompt", "imam1919"),
]

EXTRA = [  # what a real model adds on top of the pattern rules
    ("app/users.py", 26, "high", "authz", "Export has no permission check",
     "Any signed-in user can export every user's data; the endpoint never checks the caller's role.",
     "if not current_user.is_admin:\n    raise HTTPException(403)", "security"),
    ("app/utils.py", 13, "medium", "bug", "Plugin errors are hidden from the caller",
     "load_plugin returns None on failure, so callers can't tell a broken plugin from one that returned nothing.",
     None, "style"),
]


async def main(url: str) -> None:
    db = Database(url)
    await db.create_all()
    async with db.session() as s:
        if await s.scalar(select(func.count()).select_from(Review)):
            raise SystemExit("This database already has reviews. Use an empty one (e.g. demo.db).")

        inst = Installation(github_id=191826759, account_login="imam1919", account_type="User")
        s.add(inst)
        await s.flush()
        repo = Repository(github_id=1, installation_id=inst.id, full_name="imam1919/reviewbot",
                          private=False, settings={})
        other = Repository(github_id=2, installation_id=inst.id, full_name="imam1919/zadzan",
                           private=True, settings={"min_severity": "medium"})
        s.add_all([repo, other])
        await s.flush()

        diff = SAMPLE.read_text()
        rng = random.Random(7)
        statuses = ["done"] * 10 + ["failed", "skipped", "superseded", "running"]
        rng.shuffle(statuses)
        now = utcnow()
        for i, ((title, author), status) in enumerate(zip(PRS, statuses)):
            created = now - timedelta(days=26 - i * 2, hours=rng.randint(0, 8))
            target = other if i % 5 == 3 else repo
            r = Review(repository_id=target.id, pr_number=10 + i, head_sha=f"{rng.getrandbits(160):040x}",
                       pr_title=title, pr_author=author, status=status, created_at=created,
                       delivery_id=f"seed-{i}")
            s.add(r)
            await s.flush()
            if status == "done":
                llm = MockLLM(LLMSettings())
                run = await run_review(diff, ReviewConfig(), llm)
                findings = run.result.inline + run.result.general
                keep = findings[: rng.randint(3, len(findings))]
                r.mode, r.summary = run.mode, run.result.summary.replace("**", "")
                r.llm_model = "openai/gpt-oss-120b @ https://api.groq.com/openai/v1"
                r.llm_calls, r.tokens = rng.randint(4, 40), rng.randint(6000, 90000)
                r.duration_ms = rng.randint(15000, 600000)
                r.finished_at = created + timedelta(milliseconds=r.duration_ms)
                r.github_review_url = f"https://github.com/{target.full_name}/pull/{r.pr_number}"
                for f in keep:
                    s.add(FindingRow(review_id=r.id, path=f.path, line=f.line, severity=f.severity.value,
                                     category=f.category, title=f.title, message=f.message,
                                     suggestion=f.suggestion, confidence=f.confidence,
                                     reviewer=f.reviewer, is_inline=True,
                                     feedback=rng.choice([1, 1, 1, 0, 0, -1])))
                for path, line, sev, cat, t, msg, sug, who in EXTRA[: rng.randint(0, 2)]:
                    s.add(FindingRow(review_id=r.id, path=path, line=line, severity=sev, category=cat,
                                     title=t, message=msg, suggestion=sug, confidence=0.8,
                                     reviewer=who, is_inline=True, feedback=rng.choice([1, 0, -1])))
            elif status == "failed":
                r.error, r.attempts = "GitHubAPIError: GitHub API 502: Bad Gateway", 3
                r.finished_at = created + timedelta(seconds=40)
            elif status == "skipped":
                r.error = "Diff larger than 500000 bytes."
            elif status == "superseded":
                r.error = "A newer commit was pushed before this review ran."
        await s.commit()
    await db.dispose()
    print(f"Demo data written to {url}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--database", required=True, help="e.g. sqlite+aiosqlite:///./demo.db")
    asyncio.run(main(p.parse_args().database))
