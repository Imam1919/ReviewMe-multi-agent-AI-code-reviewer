"""JSON API for the dashboard. Every query is limited to repos the signed-in user can access.

Interactive docs: http://localhost:8000/docs
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, Field, ValidationError
from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import ReviewConfig
from .auth import SessionUser, current_user, require_csrf_header
from .db import FindingRow, Installation, Repository, Review, ReviewStatus, utcnow

router = APIRouter(prefix="/api", tags=["dashboard"])


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; everything we store is UTC, so say so in the JSON."""
    if dt is None or dt.tzinfo:
        return dt
    return dt.replace(tzinfo=timezone.utc)


UTCDateTime = Annotated[datetime, AfterValidator(_aware)]


# --------------------------------------------------------------------------------------
# Response models
# --------------------------------------------------------------------------------------


class Me(BaseModel):
    login: str
    name: str | None
    avatar_url: str | None
    all_access: bool


class RepoOut(BaseModel):
    id: int
    full_name: str
    private: bool
    enabled: bool
    account_login: str
    reviews: int
    findings: int
    last_review_at: UTCDateTime | None
    last_status: str | None


class RepoDetail(RepoOut):
    settings: dict  # effective settings (defaults + overrides)
    overrides: dict  # only what was saved from the dashboard


class ReviewOut(BaseModel):
    id: int
    repository_id: int
    repo_full_name: str
    pr_number: int
    pr_title: str
    pr_author: str
    head_sha: str
    status: str
    mode: str | None
    error: str | None
    attempts: int
    findings: int
    llm_model: str | None
    llm_calls: int
    tokens: int
    duration_ms: int | None
    github_review_url: str | None
    created_at: UTCDateTime
    finished_at: UTCDateTime | None


class FindingOut(BaseModel):
    id: int
    path: str
    line: int
    severity: str
    category: str
    title: str
    message: str
    suggestion: str | None
    confidence: float
    reviewer: str
    is_inline: bool
    feedback: int
    feedback_by: str | None


class ReviewDetail(ReviewOut):
    summary: str | None
    stats: dict | None
    findings_list: list[FindingOut]


class ReviewPage(BaseModel):
    items: list[ReviewOut]
    total: int


class ReviewerStats(BaseModel):
    reviewer: str
    findings: int
    helpful: int
    not_helpful: int


class DayCount(BaseModel):
    date: str
    reviews: int
    findings: int


class Stats(BaseModel):
    reviews: int
    reviews_by_status: dict[str, int]
    findings: int
    findings_by_severity: dict[str, int]
    helpful: int
    not_helpful: int
    unrated: int
    tokens: int
    avg_duration_ms: int | None
    by_reviewer: list[ReviewerStats]
    per_day: list[DayCount]


class CatchUpOut(BaseModel):
    installations: int
    repositories: int
    pull_requests: int
    queued: int


class FeedbackIn(BaseModel):
    value: Literal[-1, 0, 1]


class SettingsIn(BaseModel):
    enabled: bool | None = None
    settings: dict | None = Field(default=None, description="Same keys as .reviewbot.yml")


# --------------------------------------------------------------------------------------
# Access control helpers
# --------------------------------------------------------------------------------------


def _scope(query: Select, user: SessionUser) -> Select:
    """Restrict a query that already joins Repository to the user's installations."""
    if user.all_access:
        return query
    return query.join(Installation, Repository.installation_id == Installation.id).where(
        Installation.github_id.in_(user.installations or [-1])
    )


async def _session(request: Request):
    async with request.app.state.db.session() as s:
        yield s


CurrentUser = Annotated[SessionUser, Depends(current_user)]
DB = Annotated[AsyncSession, Depends(_session)]


async def _get_repo(s: AsyncSession, repo_id: int, user: SessionUser) -> Repository:
    q = _scope(select(Repository).where(Repository.id == repo_id), user)
    repo = await s.scalar(q)
    if repo is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    return repo


async def _get_review(s: AsyncSession, review_id: int, user: SessionUser) -> Review:
    q = _scope(select(Review).join(Repository).where(Review.id == review_id), user)
    review = await s.scalar(q)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    return review


async def _finding_counts(s: AsyncSession, review_ids: list[int]) -> dict[int, int]:
    if not review_ids:
        return {}
    rows = await s.execute(
        select(FindingRow.review_id, func.count()).where(FindingRow.review_id.in_(review_ids))
        .group_by(FindingRow.review_id)
    )
    return dict(rows.all())


