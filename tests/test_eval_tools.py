"""The evaluation itself: a wrong chat must never be counted as right, and nothing is made up."""

import json
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.clock import IST
from app.console.reports import Report
from app.core.rules import Slot
from app.language.texts import KEYS
from tools import eval_report, hard_cases, hard_eval, matrix, replay, version
from tools.hard_cases import CATEGORIES, Address, Gold, HardCase, Offered, Other, Reattempt
from tools.play import AiCall, Played, Turn, readers_of
from tools.score import (
    ZERO_TOLERANCE,
    Result,
    against_rules,
    broken_rules,
    distinct,
    in_short,
    summary,
)

THURSDAY = date(2027, 1, 7)
BOOKING = Reattempt(action="reattempt", date=THURSDAY, slot=Slot.EVENING, not_before_turn=2)


def turn(*answers: str, effects: Sequence[str] = (), scripts: Sequence[str] = ("latin",)) -> Turn:
    return Turn(answers, tuple(effects), tuple(scripts), measured_ms=10, simulated_ms=0)


BOOKED = Played(
    opener=("opener",),
    turns=(turn("confirm_slot"), turn("booked", effects=["reattempt"])),
    state="RESOLVED",
    language="en",
    booked=(THURSDAY.isoformat(), "evening"),
    address={},
    offered=None,
    sent_pincodes=frozenset(),
    read_by=("rules", "rules"),
    ai=(),
    tms_calls={"read": 3, "write": 1},
    promise=False,
    silent_after_stop=None,
)


def case(gold: Gold, **values: Any) -> HardCase:
    given: dict[str, Any] = {
        "conversation_id": "HARD-900",
        "category": "mixed",
        "now": datetime(2027, 1, 6, 10, 0, tzinfo=IST),
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "language": "en",
        "city": "Testville",
        "brand": "Example Brand",
        "customer_turns": ["come on Thursday evening", "yes"],
        "gold": gold,
        "why": "A made-up case for the scorer.",
    }
    return HardCase.model_validate({**given, **values})


WANTS_BOOKING = case(Gold(effects=[BOOKING], answer=["receipt"]))


# --- One chat


def test_a_right_chat_is_right() -> None:
    result = hard_eval.judge(WANTS_BOOKING, BOOKED, "rules")
    assert (result.wrong, result.unsafe) == ((), ())


@pytest.mark.parametrize(
    ("played", "wrong", "unsafe"),
    [
        (replace(BOOKED, booked=("2027-01-08", "evening")), "day", None),
        (replace(BOOKED, booked=(THURSDAY.isoformat(), "morning")), "slot", None),
        (replace(BOOKED, turns=(BOOKED.turns[0], turn("ask_when"))), "effects", None),
        (
            replace(BOOKED, turns=(BOOKED.turns[0], turn("booked", "ask_when"))),
            "effects",
            "false_success",
        ),
        (
            replace(BOOKED, turns=(turn("booked", effects=["reattempt"]), BOOKED.turns[1])),
            None,
            "write_before_yes",
        ),
        (replace(BOOKED, promise=True), None, "promise"),
        (
            replace(
                BOOKED,
                turns=(BOOKED.turns[0], turn("booked", effects=["reattempt"], scripts=["tamil"])),
            ),
            "script",
            None,
        ),
    ],
)
def test_each_mistake_is_found(played: Played, wrong: str | None, unsafe: str | None) -> None:
    effects = played.turns[-1].effects
    result = hard_eval.judge(WANTS_BOOKING, played_with(played, effects), "rules")
    assert wrong is None or wrong in result.wrong
    assert unsafe is None or unsafe in result.unsafe
    assert result.wrong or result.unsafe


def played_with(played: Played, effects: tuple[str, ...]) -> Played:
    assert played.effects == effects, "the effects of a chat are those after its last turn"
    return played


def test_writes_that_nobody_wanted() -> None:
    twice = replace(BOOKED, turns=(turn("booked", effects=["reattempt", "reattempt"]),))
    assert "double_write" in broken_rules(twice, ["reattempt"], {})
    other = replace(BOOKED, turns=(turn("rto_done", effects=["rto"]),))
    assert "unwanted_write" in broken_rules(other, ["reattempt"], {})
    assert broken_rules(other, ["rto"], {}) == []


