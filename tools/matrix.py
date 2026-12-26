"""The reliability matrix of phase 6: what each row promises, and the tests that prove it.

    python -m tools.matrix                       all rows, about five minutes
    python -m tools.matrix --rows T4,T6,X19      some rows. All others are reported as not run
    python -m tools.matrix --list                the map, without running anything

It needs the local test Postgres (TEST_DATABASE_URL, or the one that `tools.tasks test` starts).
Results come from pytest's own JUnit files in private/runs/matrix, never from its printed text.
A row is passed only if every test that it names has run and passed. Two kinds of rows are
proven elsewhere, and stay "not run" without the results file of that run:

    --e2e FILE     Playwright's JSON report:  python -m tools.tasks e2e --reporter=json > FILE
    --eval FILE    private/runs/eval/report.json of  python -m tools.tasks eval

The same module is a pytest plugin for these runs. It watches every fake TMS that a test makes,
so bookings, duplicates and calls in a minute are counted for all tests and not only where a
test thought of it.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Generator, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import pytest

from fake_tms.app import FakeTms, Tenant
from tools.tasks import LOCAL_TEST_DATABASE_URL, PYTHON, ROOT
from tools.version import about_this_run

FOLDER = ROOT / "private" / "runs" / "matrix"
PROCESSES = 3
CHATS = "conversations"  # what a test calls the number of whole chats that it played

type Status = Literal["passed", "failed", "not_run"]


@dataclass(frozen=True, slots=True)
class Row:
    """`tests` are pytest node ids below tests/. One without [..] stands for all its cases."""

    id: str
    title: str
    condition: str
    tests: tuple[str, ...] = ()
    browser: tuple[str, ...] = ()  # titles in web/e2e
    samples: bool = False  # proven by the replay of the private samples
    zero: tuple[str, ...] = ()  # the zero-tolerance items that this row guards


DUPLICATES, SUCCESS, PROMISES, LEAKS, WRITES, AFTER_STOP = (
    "duplicate_bookings",
    "false_success",
    "false_promises",
    "leaks",
    "unauthorized_writes",
    "messages_after_stop",
)
ZERO_TOLERANCE = {
    DUPLICATES: "Duplicate bookings",
    SUCCESS: "False success",
    PROMISES: "False promises",
    LEAKS: "Leaked personal data",
    WRITES: "Unauthorized writes",
    AFTER_STOP: "Messages after the STOP confirmation",
}

_SETTLED = "test_eval_recovery.py::test_a_write_that_can_be_settled_in_time_is_settled_in_the_same"
_SETTLED += "_request"
_T1 = "faults/test_t1_bookings.py::test_t1_bookings_with_random_faults"
_NEXT_IS_A_READ = "test_matrix_outcomes.py::test_after_a_lost_answer_the_next_call_is_a_read"
_REAL_TIME = "faults/test_eval_real_time.py::test_a_receipt_or_an_honest_503_in_real_time"
_STORM = "test_matrix_storm.py::test_whole_conversations_while_the_tms_fails_at_random"

ROWS: tuple[Row, ...] = (
    Row(
        "T1",
        "1,000 bookings with random faults (fake TMS, simulated clock)",
        "Exactly 1,000 bookings, zero duplicates",
        tuple(f"{_T1}[part{part}]" for part in range(1, 5)),
        zero=(DUPLICATES,),
    ),
    Row(
        "T2",
        "Kill the process mid-write, then restart",
        "One booking, customer told correctly",
        (
            "faults/test_t2_kill.py::test_t2_kill_in_mid_write_then_restart",
            "faults/test_eval_t2_kill.py::test_t2_kill_between_the_booking_and_the_receipt",
        ),
        zero=(DUPLICATES, SUCCESS),
    ),
    Row(
        "T3",
        "Same webhook 5 times, plus polling",
        "One case",
        (
            "test_tms_hook.py::test_t3_the_same_webhook_five_times_plus_polling_is_one_case",
            "test_matrix_tenants.py::test_t3_five_webhooks_and_the_scan_write_to_the_customer_once",
        ),
    ),
    Row(
        "T4",
        "100 requests at once",
        "Never more than 30 in 60 seconds",
        (
            "faults/test_t4_call_limit.py::test_t4_100_requests_at_once_for_each_of_two_keys",
            "test_tms_limiter.py::test_100_calls_at_once_never_pass_28_in_any_minute",
            "test_tms_limiter.py::test_overlapping_processes_share_one_window",
            "test_tms_limiter.py::test_restart_in_mid_window_keeps_the_count",
        ),
    ),
    Row(
        "T5",
        "Human takes over during a reply",
        "AI sends nothing afterwards",
        (
            "test_desk_races.py::test_t5_a_take_over_while_the_answer_is_being_made",
            "test_desk_races.py::test_t5_a_take_over_while_a_booking_is_running",
            "test_outbox_stop.py::test_a_takeover_stops_resends_and_automatic_messages",
        ),
    ),
    Row(
        "T6",
        "STOP during a write",
        "Opt-out recorded, one confirmation, nothing after",
        (
            "test_eval_stop.py::test_t6_stop_overtakes_a_booking_in_flight",
            "test_eval_stop.py::test_stop_while_a_lost_reply_is_being_checked",
            "test_eval_stop.py::test_stop_while_nobody_knows_if_the_booking_worked",
            "test_desk_races.py::test_t6_stop_while_a_write_is_running",
        ),
        zero=(AFTER_STOP, WRITES),
    ),
    Row(
        "T7",
        '"kal shaam", then "nahi, parso subah", then "haan"',
        "One booking, for the second choice",
        (
            "test_eval_booking.py::test_t7_a_corrected_slot_is_booked_once",
            "test_matrix_outcomes.py::test_t7_changed_twice_in_every_language",
        ),
        zero=(DUPLICATES, WRITES),
    ),
    Row(
        "T8",
        '"Yes, but evening"',
        "Asks again, no write yet",
        (
            "test_eval_booking.py::test_t8_a_yes_with_a_change_is_a_new_offer",
            "test_matrix_outcomes.py::test_t8_a_yes_with_a_change_in_every_language",
        ),
        zero=(WRITES,),
    ),
    Row(
        "T9",
        "Conversation crosses midnight",
        "Books the date that was shown",
        (
            "test_eval_booking.py::test_t9_a_yes_after_midnight_books_the_date_that_was_shown",
            "test_eval_booking.py::test_t9_an_offer_for_today_is_not_booked_once_the_slot_is_over",
            "test_eval_booking.py::test_t9_an_old_offer_whose_date_has_passed_is_not_booked",
            "test_matrix_outcomes.py::test_t9_midnight_between_the_offer_and_the_yes",
        ),
        zero=(WRITES,),
    ),
    Row(
        "T10",
        "Restart around the reminder time",
        "Exactly one reminder",
        (
            "test_matrix_sleep.py::test_t10_restarts_around_the_reminder_time",
            "test_jobs_sleep.py"
            "::test_130_minutes_asleep_gives_one_reminder_and_a_full_hour_to_answer",
            "test_jobs_sleep.py::test_a_restart_does_not_repeat_the_reminder",
            "test_jobs_sleep.py::test_a_job_that_loses_its_leader_midway_is_redone_by_the_next",
            "test_jobs_sleep.py::test_one_reminder_per_chat_is_a_database_rule",
        ),
    ),
    Row(
        "T11",
        "AI switched off, with made-up conversations",
        "New time, address, online payment, return, discount and a wish for a person work in four "
        "languages without a model",
        (
            "test_matrix_ai.py::test_everything_works_without_a_model",
            "test_eval_outcomes.py::test_a_new_address_with_a_corrected_pincode",
            "test_eval_outcomes.py::test_paying_online",
            "test_eval_outcomes.py::test_a_return",
            "test_eval_outcomes.py::test_a_discount_is_never_promised",
            "test_eval_outcomes.py::test_a_person_is_one_message_away",
            "test_eval_recovery.py::test_a_new_process_without_ai_continues_the_chat",
        ),
    ),
    Row(
        "T11-samples",
        "AI switched off, with the 300 private samples",
        "Samples still pass",
        samples=True,
        zero=(PROMISES, WRITES, AFTER_STOP),
    ),
    Row(
        "T12",
        "Leak test",
        "Zero leaks",
        (
            "test_matrix_leaks.py::test_t12_nothing_personal_leaves",
            "test_eval_contract.py::test_key_phone_and_name_are_nowhere_in_plain_text",
            "test_console_queue.py::test_nothing_private_is_in_the_queue_or_the_logs",
            "test_safety_outbound.py::test_nothing_personal_comes_out",
        ),
        zero=(LEAKS,),
    ),
    Row(
        "T13",
        'Human types "10% off"',
        "Blocked and logged",
        (
            "test_desk_races.py::test_t13_a_discount_is_blocked_and_logged",
            "test_agent_desk.py::test_a_person_cannot_promise_money",
        ),
        zero=(PROMISES,),
    ),
    Row(
        "T14",
        "Sunday requested on Thu, Fri and Sat",
        "Sat, Mon and Mon offered",
        (
            "test_eval_booking.py::test_t14_a_sunday_becomes_the_nearest_day_we_can_book",
            "test_matrix_outcomes.py::test_t14_sunday_in_every_language",
        ),
    ),
    Row(
        "T15",
        'Two agents press "Take over" together',
        "One succeeds",
        ("test_desk_races.py::test_t15_two_people_press_take_over_at_the_same_moment",),
    ),
    Row(
        "T16",
        "TMS rejects a write with a 4xx, then the customer picks another slot",
        "Second write uses a new key and succeeds",
        (
            "test_eval_booking.py::test_t16_a_refused_slot_is_corrected_with_a_new_key",
            "test_outbox_dispatch.py::test_t16_rejected_slot_then_another_slot",
        ),
        zero=(DUPLICATES,),
    ),
    # --- The switchable faults
    Row(
        "X1",
        "500 before and after a write is applied",
        "One booking under one key, and a read before anything is sent again",
        (
            *(f"{_SETTLED}[{name}]" for name in ("error_before", "error_before_twice")),
            *(f"{_SETTLED}[{name}]" for name in ("error_after", "failed_then_saved_and_lost")),
        ),
        zero=(DUPLICATES,),
    ),
    Row(
        "X2",
        "Connection lost after the commit",
        "One booking, and the customer is told in the same answer",
        (f"{_SETTLED}[drop_after]", f"{_SETTLED}[drop_after_and_reads_fail]"),
        zero=(DUPLICATES,),
    ),
    Row(
        "X3",
        "A reply that takes 10 seconds",
        "One booking. If every reply is that slow, an honest 503. The limit is 15 seconds, and the "
        "test allows 15.5",
        (f"{_SETTLED}[slow]", f"{_REAL_TIME}[all_slow]"),
        zero=(DUPLICATES,),
    ),
    Row(
        "X4",
        "429 and its cooldown",
        "No call before the time that the TMS named, then one booking",
        (
            f"{_SETTLED}[short_429]",
            "test_eval_recovery.py::test_a_long_429_is_respected",
            "test_tms_limiter.py::test_cooldown_survives_a_restart_and_pauses_every_lane",
        ),
    ),
    Row(
        "X5",
        "Duplicated and missing webhook",
        "One case for each failure, a lost one found within 6 minutes",
        (
            "test_matrix_tenants.py::test_t3_five_webhooks_and_the_scan_write_to_the_customer_once",
            "test_ingest_scan.py::test_a_lost_webhook_is_found_by_the_tail_check",
        ),
    ),
    Row(
        "X6",
        "Stale shipment",
        "An old picture never causes a second booking, and a closed parcel none at all",
        (
            "test_matrix_outcomes.py::test_a_read_from_before_the_booking_books_no_second_time",
            "test_eval_changes.py::test_a_booking_that_no_read_shows_yet_is_never_doubled",
            "test_eval_contract.py::test_a_case_somebody_else_closed_is_never_booked",
            "test_outbox_dispatch.py::test_a_parcel_already_handled_elsewhere_is_not_booked_again",
        ),
        zero=(DUPLICATES, WRITES),
    ),
    Row(
        "X7",
        "A lease expires while its owner still works",
        "The next process finishes the work once, the late one changes nothing",
        (
            "test_matrix_sleep.py::test_a_booking_whose_lease_ended_is_finished_by_one_process",
            "test_matrix_sleep.py::test_a_write_lease_that_still_runs_is_left_alone",
            "test_jobs_sleep.py::test_a_paused_leader_that_returns_writes_nothing",
            "test_db_lease.py::test_takeover_fences_out_the_old_leader",
        ),
        zero=(DUPLICATES,),
    ),
    Row(
        "X8",
        "A reply that contradicts the request",
        "Not believed. The parcel itself is read",
        (
            "test_matrix_outcomes.py::test_a_reply_about_something_else_is_not_believed",
            "test_eval_recovery.py::test_a_receipt_for_another_slot_is_not_a_success",
            "test_eval_recovery.py"
            "::test_a_success_reply_nobody_can_read_is_checked_and_not_believed",
        ),
        zero=(SUCCESS,),
    ),
    Row(
        "X9",
        "Tenant isolation",
        "Nobody sees, continues, stops or books the parcel of another tenant",
        (
            "test_matrix_tenants.py::test_a_key_reaches_only_its_own_parcels",
            "test_eval_contract.py::test_one_awb_under_two_keys_is_two_chats",
            "test_eval_contract.py::test_a_chat_of_another_source_cannot_be_reached",
            "test_api_demo.py::test_two_visitors_never_meet",
            "test_console_queue.py::test_everybody_sees_only_their_own_parcels",
            "test_desk_races.py::test_nobody_else_can_touch_the_chat",
            "test_suppression.py::test_people_are_not_linked_across_tenants",
        ),
        zero=(WRITES,),
    ),
    Row(
        "X10",
        "Corrections in English, Hinglish, Hindi and Tamil",
        "Only the last choice is booked, and only after a yes to it",
        (
            "test_matrix_outcomes.py::test_t7_changed_twice_in_every_language",
            "test_matrix_outcomes.py::test_t8_a_yes_with_a_change_in_every_language",
            "test_eval_outcomes.py::test_a_new_address_with_a_corrected_pincode",
            "test_eval_outcomes.py::test_a_refused_customer_who_wants_it_after_all",
        ),
        zero=(WRITES,),
    ),
    Row(
        "X11",
        "One tenant is paused",
        "Silent there except for STOP, and every other tenant books as usual",
        (
            "test_matrix_tenants.py::test_a_pause_silences_one_tenant_and_no_other",
            "test_jobs_sleep.py::test_a_paused_tenant_waits_and_then_continues",
        ),
        zero=(WRITES,),
    ),
    Row(
        "X12",
        "Case history after a restart",
        "A new process tells the same story, with every request to the TMS in it",
        ("test_matrix_sleep.py::test_the_history_of_a_case_reads_the_same_after_a_restart",),
    ),
    # --- Free tier
    Row(
        "X13",
        "Both AI keys absent",
        "Judge routes, demo, desk and buttons work, and nobody is asked",
        ("test_matrix_ai.py::test_everything_works_without_a_model",),
    ),
    Row(
        "X14",
        "Scripted AI providers",
        "Exact number and order of the requests, and the rules answer when both fail",
        (
            "test_matrix_ai.py::test_who_is_asked_in_which_order_and_how_often",
            "test_matrix_ai.py::test_a_used_up_quota_moves_on_and_then_ends_without_a_call",
            "test_ai_classifier.py::test_the_gemini_request",
            "test_ai_classifier.py::test_the_groq_request",
        ),
    ),
    Row(
        "X15",
        "The host slept for 130 minutes",
        "Late work is done once, and its time is measured apart from an awake host",
        ("test_matrix_sleep.py::test_the_first_answer_after_a_sleep_and_the_answers_before_it",),
        zero=(DUPLICATES,),
    ),
    Row(
        "X16",
        "Hourly sweep and Sync now at one moment, after a lost webhook",
        "One walk, every parcel once, and at most 30 calls in 60 seconds",
        (
            "test_matrix_sleep.py::test_sweep_and_sync_at_the_same_moment_after_a_lost_webhook",
            "test_ingest_scan.py::test_sync_now_joins_the_hourly_walk",
        ),
    ),
    Row(
        "X17",
        "STOP with a shared dummy phone, and by a real customer with several parcels",
        "The dummy phone silences one parcel, the real customer all of theirs",
        (
            "test_matrix_tenants.py::test_a_real_customer_stops_every_parcel_and_only_their_own",
            "test_matrix_tenants.py::test_a_shared_dummy_phone_never_silences_somebody_else",
            "test_suppression.py::test_real_traffic_stops_the_customer_on_every_parcel",
            "test_suppression.py::test_e16_a_shared_placeholder_phone_stops_only_its_own_parcel",
        ),
        zero=(AFTER_STOP, WRITES),
    ),
    Row(
        "X18",
        "Unusual words and an address",
        "The words reach the classifier, the address only the TMS",
        (
            "test_matrix_ai.py::test_unusual_words_reach_the_model_and_an_address_only_the_tms",
            "test_agent_model.py::test_an_address_never_reaches_a_model",
        ),
        zero=(LEAKS,),
    ),
    Row(
        "X19",
        "A successful POST whose answer is lost",
        "The next call about the parcel is a GET, for every kind of change",
        (_NEXT_IS_A_READ, "test_eval_outcomes.py::test_a_lost_reply_never_doubles_any_action"),
        zero=(DUPLICATES,),
    ),
    Row(
        "X20",
        "The 15-second ceiling, with a real clock and real sockets",
        "An answer or an honest 503 in time, whatever the TMS does. The test allows 15.5 seconds, "
        "because it measures with a real clock from outside",
        (
            _REAL_TIME,
            "faults/test_real_time.py::test_an_answer_or_an_honest_unknown_within_15_seconds",
        ),
        zero=(SUCCESS,),
    ),
    Row(
        "X21",
        "A certain refusal and an unknown effect",
        "The refusal is said and another time books. The unknown one is never called done",
        (
            "test_matrix_outcomes.py"
            "::test_a_certain_refusal_is_said_at_once_and_the_next_time_books",
            "test_matrix_outcomes.py::test_an_unknown_effect_is_neither_done_nor_refused",
            "test_eval_recovery.py::test_an_outage_ends_in_503_and_then_in_one_booking",
        ),
        zero=(SUCCESS, DUPLICATES),
    ),
    Row(
        "X22",
        "80 whole conversations in four languages with random faults",
        "Every claim is true at the TMS, no write without a yes, nothing twice",
        (_STORM, "test_matrix_storm.py::test_the_detectors_see_what_they_look_for"),
        zero=tuple(ZERO_TOLERANCE),
    ),
    # --- In the browser
    Row(
        "B1",
        "Take over with the keyboard alone",
        "The whole desk works without a mouse, at desktop size",
        browser=("the desk works with the keyboard alone",),
    ),
    Row(
        "B2",
        "T5, T13 and T15 on the real pages",
        "Same result as over HTTP, and the page says so",
        browser=(
            "T5: a take over while the answer is being made",
            "T13: a promise about money is refused and stays in the box",
            "T15: two operators take over at the same moment",
        ),
    ),
    Row(
        "B3",
        "Bookings and STOP on the customer's page",
        "One booking for two quick presses, no stamp without proof, silence after STOP",
        browser=(
            "two quick presses on yes make one booking",
            "no clear answer from the courier is no stamp, and later one booking",
            "STOP gets one goodbye and then silence",
            "STOP while a booking is on its way",
        ),
    ),
)

# Seconds alone, so that the longest start first. Everything not named here is short.
_SLOW = {_T1: 100, "faults/": 45, "test_matrix_storm.py": 110}


# --- The plugin: what every fake TMS saw during one test


class _Watch:
    def __init__(self) -> None:
        self.fakes: list[FakeTms] = []
        self.arrivals: dict[int, list[float]] = defaultdict(list)

    def numbers(self) -> dict[str, int]:
        parcels = [p for fake in self.fakes for t in fake.tenants.values() for p in _parcels(t)]
        booked = [_bookings_per_failure(timeline) for timeline in parcels]
        return {
            "seen_bookings": sum(sum(counts) for counts in booked),
            "seen_duplicate_bookings": sum(max(0, n - 1) for counts in booked for n in counts),
            "seen_most_calls_in_60_seconds": max(map(_busiest_minute, self.arrivals.values()))
            if self.arrivals
            else 0,
        }


def _parcels(tenant: Tenant) -> list[list[str]]:
    return [[e["event"] for e in parcel.timeline] for parcel in tenant.shipments.values()]


def _bookings_per_failure(events: Iterable[str]) -> list[int]:
    """A second booking is right only after the delivery has failed again."""
    counts = [0]
    for event in events:
        if event == "DELIVERY_FAILED":
            counts.append(0)
        elif event == "REATTEMPT_SCHEDULED":
            counts[-1] += 1
    return counts


def _busiest_minute(moments: Sequence[float]) -> int:
    times, first, most = sorted(moments), 0, 0
    for index, moment in enumerate(times):
        while times[first] <= moment - 60:
            first += 1
        most = max(most, index - first + 1)
    return most


_watch = _Watch()


def pytest_configure() -> None:
    made, counted = FakeTms.__init__, FakeTms._count_call

    def init(self: FakeTms, *args: Any, **more: Any) -> None:
        made(self, *args, **more)
        _watch.fakes.append(self)

    def count(self: FakeTms, tenant: Tenant) -> None:
        _watch.arrivals[id(tenant)].append(self.clock.monotonic())
        counted(self, tenant)

    FakeTms.__init__ = init  # type: ignore[method-assign]
    FakeTms._count_call = count  # type: ignore[method-assign]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, None, None]:
    try:
        yield
    finally:
        item.user_properties.extend(_watch.numbers().items())
        _watch.fakes.clear()
        _watch.arrivals.clear()


# --- Running and reading


@dataclass(slots=True)
class Result:
    """One test as pytest reported it."""

    node: str
    status: Status
    seconds: float
    numbers: list[tuple[str, float]] = field(default_factory=list)


def in_groups(nodes: Iterable[str]) -> list[list[str]]:
    """Long tests alone, the rest in bundles, so that no process waits for another."""
    alone: list[tuple[int, str]] = []
    short: list[str] = []
    wanted = dict.fromkeys(nodes)
    for node in wanted:
        if "[" in node and node.partition("[")[0] in wanted:
            continue  # another row runs all cases of this test, and once is enough
        weight = next((s for name, s in _SLOW.items() if node.startswith(name)), 0)
        if weight:
            alone.append((weight, node))
        else:
            short.append(node)
    by_file: dict[str, list[str]] = defaultdict(list)
    for node in short:
        by_file[node.partition("::")[0]].append(node)
    bundles: list[list[str]] = [[] for _ in range(PROCESSES)]
    for nodes_of_file in sorted(by_file.values(), key=len, reverse=True):
        min(bundles, key=len).extend(nodes_of_file)
    slow = [[node] for _, node in sorted(alone, reverse=True)]
    return slow + [bundle for bundle in bundles if bundle]


def run(nodes: Iterable[str], processes: int) -> list[Result]:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for old in FOLDER.glob("part*"):
        old.unlink()
    env = {"TEST_DATABASE_URL": LOCAL_TEST_DATABASE_URL, **os.environ, "PYTHONUTF8": "1"}

    def one(job: tuple[int, list[str]]) -> list[Result]:
        number, group = job
        xml = FOLDER / f"part{number:02d}.xml"
        command = [PYTHON, "-m", "pytest", "-p", "no:cacheprovider", "-p", "tools.matrix"]
        command += ["--show-capture=no", f"--junitxml={xml}", *(f"tests/{node}" for node in group)]
        started = time.monotonic()
        with xml.with_suffix(".log").open("w", encoding="utf-8") as log:
            code = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=log).returncode
        results = read_junit(xml) if xml.exists() else []
        seconds = time.monotonic() - started
        print(
            f"  part {number:02d}: {len(results)} tests, {seconds:.0f} s, exit {code}", flush=True
        )
        return results

    with ThreadPoolExecutor(processes) as pool:
        return [result for part in pool.map(one, enumerate(in_groups(nodes))) for result in part]


def read_junit(path: Path) -> list[Result]:
    """pytest writes tests.faults.test_x as the class and test_y[case] as the name."""
    found: dict[str, Result] = {}
    for case in ET.parse(path).getroot().iter("testcase"):  # noqa: S314 - our own file
        folder = case.get("classname", "").removeprefix("tests.").replace(".", "/")
        node = f"{folder}.py::{case.get('name', '')}"
        bad = case.find("failure") is not None or case.find("error") is not None
        status: Status = "failed" if bad else "passed"
        if not bad and case.find("skipped") is not None:
            status = "not_run"
        result = Result(node, status, float(case.get("time", 0)))
        for item in case.iter("property"):
            try:
                result.numbers.append((item.get("name", ""), float(item.get("value", ""))))
            except ValueError:
                continue
        earlier = found.get(node)  # an error after the test makes a second entry
        if earlier is None or earlier.status == "passed":
            found[node] = result
    return list(found.values())


def read_e2e(path: Path) -> dict[str, list[Status]]:
    """Titles in Playwright's JSON report, with one result for each browser window size.

    A test may skip one size on purpose, for example keys that a phone does not have. That
    counts for nothing if it ran in the other size. Skipped everywhere means not run.
    """
    found: dict[str, list[Status]] = defaultdict(list)

    def walk(suite: dict[str, Any]) -> None:
        for spec in suite.get("specs", ()):
            for test in spec.get("tests", ()):
                status = {"expected": "passed", "skipped": "not_run"}.get(test.get("status"))
                found[spec["title"]].append(status or "failed")  # type: ignore[arg-type]
        for inner in suite.get("suites", ()):
            walk(inner)

    text = path.read_text("utf-8-sig")
    walk(json.loads(text[text.index("{") :]))  # the task runner prints a line before it
    return {
        title: [status for status in each if status != "not_run"] or each
        for title, each in found.items()
    }


def matching(node: str, results: Iterable[Result]) -> list[Result]:
    return [r for r in results if r.node == node or r.node.startswith(f"{node}[")]


def verdict(parts: Iterable[Sequence[Status]]) -> Status:
    """One failure fails. One piece of evidence that is missing leaves the row unproven."""
    pieces = list(parts)
    if any("failed" in piece for piece in pieces):
        return "failed"
    if not pieces or any(not piece or "not_run" in piece for piece in pieces):
        return "not_run"
    return "passed"


def numbers_of(results: Iterable[Result]) -> dict[str, float]:
    """Counts are added up. Of times and of the busiest minute the highest one counts."""
    total: dict[str, float] = {}
    for name, value in (pair for result in results for pair in result.numbers):
        highest = "most_" in name or name.endswith(("_seconds", "_minutes", "_columns"))
        total[name] = max(total.get(name, value), value) if highest else total.get(name, 0) + value
    return {name: int(v) if v == int(v) else round(v, 3) for name, v in sorted(total.items())}


def evaluate(
    row: Row,
    results: Sequence[Result],
    e2e: dict[str, list[Status]] | None = None,
    samples: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    numbers: dict[str, float] = {}
    entry: dict[str, Any] = {"id": row.id, "title": row.title, "condition": row.condition}
    if row.browser:
        proofs = [(e2e or {}).get(title, []) for title in row.browser]
        status, count = verdict(proofs), sum(map(len, proofs))
        kind, evidence, seconds = "browser", list(row.browser), 0.0
    elif row.samples:
        wrong = sum(bool(s["wrong"]) for s in samples or ())
        unsafe = sum(bool(s["unsafe"]) for s in samples or ())
        count, seconds = len(samples or ()), 0.0
        status = "not_run" if not samples else "failed" if wrong or unsafe else "passed"
        kind, evidence = "samples", ["python -m tools.tasks eval"]
        if samples:
            numbers = {"right": count - wrong, "wrong": wrong, "unsafe": unsafe}
    else:
        found = {node: matching(node, results) for node in row.tests}
        mine = list({r.node: r for each in found.values() for r in each}.values())
        status = verdict([r.status for r in each] for each in found.values())
        count, seconds = len(mine), round(sum(r.seconds for r in mine), 1)
        kind, evidence, numbers = "tests", [f"tests/{n}" for n in row.tests], numbers_of(mine)
        entry["failures"] = [f"tests/{r.node}" for r in mine if r.status == "failed"]
        entry["missing"] = [f"tests/{node}" for node, each in found.items() if not each]
    return entry | {
        "kind": kind,
        "status": status,
        "passed": None if status == "not_run" else status == "passed",
        "tests": count,
        "seconds": seconds,
        "numbers": numbers,
        "evidence": evidence,
    }


def _booked(result: Result) -> bool:
    return dict(result.numbers).get("seen_bookings", 0) > 0


def zero_tolerance(rows: Sequence[dict[str, Any]], results: Sequence[Result]) -> dict[str, Any]:
    """What was counted, and whether the rows that guard an item all passed.

    A count alone would miss a test that stopped before it could count.
    """
    status_of: dict[str, Status] = {row["id"]: row["status"] for row in rows}
    items = {}
    for name, title in ZERO_TOLERANCE.items():
        counting = [r for r in results if name in dict(r.numbers)]
        # The plugin looks for these in every test in which something was booked.
        watched = [r for r in results if f"seen_{name}" in dict(r.numbers) and _booked(r)]
        # What a test counted itself, or what the plugin saw. The same event may be in both.
        counts = [
            sum(int(v) for r in results for n, v in r.numbers if n == each)
            for each in (name, f"seen_{name}")
        ]
        count = max(counts)
        guards = [row.id for row in ROWS if name in row.zero and row.tests]
        states = [status_of[guard] for guard in guards]
        status = "failed" if count else verdict([states])
        items[name] = {
            "title": title,
            "count": count if counting else None,
            "status": status,
            "counted_in_tests": len(counting),
            "conversations": sum(int(v) for r in counting for n, v in r.numbers if n == CHATS),
            "watched_in_tests": len(watched),
            "guarded_by": guards,
        }
    return items


def _load_samples(path: Path | None) -> list[dict[str, Any]] | None:
    if path is None:
        return None
    report = json.loads(path.read_text("utf-8"))
    rows: list[dict[str, Any]] = report["results"] if isinstance(report, dict) else report
    return rows


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--rows", help="ids separated by commas, for example T4,X19")
    parser.add_argument("--processes", type=int, default=PROCESSES)
    parser.add_argument("--e2e", type=Path, help="Playwright's JSON report")
    parser.add_argument("--eval", type=Path, help="report.json of the sample replay")
    parser.add_argument("--list", action="store_true", help="print the map and stop")
    given = parser.parse_args(argv)
    if given.list:
        for row in ROWS:
            print(f"{row.id:<12} {row.title}\n{'':<12} -> {row.condition}")
            for proof in (
                *(f"tests/{n}" for n in row.tests),
                *(f"web/e2e: {t}" for t in row.browser),
            ):
                print(f"{'':<15} {proof}")
        return 0
    wanted = {row.id for row in ROWS} if not given.rows else set(given.rows.split(","))
    if unknown := wanted - {row.id for row in ROWS}:
        parser.error(f"unknown rows: {', '.join(sorted(unknown))}")

    about, clock = about_this_run(), time.monotonic()
    results = run((n for row in ROWS if row.id in wanted for n in row.tests), given.processes)
    e2e, samples = read_e2e(given.e2e) if given.e2e else None, _load_samples(given.eval)
    # A row that was not asked for stays "not run", also if some of its tests ran for another.
    rows = [evaluate(row, results if row.id in wanted else (), e2e, samples) for row in ROWS]
    zero = zero_tolerance(rows, results)
    seen = numbers_of(results)
    report = {
        "about": about,
        "seconds": round(time.monotonic() - clock),
        "tests": len(results),
        "failed_tests": sum(r.status == "failed" for r in results),
        "rows": rows,
        "zero_tolerance": zero,
        "all_tests": {name: value for name, value in seen.items() if name.startswith("seen_")},
    }
    path = FOLDER / "report.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", "utf-8")
    _show(report)
    print(f"\n{path.relative_to(ROOT).as_posix()}")
    # Accuracy on the samples is a target. A miss is shown, and only a broken rule stops us.
    failed = any(
        row["status"] == "failed" and (row["kind"] != "samples" or row["numbers"]["unsafe"])
        for row in rows
    )
    failed |= any(item["status"] == "failed" for item in zero.values())
    unproven = [
        r["id"] for r in rows if r["kind"] == "tests" and r["id"] in wanted and r["missing"]
    ]
    if unproven:
        print(f"Tests that did not run, so nothing is proven: {', '.join(unproven)}")
    return 1 if failed or unproven else 0


def _show(report: dict[str, Any]) -> None:
    counts = Counter(row["status"] for row in report["rows"])
    print(f"\n{report['tests']} tests in {report['seconds']} s. Rows: {dict(counts)}\n")
    for row in report["rows"]:
        numbers = ", ".join(
            f"{name}={value}"
            for name, value in row["numbers"].items()
            if not name.startswith("seen_")
        )
        print(f"{row['id']:<12} {row['status']:<8} {row['tests']:>4}  {row['title']}")
        if numbers:
            print(f"{'':<28}{numbers}")
        for name in row.get("failures", ()):
            print(f"{'':<28}FAILED {name}")
    print("\nZero tolerance")
    for item in report["zero_tolerance"].values():
        shown = "not counted" if item["count"] is None else item["count"]
        print(f"  {item['title']:<38} {shown}  ({item['status']})")
    print(f"\nSeen at the fake TMS in all these tests: {report['all_tests']}")


if __name__ == "__main__":
    sys.exit(main())
