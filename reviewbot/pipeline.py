"""Orchestration: Analyzer -> reviewers in parallel -> Summarizer."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from .agents import Analyzer, GeneralistReviewer, Summarizer
from .agents.reviewers import REVIEWERS
from .config import ReviewConfig
from .llm import LLMClient
from .models import AnalysisResult, Finding, ReviewResult
from .static_analysis import FileSource, Hint, collect_hints


@dataclass
class PipelineRun:
    result: ReviewResult
    analysis: AnalysisResult
    mode: str
    timings: dict = field(default_factory=dict)
    raw_findings: list[Finding] = field(default_factory=list)


def attach_hints(analysis: AnalysisResult, hints: list[Hint]) -> int:
    """Give each chunk the hints that point at its added lines. Returns how many attached."""
    attached = 0
    for chunk in analysis.chunks:
        added = chunk.added_lines()
        for h in hints:
            if h.path == chunk.path and h.line in added:
                chunk.hints.setdefault(h.reviewer, []).append(h.render())
                attached += 1
    return attached


async def run_review(
    diff_text: str,
    config: ReviewConfig,
    llm: LLMClient,
    single: bool = False,
    file_source: FileSource | None = None,
) -> PipelineRun:
    """Analyzer -> (static analysis) -> reviewers in parallel -> Summarizer.

    `file_source(path)` returns a file's full content at the reviewed commit. When given
    (and `config.static_analysis` is on), Ruff/Semgrep run first and their results go to
    the reviewers as hints.
    """
    timings: dict[str, float] = {}
    t0 = time.perf_counter()

    if single:
        mode = "single-agent baseline"
        agents = [GeneralistReviewer(llm)]
    else:
        mode = "multi-agent"
        agents = [cls(llm) for name, cls in REVIEWERS.items() if config.reviewers.get(name, True)]

    # 1. Analyzer
    analysis = Analyzer(config).run(diff_text, [a.name for a in agents])
    timings["analyzer"] = time.perf_counter() - t0

    hints: list[Hint] = []
    attached = 0
    if file_source is not None and config.static_analysis:
        ts = time.perf_counter()
        hints = await asyncio.to_thread(
            collect_hints, [f.path for f in analysis.files], file_source
        )
        attached = attach_hints(analysis, hints)
        timings["static_analysis"] = time.perf_counter() - ts

    # 2. Reviewers run at the same time (each also reviews its chunks concurrently;
    #    the LLM client's semaphore keeps us under the provider's rate limit)
    async def timed(agent):
        start = time.perf_counter()
        out = await agent.run(
            analysis.routing.get(agent.name, []), max_files=config.max_files_per_call,
            max_lines=config.max_lines_per_chunk, max_chars=config.max_chars_per_chunk,
        )
        timings[agent.name] = time.perf_counter() - start
        return out

    t1 = time.perf_counter()
    batches = await asyncio.gather(*(timed(a) for a in agents))
    timings["reviewers_wall_clock"] = time.perf_counter() - t1
    findings = [f for batch in batches for f in batch]

    # 3. Summarizer
    t2 = time.perf_counter()
    result = await Summarizer(llm, config).run(findings, analysis)
    timings["summarizer"] = time.perf_counter() - t2
    timings["total"] = time.perf_counter() - t0

    result.stats["static_hints"] = len(hints)
    result.stats["static_hints_attached"] = attached
    result.stats["llm_calls"] = llm.usage.calls
    result.stats["llm_failures"] = llm.usage.failures
    result.stats["review_parts"] = llm.usage.parts
    result.stats["failed_parts"] = llm.usage.failures
    result.stats["unreviewed_files"] = sorted(llm.usage.unreviewed)
    result.stats["quota_error"] = llm.usage.quota_error
    result.stats["tokens"] = llm.usage.prompt_tokens + llm.usage.completion_tokens
    result.stats["tokens_by_agent"] = llm.usage.by_role
    return PipelineRun(result=result, analysis=analysis, mode=mode, timings=timings,
                       raw_findings=findings)