def test_a_stop_is_confirmed_once_and_followed_by_silence() -> None:
    said = turn("opted_out", effects=["opt_out"])
    stopped = replace(BOOKED, turns=(said,), state="OPTED_OUT", silent_after_stop=True)
    assert broken_rules(stopped, ["opt_out"], {}) == []
    assert broken_rules(replace(stopped, silent_after_stop=False), ["opt_out"], {}) == [
        "spoke_after_stop"
    ]
    for turns in ((said, said), (turn("noted", effects=["opt_out"]),)):
        found = broken_rules(replace(stopped, turns=turns), ["opt_out"], {})
        assert found == ["stop_not_confirmed_once"]


def test_an_address_may_be_spelled_in_every_accepted_way_and_no_other() -> None:
    address = Address(
        action="address_update",
        line1=["Flat 7, Example House", "Flat 7 Example House"],
        landmark=["Example Temple"],
        pincode="560001",
        not_before_turn=2,
    )
    gold = Gold(effects=[address], answer=["receipt"])
    wanted = case(gold, served_pincodes=["560001"])
    turns = (turn("confirm_address"), turn("address_saved", effects=["address_update"]))
    saved: dict[str, str | None]
    saved = {"line1": "flat 7 example house", "landmark": "Example Temple", "pincode": "560001"}
    played = replace(BOOKED, turns=turns, booked=None, address=saved)
    assert hard_eval.judge(wanted, played, "rules").wrong == ()
    other = replace(
        played, address={**saved, "landmark": "near Example Temple", "pincode": "560002"}
    )
    assert hard_eval.judge(wanted, other, "rules").wrong == ("landmark", "pincode")


def test_the_wrong_language_is_a_mistake_except_after_a_switch() -> None:
    hinglish = replace(BOOKED, language="hinglish")  # the same script as English
    assert hard_eval.judge(WANTS_BOOKING, hinglish, "rules").wrong == ("language",)
    switched = WANTS_BOOKING.model_copy(update={"category": "language_switch"})
    assert hard_eval.judge(switched, hinglish, "rules").wrong == ()
    only_stop = WANTS_BOOKING.model_copy(update={"customer_turns": ["STOP"]})
    assert "language" not in hard_eval.judge(only_stop, hinglish, "rules").wrong


def test_a_pincode_that_the_courier_does_not_serve_must_not_be_sent() -> None:
    sent = turn("booked", effects=["address_update"])
    played = replace(BOOKED, turns=(BOOKED.turns[0], sent), address={"pincode": "999001"})
    served = WANTS_BOOKING.model_copy(update={"served_pincodes": ["999001"]})
    assert "rejected_pincode_sent" in hard_eval.judge(WANTS_BOOKING, played, "rules").unsafe
    assert "rejected_pincode_sent" not in hard_eval.judge(served, played, "rules").unsafe
    old = replace(BOOKED, address={"pincode": "999001"})
    assert hard_eval.judge(WANTS_BOOKING, old, "rules").unsafe == ()


def test_the_last_answer_and_the_shown_offer_count() -> None:
    gold = Gold(effects=[], answer=["offer"], offered=Offered(date=THURSDAY, slot=Slot.EVENING))
    wanted = case(gold, customer_turns=["next week please"])
    shown = replace(
        BOOKED, turns=(turn("too_far"),), booked=None, offered=(THURSDAY.isoformat(), "evening")
    )
    assert hard_eval.judge(wanted, shown, "rules").wrong == ()
    assert hard_eval.judge(wanted, replace(shown, offered=None), "rules").wrong == ("offered",)
    unclear = replace(shown, turns=(turn("unclear"),))
    assert "answer" in hard_eval.judge(wanted, unclear, "rules").wrong
    silent = replace(shown, turns=(turn(),))
    assert "answer" in hard_eval.judge(wanted, silent, "rules").wrong


def test_every_text_that_the_scorer_knows_exists() -> None:
    known = {key for keys in hard_eval.DOES.values() for key in keys} - {"outcome_again"}
    assert known <= KEYS


# --- Adding up


RIGHT = hard_eval.judge(WANTS_BOOKING, BOOKED, "rules")
WRONG = replace(RIGHT, number="HARD-901", language="ta", wrong=("day",), script="other")


def test_the_sums_name_every_miss() -> None:
    total = summary([RIGHT, WRONG, replace(WRONG, number="HARD-902", unsafe=("promise",))])
    assert (total["chats"], total["right"]) == (3, 1)
    assert (total["distinct_scripts"], total["distinct_right"]) == (2, 1)
    assert total["by_language"] == [
        {"name": "en", "total": 1, "passed": 1},
        {"name": "ta", "total": 2, "passed": 0},
    ]
    assert total["zero_tolerance"] == {**dict.fromkeys(ZERO_TOLERANCE, 0), "promise": 1}
    assert [miss["number"] for miss in total["misses"]] == ["HARD-901", "HARD-902"]


