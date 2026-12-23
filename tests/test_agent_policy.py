"""The decision rules on plain data. Dates: Monday 21 Dec 2026, 10:00 IST."""

from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from app.agent.policy import (
    Book,
    Draft,
    NewOffer,
    PendingOffer,
    Reply,
    ShowOutcome,
    Silence,
    Situation,
    Step,
    decide,
)
from app.agent.states import IllegalMove, State, check_move
from app.clock import IST
from app.core.rules import Reattempt, Slot
from app.language.types import DayWords, Language, Understood, Want

MONDAY = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
TOMORROW, PARSO = DayWords(offset=1), DayWords(offset=2)
YES = Understood(yes=True)


def offer(day: int = 22, slot: Slot = Slot.EVENING, **note: Any) -> PendingOffer:
    payload = Reattempt(date=date(2026, 12, day), slot=slot, **note)
    return PendingOffer(UUID(int=1), "digest", shown_turn=1, shown_at=MONDAY, payload=payload)


def chat(state: State = State.COLLECTING, **values: Any) -> Situation:
    if values.get("offer") is not None:
        state = State.AWAITING_CONFIRMATION
    return Situation(version=1, state=state, language=Language.HINGLISH, **values)


def step(situation: Situation, heard: Understood, *, turn: int = 2, now: datetime = MONDAY) -> Step:
    return decide(situation, heard, turn=turn, received=now, now=now)


def test_a_day_and_a_slot_make_an_exact_offer() -> None:
    said = step(chat(State.OPENED), Understood(day=TOMORROW, slot=Slot.EVENING))
    assert said == NewOffer("confirm_slot", Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING))


def test_a_missing_part_is_proposed_and_not_asked_for() -> None:
    day_only = step(chat(), Understood(day=TOMORROW))
    slot_only = step(chat(), Understood(slot=Slot.MORNING))
    assert day_only == NewOffer(
        "propose_slot", Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING)
    )
    assert slot_only == NewOffer(
        "propose_slot", Reattempt(date=date(2026, 12, 21), slot=Slot.MORNING)
    )


def test_only_a_plain_yes_to_a_shown_offer_books() -> None:
    pending = offer()
    assert step(chat(offer=pending), YES) == Book(pending)
    assert isinstance(step(chat(), YES), Reply), "a yes to nothing"
    assert isinstance(step(chat(State.OPENED), YES), Reply)
    assert not isinstance(step(chat(offer=pending), YES, turn=1), Book), "sent before the offer"
    waited = decide(
        chat(offer=pending), YES, turn=2, received=MONDAY - timedelta(seconds=1), now=MONDAY
    )
    assert isinstance(waited, Reply), "it stood in the queue while the offer was made"
    assert waited.about == pending.payload
    for more in (
        Understood(yes=True, unknown=True),
        Understood(yes=True, no=True),
        Understood(yes=True, abuse=True),
        Understood(yes=True, note="CALL BEFORE ARRIVAL"),
        Understood(yes=True, slot=Slot.MORNING),
        Understood(yes=True, day=PARSO),
        Understood(yes=True, want=Want.ADDRESS),
        Understood(slot=Slot.EVENING),
        Understood(thanks=True),
        Understood(empty=True),
    ):
        assert not isinstance(step(chat(offer=pending), more), Book), more


def test_a_yes_that_repeats_the_offer_is_a_yes() -> None:
    pending = offer()
    assert step(chat(offer=pending), Understood(yes=True, day=TOMORROW)) == Book(pending)
    heard = Understood(yes=True, day=TOMORROW, slot=Slot.EVENING)
    assert step(chat(offer=pending), heard) == Book(pending)


def test_every_new_detail_replaces_the_offer_and_keeps_the_rest() -> None:
    pending = offer(23, Slot.MORNING, note="CALL BEFORE ARRIVAL")
    said = step(chat(offer=pending), Understood(yes=True, slot=Slot.EVENING))
    assert said == NewOffer(
        "confirm_slot",
        Reattempt(date=date(2026, 12, 23), slot=Slot.EVENING, note="CALL BEFORE ARRIVAL"),
    )
    noted = step(chat(offer=offer()), Understood(note="HAND TO FAMILY AT HOME"))
    assert isinstance(noted, NewOffer)
    assert noted.payload.note == "HAND TO FAMILY AT HOME"


def test_no_withdraws_the_offer_but_remembers_it() -> None:
    said = step(chat(offer=offer()), Understood(no=True))
    assert isinstance(said, Reply)
    assert (said.template, said.state) == ("ask_change", State.COLLECTING)
    remembered = chat(draft=Draft(date(2026, 12, 22), Slot.EVENING))
    assert isinstance(step(remembered, YES), Reply), "a yes after no books nothing"
    assert step(remembered, Understood(slot=Slot.MORNING)) == NewOffer(
        "confirm_slot", Reattempt(date=date(2026, 12, 22), slot=Slot.MORNING)
    )


