"""Agents 2 and 3 - specialist reviewers (plus a single-agent baseline for evaluation).

Each reviewer sees only the chunks the Analyzer routed to it, reviews them concurrently,
and returns structured findings. Prompts live here so they're easy to tune.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import PurePosixPath

from pydantic import ValidationError

from ..llm import LLMClient
from ..models import Chunk, Finding

log = logging.getLogger(__name__)

OUTPUT_RULES = """
How to read the diff:
- Lines look like "L42 + code" (added), "L43   code" (unchanged context) or "      - code" (removed).
- The number after L is the line number in the NEW file.

What you can and can't see:
- You only see the changed lines plus a little context, NOT whole files. Imports,
  definitions, callers and checks usually live outside your view. Never report a missing
  import, an undefined name, an unused variable, or a check that could exist elsewhere.

Before you report anything, it must pass all of these filters:
- Real and concrete: name the specific input or situation that triggers the problem.
  If it only "could" or "may" be a problem in theory, leave it out.
- Trust: environment variables, settings/config files, command-line arguments and the
  app's own constants are set by the developer and are TRUSTED - don't report them as
  attacker-controlled. Data from HTTP requests, webhooks, uploads, files from users, and
  parameters of functions that handle such data are UNTRUSTED.
- Tests and local setup: files under tests/, test_*.py, fixtures, .env.example and
  docker-compose files for local development use fake secrets, fixed values and assert
  on purpose. Only report real bugs there.
- No generic advice ("consider adding logging/validation/type hints"), no style opinions,
  and report each problem once, on the line where it happens.
- If you're unsure, lower the confidence - don't raise the severity.

Severity: critical = exploitable now (RCE, SQL injection, auth bypass, leaked real secret);
high = likely bug or vulnerability with real impact; medium = real but limited impact;
low = minor.

Fields:
- "line": the L-number of an ADDED line ("+").
- "code": copy that line's code exactly, so the comment lands on the right line.
- confidence 0.0-1.0; "message" 1-3 sentences; "suggestion" a concrete fix (code welcome).

Reply with ONLY this JSON, nothing else. An empty list is a good answer when nothing passes
the filters:
{"findings": [{"line": 42, "code": "the exact code on line 42", "severity": "low|medium|high|critical",
  "category": "short-slug", "title": "short title", "message": "...",
  "suggestion": "... or null", "confidence": 0.8}]}
