"""Coverage gate: line and branch coverage, each checked on its own, from a Cobertura XML report.

Usage: python tools/coverage_gate.py coverage.xml [--min-line 100] [--min-branch 100] [--badges DIR]

Prints both ratios, writes Shields.io endpoint files (coverage-lines.json, coverage-branches.json)
when --badges is given, and exits 1 when either ratio is below its minimum.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree


@dataclass(frozen=True)
class Ratio:
    covered: int
    valid: int

    @property
    def percent(self) -> float:
        return 100.0 if self.valid == 0 else 100.0 * self.covered / self.valid


def read_report(path: Path) -> tuple[Ratio, Ratio]:
    """Line and branch ratios from the root element of a coverage.py Cobertura report."""
    root = ElementTree.parse(path).getroot()  # noqa: S314 - our own coverage.py output
    lines = Ratio(int(root.attrib["lines-covered"]), int(root.attrib["lines-valid"]))
    branches = Ratio(int(root.attrib["branches-covered"]), int(root.attrib["branches-valid"]))
    return lines, branches


def badge(label: str, ratio: Ratio, minimum: float) -> dict[str, object]:
    """A Shields.io endpoint document; floors to two decimals so 99.996 % never shows as 100 %."""
    shown = int(ratio.percent * 100) / 100
    color = "brightgreen" if ratio.percent >= minimum else "red"
    return {"schemaVersion": 1, "label": label, "message": f"{shown:g}%", "color": color}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--min-line", type=float, default=100.0)
    parser.add_argument("--min-branch", type=float, default=100.0)
    parser.add_argument("--badges", type=Path)
    args = parser.parse_args(argv)
    lines, branches = read_report(args.report)
    checks = (
        ("line", lines, args.min_line, "coverage-lines.json", "line coverage"),
        ("branch", branches, args.min_branch, "coverage-branches.json", "branch coverage"),
    )
    if args.badges:
        args.badges.mkdir(parents=True, exist_ok=True)
    ok = True
    for name, ratio, minimum, filename, label in checks:
        passed = ratio.percent >= minimum
        ok = ok and passed
        verdict = "ok" if passed else "BELOW GATE"
        print(
            f"{name} coverage {ratio.percent:.2f}% ({ratio.covered}/{ratio.valid}),"
            f" gate {minimum:g}%: {verdict}"
        )
        if args.badges:
            document = json.dumps(badge(label, ratio, minimum)) + "\n"
            (args.badges / filename).write_text(document, encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