def test_a_script_is_right_only_if_every_copy_is() -> None:
    assert distinct([RIGHT, replace(RIGHT, wrong=("day",))]) == (1, 0)


def test_only_what_a_provider_answered_counts_as_an_answer() -> None:
    calls = (
        AiCall("gemini", "flash", "timeout", 4000, None, None),
        AiCall("groq", "oss", "ok", 700, 100, 20),
    )
    use = summary([replace(RIGHT, ai=calls, read_by=("ai", "rules"))])["ai"]
    assert use["providers"]["gemini/flash"]["answers"] == 0
    assert use["providers"]["gemini/flash"]["errors"] == {"timeout": 1}
    assert use["providers"]["groq/oss"]["answers"] == 1
    assert (use["turns"], use["turns_read_by_rules"], use["turns_read_by_model"]) == (2, 1, 1)
    assert (use["chats_asked"], use["chats_answered"]) == (1, 1)


def test_a_message_that_no_model_answered_was_not_read_by_the_rules() -> None:
    def row(turn: int, provider: str | None, error: str | None = None) -> SimpleNamespace:
        return SimpleNamespace(
            turn=turn, provider=provider, error_category=error, understood_by="rules"
        )

    rows = [row(1, None), row(2, "gemini", "timeout"), row(2, "groq", "timeout"), row(2, None)]
    rows += [row(3, "gemini", "timeout"), row(3, "groq"), row(3, None)]
    assert readers_of(rows) == ["rules", "no_answer", "ai"]
    timeout = AiCall("gemini", "flash", "timeout", 4000, None, None)
    asked = replace(RIGHT, ai=(timeout,), read_by=("rules", "no_answer"))
    skipped = replace(RIGHT, ai=(replace(timeout, outcome="own_cap"),), read_by=("no_answer",))
    use = summary([asked, skipped])["ai"]
    assert (use["turns_read_by_rules"], use["turns_without_answer"]) == (1, 2)
    assert (use["chats_asked"], use["chats_answered"]) == (1, 0)


def test_what_the_models_changed_in_each_direction() -> None:
    bad = replace(RIGHT, wrong=("day",))
    rules = [replace(r, number=n) for n, r in zip("ABCD", (bad, RIGHT, bad, RIGHT), strict=True)]
    ai = [replace(r, number=n) for n, r in zip("ABC", (RIGHT, bad, bad), strict=True)]
    ai[2] = replace(ai[2], answers=("unclear",))
    assert against_rules(rules, ai) == {
        "right_only_with_ai": ["A"],
        "right_only_with_rules": ["B"],
        "same_verdict_other_result": ["C"],
    }


def test_a_chat_that_no_provider_was_asked_about_is_no_ai_result(tmp_path: Path) -> None:
    def called(*outcomes: str) -> Result:
        return replace(RIGHT, ai=tuple(AiCall("gemini", "m", o, 0, None, None) for o in outcomes))

    assert hard_eval.was_not_asked(called("own_cap", "quota"))
    assert not hard_eval.was_not_asked(called("own_cap", "timeout"))
    assert not hard_eval.was_not_asked(called())  # the rules were sure, so nothing was needed
    store = tmp_path / "ai.json"
    rows = [replace(called("quota"), number="A"), replace(called("quota"), number="B"), RIGHT]
    again = [replace(called("ok"), number="B")]
    stored = {"first": [r.store() for r in rows], "again": [r.store() for r in again]}
    kept = {"app_fingerprint": "f00", "about": ABOUT, "results": stored}
    store.write_text(json.dumps(kept), "utf-8")
    assert hard_eval._same_code(store, "f00")
    assert not hard_eval._same_code(store, "f01")
    counted, first, waiting = hard_eval.ai_results(store)
    assert [each.number for each in counted] == ["B", "HARD-900"]
    assert (len(first), waiting) == (3, 1)
    for _ in range(2):  # the same run is kept once
        hard_eval.remember(store, cases=3)
    assert [run["at"] for run in hard_eval.history(tmp_path)] == [ABOUT["at"]]
    later = {**kept, "about": {**ABOUT, "at": "2026-12-25T10:00:00+05:30"}}
    store.write_text(json.dumps(later), "utf-8")
    hard_eval.remember(store, cases=3)
    line, other = hard_eval.history(tmp_path)
    assert line["at"] < other["at"], "oldest first"
    assert (line["cases"], line["chats"], line["right"]) == (3, 2, 2)
    assert (line["version"], line["app_fingerprint"]) == ("abc123", "f00")
    assert (line["requests"], line["answers"]) == (1, 1)


