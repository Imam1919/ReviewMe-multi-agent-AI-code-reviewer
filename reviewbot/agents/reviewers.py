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

from ..llm import LLMClient, QuotaExhausted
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
- "path": the FILE the line is in (a request can contain several files).
- "line": the L-number of an ADDED line ("+").
- "code": copy that line's code exactly, so the comment lands on the right line.
- confidence 0.0-1.0; "message" 1-3 sentences; "suggestion" a concrete fix (code welcome).

Reply with ONLY this JSON, nothing else. An empty list is a good answer when nothing passes
the filters:
{"findings": [{"path": "src/app.py", "line": 42, "code": "the exact code on line 42", "severity": "low|medium|high|critical",
  "category": "short-slug", "title": "short title", "message": "...",
  "suggestion": "... or null", "confidence": 0.8}]}
"""

_CHUNK_LINE = re.compile(r"^L(\d+)\s+([+ ]) (.*)$")


# Reviewed last, so if the AI provider's limit runs out mid-review the code got looked at
_LOW_PRIORITY = {"css", "html", "json", "yaml", "toml", "markdown", "text"}


def plan_calls(chunks: list[Chunk], max_files: int = 1, max_lines: int = 300,
               max_chars: int = 12000) -> list[list[Chunk]]:
    """Pack chunks into AI calls: small files share a call (up to `max_files` files and the
    same line/character budget as one chunk), big ones get a call of their own."""
    ordered = sorted(chunks, key=lambda c: c.language in _LOW_PRIORITY)  # stable sort
    calls: list[list[Chunk]] = []
    current: list[Chunk] = []
    n_lines = n_chars = 0
    for c in ordered:
        c_lines, c_chars = c.text.count("\n") + 1, len(c.text)
        if current and (len(current) >= max(1, max_files) or n_lines + c_lines > max_lines
                        or n_chars + c_chars > max_chars):
            calls.append(current)
            current, n_lines, n_chars = [], 0, 0
        current.append(c)
        n_lines += c_lines
        n_chars += c_chars
    if current:
        calls.append(current)
    return calls


def _clean_path(path: str) -> str:
    path = path.strip().strip("`").replace("\\", "/")
    for prefix in ("./", "a/", "b/"):
        path = path.removeprefix(prefix)
    return path


def match_chunk(batch: list[Chunk], path: object, line: object) -> Chunk | None:
    """Which chunk of a multi-file call a finding belongs to (by its "path")."""
    if len(batch) == 1:
        return batch[0]
    if not isinstance(path, str) or not path.strip():
        return None
    want = _clean_path(path)
    found = [c for c in batch if c.path == want] or [
        c for c in batch if c.path.endswith("/" + want) or want.endswith("/" + c.path)
    ]
    if not found:
        return None
    if len(found) > 1 and isinstance(line, int):
        for c in found:
            if c.line_range[0] <= line <= c.line_range[1]:
                return c
    return found[0]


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

    def build_call_prompt(self, batch: list[Chunk]) -> str:
        if len(batch) == 1:
            return self.build_user_prompt(batch[0])
        sections = "\n=====\n\n".join(self.build_user_prompt(c) for c in batch)
        return (
            f"This request contains {len(batch)} files, separated by =====. Review each one, "
            'and give every finding the "path" of the FILE it is in.\n\n' + sections
        )

    async def review_chunk(self, chunk: Chunk) -> list[Finding]:
        return await self.review_call([chunk])

    async def review_call(self, batch: list[Chunk]) -> list[Finding]:
        usage = self.llm.usage
        usage.parts += 1
        try:
            data = await self.llm.chat_json(
                self.system_prompt + OUTPUT_RULES, self.build_call_prompt(batch), role=self.name
            )
        except Exception as e:  # noqa: BLE001 - one bad call shouldn't sink the whole review
            usage.failures += 1
            usage.unreviewed.update(c.path for c in batch)
            paths = ", ".join(c.path for c in batch)
            if isinstance(e, QuotaExhausted):
                log.debug("%s skipped %s: %s", self.name, paths, e)
            else:
                log.warning("%s failed on %s: %s", self.name, paths, e)
            return []

        findings = []
        for raw in data.get("findings", []) or []:
            if not isinstance(raw, dict):
                continue
            line = raw.get("line")
            line = int(line) if isinstance(line, (int, str)) and str(line).isdigit() else line
            chunk = match_chunk(batch, raw.get("path"), line)
            if chunk is None:
                log.debug("Dropping finding from %s with unknown path %r", self.name,
                          raw.get("path"))
                continue
            raw = {**raw, "path": chunk.path, "reviewer": self.name}
            code = raw.pop("code", None)
            try:
                if isinstance(line, int):
                    raw["line"] = snap_line(chunk, line, code if isinstance(code, str) else None)
                findings.append(Finding(**raw))
            except ValidationError as e:
                log.debug("Dropping malformed finding from %s: %s", self.name, e)
        return findings

    async def run(self, chunks: list[Chunk], max_files: int = 1, max_lines: int = 300,
                  max_chars: int = 12000) -> list[Finding]:
        calls = plan_calls(chunks, max_files, max_lines, max_chars)
        results = await asyncio.gather(*(self.review_call(b) for b in calls))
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
