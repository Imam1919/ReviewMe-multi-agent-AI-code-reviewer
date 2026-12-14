"""The evaluation's answer key and scoring rules."""

import pytest

from evaluation.dataset import Case, Label, load_cases
from evaluation.metrics import score_case, summarize

CASES = load_cases()


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_labels_point_at_the_right_code(case):
    for label in case.bugs + case.optional:
        lines = case.files[label.path].splitlines()
        assert label.code in lines[label.line - 1], f"{case.name}:{label.id} drifted"
        if label.span:
            assert label.span[0] <= label.line <= label.span[1]


def test_dataset_shape():
    assert sum(len(c.bugs) for c in CASES) == 23
    assert sum(c.clean for c in CASES) == 3
    assert all(not c.bugs for c in CASES if c.clean)
    ids = [b.id for c in CASES for b in c.bugs]
    assert len(ids) == len(set(ids))


def test_case_diff_adds_every_file():
    case = next(c for c in CASES if c.name == "flask_users")
    diff = case.diff()
    assert diff.count("diff --git") == len(case.files)
    assert "+JWT_SECRET" in diff


def _case():
    return Case(
        name="t", description="", clean=False, files={"a.py": ""},
        bugs=[Label("sqli", "a.py", 10, "x", kind="security"),
              Label("authz", "a.py", 30, "y", kind="security", span=(25, 35)),
              Label("loop", "a.py", 50, "z", kind="performance")],
        optional=[Label("minor", "a.py", 70, "m")],
    )


def f(line, path="a.py", title="t"):
    return {"path": path, "line": line, "title": title}


def test_scoring_rules():
    s = score_case(_case(), [
        f(12),            # within 3 lines of sqli -> TP
        f(9),             # sqli again -> duplicate, not a false positive
        f(26),            # inside authz's span -> TP
        f(71),            # optional minor issue -> acceptable
        f(90),            # nothing there -> FP
        f(10, "b.py"),    # wrong file -> FP
    ])
    assert s.caught == ["sqli", "authz"] and s.missed == ["loop"]
    assert (s.true_positives, s.duplicates, s.acceptable, s.false_positives) == (2, 1, 1, 2)
    assert s.kinds == {"security": [2, 2], "performance": [0, 1]}


def test_a_finding_prefers_an_unmatched_bug():
    case = _case()
    case.bugs.append(Label("near", "a.py", 13, "w", kind="logic"))
    s = score_case(case, [f(11), f(12)])
    assert sorted(s.caught) == ["near", "sqli"] and s.duplicates == 0


def test_every_finding_on_clean_code_is_a_false_positive():
    clean = Case(name="c", description="", clean=True, files={})
    s = score_case(clean, [f(1), f(2)])
    assert s.false_positives == 2 and s.bugs == 0


def test_summary_averages_runs():
    case = _case()

    def run(findings, tokens):
        return [{"score": score_case(case, findings).to_dict(),
                 "usage": {"tokens": tokens, "llm_calls": 2, "seconds": 1.0, "llm_failures": 0}}]

    s = summarize("multi", [run([f(10), f(30)], 100), run([f(10), f(90)], 300)])
    assert s.runs == 2 and s.bugs == 3
    assert s.caught == 1.5 and s.recall == pytest.approx(0.5)
    assert s.recall_min == pytest.approx(1 / 3) and s.recall_max == pytest.approx(2 / 3)
    assert s.precision == pytest.approx((1.0 + 0.5) / 2)
    assert s.tokens == 200
