"""Mapping pytest's JUnit XML back to the node ids that eval cases name."""

from __future__ import annotations

from pathlib import Path

from app.evals.runner import BACKEND_ROOT, _junit_outcomes, _node_prefix


def test_class_based_tests_map_to_their_node_ids(tmp_path: Path) -> None:
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_parsing.py").write_text("", encoding="utf-8")
    junit = tmp_path / "junit.xml"
    junit.write_text(
        """<testsuites><testsuite>
        <testcase classname="tests.unit.test_parsing" name="test_plain"/>
        <testcase classname="tests.unit.test_parsing.TestMoney" name="test_blank[None]"/>
        <testcase classname="tests.unit.test_parsing.TestMoney" name="test_blank[-]">
          <failure message="boom"/></testcase>
        <testcase classname="tests.unit.test_parsing.TestMoney.TestInner" name="test_deep"/>
        <testcase classname="tests.unit.test_parsing.TestMoney" name="test_skip">
          <skipped/></testcase>
        </testsuite></testsuites>""",
        encoding="utf-8",
    )
    outcome = _junit_outcomes(junit, root=tmp_path)
    assert outcome["tests/unit/test_parsing.py::test_plain"] is True
    assert outcome["tests/unit/test_parsing.py::TestMoney::test_blank[None]"] is True
    assert outcome["tests/unit/test_parsing.py::TestMoney::test_blank"] is False
    assert outcome["tests/unit/test_parsing.py::TestMoney::TestInner::test_deep"] is True
    assert outcome["tests/unit/test_parsing.py::TestMoney::test_skip"] is False
    assert not any("test_parsing/TestMoney.py" in node for node in outcome)


def test_node_prefix_without_the_file_splits_at_the_class() -> None:
    root = Path("/nonexistent")
    assert _node_prefix("tests.unit.test_x.TestA", root) == "tests/unit/test_x.py::TestA"
    assert _node_prefix("tests.unit.test_x", root) == "tests/unit/test_x.py"


def test_real_class_based_case_node_resolves_against_the_repo() -> None:
    assert (
        _node_prefix("tests.unit.test_parsing.TestParseMoneyCell", BACKEND_ROOT)
        == "tests/unit/test_parsing.py::TestParseMoneyCell"
    )