@pytest.mark.parametrize(
    ("heard", "template", "day"),
    [
        (Understood(day=DayWords(weekday=6)), "too_far", 24),  # Sunday is six days away
        (Understood(day=DayWords(offset=5)), "too_far", 24),
        (Understood(day=DayWords(beyond=True)), "too_far", 24),
        (Understood(day=DayWords(day=20, month=12)), "propose_slot", 22),
    ],
)
def test_an_impossible_day_gets_a_possible_offer(
    heard: Understood, template: str, day: int
) -> None:
    said = step(chat(), heard)
    assert isinstance(said, NewOffer)
    assert (said.template, said.payload.date) == (template, date(2026, 12, day))


def test_who_insists_on_an_impossible_day_gets_a_person() -> None:
    again = step(chat(offer=offer(24), last_question="too_far"), Understood(day=DayWords(offset=6)))
    assert isinstance(again, Reply)
    assert (again.state, again.reason) == (State.NEEDS_HUMAN, "too_far")


def test_a_slot_that_is_over_is_replaced() -> None:
    late = datetime(2026, 12, 21, 20, 0, tzinfo=IST)
    said = step(chat(), Understood(day=DayWords(offset=0), slot=Slot.EVENING), now=late)
    assert said == NewOffer("slot_over", Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING))


def test_unclear_twice_goes_to_the_desk_and_a_clear_request_brings_it_back() -> None:
    first = step(chat(), Understood(unknown=True))
    assert isinstance(first, Reply)
    assert (first.unclear, first.state) == (True, State.COLLECTING)
    second = step(chat(unclear_turns=1), Understood(unknown=True))
    assert isinstance(second, Reply)
    assert (second.state, second.reason) == (State.NEEDS_HUMAN, "unclear")
    back = step(chat(State.NEEDS_HUMAN, reason="unclear"), Understood(day=TOMORROW))
    assert isinstance(back, NewOffer)


@pytest.mark.parametrize("want", [Want.HUMAN, Want.ADDRESS, Want.PAY_ONLINE, Want.RETURN])
def test_requests_we_cannot_serve_yet_stay_with_the_desk(want: Want) -> None:
    said = step(chat(offer=offer()), Understood(want=want))
    assert isinstance(said, Reply)
    assert (said.state, said.reason) == (State.NEEDS_HUMAN, f"wants_{want}")
    waiting = chat(State.NEEDS_HUMAN, reason=f"wants_{want}")
    for heard in (YES, Understood(day=TOMORROW, slot=Slot.EVENING)):
        assert isinstance(step(waiting, heard), Reply), "no booking behind the desk's back"


def test_a_request_beats_abuse_and_abuse_ends_politely_once() -> None:
    assert isinstance(step(chat(), Understood(abuse=True, day=TOMORROW)), NewOffer)
    closed = step(chat(offer=offer()), Understood(abuse=True))
    assert isinstance(closed, Reply)
    assert closed.state is State.CLOSED
    assert isinstance(step(chat(State.CLOSED), Understood(abuse=True)), Silence)
    assert isinstance(step(chat(State.CLOSED), Understood(day=TOMORROW)), NewOffer)


def test_after_a_booking_nothing_can_book_again() -> None:
    booked = Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING)
    done = chat(State.RESOLVED, finished=True, booked=booked, case_open=False)
    for same in (YES, Understood(empty=True), Understood(day=TOMORROW, slot=Slot.EVENING)):
        assert isinstance(step(done, same), ShowOutcome)
    for change in (
        Understood(slot=Slot.MORNING),
        Understood(yes=True, day=PARSO),
        Understood(no=True),
        Understood(want=Want.RETURN),
    ):
        said = step(done, change)
        assert isinstance(said, Reply)
        assert (said.state, said.about) == (State.NEEDS_HUMAN, booked)


def test_a_closed_or_older_case_never_leads_to_an_offer() -> None:
    request = Understood(day=TOMORROW, slot=Slot.EVENING)
    for old in (
        chat(State.CLOSED, case_open=False),
        chat(State.RESOLVED, finished=True, superseded=True),
        chat(State.CLOSED, superseded=True),
    ):
        said = step(old, request)
        assert isinstance(said, Reply)
        assert (said.template, said.state) == ("already_handled", old.state)


def test_a_reply_cannot_enter_or_leave_a_write() -> None:
    for state in State:
        with pytest.raises(IllegalMove):
            check_move(state, State.WRITING)
        with pytest.raises(IllegalMove):
            check_move(State.OPTED_OUT, state)
        if state is not State.RESOLVED:
            with pytest.raises(IllegalMove):
                check_move(state, State.RESOLVED)