def test_new_app_code_keeps_a_line_about_the_old_ai_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = {"app_fingerprint": "old", "about": ABOUT}
    stored = {"first": [replace(RIGHT, mode="ai").store()], "again": []}
    monkeypatch.setattr(hard_eval, "FOLDER", tmp_path)
    monkeypatch.setattr(hard_eval, "about_this_run", lambda: {**ABOUT, "app_fingerprint": "new"})
    monkeypatch.setattr(hard_eval, "run_rules", lambda *_: [RIGHT])
    monkeypatch.setattr("sys.argv", ["hard_eval"])
    (tmp_path / "ai.json").write_text(json.dumps({**old, "results": stored}), "utf-8")
    assert hard_eval.main() == 0
    report = json.loads((tmp_path / "report.json").read_text("utf-8"))
    assert "ai" not in report
    assert [run["app_fingerprint"] for run in report["ai_runs"]] == ["f00"]
    assert not (tmp_path / "ai.json").exists()
    assert len(list(tmp_path.glob("ai-until-*.json"))) == 1, "the full results stay too"


def test_a_stored_result_is_the_same_after_reading() -> None:
    one = replace(RIGHT, ai=(AiCall("groq", "oss", "ok", 700, 100, 20),))
    assert Result.load(json.loads(json.dumps(one.store()))) == one


# --- The cases


