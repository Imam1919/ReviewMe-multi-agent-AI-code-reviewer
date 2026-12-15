"""Free-tier AI limits: waiting out rate limits, stopping on daily limits, packing small
files into fewer calls, and never calling a review complete when parts of it failed."""

from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest

from reviewbot.agents import Analyzer
from reviewbot.agents.reviewers import SecurityReviewer, match_chunk, plan_calls
from reviewbot.agents.summarizer import render_markdown
from reviewbot.config import LLMSettings, ReviewConfig
from reviewbot.llm import (
    MockLLM,
    OpenAICompatibleLLM,
    QuotaExhausted,
    is_long_limit,
    rate_limit_wait,
)
from reviewbot.models import Chunk
from reviewbot.pipeline import run_review

SAMPLE = (Path(__file__).parent / "fixtures" / "sample.diff").read_text()

DAILY = ("Error code: 429 - Rate limit reached for model `openai/gpt-oss-120b` on requests per "
         "day (RPD): Limit 100, Used 100, Requested 1. Please try again in 14m24s.")
MINUTE = ("Error code: 429 - Rate limit reached for model `openai/gpt-oss-120b` on tokens per "
          "minute (TPM): Limit 8000, Used 7500, Requested 1200. Please try again in 5.2s.")


def rate_limit(message: str, retry_after: str | None = None) -> openai.RateLimitError:
    headers = {"retry-after": retry_after} if retry_after else {}
    response = httpx.Response(429, headers=headers,
                              request=httpx.Request("POST", "https://api.test/chat"))
    return openai.RateLimitError(message, response=response, body=None)


def chunk(path: str, lines: int = 5, lang: str = "python", start: int = 1) -> Chunk:
    text = "\n".join(f"L{start + i:<4} + x = {i}" for i in range(lines))
    return Chunk(path=path, language=lang, text=text, line_range=(start, start + lines - 1))


# ---------- reading the provider's limits ----------

def test_rate_limit_wait_reads_header_or_message():
    assert rate_limit_wait(rate_limit(MINUTE, retry_after="7")) == 7.0
    assert rate_limit_wait(rate_limit(MINUTE)) == pytest.approx(5.2)
    assert rate_limit_wait(rate_limit(DAILY)) == pytest.approx(14 * 60 + 24)
    assert rate_limit_wait(rate_limit("Please try again in 1h2m3.5s")) == pytest.approx(3723.5)
    assert rate_limit_wait(rate_limit("try again in 250ms")) == pytest.approx(0.25)
    assert rate_limit_wait(rate_limit("slow down")) is None
    assert is_long_limit(rate_limit(DAILY)) and not is_long_limit(rate_limit(MINUTE))


