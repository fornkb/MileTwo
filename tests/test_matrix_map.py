"""The map of tools/matrix.py: every proof exists, and nothing counts as passed without a run."""

import ast
import json
from pathlib import Path

import pytest

from tools import matrix
from tools.matrix import ROWS, ZERO_TOLERANCE, Result, Row

ROOT = Path(__file__).resolve().parents[1]


def test_every_row_of_the_phase_is_there_with_a_proof() -> None:
    ids = [row.id for row in ROWS]
    assert len(ids) == len(set(ids))
    assert {f"T{number}" for number in range(1, 17)} <= set(ids)
    for row in ROWS:
        assert sum(map(bool, (row.tests, row.browser, row.samples))) == 1, row.id
        assert set(row.zero) <= set(ZERO_TOLERANCE), row.id
    for name in ZERO_TOLERANCE:
        assert any(name in row.zero and row.tests for row in ROWS), name


def test_every_test_that_the_map_names_exists() -> None:
    names: dict[str, set[str]] = {}
    for node in {node for row in ROWS for node in row.tests}:
        file, _, test = node.partition("::")
        if file not in names:
            tree = ast.parse((ROOT / "tests" / file).read_text("utf-8"))
            functions = (ast.FunctionDef, ast.AsyncFunctionDef)
            names[file] = {each.name for each in tree.body if isinstance(each, functions)}
        assert test.partition("[")[0] in names[file], node
    pages = "".join(path.read_text("utf-8") for path in (ROOT / "web" / "e2e").glob("*.spec.ts"))
    for title in {title for row in ROWS for title in row.browser}:
        assert f'"{title}"' in pages, title


ROW = Row("X", "title", "condition", ("a.py::one", "a.py::two[x]"), zero=("leaks",))


def result(node: str, status: matrix.Status = "passed", **numbers: float) -> Result:
    return Result(node, status, 1.0, list(numbers.items()))


@pytest.mark.parametrize(
    ("results", "status"),
    [
        ([], "not_run"),
        ([result("a.py::one")], "not_run"),
        ([result("a.py::one"), result("a.py::two[y]")], "not_run"),
        ([result("a.py::one_more"), result("a.py::two[x]")], "not_run"),
        ([result("a.py::one"), result("a.py::two[x]", "not_run")], "not_run"),
        ([result("a.py::one[1]"), result("a.py::one[2]"), result("a.py::two[x]")], "passed"),
        ([result("a.py::one[1]"), result("a.py::one[2]", "failed")], "failed"),
    ],
)
def test_a_row_passes_only_with_all_its_tests(results: list[Result], status: str) -> None:
    entry = matrix.evaluate(ROW, results)
    assert entry["status"] == status
    assert entry["passed"] == {"passed": True, "failed": False, "not_run": None}[status]


def test_rows_from_elsewhere_need_their_file(tmp_path: Path) -> None:
    page = Row("B", "title", "condition", browser=("one", "two"))
    assert matrix.evaluate(page, [])["passed"] is None

    def spec(title: str, *states: str) -> dict[str, object]:
        return {"title": title, "tests": [{"status": state} for state in states]}

    report = tmp_path / "e2e.json"
    for second, status in (
        (["expected", "expected"], "passed"),
        (["expected", "unexpected"], "failed"),
        (["expected", "flaky"], "failed"),
        (["skipped"], "not_run"),
        (["skipped", "skipped"], "not_run"),
        (["expected", "skipped"], "passed"),
        (["unexpected", "skipped"], "failed"),
    ):
        inner = {"specs": [spec("two", *second)]}
        body = {"suites": [{"specs": [spec("one", "expected")], "suites": [inner]}]}
        report.write_text("$ npx playwright test\n" + json.dumps(body), "utf-8")
        assert matrix.evaluate(page, [], matrix.read_e2e(report))["status"] == status

    samples = Row("S", "title", "condition", samples=True)
    fine: dict[str, list[str]] = {"wrong": [], "unsafe": []}
    wrong = {**fine, "wrong": ["day"]}
    assert matrix.evaluate(samples, [])["status"] == "not_run"
    assert matrix.evaluate(samples, [], None, [fine])["status"] == "passed"
    assert matrix.evaluate(samples, [], None, [fine, wrong])["status"] == "failed"


