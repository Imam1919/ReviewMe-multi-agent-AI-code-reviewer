"""LLM access behind one small interface.

Any OpenAI-compatible endpoint works (Ollama, Groq, Gemini, OpenAI, ...), so switching
provider is a config change. `MockLLM` runs fully offline using pattern rules, which is
handy for tests, demos and building the rest of the app before you pick a model.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field

from .config import LLMSettings


class LLMError(RuntimeError):
    pass


class QuotaExhausted(LLMError):
    """The provider's daily (or other long) limit is used up. Further calls in this review
    are pointless, so the client stops sending them."""


# Waits longer than this aren't worth sitting through inside one review
MAX_RATE_LIMIT_WAIT = 90.0
_RETRY_IN = re.compile(r"try again in\s+((?:\d+(?:\.\d+)?(?:ms|h|m|s)\s*)+)", re.IGNORECASE)
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")


def _parse_duration(text: str) -> float:
    unit = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}
    return sum(float(n) * unit[u] for n, u in _DURATION_PART.findall(text))


def rate_limit_wait(exc: Exception) -> float | None:
    """Seconds the provider asks us to wait, from the retry-after header or the message
    ("Please try again in 14m24s"). None if it doesn't say."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    value = headers.get("retry-after") if hasattr(headers, "get") else None
    if value:
        try:
            return float(value)
        except ValueError:
            pass
    m = _RETRY_IN.search(str(exc))
    return _parse_duration(m.group(1)) if m else None


def is_long_limit(exc: Exception) -> bool:
    """A per-day limit (Groq says 'requests per day (RPD)' / 'tokens per day (TPD)')."""
    text = str(exc).lower()
    return "per day" in text or "(rpd)" in text or "(tpd)" in text


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    failures: int = 0  # review parts that failed for good (their files weren't reviewed)
    parts: int = 0  # review parts (one AI call each, before retries) the reviewers attempted
    unreviewed: set = field(default_factory=set)  # files in failed parts
    quota_error: str | None = None  # set when the provider's daily limit ran out
    repairs: int = 0  # replies that weren't valid JSON but were fixed by asking again
    by_role: dict = field(default_factory=dict)

    def add(self, role: str, prompt: int, completion: int) -> None:
        self.calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        r = self.by_role.setdefault(role, {"calls": 0, "tokens": 0})
        r["calls"] += 1
        r["tokens"] += prompt + completion


