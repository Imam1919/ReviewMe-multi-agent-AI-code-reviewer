from reviewbot.agents import Analyzer
from reviewbot.agents.reviewers import GeneralistReviewer, SecurityReviewer, StyleReviewer
from reviewbot.config import LLMSettings, ReviewConfig
from reviewbot.llm import MockLLM
from reviewbot.pipeline import attach_hints, run_review
from reviewbot.static_analysis import Hint, collect_hints

APP = '''import subprocess
import time


def run(name):
    subprocess.run(f"echo {name}", shell=True)


async def wait():
    time.sleep(1)
'''

TEST = '''SECRET = "fake-secret-for-tests"


def test_it():
    assert SECRET
'''


def new_file_diff(path: str, content: str) -> str:
    lines = content.splitlines()
    return (f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines))


def test_ruff_hints_and_routing():
    files = {"app/run.py": APP, "tests/test_x.py": TEST, "README.md": "# hi"}
    hints = collect_hints(list(files), files.get)
    by_rule = {h.rule: h for h in hints}
    assert by_rule["S602"].path == "app/run.py" and by_rule["S602"].line == 6
    assert by_rule["S602"].reviewer == "security"
    assert by_rule["ASYNC251"].reviewer == "style"
    # Fake secrets and asserts in tests are not hints
    assert not [h for h in hints if h.path.startswith("tests/")]


def test_collect_hints_refuses_paths_outside_the_temp_folder():
    assert collect_hints(["../evil.py", "/etc/x.py"], lambda p: "import os\n") == []


def test_unreadable_files_are_skipped():
    def source(path):
        raise RuntimeError("network down")
    assert collect_hints(["a.py"], source) == []


def test_tools_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("STATIC_TOOLS", "")
    assert collect_hints(["app/run.py"], {"app/run.py": APP}.get) == []


def test_hints_attach_only_to_added_lines_and_reach_the_right_reviewer():
    diff = new_file_diff("app/run.py", APP)
    analysis = Analyzer(ReviewConfig()).run(diff, ["security", "style"])
    hints = [Hint("ruff", "app/run.py", 6, "S602", "shell=True"),
             Hint("ruff", "app/run.py", 10, "ASYNC251", "time.sleep in async"),
             Hint("ruff", "app/run.py", 99, "F401", "not in the diff"),
             Hint("ruff", "other.py", 1, "S105", "other file")]
    assert attach_hints(analysis, hints) == 2
    chunk = analysis.chunks[0]
    llm = MockLLM(LLMSettings())
    assert "S602" in SecurityReviewer(llm).build_user_prompt(chunk)
    assert "S602" not in StyleReviewer(llm).build_user_prompt(chunk)
    assert "ASYNC251" in StyleReviewer(llm).build_user_prompt(chunk)
    both = GeneralistReviewer(llm).build_user_prompt(chunk)
    assert "S602" in both and "ASYNC251" in both
    assert "STATIC ANALYSIS HINTS" in both


async def test_pipeline_runs_tools_only_with_a_file_source():
    diff = new_file_diff("app/run.py", APP)
    without = await run_review(diff, ReviewConfig(), MockLLM(LLMSettings()))
    assert without.result.stats["static_hints"] == 0
    with_tools = await run_review(diff, ReviewConfig(), MockLLM(LLMSettings()),
                                  file_source={"app/run.py": APP}.get)
    assert with_tools.result.stats["static_hints_attached"] >= 2
    off = await run_review(diff, ReviewConfig(static_analysis=False), MockLLM(LLMSettings()),
                           file_source={"app/run.py": APP}.get)
    assert off.result.stats["static_hints"] == 0