def test_junit_results_and_their_numbers(tmp_path: Path) -> None:
    path = tmp_path / "part.xml"
    path.write_text(
        '<testsuites><testsuite><testcase classname="tests.faults.test_a" name="test_x[1]"'
        ' time="2.5"><properties><property name="bookings" value="3"/>'
        '<property name="note" value="text"/></properties></testcase>'
        '<testcase classname="tests.test_b" name="test_y" time="1"/>'
        '<testcase classname="tests.test_b" name="test_y" time="1"><error message="x"/></testcase>'
        '<testcase classname="tests.test_b" name="test_z" time="0"><skipped/></testcase>'
        "</testsuite></testsuites>",
        "utf-8",
    )
    read = {each.node: each for each in matrix.read_junit(path)}
    assert read["faults/test_a.py::test_x[1]"].numbers == [("bookings", 3.0)]
    assert [(node, each.status) for node, each in read.items()] == [
        ("faults/test_a.py::test_x[1]", "passed"),
        ("test_b.py::test_y", "failed"),
        ("test_b.py::test_z", "not_run"),
    ]


def test_counts_are_added_and_of_times_the_worst_one_counts() -> None:
    results = [
        result("a", bookings=2, most_calls_in_60_seconds=9, longest_answer_seconds=1.5),
        result("b", bookings=3, most_calls_in_60_seconds=7, longest_answer_seconds=2.25),
    ]
    assert matrix.numbers_of(results) == {
        "bookings": 5,
        "most_calls_in_60_seconds": 9,
        "longest_answer_seconds": 2.25,
    }


def test_a_violation_fails_and_nothing_counted_is_not_zero() -> None:
    rows = [{"id": row.id, "status": "passed" if row.tests else "not_run"} for row in matrix.ROWS]
    counted = result("a", leaks=0, duplicate_bookings=0, seen_duplicate_bookings=1)
    zero = matrix.zero_tolerance(rows, [counted])
    assert (zero["leaks"]["count"], zero["leaks"]["status"]) == (0, "passed")
    assert (zero["duplicate_bookings"]["count"], zero["duplicate_bookings"]["status"]) == (
        1,
        "failed",
    )
    assert zero["false_success"]["count"] is None
    for row in rows:
        row["status"] = "not_run"
    assert matrix.zero_tolerance(rows, [counted])["leaks"]["status"] == "not_run"


def test_a_second_booking_counts_unless_the_delivery_failed_again() -> None:
    failed, booked = "DELIVERY_FAILED", "REATTEMPT_SCHEDULED"
    assert matrix._bookings_per_failure([failed, booked, failed, booked]) == [0, 1, 1]
    assert matrix._bookings_per_failure([failed, booked, booked]) == [0, 2]
    assert matrix._busiest_minute([0, 1, 59, 60, 61, 200]) == 3
    assert matrix._busiest_minute([]) == 0


def test_every_test_is_in_exactly_one_process() -> None:
    nodes = [node for row in ROWS for node in row.tests]
    groups = matrix.in_groups(nodes)
    # A test that one row names whole and another by one case runs once, as a whole.
    once = {node for node in nodes if "[" not in node or node.partition("[")[0] not in nodes}
    assert once < set(nodes)
    assert sorted(node for group in groups for node in group) == sorted(once)
    assert all(len(group) == 1 for group in groups[: -matrix.PROCESSES]), "long ones run alone"


def test_the_zero_table_knows_how_many_tests_looked() -> None:
    rows = [{"id": row.id, "status": "passed"} for row in ROWS]
    results = [
        result("a", false_promises=0, conversations=20, seen_bookings=3, seen_duplicate_bookings=0),
        result("b", false_promises=0, seen_bookings=0, seen_duplicate_bookings=0),
        result("c", conversations=7),
    ]
    item = matrix.zero_tolerance(rows, results)["false_promises"]
    assert (item["counted_in_tests"], item["conversations"], item["watched_in_tests"]) == (2, 20, 0)
    item = matrix.zero_tolerance(rows, results)["duplicate_bookings"]
    assert (item["counted_in_tests"], item["watched_in_tests"]) == (0, 1), "only where one booked"


def test_the_map_states_the_tolerance_of_the_real_clock() -> None:
    for name in ("test_eval_real_time.py", "test_real_time.py"):
        assert "BUDGET + 0.5" in (ROOT / "tests" / "faults" / name).read_text("utf-8")
    conditions = {row.id: row.condition for row in ROWS}
    assert "15.5" in conditions["X20"]
    assert "15.5" in conditions["X3"]
