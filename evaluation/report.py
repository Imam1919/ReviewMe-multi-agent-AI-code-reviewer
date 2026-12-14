"""Turn saved evaluation results into report.md and summary.json.

    python -m evaluation.report --name first-run
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from .dataset import load_cases
from .metrics import ModeSummary, summarize

ORDER = ["ruff", "single", "multi", "multi+tools"]
RESULTS = Path(__file__).parent / "results"


def _load(out: Path) -> dict[str, list[list[dict]]]:
    """mode -> runs -> case results"""
    by_mode: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for f in sorted(out.glob("*/run*/*.json")):
        r = json.loads(f.read_text())
        by_mode[r["mode"]][f.parent.name].append(r)
    return {m: list(runs.values()) for m, runs in by_mode.items()}


def write_report(out: Path) -> list[ModeSummary]:
    data = _load(out)
    modes = sorted(data, key=lambda m: ORDER.index(m) if m in ORDER else 99)
    cases = {c.name: c for c in load_cases()}
    # Only score complete runs (every case present), so modes are compared fairly
    complete = {m: [run for run in data[m] if len(run) == len(cases)] for m in modes}
    summaries = [summarize(m, complete[m]) for m in modes if complete[m]]

    lines = [f"# Evaluation results: {out.name}", ""]
    if not summaries:
        lines.append("No complete runs yet.")
        (out / "report.md").write_text("\n".join(lines) + "\n")
        return []
    total_bugs = summaries[0].bugs
    model = next((r["usage"]["model"] for m in modes if m != "ruff" for run in complete.get(m, [])
                  for r in run), "n/a")
    lines += [
        (f"{len(cases)} cases: {total_bugs} planted bugs in "
         f"{sum(1 for c in cases.values() if not c.clean)} cases, plus "
         f"{sum(1 for c in cases.values() if c.clean)} clean cases with no bugs. Model: `{model}`."),
        "",
        ("| Mode | Runs | Bugs caught | Recall | Precision | False positives | On clean code "
         "| Acceptable extras | Tokens | Time |"),
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        rng = f" ({s.recall_min:.0%}-{s.recall_max:.0%})" if s.runs > 1 else ""
        lines.append(
            f"| {s.mode} | {s.runs} | {s.caught:.1f} / {s.bugs} | {s.recall:.0%}{rng} | "
            f"{s.precision:.0%} | {s.false_positives:.1f} | {s.false_positives_clean:.1f} | "
            f"{s.acceptable:.1f} | {s.tokens:,.0f} | {s.seconds:.0f}s |"
        )
    lines += ["", ("Numbers are averages per run. Recall = planted bugs found. Precision = findings "
                   "that point at a planted bug, out of all findings except known minor extras."), ""]

    kinds = sorted({k for s in summaries for k in s.recall_by_kind})
    lines += ["## Recall by kind of bug", "", "| Mode | " + " | ".join(kinds) + " |",
              "|---|" + "---|" * len(kinds)]
    for s in summaries:
        lines.append(f"| {s.mode} | " + " | ".join(f"{s.recall_by_kind.get(k, 0):.0%}" for k in kinds) + " |")

    lines += ["", "## Each planted bug", "", "How many runs caught it.", "",
              "| Case | Bug | Kind | " + " | ".join(s.mode for s in summaries) + " |",
              "|---|---|---|" + "---|" * len(summaries)]
    for case in cases.values():
        for bug in case.bugs:
            cells = []
            for s in summaries:
                runs = complete[s.mode]
                n = sum(bug.id in next(r for r in run if r["case"] == case.name)["score"]["caught"]
                        for run in runs)
                cells.append(f"{n}/{len(runs)}" if n else "·")
            lines.append(f"| {case.name} | {bug.id} | {bug.kind} | " + " | ".join(cells) + " |")

    lines += ["", "## False positives (first run of each mode)", ""]
    for s in summaries:
        fps = [t for r in complete[s.mode][0] for t in r["score"]["false_positive_titles"]]
        lines.append(f"**{s.mode}** ({len(fps)})")
        lines += [f"- `{t}`" for t in fps[:25]] or ["- none"]
        lines.append("")

    (out / "report.md").write_text("\n".join(lines) + "\n")
    (out / "summary.json").write_text(json.dumps([asdict(s) for s in summaries], indent=2))
    return summaries


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", required=True)
    out = RESULTS / p.parse_args().name
    for s in write_report(out):
        print(f"{s.mode:12} recall {s.recall:.0%}  precision {s.precision:.0%}  "
              f"false positives {s.false_positives:.1f}")
    print(out / "report.md")
