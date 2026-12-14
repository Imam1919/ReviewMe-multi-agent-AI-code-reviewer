"""FastAPI web server: GitHub webhooks, the dashboard API and the dashboard itself.

Run locally:   uvicorn reviewbot.server.api:app --reload
Dashboard:     http://localhost:8000
API docs:      http://localhost:8000/docs
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text

from . import auth as auth_routes
from . import dashboard_api
from .catchup import startup_catch_up
from .db import Database, Review
from .github_app import GitHubAppAuth
from .jobs import JobContext
from .queue import ArqQueue, InlineQueue
from .settings import ServerSettings
from .webhooks import handle_event, verify_signature

log = logging.getLogger("reviewbot.server")


def create_app(
    settings: ServerSettings | None = None,
    db: Database | None = None,
    queue=None,
    oauth_transport=None,
) -> FastAPI:
    """Build the app. Tests pass their own db/queue; in production they come from settings."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or ServerSettings.from_env()
        missing = s.missing_app_settings()
        if missing:
            raise RuntimeError(
                f"Missing settings: {', '.join(missing)}. See README > Phase 1 setup."
            )
        database = db or Database(s.database_url)
        if s.auto_create_tables:
            await database.create_all()

        auth = None
        q = queue
        job_ctx: JobContext | None = getattr(q, "ctx", None)  # tests pass a queue with a ctx
        if job_ctx is None:
            auth = GitHubAppAuth(s.github_app_id, s.github_private_key)
            job_ctx = JobContext(db=database, auth=auth, settings=s)
        if q is None:
            if s.queue_backend == "arq":
                q = ArqQueue(s.redis_url)
            else:
                q = InlineQueue(job_ctx)
                log.info("QUEUE_BACKEND=inline: reviews run inside the web process (no Redis)")

        if not s.session_secret:
            s.session_secret = secrets.token_hex(32)
            log.warning("SESSION_SECRET not set: using a temporary one (you'll be signed out "
                        "whenever the server restarts)")
        if s.auth_mode == "dev":
            log.warning("AUTH_MODE=dev: the dashboard has NO login. Never use this on a server.")

        app.state.settings, app.state.db, app.state.queue = s, database, q
        app.state.job_ctx = job_ctx
        app.state.oauth = auth_routes.GitHubOAuth(s, transport=oauth_transport)
        _mount_dashboard(app, Path(s.dashboard_dir))
        catch_up_task = None
        if s.catch_up_on_startup:
            # In the background, so the server answers health checks and webhooks right away
            catch_up_task = asyncio.create_task(
                startup_catch_up(job_ctx, q, requeue=isinstance(q, InlineQueue))
            )
        yield
        if catch_up_task and not catch_up_task.done():
            catch_up_task.cancel()
        if hasattr(q, "close"):
            await q.close()
        if auth:
            await auth.close()
        if db is None:
            await database.dispose()

    app = FastAPI(title="reviewbot", version="0.4.0", lifespan=lifespan)
    app.include_router(auth_routes.router)
    app.include_router(dashboard_api.router)

    @app.get("/health")
    async def health(request: Request):
        """Liveness + database check (for Docker / hosting health checks)."""
        async with request.app.state.db.session() as s:
            await s.execute(text("SELECT 1"))
            queued = await s.scalar(
                select(func.count()).select_from(Review).where(Review.status == "queued")
            )
        return {"status": "ok", "queued_reviews": queued}

    @app.post("/webhooks/github", status_code=202)
    async def github_webhook(request: Request):
        body = await request.body()
        signature = request.headers.get("X-Hub-Signature-256")
        if not verify_signature(body, signature, request.app.state.settings.webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid signature")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Body is not JSON") from None

        event = request.headers.get("X-GitHub-Event", "")
        delivery = request.headers.get("X-GitHub-Delivery")
        result = await handle_event(
            event, payload, delivery, request.app.state.db, request.app.state.queue
        )
        log.info("delivery=%s event=%s action=%s -> %s", delivery, event,
                 payload.get("action"), result.get("status"))
        return result

    return app


RESERVED = ("api/", "auth/", "webhooks/", "docs", "openapi.json", "redoc", "health")


def _mount_dashboard(app: FastAPI, dist: Path) -> None:
    """Serve the built React app (dashboard/dist). Any other path returns index.html so
    client-side routes like /reviews/12 work on refresh."""
    if getattr(app.state, "dashboard_mounted", False):
        return
    app.state.dashboard_mounted = True
    index = dist / "index.html"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith(RESERVED):
            raise HTTPException(status_code=404)
        if not index.is_file():
            return JSONResponse({"message": "The dashboard isn't built yet. Run: cd dashboard; "
                                            "npm install; npm run build"}, status_code=200)
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)  # favicon.svg etc.
        return FileResponse(index)


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = create_app()