"""

_CHUNK_LINE = re.compile(r"^L(\d+)\s+([+ ]) (.*)$")


def is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    return (
        "tests" in p.parts or "test" in p.parts or p.name.startswith("test_")
        or p.name.endswith(("_test.py", ".test.ts", ".test.js", ".spec.ts", ".spec.js"))
        or "fixtures" in p.parts
    )


def _norm(code: str) -> str:
    return " ".join(code.split())


def snap_line(chunk: Chunk, line: int, code: str | None) -> int:
    """Models sometimes miscount by a line or two. If the finding quotes the code it means,
    move it to the nearest added line (within 5) that actually contains that code."""
    if not code or not _norm(code):
        return line
    want = _norm(code)
    lines = {}
    for raw in chunk.text.splitlines():
        m = _CHUNK_LINE.match(raw)
        if m:
            lines[int(m.group(1))] = (m.group(2), _norm(m.group(3)))
    current = lines.get(line)
    if current and current[0] == "+" and (want in current[1] or current[1] in want) and current[1]:
        return line
    candidates = [
        n for n, (kind, text) in lines.items()
        if kind == "+" and text and abs(n - line) <= 5 and (want in text or text in want)
    ]
    if not candidates:
        return line
    return min(candidates, key=lambda n: (abs(n - line), n))


class ReviewerAgent:
    name = "reviewer"
    system_prompt = ""

    def __init__(self, llm: LLMClient):
        self.llm = llm

    def hints_for(self, chunk: Chunk) -> list[str]:
        return chunk.hints.get(self.name, [])

    def build_user_prompt(self, chunk: Chunk) -> str:
        kind = "test code" if is_test_path(chunk.path) else "application code"
        prompt = (
            f"FILE: {chunk.path}\nLANGUAGE: {chunk.language}\nKIND: {kind}\n\n"
            f"DIFF:\n{chunk.text}\n"
        )
        hints = self.hints_for(chunk)
        if hints:
            prompt += (
                "\nSTATIC ANALYSIS HINTS (from linters run on the whole file). They can be wrong "
                "or irrelevant: report one only if it is a real problem in this code, in your own "
                "words, and still look for problems the tools can't see.\n"
                + "\n".join(hints) + "\n"
            )
        return prompt

    async def review_chunk(self, chunk: Chunk) -> list[Finding]:
        try:
            data = await self.llm.chat_json(
                self.system_prompt + OUTPUT_RULES, self.build_user_prompt(chunk), role=self.name
            )
        except Exception as e:  # noqa: BLE001 - one bad chunk shouldn't sink the whole review
            log.warning("%s failed on %s: %s", self.name, chunk.path, e)
            self.llm.usage.failures += 1
            return []

        findings = []
        for raw in data.get("findings", []) or []:
            if not isinstance(raw, dict):
                continue
            raw = {**raw, "path": chunk.path, "reviewer": self.name}
            code = raw.pop("code", None)
            try:
                if isinstance(raw.get("line"), (int, str)) and str(raw["line"]).isdigit():
                    raw["line"] = snap_line(chunk, int(raw["line"]), code if isinstance(code, str) else None)
                findings.append(Finding(**raw))
            except ValidationError as e:
                log.debug("Dropping malformed finding from %s: %s", self.name, e)
        return findings

    async def run(self, chunks: list[Chunk]) -> list[Finding]:
        results = await asyncio.gather(*(self.review_chunk(c) for c in chunks))
        return [f for batch in results for f in batch]


class SecurityReviewer(ReviewerAgent):
    name = "security"
    system_prompt = """You are a senior application security engineer reviewing a pull request.
Focus ONLY on security:
- injection (SQL, command, template, path traversal, XSS)
- hardcoded secrets, keys, tokens, passwords in application code
- missing or broken authentication / authorization checks
- unsafe deserialization, eval/exec, insecure crypto or randomness
- real secrets written to logs, disabled TLS verification, overly permissive CORS
- SSRF and unvalidated redirects, where the URL comes from untrusted input
Ignore style and performance; another reviewer handles those.
Don't report: reading environment variables or config files, settings-based URLs or
paths, error messages that include API responses, or test/fixture values.
"""


class StyleReviewer(ReviewerAgent):
    name = "style"
    system_prompt = """You are a senior software engineer reviewing a pull request.
Focus ONLY on correctness, performance and maintainability:
- bugs and edge cases (off-by-one, None/null handling, wrong conditions)
- performance (N+1 queries, work inside loops that could be done once, needless copies)
- error handling (swallowed exceptions, missing cleanup)
- readability (unclear names, overly complex functions, duplicated logic)
- missing tests for new behaviour
Ignore security; another reviewer handles that.
Don't report: framework conventions (e.g. class attributes a library requires, module-level
app objects), micro-optimisations on small lists, or asserts inside tests.
Remember Python facts: asyncio.CancelledError is a BaseException (not caught by
`except Exception`) and PyJWT 2.x returns str from jwt.encode.
"""


class GeneralistReviewer(ReviewerAgent):
    """Single-agent baseline: one prompt covers everything. Used to measure whether the
    multi-agent team actually does better (run with --single)."""

    name = "generalist"
    system_prompt = """You are a senior software engineer reviewing a pull request.
Report security problems, bugs, performance issues and maintainability problems.
"""  # deliberately minimal: the baseline the specialist team is compared against

    def hints_for(self, chunk: Chunk) -> list[str]:
        return [h for hs in chunk.hints.values() for h in hs]


REVIEWERS = {"security": SecurityReviewer, "style": StyleReviewer}
