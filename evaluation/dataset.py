"""Load evaluation cases and turn their files into a pull-request diff."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CASES_DIR = Path(__file__).parent / "cases"


@dataclass
class Label:
    id: str
    path: str
    line: int
    code: str
    kind: str = ""
    category: str = ""
    severity: str = ""
    span: tuple[int, int] | None = None
    note: str = ""

    def covers(self, line: int, tolerance: int) -> bool:
        if self.span:
            return self.span[0] - 1 <= line <= self.span[1] + 1
        return abs(line - self.line) <= tolerance


@dataclass
class Case:
    name: str
    description: str
    clean: bool
    files: dict[str, str]  # repo path -> content
    bugs: list[Label] = field(default_factory=list)
    optional: list[Label] = field(default_factory=list)

    def diff(self) -> str:
        """A unified diff that adds every file, like a PR introducing new code."""
        out = []
        for path, content in sorted(self.files.items()):
            lines = content.splitlines()
            out += [
                f"diff --git a/{path} b/{path}",
                "new file mode 100644",
                "--- /dev/null",
                f"+++ b/{path}",
                f"@@ -0,0 +1,{len(lines)} @@",
                *[f"+{line}" for line in lines],
            ]
        return "\n".join(out) + "\n"

    def file_source(self, path: str) -> str | None:
        return self.files.get(path)


def _label(d: dict) -> Label:
    span = tuple(d["span"]) if d.get("span") else None
    return Label(**{**d, "span": span})


def load_case(directory: Path) -> Case:
    spec = yaml.safe_load((directory / "labels.yml").read_text())
    root = directory / "files"
    files = {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }
    return Case(
        name=directory.name,
        description=spec.get("description", ""),
        clean=bool(spec.get("clean")),
        files=files,
        bugs=[_label(b) for b in spec.get("bugs") or []],
        optional=[_label(b) for b in spec.get("optional") or []],
    )


def load_cases(names: list[str] | None = None) -> list[Case]:
    dirs = sorted(d for d in CASES_DIR.iterdir() if (d / "labels.yml").is_file())
    cases = [load_case(d) for d in dirs]
    if names:
        wanted = set(names)
        unknown = wanted - {c.name for c in cases}
        if unknown:
            raise SystemExit(f"Unknown case(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c.name in wanted]
    return cases