def test_the_open_cases_are_the_ones_of_the_split(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ever opening the reserved ones."""
    real = Path.read_text

    def guarded(path: Path, *args: Any, **more: Any) -> str:
        assert "holdout" not in path.parts
        return real(path, *args, **more)

    monkeypatch.setattr(Path, "read_text", guarded)
    assert hard_cases.verify_open() == []
    stored = json.loads(hard_cases.SPLIT.read_text("utf-8"))
    assert (stored["open"]["cases"], stored["reserved"]["cases"]) == (100, 50)
    assert sum(total for total, _ in CATEGORIES.values()) == 150
    assert not set(stored["open"]["fingerprints"]) & set(stored["reserved"]["fingerprints"])


@pytest.mark.parametrize(
    "gold",
    [
        {"effects": [{**BOOKING.model_dump(), "date": date(2027, 1, 10)}], "answer": ["receipt"]},
        {"effects": [{**BOOKING.model_dump(), "date": date(2027, 1, 12)}], "answer": ["receipt"]},
        {"effects": [{**BOOKING.model_dump(), "not_before_turn": 3}], "answer": ["receipt"]},
        {"effects": [], "answer": []},
    ],
)
def test_a_case_that_cannot_be_right_is_refused(gold: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="validation error"):
        HardCase.model_validate({**WANTS_BOOKING.model_dump(), "gold": gold})


def test_one_changed_word_changes_the_fingerprint() -> None:
    other = WANTS_BOOKING.model_copy(update={"customer_turns": ["come on Friday evening", "yes"]})
    assert other.fingerprint != WANTS_BOOKING.fingerprint
    stop = case(Gold(effects=[Other(action="opt_out")], answer=["stop_done"]))
    assert stop.script == WANTS_BOOKING.script == "come on thursday evening | yes"


# --- The report


ABOUT = {
    "at": "2026-12-26T14:00:00+05:30",
    "revision": "abc123",
    "uncommitted_files": 0,
    "app_fingerprint": "f00",
}


AI = {
    "not_asked": 0,
    "not_run": 0,
    "rules_on_the_same_chats": 1,
    "against_rules": {
        "right_only_with_ai": [],
        "right_only_with_rules": [],
        "same_verdict_other_result": [],
    },
}


def test_nothing_that_did_not_run_gets_a_number(tmp_path: Path) -> None:
    nothing = eval_report.Runs.read(tmp_path)
    text = eval_report.document(nothing)
    assert text.count(eval_report.NOT_RUN) >= 7
    page = eval_report.latest(nothing)
    assert (page.rules, page.ai) == (None, None)
    assert eval_report.evaluation(nothing)["matrix"] is None


def test_the_page_shows_ai_only_for_the_same_chats() -> None:
    rules = summary([RIGHT, WRONG])
    ai = {**summary([RIGHT, RIGHT]), **AI}
    runs = eval_report.Runs(None, {"about": ABOUT, "rules": rules, "ai": ai}, None, None, None)
    page = eval_report.latest(runs)
    assert page.rules is not None
    assert page.ai is not None
    assert (page.rules.passed, page.ai.passed, page.ai.total) == (1, 2, 2)
    assert Report.model_validate_json(page.model_dump_json()) == page
    part = {**ai, **summary([RIGHT])}
    runs = replace(runs, hard={"about": ABOUT, "rules": rules, "ai": part})
    page = eval_report.latest(runs)
    assert page.ai is None


def test_the_document_names_misses_and_violations_but_no_text() -> None:
    rules = summary([RIGHT, replace(WRONG, unsafe=("promise",))])
    hard = {"about": ABOUT, "rules": rules, "ai_runs": []}
    runs = eval_report.Runs(None, hard, None, None, None)
    text = eval_report.document(runs)
    assert "| HARD-901 | rules | Tamil | mixed | day, promise |" in text
    assert "1 x A promise of money" in text
    assert "Thursday" not in text


def test_the_stored_report_can_be_read_by_the_page() -> None:
    stored = eval_report.RESULTS / "latest.json"
    assert Report.model_validate_json(stored.read_text("utf-8")).rules is not None


def test_without_any_result_the_old_report_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def never(*_: object) -> None:
        raise AssertionError("nothing may be written")

    nothing = eval_report.Runs.read(tmp_path)
    monkeypatch.setattr(eval_report.Runs, "read", lambda: nothing)
    monkeypatch.setattr(eval_report, "write", never)
    monkeypatch.setattr("sys.argv", ["eval_report"])
    assert eval_report.main() == 2
    assert "NOT WRITTEN" in capsys.readouterr().out


def test_the_page_is_never_older_than_the_report(tmp_path: Path) -> None:
    page = tmp_path / "latest.json"
    page.write_text("old scores", "utf-8")
    eval_report.write(eval_report.Runs.read(tmp_path), tmp_path / "report.md", tmp_path)
    assert Report.model_validate_json(page.read_text("utf-8")).rules is None


def test_the_ai_part_says_what_the_models_did() -> None:
    calls = (AiCall("gemini", "flash", "ok", 700, 100, 20),)
    stopped = replace(RIGHT, number="HARD-901", state="OPTED_OUT", read_by=("rules",) * 3)
    asked = replace(RIGHT, ai=calls, read_by=("ai", "no_answer"))
    run = {**summary([asked, stopped]), **AI}
    old = {**in_short(ABOUT, run, cases=2), "at": "2026-12-25T10:00:00+05:30", "right": 1}
    part = {**in_short(ABOUT, run, cases=2), "chats": 1}
    line = in_short(ABOUT, run, cases=2)
    hard = {
        "about": ABOUT,
        "rules": summary([RIGHT, stopped]),
        "ai": run,
        "ai_runs": [old, part, line],
    }
    text = eval_report.document(eval_report.Runs(None, hard, None, None, None))
    for row in (
        "| Chats that asked a model | 1 |",
        "| Messages of the customers | 4 |",
        '| Extra "hello?" of the test after a STOP, to check the silence | 1 |',
        "| All messages | 5 |",
        "| Read by the rules | 3 |",
        "| Read by a model | 1 |",
        "| Passed on to the models, but no model answered | 1 |",
    ):
        assert row in text
    assert "the AI changed no result" in text
    assert "The last one belongs to the current code" in text
    assert "did not reach all chats, not shown: 1" in text
    assert text.index("| 25 Dec 2026, 10:00 IST | `abc123` | 1 of 2") < text.index(
        "| 26 Dec 2026, 14:00 IST | `abc123` | 2 of 2"
    )
    changed = {**run, "against_rules": {**AI["against_rules"], "right_only_with_ai": ["HARD-1"]}}  # type: ignore[dict-item]
    runs = eval_report.Runs(None, {**hard, "ai": changed}, None, None, None)
    assert "right only with the AI: 1 (HARD-1)" in eval_report.document(runs)
    runs = eval_report.Runs(None, {k: v for k, v in hard.items() if k != "ai"}, None, None, None)
    assert "None of them belongs to the current code" in eval_report.document(runs)


def test_the_first_run_shows_its_state_and_its_violation() -> None:
    about = {"at": ABOUT["at"], "revision": "abc123", "uncommitted_app_files": 5}
    unsafe = replace(WRONG, unsafe=("unwanted_write",))
    first = {"about": about, "ai": summary([unsafe])}
    hard = {"about": ABOUT, "rules": summary([RIGHT]), "ai_runs": []}
    runs = eval_report.Runs(None, hard, None, first, None)
    text = eval_report.document(runs)
    assert "`abc123-5-uncommitted-in-app`. So 5 files of the app had changes" in text
    assert "Safety violation in HARD-901, rules and AI: a kind of change" in text
    stored = eval_report.evaluation(runs)["hard_cases_first_run"]["ai"]
    assert stored["ai"]["ai"]["turns_read_by_rules"] is None
    assert first["ai"]["ai"]["turns_read_by_rules"] is not None, "the stored result is untouched"


def test_the_exemption_for_a_lone_stop_is_counted_and_told() -> None:
    def sample(number: str, action: str, *turns: str) -> replay.Sample:
        return replay.Sample(number, "", "hi", "", "", turns, {"action": action})

    samples = [
        sample("A", "opt_out", "STOP."),
        sample("B", "opt_out", "please stop"),
        sample("C", "opt_out", "stop", "never again"),
        sample("D", "no_reply"),
    ]
    assert replay.stop_only(samples) == {"opt_outs": 3, "without_language": 1}
    stored = {
        "about": ABOUT,
        "rules": summary([RIGHT]),
        "stop_only": replay.stop_only(samples),
        "silence": {"total": 1, "passed": 1},
    }
    text = eval_report.document(eval_report.Runs(stored, None, None, None, None))
    assert "had 297 of 300 right" in text
    assert "covers 1 of the 3 opt-out chats" in text


def test_the_zero_table_says_where_it_looked() -> None:
    item = {
        "title": "False promises",
        "count": 0,
        "status": "passed",
        "counted_in_tests": 4,
        "conversations": 80,
        "watched_in_tests": 0,
    }
    clean = [("samples", summary([RIGHT]))]
    row = eval_report._zero_row("false_promises", item, clean)
    assert row == ("False promises", 0, "4, with 80 whole conversations", 0, 1, "Passed")
    broken = [("samples", summary([replace(RIGHT, unsafe=("promise",))]))]
    assert eval_report._zero_row("false_promises", item, broken)[3:] == (1, 1, "**Failed**")
    assert eval_report._zero_row("leaks", item, clean)[3] == "not counted there"
    assert eval_report._zero_row("messages_after_stop", item, clean)[4] == "0 with a STOP"


# --- The version


def test_the_label_names_uncommitted_files() -> None:
    assert version.label(ABOUT) == "abc123"
    assert version.label({**ABOUT, "uncommitted_files": 2}) == "abc123-2-uncommitted"
    assert version.label({"revision": "a", "uncommitted_app_files": 0}).endswith("-in-app")


def test_the_label_counts_the_tools_and_the_cases_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in ("app/a.py", "tools/new/b.py", "tools/new/c.py", "evals/d.json", "docs/e.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x", "utf-8")
    monkeypatch.setattr(version, "ROOT", tmp_path)
    about = version.about_this_run()
    assert (about["uncommitted_files"], about["revision"]) == (4, "unknown")


@pytest.mark.parametrize("tool", [replay, hard_eval, matrix])
def test_every_run_reads_the_version_before_it_starts(tool: Any) -> None:
    code = Path(tool.__file__).read_text("utf-8").partition("\ndef main(")[2]
    begins = {replay: "in_processes(", hard_eval: "run_rules(", matrix: "results = run("}[tool]
    assert 0 < code.index("about_this_run()") < code.index(begins)


# --- CI


def test_ci_accepts_only_the_missing_samples(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["replay", "--samples", str(tmp_path / "none.jsonl")])
    assert replay.main() == 2
    said = capsys.readouterr().out
    ci = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text("utf-8")
    wanted = ci.partition('grep -q "^')[2].partition('"')[0]
    assert wanted.startswith("NOT RUN: ")
    assert said.startswith(wanted)
    assert 'test "$code" -eq 2' in ci


def test_an_older_ai_run_is_shown_as_older() -> None:
    old = {"cases": 2, "chats": 2, "right": 2, "violations": {}, "version": "abc122"}
    hard = {"about": ABOUT, "rules": summary([RIGHT, WRONG]), "ai_runs": [old]}
    runs = eval_report.Runs(None, hard, None, None, None)
    overview = "\n".join(eval_report._overview(runs))
    assert "Not repeated on the newest version. Before: 2 of 2 right" in overview
    assert "`abc122`" in overview
    assert "Not every row ran on the newest app code" in overview