class _FakeCompletions:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)

        message = SimpleNamespace(content='{"findings": []}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def groq_like(errors) -> tuple[OpenAICompatibleLLM, _FakeCompletions]:
    llm = OpenAICompatibleLLM(LLMSettings(provider="openai_compatible",
                                          base_url="https://api.test", model="m"))
    fake = _FakeCompletions(errors)
    llm._client = type("C", (), {"chat": type("Chat", (), {"completions": fake})()})()
    return llm, fake


@pytest.fixture
def no_sleep(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr("reviewbot.llm.asyncio.sleep", fake_sleep)
    return waits


async def test_short_rate_limits_are_waited_out(no_sleep):
    llm, fake = groq_like([rate_limit(MINUTE, retry_after="6"), rate_limit(MINUTE)])
    assert await llm.chat_json("s", "u", role="security") == {"findings": []}
    assert fake.calls == 3
    assert no_sleep[0] == pytest.approx(6.5) and no_sleep[1] == pytest.approx(5.7)
    assert llm.usage.quota_error is None


async def test_daily_limit_stops_every_later_call(no_sleep):
    llm, fake = groq_like([rate_limit(DAILY)])
    with pytest.raises(QuotaExhausted, match="daily request limit is used up"):
        await llm.chat_json("s", "u", role="security")
    assert "14 min" in llm.usage.quota_error
    # Later calls fail straight away, without another request to the provider
    with pytest.raises(QuotaExhausted):
        await llm.chat_json("s", "u", role="style")
    assert fake.calls == 1 and no_sleep == []


async def test_a_very_long_wait_counts_as_used_up(no_sleep):
    llm, fake = groq_like([rate_limit("Please try again in 30m", retry_after="1800")])
    with pytest.raises(QuotaExhausted):
        await llm.chat_text("s", "u", role="summarizer")
    assert "30 min" in llm.usage.quota_error and fake.calls == 1


# ---------- fewer, smaller calls ----------

def test_small_files_share_a_call_and_big_ones_go_alone():
    small = [chunk(f"src/f{i}.js", 10, "javascript") for i in range(20)]
    big = chunk("src/big.js", 290, "javascript")
    calls = plan_calls(small + [big], max_files=8, max_lines=300, max_chars=100_000)
    assert sum(len(c) for c in calls) == 21
    assert max(len(c) for c in calls) == 8
    assert [big] in calls
    assert len(calls) == 4  # 8 + 8 + 4 small files, then the big one
    # One file per call when packing is turned off
    assert len(plan_calls(small, max_files=1)) == 20


def test_code_is_reviewed_before_styles_and_data():
    chunks = [chunk("a.css", lang="css"), chunk("b.json", lang="json"), chunk("c.js", lang="javascript")]
    calls = plan_calls(chunks, max_files=1)
    assert [c[0].path for c in calls] == ["c.js", "a.css", "b.json"]


def test_chunks_respect_the_character_limit():
    long_line = "x" * 190
    body = "".join(f"+const v{i} = '{long_line}';\n" for i in range(120))
    diff = (
        "diff --git a/src/data.js b/src/data.js\n--- a/src/data.js\n+++ b/src/data.js\n"
        f"@@ -0,0 +1,120 @@\n{body}"
    )
    cfg = ReviewConfig(max_chars_per_chunk=6000)
    a = Analyzer(cfg).run(diff, ["security"])
    assert len(a.chunks) >= 4
    assert all(len(c.text) <= 6000 for c in a.chunks)
    # Nothing lost: every added line is in exactly one chunk
    assert sorted(n for c in a.chunks for n in c.added_lines()) == list(range(1, 121))


def test_findings_are_matched_to_the_right_file():
    batch = [chunk("src/a.js"), chunk("src/b.js"), chunk("src/b.js", start=100)]
    assert match_chunk(batch, "src/a.js", 2) is batch[0]
    assert match_chunk(batch, "./src/a.js", 2) is batch[0]
    assert match_chunk(batch, "b/src/b.js", 101) is batch[2]
    assert match_chunk(batch, "b.js", 3) is batch[1]
    assert match_chunk(batch, "src/zzz.js", 1) is None
    assert match_chunk(batch, None, 1) is None
    assert match_chunk(batch[:1], None, 1) is batch[0]  # one file: no path needed


async def test_one_call_reviews_several_files():
    llm = MockLLM(LLMSettings())
    a = chunk("src/a.py")
    b = Chunk(path="src/b.py", language="python", line_range=(7, 7),
              text='L7    + cursor.execute(f"SELECT * FROM t WHERE id = {uid}")')
    findings = await SecurityReviewer(llm).run([a, b], max_files=8)
    assert llm.usage.calls == 1 and llm.usage.parts == 1
    assert [(f.path, f.line) for f in findings] == [("src/b.py", 7)]


async def test_packing_cuts_the_number_of_calls():
    one_by_one = MockLLM(LLMSettings())
    await run_review(SAMPLE, ReviewConfig(max_files_per_call=1), one_by_one)
    packed = MockLLM(LLMSettings())
    run = await run_review(SAMPLE, ReviewConfig(), packed)
    assert packed.usage.parts < one_by_one.usage.parts
    assert run.result.stats["failed_parts"] == 0 and run.result.stats["unreviewed_files"] == []


# ---------- honest results ----------

class FailingStyleLLM(MockLLM):
    """The security reviewer works, every style call fails."""

    async def _chat_json(self, system, user, role):
        if role == "style":
            raise RuntimeError("boom")
        return await super()._chat_json(system, user, role)


class UsedUpLLM(MockLLM):
    async def _chat_json(self, system, user, role):
        self.usage.quota_error = "The AI provider's daily request limit is used up."
        raise QuotaExhausted(self.usage.quota_error)


async def test_partial_review_says_what_was_not_reviewed():
    run = await run_review(SAMPLE, ReviewConfig(max_files_per_call=1), FailingStyleLLM(LLMSettings()))
    stats = run.result.stats
    assert stats["failed_parts"] == 2 and stats["review_parts"] == 4
    assert stats["unreviewed_files"] == ["app/users.py", "app/utils.py"]
    body = render_markdown(run.result, run.analysis, run.mode)
    assert "Incomplete review" in body and "Not reviewed" in body
    assert "no issues worth flagging" not in body


async def test_used_up_quota_never_says_no_issues():
    run = await run_review(SAMPLE, ReviewConfig(), UsedUpLLM(LLMSettings()))
    stats = run.result.stats
    assert stats["failed_parts"] == stats["review_parts"] > 0
    assert stats["quota_error"]
    body = render_markdown(run.result, run.analysis, run.mode)
    assert "no issues worth flagging" not in body
    assert "daily request limit is used up" in body