def _review_out(r: Review, repo_name: str, findings: int) -> ReviewOut:
    return ReviewOut(
        id=r.id, repository_id=r.repository_id, repo_full_name=repo_name, pr_number=r.pr_number,
        pr_title=r.pr_title, pr_author=r.pr_author, head_sha=r.head_sha, status=r.status,
        mode=r.mode, error=r.error, attempts=r.attempts or 0, findings=findings,
        llm_model=r.llm_model, llm_calls=r.llm_calls or 0, tokens=r.tokens or 0,
        duration_ms=r.duration_ms, github_review_url=r.github_review_url,
        created_at=r.created_at, finished_at=r.finished_at,
    )


async def _repo_out(s: AsyncSession, repo: Repository) -> dict:
    inst = await s.get(Installation, repo.installation_id)
    reviews = await s.scalar(
        select(func.count()).select_from(Review).where(Review.repository_id == repo.id))
    findings = await s.scalar(
        select(func.count()).select_from(FindingRow).join(Review)
        .where(Review.repository_id == repo.id))
    last = await s.scalar(
        select(Review).where(Review.repository_id == repo.id).order_by(Review.id.desc()).limit(1))
    return {
        "id": repo.id, "full_name": repo.full_name, "private": repo.private,
        "enabled": repo.enabled, "account_login": inst.account_login if inst else "",
        "reviews": reviews or 0, "findings": findings or 0,
        "last_review_at": last.created_at if last else None,
        "last_status": last.status if last else None,
    }


# --------------------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------------------


@router.get("/me", response_model=Me)
async def me(user: CurrentUser):
    return Me(login=user.login, name=user.name, avatar_url=user.avatar_url,
              all_access=user.all_access)


@router.get("/repos", response_model=list[RepoOut])
async def list_repos(user: CurrentUser, s: DB):
    repos = (await s.scalars(_scope(select(Repository), user).order_by(Repository.full_name))).all()
    return [await _repo_out(s, r) for r in repos]


@router.get("/repos/{repo_id}", response_model=RepoDetail)
async def get_repo(repo_id: int, user: CurrentUser, s: DB):
    repo = await _get_repo(s, repo_id, user)
    overrides = dict(repo.settings or {})
    try:
        effective = ReviewConfig(**overrides).model_dump(mode="json")
    except ValidationError:
        effective = ReviewConfig().model_dump(mode="json")
    return RepoDetail(**await _repo_out(s, repo), settings=effective, overrides=overrides)


@router.put("/repos/{repo_id}/settings", response_model=RepoDetail,
            dependencies=[Depends(require_csrf_header)])
async def update_settings(repo_id: int, body: SettingsIn,
                          user: CurrentUser, s: DB):
    repo = await _get_repo(s, repo_id, user)
    if body.enabled is not None:
        repo.enabled = body.enabled
    if body.settings is not None:
        try:
            validated = ReviewConfig(**body.settings)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=e.errors(include_url=False)) from None
        # Save only the keys that were sent, normalised by the validator
        dumped = validated.model_dump(mode="json")
        repo.settings = {k: dumped[k] for k in body.settings if k in dumped}
    await s.commit()
    return await get_repo(repo_id, user, s)


