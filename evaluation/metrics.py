"""Scoring: match a review's findings against a case's answer key.

A finding is
  * a true positive   if it points at a planted bug that hasn't been matched yet,
  * a duplicate       if it points at a bug another finding already matched,
  * acceptable        if it points at a known minor issue listed under `optional`,
  * a false positive  otherwise.

"Points at" means same file, and the line is inside the bug's span (the whole function
for function-level bugs like a missing permission check) or within `tolerance` lines.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field

from .dataset import Case


@dataclass
class CaseScore:
    case: str
    clean: bool
    bugs: int
    caught: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    true_positives: int = 0
    false_positives: int = 0
    duplicates: int = 0
    acceptable: int = 0
    false_positive_titles: list[str] = field(default_factory=list)
    kinds: dict = field(default_factory=dict)  # kind -> [caught, total]

    def to_dict(self) -> dict:
        return asdict(self)


def score_case(case: Case, findings: list[dict], tolerance: int = 3) -> CaseScore:
    s = CaseScore(case=case.name, clean=case.clean, bugs=len(case.bugs))
    matched: set[str] = set()
    for f in sorted(findings, key=lambda f: (f["path"], f["line"])):
        hits = [b for b in case.bugs if b.path == f["path"] and b.covers(f["line"], tolerance)]
        if hits:
            # Prefer a bug that isn't matched yet, then the closest one
            bug = min(hits, key=lambda b: (b.id in matched, abs(b.line - f["line"])))
            if bug.id in matched:
                s.duplicates += 1
            else:
                matched.add(bug.id)
                s.true_positives += 1
        elif any(o.path == f["path"] and o.covers(f["line"], tolerance) for o in case.optional):
            s.acceptable += 1
        else:
            s.false_positives += 1
            s.false_positive_titles.append(f"{f['path']}:{f['line']} {f.get('title', '')}")
    s.caught = [b.id for b in case.bugs if b.id in matched]
    s.missed = [b.id for b in case.bugs if b.id not in matched]
    kinds: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for b in case.bugs:
        kinds[b.kind][1] += 1
        kinds[b.kind][0] += b.id in matched
    s.kinds = dict(kinds)
    return s


@dataclass
class ModeSummary:
    mode: str
    runs: int
    bugs: int
    caught: float  # average per run
    recall: float
    precision: float
    false_positives: float  # average per run
    false_positives_clean: float  # on the clean cases, average per run
    acceptable: float
    duplicates: float
    tokens: float
    llm_calls: float
    seconds: float
    recall_by_kind: dict
    recall_min: float
    recall_max: float
    incomplete: int


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def summarize(mode: str, runs: list[list[dict]]) -> ModeSummary:
    """`runs` is one list per repeat, of per-case result dicts (score + usage)."""
    per_run_recall, caught, fp, fp_clean, acc, dup, tok, calls, secs, prec = ([] for _ in range(10))
    kind_totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    bugs = 0
    incomplete = 0
    for results in runs:
        s_bugs = sum(r["score"]["bugs"] for r in results)
        s_tp = sum(r["score"]["true_positives"] for r in results)
        s_fp = sum(r["score"]["false_positives"] for r in results)
        bugs = s_bugs
        caught.append(s_tp)
        per_run_recall.append(s_tp / s_bugs if s_bugs else 0)
        prec.append(s_tp / (s_tp + s_fp) if (s_tp + s_fp) else 1.0)
        fp.append(s_fp)
        fp_clean.append(sum(r["score"]["false_positives"] for r in results if r["score"]["clean"]))
        acc.append(sum(r["score"]["acceptable"] for r in results))
        dup.append(sum(r["score"]["duplicates"] for r in results))
        tok.append(sum(r["usage"]["tokens"] for r in results))
        calls.append(sum(r["usage"]["llm_calls"] for r in results))
        secs.append(sum(r["usage"]["seconds"] for r in results))
        incomplete += sum(1 for r in results if r["usage"].get("llm_failures"))
        for r in results:
            for kind, (c, t) in r["score"]["kinds"].items():
                kind_totals[kind][0] += c
                kind_totals[kind][1] += t
    return ModeSummary(
        mode=mode, runs=len(runs), bugs=bugs, caught=_mean(caught), recall=_mean(per_run_recall),
        precision=_mean(prec), false_positives=_mean(fp), false_positives_clean=_mean(fp_clean),
        acceptable=_mean(acc), duplicates=_mean(dup), tokens=_mean(tok), llm_calls=_mean(calls),
        seconds=_mean(secs),
        recall_by_kind={k: (c / t if t else 0) for k, (c, t) in sorted(kind_totals.items())},
        recall_min=min(per_run_recall, default=0), recall_max=max(per_run_recall, default=0),
        incomplete=incomplete,
    )
