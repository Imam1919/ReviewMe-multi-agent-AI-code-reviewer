"""Run the planted-bug evaluation.

    python -m evaluation.run --name first-run                       # all modes, once
    python -m evaluation.run --name first-run --modes multi,single --repeats 3
    python -m evaluation.run --name smoke --provider mock           # offline smoke test

Modes
  ruff         static analysis only, no AI (what a linter alone catches)
  single       one generalist AI reviewer (baseline)
  multi        the specialist team (security + style + summarizer)
  multi+tools  the team, with Ruff hints in their prompts

Every case result is saved as soon as it finishes, so you can stop and re-run the same
command to continue (handy when a free tier's daily limit runs out). Results whose AI
calls failed are re-run with --retry-incomplete.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from reviewbot.config import LLMSettings, ReviewConfig, load_dotenv
from reviewbot.llm import make_llm
from reviewbot.pipeline import run_review
from reviewbot.static_analysis import collect_hints

from .dataset import Case, load_cases
from .metrics import score_case
from .report import write_report

MODES = ["ruff", "single", "multi", "multi+tools"]
RESULTS = Path(__file__).parent / "results"
console = Console()


def _finding_dicts(run) -> list[dict]:
    return [
        {"path": f.path, "line": f.line, "severity": f.severity.value, "category": f.category,
         "title": f.title, "message": f.message, "reviewer": f.reviewer,
         "confidence": f.confidence}
        for f in run.result.inline + run.result.general
    ]


async def run_case(case: Case, mode: str, settings: LLMSettings) -> dict:
    started = time.perf_counter()
    if mode == "ruff":
        hints = await asyncio.to_thread(collect_hints, list(case.files), case.file_source)
        findings = [{"path": h.path, "line": h.line, "severity": "", "category": h.rule,
                     "title": f"{h.rule} {h.message}", "message": h.message, "reviewer": "ruff",
                     "confidence": 1.0} for h in hints]
        usage = {"tokens": 0, "llm_calls": 0, "llm_failures": 0, "model": "ruff"}
    else:
        llm = make_llm(settings)
        run = await run_review(
            case.diff(), ReviewConfig(), llm, single=(mode == "single"),
            file_source=case.file_source if mode.endswith("+tools") else None,
        )
        findings = _finding_dicts(run)
        usage = {"tokens": llm.usage.prompt_tokens + llm.usage.completion_tokens,
                 "llm_calls": llm.usage.calls, "llm_failures": llm.usage.failures,
                 "llm_repairs": llm.usage.repairs,
                 "model": llm.label}
    usage["seconds"] = round(time.perf_counter() - started, 2)
    return {"case": case.name, "mode": mode, "findings": findings,
            "score": score_case(case, findings).to_dict(), "usage": usage}


async def main(args) -> int:
    load_dotenv()
    settings = LLMSettings.from_env()
    if args.provider:
        settings.provider = args.provider
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    bad = [m for m in modes if m not in MODES]
    if bad:
        console.print(f"[red]Unknown mode(s): {', '.join(bad)}. Choose from {', '.join(MODES)}[/]")
        return 2
    cases = load_cases(args.cases.split(",") if args.cases else None)
    out = RESULTS / args.name
    if settings.provider == "mock" and any(m != "ruff" for m in modes):
        console.print("[yellow]LLM_PROVIDER=mock: this only checks the harness works. "
                      "Use a real model for real numbers.[/]")

    todo = []
    for mode in modes:
        repeats = 1 if mode == "ruff" else args.repeats  # Ruff gives the same answer every time
        for rep in range(1, repeats + 1):
            for case in cases:
                path = out / mode.replace("+", "_") / f"run{rep}" / f"{case.name}.json"
                if path.exists():
                    prev = json.loads(path.read_text())
                    if not (args.retry_incomplete and prev["usage"].get("llm_failures")):
                        continue
                todo.append((mode, rep, case, path))

    console.print(f"[bold]{len(todo)}[/] case runs to do "
                  f"({len(cases)} cases, modes: {', '.join(modes)}), results in {out}")
    for i, (mode, rep, case, path) in enumerate(todo, 1):
        console.print(f"[dim]{i}/{len(todo)}[/] {mode:12} run {rep}  {case.name} ...", end=" ")
        try:
            result = await run_case(case, mode, settings)
        except KeyboardInterrupt:
            raise
        except Exception as e:  # noqa: BLE001 - keep going, report what failed
            console.print(f"[red]error: {e}[/]")
            continue
        result["repeat"] = rep
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2))
        s, u = result["score"], result["usage"]
        warn = f" [red]{u['llm_failures']} AI call(s) failed[/]" if u.get("llm_failures") else ""
        console.print(f"caught {len(s['caught'])}/{s['bugs']}, false positives "
                      f"{s['false_positives']}, {u['seconds']}s{warn}")

    summaries = write_report(out)
    table = Table(title=f"Evaluation: {args.name}")
    for col in ["Mode", "Runs", "Bugs caught", "Recall", "Precision", "False pos.",
                "FP on clean code", "Tokens", "Time"]:
        table.add_column(col, justify="left" if col == "Mode" else "right")
    for s in summaries:
        table.add_row(s.mode, str(s.runs), f"{s.caught:.1f}/{s.bugs}", f"{s.recall:.0%}",
                      f"{s.precision:.0%}", f"{s.false_positives:.1f}",
                      f"{s.false_positives_clean:.1f}", f"{s.tokens:,.0f}", f"{s.seconds:.0f}s")
    console.print(table)
    console.print(f"Report: {out / 'report.md'}")
    return 0


def cli() -> None:
    p = argparse.ArgumentParser(description="Planted-bug evaluation for reviewbot")
    p.add_argument("--name", required=True, help="Folder name for this evaluation's results")
    p.add_argument("--modes", default="ruff,single,multi,multi+tools")
    p.add_argument("--repeats", type=int, default=1, help="Runs per AI mode (LLMs vary)")
    p.add_argument("--cases", help="Comma-separated case names (default: all)")
    p.add_argument("--provider", help="Override LLM_PROVIDER, e.g. mock")
    p.add_argument("--retry-incomplete", action="store_true",
                   help="Re-run saved results where AI calls failed")
    raise SystemExit(asyncio.run(main(p.parse_args())))


if __name__ == "__main__":
    cli()
