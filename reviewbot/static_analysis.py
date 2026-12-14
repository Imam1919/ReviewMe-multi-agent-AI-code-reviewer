"""Static analysis hints for the reviewers.

Real tools are precise about the patterns they know; LLMs are good at judging context. So
the tools run first, and their results go into each reviewer's prompt as hints to verify,
not as findings: the model decides whether each one is a real problem.

* Ruff (always available - it's a dependency): pyflakes errors (F), bug patterns (B),
  Bandit's security rules (S), blocking calls in async code (ASYNC), pylint errors (PLE).
* Semgrep (optional, if installed and STATIC_TOOLS includes it): many languages incl. JS/TS.

Tools need whole files, not diff fragments. A `FileSource` returns a file's full content at
the reviewed commit: from the diff itself (new files), the local checkout, or the GitHub API.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

log = logging.getLogger(__name__)

FileSource = Callable[[str], "str | None"]

RUFF_RULES = "F,E7,E9,B,S,ASYNC,PLE"
# Noise in tests: asserts, fake secrets and non-crypto random are fine there
TEST_IGNORES = {"S101", "S105", "S106", "S107", "S311", "B011"}
MAX_FILE_BYTES = 300_000


@dataclass
class Hint:
    tool: str
    path: str
    line: int
    rule: str
    message: str

    @property
    def reviewer(self) -> str:
        """Which reviewer this hint is for."""
        r = self.rule.upper()
        if self.tool == "semgrep":
            return "security" if "security" in self.rule.lower() else "style"
        return "security" if r.startswith("S") and not r.startswith("SIM") else "style"

    def render(self) -> str:
        return f"L{self.line} [{self.tool} {self.rule}] {self.message}"


def _is_test(path: str) -> bool:
    p = PurePosixPath(path)
    return "tests" in p.parts or p.name.startswith("test_") or p.name.endswith("_test.py")


def enabled_tools() -> list[str]:
    wanted = [t.strip().lower() for t in os.getenv("STATIC_TOOLS", "ruff").split(",") if t.strip()]
    return [t for t in wanted if t in ("ruff", "semgrep")]


def _ruff_command() -> list[str] | None:
    exe = shutil.which("ruff")
    if exe:
        return [exe]
    try:  # installed as a Python package but not on PATH (common on Windows venvs)
        import ruff  # noqa: F401

        return [sys.executable, "-m", "ruff"]
    except ImportError:
        return None


def _run_ruff(root: Path, timeout: int) -> list[Hint]:
    cmd = _ruff_command()
    if cmd is None:
        log.info("ruff not installed; skipping")
        return []
    proc = subprocess.run(
        [*cmd, "check", "--isolated", "--no-cache", "--exit-zero", "--output-format", "json",
         "--select", RUFF_RULES, "."],
        cwd=root, capture_output=True, text=True, timeout=timeout, check=False,
    )
    try:
        results = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        log.warning("Could not read ruff output: %s", proc.stderr[:300])
        return []
    hints = []
    for r in results:
        path = Path(r["filename"]).resolve().relative_to(root.resolve()).as_posix()
        if _is_test(path) and r.get("code") in TEST_IGNORES:
            continue
        hints.append(Hint("ruff", path, r["location"]["row"], r.get("code") or "?", r["message"]))
    return hints


def _run_semgrep(root: Path, timeout: int) -> list[Hint]:
    exe = shutil.which("semgrep")
    if not exe:
        log.info("semgrep not installed; skipping")
        return []
    config = os.getenv("SEMGREP_CONFIG", "p/default")
    proc = subprocess.run(
        [exe, "scan", "--config", config, "--json", "--quiet", "--metrics=off", "."],
        cwd=root, capture_output=True, text=True, timeout=timeout, check=False,
    )
    try:
        results = json.loads(proc.stdout or "{}").get("results", [])
    except json.JSONDecodeError:
        return []
    return [
        Hint("semgrep", Path(r["path"]).as_posix().lstrip("./"), r["start"]["line"],
             r["check_id"].split(".")[-1], r["extra"]["message"].strip().split("\n")[0][:200])
        for r in results
    ]


def collect_hints(paths: list[str], source: FileSource, timeout: int = 60) -> list[Hint]:
    """Write the reviewed files to a temp folder, run the tools there, return their hints."""
    tools = enabled_tools()
    if not tools:
        return []
    if "semgrep" not in tools:  # Ruff only reads Python; don't fetch other files for nothing
        paths = [p for p in paths if p.endswith((".py", ".pyi"))]
    if not paths:
        return []
    with tempfile.TemporaryDirectory(prefix="reviewbot-") as tmp:
        root = Path(tmp)
        written = 0
        for path in paths:
            if ".." in PurePosixPath(path).parts or path.startswith("/"):
                continue  # never write outside the temp folder
            try:
                content = source(path)
            except Exception as e:  # noqa: BLE001 - one unreadable file shouldn't stop the rest
                log.debug("No content for %s: %s", path, e)
                continue
            if content is None or len(content.encode()) > MAX_FILE_BYTES:
                continue
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            written += 1
        if not written:
            return []
        hints: list[Hint] = []
        for tool in tools:
            try:
                hints += (_run_ruff if tool == "ruff" else _run_semgrep)(root, timeout)
            except (subprocess.TimeoutExpired, OSError) as e:
                log.warning("%s failed: %s", tool, e)
        return hints


def local_file_source(base: str | Path = ".") -> FileSource:
    """Read files from a local checkout (for `git diff | reviewbot review --diff-file -`)."""
    root = Path(base).resolve()

    def read(path: str) -> str | None:
        p = (root / path).resolve()
        if root not in p.parents or not p.is_file():
            return None
        return p.read_text(encoding="utf-8", errors="replace")

    return read