@router.get("/repos/{repo_id}/reviews", response_model=ReviewPage)
async def list_reviews(
    repo_id: int,
    user: CurrentUser,
    s: DB,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    repo = await _get_repo(s, repo_id, user)
    q = select(Review).where(Review.repository_id == repo.id)
    if status:
        q = q.where(Review.status == status)
    total = await s.scalar(select(func.count()).select_from(q.subquery()))
    rows = (await s.scalars(q.order_by(Review.id.desc()).limit(limit).offset(offset))).all()
    counts = await _finding_counts(s, [r.id for r in rows])
    return ReviewPage(items=[_review_out(r, repo.full_name, counts.get(r.id, 0)) for r in rows],
                      total=total or 0)


@router.get("/reviews/{review_id}", response_model=ReviewDetail)
async def get_review(review_id: int, user: CurrentUser,
                     s: DB):
    review = await _get_review(s, review_id, user)
    repo = await s.get(Repository, review.repository_id)
    findings = (await s.scalars(
        select(FindingRow).where(FindingRow.review_id == review.id)
        .order_by(FindingRow.path, FindingRow.line)
    )).all()
    base = _review_out(review, repo.full_name, len(findings)).model_dump()
    return ReviewDetail(
        **base, summary=review.summary, stats=review.stats,
        findings_list=[FindingOut.model_validate(f, from_attributes=True) for f in findings],
    )


def is_incomplete(stats: dict | None) -> bool:
    """Some files weren't reviewed because AI calls failed (e.g. a daily limit ran out)."""
    stats = stats or {}
    return bool(stats.get("failed_parts") or stats.get("llm_failures"))


@router.post("/reviews/{review_id}/retry", response_model=ReviewOut,
             dependencies=[Depends(require_csrf_header)])
async def retry_review(review_id: int, request: Request,
                       user: CurrentUser, s: DB):
    review = await _get_review(s, review_id, user)
    if review.status == ReviewStatus.DONE and is_incomplete(review.stats):
        # Review the whole PR again and post a fresh review with the full results
        await s.execute(delete(FindingRow).where(FindingRow.review_id == review.id))
        review.github_review_id = review.github_review_url = None
    elif review.status != ReviewStatus.FAILED:
        raise HTTPException(status_code=409,
                            detail="Only failed or incomplete reviews can be retried")
    review.status, review.error, review.attempts = ReviewStatus.QUEUED, None, 0
    review.started_at = review.finished_at = None
    await s.commit()
    await request.app.state.queue.enqueue_review(review.id)
    repo = await s.get(Repository, review.repository_id)
    return _review_out(review, repo.full_name, 0)


@router.post("/catch-up", response_model=CatchUpOut, dependencies=[Depends(require_csrf_header)])
async def catch_up_now(request: Request, user: CurrentUser):
    """Look for open pull requests with new commits that haven't been reviewed (for example
    because the server was asleep when GitHub sent the webhook) and queue them."""
    from .catchup import catch_up

    stats = await catch_up(
        request.app.state.job_ctx, request.app.state.queue,
        installation_ids=None if user.all_access else list(user.installations),
    )
    return CatchUpOut(**stats)


@router.post("/findings/{finding_id}/feedback", response_model=FindingOut,
             dependencies=[Depends(require_csrf_header)])
async def set_feedback(finding_id: int, body: FeedbackIn,
                       user: CurrentUser, s: DB):
    q = _scope(select(FindingRow).join(Review).join(Repository).where(FindingRow.id == finding_id),
               user)
    finding = await s.scalar(q)
    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found")
    finding.feedback = body.value
    finding.feedback_by = user.login if body.value else None
    finding.feedback_at = utcnow() if body.value else None
    await s.commit()
    return FindingOut.model_validate(finding, from_attributes=True)


@router.get("/stats", response_model=Stats)
async def stats(user: CurrentUser, s: DB, repo_id: int | None = None,
                days: Annotated[int, Query(ge=1, le=365)] = 30):
    """Totals for all your repos, or one repo. Aggregated in Python so it works the same on
    SQLite and PostgreSQL."""
    rq = _scope(select(Review).join(Repository), user)
    if repo_id is not None:
        await _get_repo(s, repo_id, user)
        rq = rq.where(Review.repository_id == repo_id)
    reviews = (await s.scalars(rq)).all()
    review_ids = [r.id for r in reviews]
    findings = (await s.scalars(
        select(FindingRow).where(FindingRow.review_id.in_(review_ids or [-1]))
    )).all()

    by_reviewer: dict[str, Counter] = defaultdict(Counter)
    for f in findings:
        # a finding flagged by two agents ("security+style") counts for both
        for name in f.reviewer.split("+"):
            c = by_reviewer[name]
            c["findings"] += 1
            c["helpful"] += f.feedback == 1
            c["not_helpful"] += f.feedback == -1

    since = (utcnow() - timedelta(days=days - 1)).date()
    per_day: dict[str, Counter] = {
        (since + timedelta(days=i)).isoformat(): Counter() for i in range(days)
    }
    review_day = {}
    for r in reviews:
        day = _aware(r.created_at).date().isoformat()
        review_day[r.id] = day
        if day in per_day:
            per_day[day]["reviews"] += 1
    for f in findings:
        day = review_day.get(f.review_id)
        if day in per_day:
            per_day[day]["findings"] += 1

    durations = [r.duration_ms for r in reviews if r.status == ReviewStatus.DONE and r.duration_ms]
    return Stats(
        reviews=len(reviews),
        reviews_by_status=dict(Counter(r.status for r in reviews)),
        findings=len(findings),
        findings_by_severity=dict(Counter(f.severity for f in findings)),
        helpful=sum(f.feedback == 1 for f in findings),
        not_helpful=sum(f.feedback == -1 for f in findings),
        unrated=sum(f.feedback == 0 for f in findings),
        tokens=sum(r.tokens or 0 for r in reviews),
        avg_duration_ms=int(sum(durations) / len(durations)) if durations else None,
        by_reviewer=[ReviewerStats(reviewer=k, **v) for k, v in sorted(by_reviewer.items())],
        per_day=[DayCount(date=d, reviews=c["reviews"], findings=c["findings"])
                 for d, c in per_day.items()],
    )

