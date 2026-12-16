"""The coverage gate checks line and branch coverage separately and writes badge data."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools" / "coverage_gate.py"


@pytest.fixture(scope="module")
def gate() -> ModuleType:
    spec = importlib.util.spec_from_file_location("coverage_gate", TOOL)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while it is executing
    spec.loader.exec_module(module)
    return module


def report(tmp_path: Path, lines: tuple[int, int], branches: tuple[int, int]) -> Path:
    path = tmp_path / "coverage.xml"
    path.write_text(
        f'<?xml version="1.0" ?><coverage lines-covered="{lines[0]}" lines-valid="{lines[1]}"'
        f' branches-covered="{branches[0]}" branches-valid="{branches[1]}"/>',
        encoding="utf-8",
    )
    return path


def test_full_coverage_passes_and_writes_badges(
    gate: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    xml = report(tmp_path, (1000, 1000), (1000, 1000))
    assert gate.main([str(xml), "--badges", str(tmp_path / "badges")]) == 0
    out = capsys.readouterr().out
    assert "line coverage 100.00% (1000/1000), gate 100%: ok" in out
    assert "branch coverage 100.00% (1000/1000), gate 100%: ok" in out
    lines = json.loads((tmp_path / "badges" / "coverage-lines.json").read_text(encoding="utf-8"))
    assert lines == {
        "schemaVersion": 1,
        "label": "line coverage",
        "message": "100%",
        "color": "brightgreen",
    }
    branches = json.loads((tmp_path / "badges" / "coverage-branches.json").read_text("utf-8"))
    assert branches["message"] == "100%"


def test_branch_coverage_below_the_gate_fails_even_when_lines_pass(
    gate: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    xml = report(tmp_path, (1000, 1000), (999, 1000))
    assert gate.main([str(xml), "--badges", str(tmp_path)]) == 1
    assert "branch coverage 99.90% (999/1000), gate 100%: BELOW GATE" in capsys.readouterr().out
    branches = json.loads((tmp_path / "coverage-branches.json").read_text(encoding="utf-8"))
    assert branches["color"] == "red"


def test_line_coverage_below_its_own_gate_fails(gate: ModuleType, tmp_path: Path) -> None:
    xml = report(tmp_path, (985, 1000), (1000, 1000))
    assert gate.main([str(xml)]) == 1
    assert gate.main([str(xml), "--min-line", "99"]) == 1
    assert gate.main([str(xml), "--min-line", "98.5"]) == 0
    assert not (tmp_path / "coverage-lines.json").exists()


def test_badge_never_rounds_up_to_a_full_score(gate: ModuleType) -> None:
    almost = gate.Ratio(covered=99_996, valid=100_000)
    assert gate.badge("line coverage", almost, 100.0)["message"] == "99.99%"
    assert gate.Ratio(covered=0, valid=0).percent == 100.0
