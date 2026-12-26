"""The evaluation itself: a wrong chat must never be counted as right, and nothing is made up."""

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from app.clock import IST
from app.console.reports import Report
from app.core.rules import Slot
from app.language.texts import KEYS
from tools import eval_report, hard_cases, hard_eval
from tools.hard_cases import CATEGORIES, Address, Gold, HardCase, Offered, Other, Reattempt
from tools.play import AiCall, Played, Turn
from tools.score import ZERO_TOLERANCE, Result, broken_rules, distinct, summary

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
    assert (use["turns"], use["turns_read_by_rules"]) == (2, 1)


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
    store.write_text(json.dumps({"app_fingerprint": "f00", "results": stored}), "utf-8")
    assert hard_eval._same_code(store, "f00")
    assert not hard_eval._same_code(store, "f01")
    counted, first, waiting = hard_eval.ai_results(store)
    assert [each.number for each in counted] == ["B", "HARD-900"]
    assert (len(first), waiting) == (3, 1)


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
    "uncommitted_app_files": 0,
    "app_fingerprint": "f00",
}


def test_nothing_that_did_not_run_gets_a_number(tmp_path: Path) -> None:
    nothing = eval_report.Runs.read(tmp_path)
    text = eval_report.document(nothing)
    assert text.count(eval_report.NOT_RUN) >= 7
    assert eval_report.latest(nothing) is None
    assert eval_report.evaluation(nothing)["matrix"] is None


def test_the_page_shows_ai_only_for_the_same_chats() -> None:
    rules = summary([RIGHT, WRONG])
    ai = {**summary([RIGHT, RIGHT]), "not_asked": 0, "not_run": 0, "rules_on_the_same_chats": 1}
    runs = eval_report.Runs(None, {"about": ABOUT, "rules": rules, "ai": ai}, None, None, None)
    page = eval_report.latest(runs)
    assert page is not None
    assert page.rules is not None
    assert page.ai is not None
    assert (page.rules.passed, page.ai.passed, page.ai.total) == (1, 2, 2)
    assert Report.model_validate_json(page.model_dump_json()) == page
    part = {**ai, **summary([RIGHT])}
    runs = replace(runs, hard={"about": ABOUT, "rules": rules, "ai": part})
    page = eval_report.latest(runs)
    assert page is not None
    assert page.ai is None


def test_the_document_names_misses_and_violations_but_no_text() -> None:
    rules = summary([RIGHT, replace(WRONG, unsafe=("promise",))])
    runs = eval_report.Runs(None, {"about": ABOUT, "rules": rules}, None, None, None)
    text = eval_report.document(runs)
    assert "| HARD-901 | rules | Tamil | mixed | day, promise |" in text
    assert "1 x A promise of money" in text
    assert "Thursday" not in text


def test_the_stored_report_can_be_read_by_the_page() -> None:
    stored = eval_report.RESULTS / "latest.json"
    assert Report.model_validate_json(stored.read_text("utf-8")).rules is not None