def extract_json(text: str) -> dict:
    """Models sometimes wrap JSON in prose or ```json fences. Pull out the object."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    raise LLMError(f"Model did not return valid JSON: {text[:200]!r}")


class LLMClient:
    """Base interface. `role` is the agent name, used for usage stats (and by MockLLM)."""

    def __init__(self, settings: LLMSettings):
        self.settings = settings
        self.usage = Usage()
        self._sem = asyncio.Semaphore(max(1, settings.max_concurrency))

    def _check_quota(self) -> None:
        if self.usage.quota_error:
            raise QuotaExhausted(self.usage.quota_error)

    async def chat_json(self, system: str, user: str, role: str) -> dict:
        self._check_quota()
        async with self._sem:
            self._check_quota()  # it may have run out while we waited for a slot
            return await self._chat_json(system, user, role)

    async def chat_text(self, system: str, user: str, role: str) -> str:
        self._check_quota()
        async with self._sem:
            self._check_quota()
            return await self._chat_text(system, user, role)

    async def _chat_json(self, system: str, user: str, role: str) -> dict:  # pragma: no cover
        raise NotImplementedError

    async def _chat_text(self, system: str, user: str, role: str) -> str:  # pragma: no cover
        raise NotImplementedError

    @property
    def label(self) -> str:
        return self.settings.provider


class OpenAICompatibleLLM(LLMClient):
    def __init__(self, settings: LLMSettings):
        super().__init__(settings)
        if not settings.base_url or not settings.model:
            raise LLMError("Set LLM_BASE_URL and LLM_MODEL (see .env.example).")
        from openai import AsyncOpenAI

        # Retries are handled in _complete so rate limits can be waited out properly
        self._client = AsyncOpenAI(
            base_url=settings.base_url, api_key=settings.api_key or "none", max_retries=0
        )

    @property
    def label(self) -> str:
        return f"{self.settings.model} @ {self.settings.base_url}"

    async def _create(self, system: str, user: str):
        """One chat completion, waiting out short rate limits (free tiers allow only a few
        requests and tokens per minute) and stopping for good on daily limits."""
        import openai

        attempts = 8
        for attempt in range(attempts):
            self._check_quota()
            try:
                return await self._client.chat.completions.create(
                    model=self.settings.model,
                    temperature=self.settings.temperature,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                )
            except openai.RateLimitError as e:
                wait = rate_limit_wait(e)
                if is_long_limit(e) or (wait is not None and wait > MAX_RATE_LIMIT_WAIT):
                    self.usage.quota_error = _short_quota_message(e, wait)
                    raise QuotaExhausted(self.usage.quota_error) from e
                if attempt == attempts - 1:
                    raise
                await asyncio.sleep((wait if wait is not None else 5.0 * (attempt + 1)) + 0.5)
            except (openai.APIConnectionError, openai.InternalServerError):
                if attempt >= 3:
                    raise
                await asyncio.sleep(2.0 * 2**attempt)
        raise LLMError("unreachable")  # pragma: no cover

    async def _complete(self, system: str, user: str, role: str) -> str:
        resp = await self._create(system, user)
        if resp.usage:
            self.usage.add(role, resp.usage.prompt_tokens or 0, resp.usage.completion_tokens or 0)
        else:
            self.usage.add(role, 0, 0)
        return resp.choices[0].message.content or ""

    async def _chat_json(self, system: str, user: str, role: str) -> dict:
        text = await self._complete(system, user, role)
        try:
            return extract_json(text)
        except LLMError:
            # One repair attempt: show the model its output and ask for JSON only.
            self.usage.repairs += 1
            repair = (
                user
                + "\n\nYour previous reply was not valid JSON:\n"
                + text[:2000]
                + "\n\nReply again with ONLY the JSON object, no other text."
            )
            return extract_json(await self._complete(system, repair, role))

    async def _chat_text(self, system: str, user: str, role: str) -> str:
        return (await self._complete(system, user, role)).strip()


def _short_quota_message(exc: Exception, wait: float | None) -> str:
    text = str(exc)
    kind = "daily request limit" if "(rpd)" in text.lower() else (
        "daily token limit" if "(tpd)" in text.lower() else "usage limit")
    when = ""
    if wait is not None:
        mins = int(wait // 60)
        when = f" It resets in about {mins // 60} h {mins % 60} min." if mins >= 60 else (
            f" It resets in about {max(mins, 1)} min.")
    return f"The AI provider's {kind} is used up.{when}"


# --------------------------------------------------------------------------------------
# Offline mock
# --------------------------------------------------------------------------------------

_LINE_RE = re.compile(r"^L(\d+)\s+\+ (.*)$")
_FILE_RE = re.compile(r"^FILE: (.+)$", re.MULTILINE)

# (pattern, severity, category, title, message, suggestion)
_SECURITY_RULES = [
    (
        r"(execute|raw|query)\(\s*f[\"']|(execute|query)\(.*(\+|%)\s*\w",
        "critical",
        "sql-injection",
        "Possible SQL injection",
        "User-controlled values appear to be built into a SQL string. An attacker could change the query.",
        "Use parameterised queries, e.g. cursor.execute('... WHERE id = %s', (user_id,)).",
    ),
    (
        r"(api[_-]?key|secret|password|token)\s*=\s*[\"'][^\"']{6,}[\"']",
        "high",
        "hardcoded-secret",
        "Hardcoded secret",
        "A credential is written directly in the code, so anyone with repo access can read it.",
        "Load it from an environment variable or a secrets manager and rotate the leaked value.",
    ),
    (
        r"\beval\(|\bexec\(",
        "high",
        "code-injection",
        "Use of eval/exec",
        "eval/exec runs arbitrary code. If any part of the input comes from a user, this is remote code execution.",
        "Parse the input explicitly (e.g. json.loads or ast.literal_eval) instead.",
    ),
    (
        r"subprocess\.\w+\(.*shell\s*=\s*True|os\.system\(",
        "high",
        "command-injection",
        "Shell command built from input",
        "Running commands through a shell lets special characters in input run extra commands.",
        "Pass an argument list to subprocess.run without shell=True.",
    ),
    (
        r"pickle\.loads?\(|yaml\.load\((?!.*Loader=yaml\.SafeLoader)",
        "high",
        "unsafe-deserialization",
        "Unsafe deserialization",
        "Deserializing untrusted data with pickle or yaml.load can execute code.",
        "Use json, or yaml.safe_load.",
    ),
    (
        r"verify\s*=\s*False",
        "medium",
        "tls",
        "TLS verification disabled",
        "Turning off certificate checks allows man-in-the-middle attacks.",
        "Remove verify=False, or point verify at the right CA bundle.",
    ),
]

_STYLE_RULES = [
    (
        r"^\s*for .+ in .+:\s*$",
        None,  # needs a follow-up check, see below
        "performance",
        "Query inside a loop (N+1)",
        "A database or network call runs once per loop iteration, which gets slow as data grows.",
        "Fetch everything in one query before the loop (e.g. WHERE id IN (...)) or use a join.",
    ),
    (
        r"except\s*:\s*$|except Exception\s*:\s*pass",
        "medium",
        "error-handling",
        "Error silently swallowed",
        "A bare or empty except hides real failures and makes bugs hard to find.",
        "Catch the specific exception and log or re-raise it.",
    ),
    (
        r"^\s*print\(",
        "low",
        "logging",
        "print() left in code",
        "Debug prints end up in production output.",
        "Use the logging module, or remove it.",
    ),
    (
        r"#\s*(TODO|FIXME|HACK)\b",
        "low",
        "maintainability",
        "Unresolved TODO",
        "This change adds a TODO/FIXME. Consider an issue so it isn't forgotten.",
        None,
    ),
    (
        r"def \w+\(.*=\s*(\[\]|\{\})",
        "medium",
        "bug-risk",
        "Mutable default argument",
        "Default lists/dicts are shared between calls, so changes leak from one call to the next.",
        "Default to None and create the list/dict inside the function.",
    ),
]

_QUERY_CALL = re.compile(r"\.(execute|query|get|filter|find|fetch\w*|objects\.)|requests\.\w+\(")


class MockLLM(LLMClient):
    """Pattern-based stand-in for a real model. Same inputs and outputs as the real thing."""

    async def _chat_json(self, system: str, user: str, role: str) -> dict:
        await asyncio.sleep(0)  # behave like an async call
        self.usage.add(role, len(user) // 4, 50)
        if role == "security":
            rule_sets = [_SECURITY_RULES]
        elif role == "style":
            rule_sets = [_STYLE_RULES]
        elif role == "generalist":
            rule_sets = [_SECURITY_RULES, _STYLE_RULES]
        else:
            return {"findings": []}
        # A request can hold several files ("FILE: ..." sections); review each one
        starts = list(_FILE_RE.finditer(user)) or [None]
        findings = []
        for i, m in enumerate(starts):
            path = m.group(1).strip() if m else "unknown"
            end = starts[i + 1].start() if m and i + 1 < len(starts) else len(user)
            section = user[m.start() if m else 0 : end]
            added = [
                (int(lm.group(1)), lm.group(2))
                for lm in (_LINE_RE.match(ln) for ln in section.splitlines())
                if lm
            ]
            for rules in rule_sets:
                findings += self._apply(rules, added, path)
        return {"findings": findings}

    def _apply(self, rules, added, path) -> list[dict]:
        findings = []
        for idx, (lineno, code) in enumerate(added):
            for pattern, sev, cat, title, msg, fix in rules:
                if not re.search(pattern, code, re.IGNORECASE):
                    continue
                if cat == "performance":
                    # Only flag a loop if a query/HTTP call appears in the next few lines
                    body = [c for _, c in added[idx + 1 : idx + 5]]
                    if not any(_QUERY_CALL.search(c) for c in body):
                        continue
                    sev = "medium"
                findings.append(
                    {
                        "path": path,
                        "line": lineno,
                        "severity": sev,
                        "category": cat,
                        "title": title,
                        "message": msg,
                        "suggestion": fix,
                        "confidence": 0.8,
                    }
                )
        return findings

    async def _chat_text(self, system: str, user: str, role: str) -> str:
        self.usage.add(role, len(user) // 4, 40)
        return ""  # the summarizer falls back to its template summary


def make_llm(settings: LLMSettings) -> LLMClient:
    if settings.provider == "mock":
        return MockLLM(settings)
    if settings.provider in ("openai_compatible", "openai", "ollama", "groq", "gemini"):
        return OpenAICompatibleLLM(settings)
    raise LLMError(f"Unknown LLM_PROVIDER {settings.provider!r}. Use 'mock' or 'openai_compatible'.")
