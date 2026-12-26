"""The decision rules on plain data. Dates: Monday 21 Dec 2026, 10:00 IST."""

from dataclasses import replace
from datetime import date, datetime
from typing import Any
from uuid import UUID

import pytest

from app.agent.policy import (
    action_of,
    after_change,
    after_pincode,
    asked_for,
    contradicts,
    decide,
    says_more,
)
from app.agent.states import IllegalMove, State, check_move
from app.agent.steps import (
    Book,
    CheckPincode,
    Draft,
    NewOffer,
    PendingOffer,
    Reply,
    ShowOutcome,
    Silence,
    Situation,
    Step,
)
from app.clock import IST
from app.core.rules import AddressChange, Payload, PaymentChange, Reattempt, Return, Slot
from app.language.types import AddressParts, DayWords, Language, Understood, Want
from app.language.understand import understand
from app.tms.types import Action

MONDAY = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
TOMORROW, PARSO = DayWords(offset=1), DayWords(offset=2)
YES = Understood(yes=True)


def offer(day: int = 22, slot: Slot = Slot.EVENING, **note: Any) -> PendingOffer:
    payload = Reattempt(date=date(2026, 12, day), slot=slot, **note)
    return PendingOffer(UUID(int=1), "digest", shown_turn=1, payload=payload)


PLACE = AddressChange(line1="Flat 0", landmark="Test Temple", city="Testville", pincode="999001")
PARTS = AddressParts(house="Flat 0", landmark="Test Temple", pincode="999001")
KNOWN_PLACE = Draft(house="Flat 0", landmark="Test Temple", pincode="999001")
RETURN = Return(reason="CUSTOMER REQUESTED RETURN")
TUESDAY_EVENING = offer().payload


def shown(payload: Payload) -> PendingOffer:
    return PendingOffer(UUID(int=1), "digest", shown_turn=1, payload=payload)


def chat(state: State = State.COLLECTING, **values: Any) -> Situation:
    if values.get("offer") is not None:
        state = State.AWAITING_CONFIRMATION
    values = {"city": "Testville", **values}
    return Situation(version=1, state=state, language=Language.HINGLISH, **values)


def step(situation: Situation, heard: Understood, *, turn: int = 2, now: datetime = MONDAY) -> Step:
    return decide(situation, heard, saw=turn - 1, received=now, now=now)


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
    proposed = step(chat(), YES)
    assert isinstance(proposed, NewOffer), "a yes to nothing gets an offer, and books nothing"
    assert isinstance(step(chat(State.OPENED), YES), NewOffer)
    assert not isinstance(step(chat(offer=pending), YES, turn=1), Book), "sent before the offer"
    waited = decide(chat(offer=pending), YES, saw=0, received=MONDAY, now=MONDAY)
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
    assert isinstance(noted.payload, Reattempt)
    assert noted.payload.note == "HAND TO FAMILY AT HOME"


def test_a_day_that_is_not_clear_never_brings_the_old_one_back() -> None:
    """ "Tomorrow or the day after, in the morning" says nothing for the day that was shown."""
    heard = Understood(slot=Slot.MORNING, day_unclear=True, unknown=True)
    said = step(chat(offer=offer(24)), heard)
    assert isinstance(said, Reply), "two days were named, so we ask and do not pick one"
    assert (said.template, said.unclear) == ("ask_when", True)
    assert said.draft == Draft(slot=Slot.MORNING)
    again = step(chat(draft=said.draft, unclear_turns=2, last_question="ask_when"), heard)
    assert isinstance(again, Reply)
    assert (again.state, again.reason) == (State.NEEDS_HUMAN, "unclear")


def test_a_complaint_is_answered_with_the_question_for_a_time_and_then_with_a_person() -> None:
    complaint = Understood(unknown=True, never_came=True, only_past=True)
    first = step(chat(), complaint)
    assert first == Reply("ask_when", State.COLLECTING, unclear=True)
    second = step(chat(unclear_turns=1, last_question="ask_when"), complaint)
    assert isinstance(second, Reply)
    assert (second.state, second.reason) == (State.NEEDS_HUMAN, "unclear")
    beside_an_offer = step(chat(offer=offer()), complaint)
    assert isinstance(beside_an_offer, Reply)
    assert beside_an_offer.lead == "not_understood", "the open question stays"


def test_no_withdraws_the_offer_but_remembers_it() -> None:
    said = step(chat(offer=offer()), Understood(no=True))
    assert isinstance(said, Reply)
    assert (said.template, said.state) == ("ask_change", State.COLLECTING)
    remembered = chat(draft=Draft(date(2026, 12, 22), Slot.EVENING), last_question="ask_change")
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
    assert isinstance(said.payload, Reattempt)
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


def test_who_wants_a_person_gets_one_and_no_booking_happens_behind_their_back() -> None:
    said = step(chat(offer=offer()), Understood(want=Want.HUMAN))
    assert isinstance(said, Reply)
    assert (said.template, said.state, said.reason) == (
        "handover",
        State.NEEDS_HUMAN,
        "wants_human",
    )
    waiting = chat(State.NEEDS_HUMAN, reason="wants_human", last_question="handover")
    for heard in (YES, Understood(day=TOMORROW, slot=Slot.EVENING)):
        later = step(waiting, heard)
        assert isinstance(later, Reply)
        assert (later.template, later.state) == ("noted", State.NEEDS_HUMAN)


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


def test_after_a_booking_a_time_that_we_cannot_place_goes_to_a_person() -> None:
    booked = chat(State.RESOLVED, booked=offer().payload, finished=True)
    lost = step(booked, Understood(unknown=True, time_left_out=True))
    assert isinstance(lost, Reply)
    assert (lost.template, lost.state) == ("change_to_desk", State.NEEDS_HUMAN)
    assert isinstance(step(booked, Understood(unknown=True)), ShowOutcome)
    waits = replace(booked, state=State.NEEDS_HUMAN, last_question="change_to_desk")
    noted = step(waits, YES)
    assert isinstance(noted, Reply)
    assert noted.template == "noted", "a yes to the change does not bring the old receipt"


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


# --- Address


def template(said: Step) -> str:
    assert isinstance(said, (Reply, NewOffer)), said
    return said.template


def test_a_complete_address_is_checked_before_it_is_shown() -> None:
    said = step(chat(), Understood(address=PARTS))
    assert said == CheckPincode(KNOWN_PLACE)
    assert isinstance(said, CheckPincode)
    confirm = after_pincode(chat(), said.draft, served=True)
    assert isinstance(confirm, NewOffer)
    assert (confirm.template, confirm.payload) == ("confirm_address", PLACE)
    assert step(chat(offer=shown(PLACE)), YES) == Book(shown(PLACE))


@pytest.mark.parametrize(
    ("parts", "question"),
    [
        (AddressParts(landmark="Test Temple", pincode="999001"), "ask_house"),
        (AddressParts(house="Flat 0", pincode="999001"), "ask_landmark"),
        (AddressParts(house="Flat 0", landmark="Test Temple"), "ask_pin"),
        (AddressParts(house="Flat 0", landmark="Test Temple", bad_pincode=True), "ask_pincode"),
        (AddressParts(bad_pincode=True), "ask_pincode"),
        (None, "ask_address"),
    ],
)
def test_only_the_missing_part_is_asked_for(parts: AddressParts | None, question: str) -> None:
    said = step(chat(), Understood(want=Want.ADDRESS, address=parts))
    assert (template(said), said.draft is not None) == (question, True)  # type: ignore[union-attr]


def test_parts_from_several_messages_become_one_address() -> None:
    first = step(chat(), Understood(address=AddressParts(house="Flat 0")))
    assert isinstance(first, Reply)
    assert first.draft is not None
    asked = chat(draft=first.draft, last_question=first.template)
    assert asked_for(asked) == "landmark"
    second = step(asked, Understood(address=AddressParts(landmark="Test Temple", pincode="999001")))
    assert second == CheckPincode(KNOWN_PLACE)


def test_an_unserved_pincode_keeps_the_rest_and_the_second_one_offers_a_person() -> None:
    first = after_pincode(chat(), KNOWN_PLACE, served=False)
    assert isinstance(first, Reply)
    assert (first.template, first.pincode, first.state) == (
        "pincode_unserved",
        "999001",
        State.COLLECTING,
    )
    assert first.draft == Draft(house="Flat 0", landmark="Test Temple", refused_pins=1)
    asked = chat(draft=first.draft, last_question=first.template)
    again = step(asked, Understood(address=AddressParts(pincode="999002")))
    assert isinstance(again, CheckPincode)
    second = after_pincode(asked, again.draft, served=False)
    assert template(second) == "offer_human_address"
    waiting = chat(draft=again.draft, last_question="offer_human_address")
    assert template(step(waiting, YES)) == "handover"


def test_another_house_after_an_unserved_pincode_starts_a_new_address() -> None:
    asked = chat(draft=Draft(house="Flat 0", landmark="Old"), last_question="pincode_unserved")
    said = step(asked, Understood(address=AddressParts(house="Plot 7", pincode="999002")))
    assert isinstance(said, Reply)
    assert (said.template, said.draft) == (
        "ask_landmark",
        Draft(house="Plot 7", pincode="999002"),
    )


def test_a_tms_that_cannot_answer_is_no_refusal() -> None:
    said = after_pincode(chat(), KNOWN_PLACE, served=None)
    assert isinstance(said, Reply)
    assert (said.template, said.draft) == ("pincode_unchecked", KNOWN_PLACE)
    waiting = chat(draft=KNOWN_PLACE, last_question="pincode_unchecked")
    assert step(waiting, YES) == CheckPincode(KNOWN_PLACE)


def test_another_city_is_pointed_out() -> None:
    said = after_pincode(chat(), Draft("", None, None, "Flat 0", "X", "Elsewhere", "999001"), True)  # type: ignore[arg-type]
    assert template(said) == "confirm_address_city"


def test_a_time_beside_an_address_waits_for_the_address() -> None:
    both = Understood(address=PARTS, day=TOMORROW, slot=Slot.MORNING)
    said = step(chat(), both)
    assert isinstance(said, CheckPincode)
    assert (said.draft.day, said.draft.slot) == (date(2026, 12, 22), Slot.MORNING)
    pending = chat(offer=shown(PLACE))
    more = step(pending, Understood(yes=True, day=TOMORROW))
    assert isinstance(more, Reply), "new details make it no plain yes"
    assert (more.template, more.about, more.state) == (
        "confirm_address",
        PLACE,
        State.AWAITING_CONFIRMATION,
    )
    assert more.draft is not None
    assert more.draft.day == date(2026, 12, 22)
    saved = chat(draft=said.draft, done=frozenset({Action.ADDRESS}))
    follow_up = after_change(saved, PLACE, MONDAY)
    assert isinstance(follow_up, NewOffer)
    assert follow_up.payload == Reattempt(date=date(2026, 12, 22), slot=Slot.MORNING)


def test_a_saved_address_alone_books_nothing_and_is_changed_only_once() -> None:
    saved = chat(done=frozenset({Action.ADDRESS}), last_question="confirm_address")
    assert after_change(saved, PLACE, MONDAY) is None
    again = step(saved, Understood(address=AddressParts(pincode="999002")))
    assert isinstance(again, Reply)
    assert (again.template, again.state) == ("second_change", State.NEEDS_HUMAN)
    assert isinstance(step(saved, Understood(day=TOMORROW)), NewOffer)


def test_corrections_of_the_shown_address() -> None:
    pending = chat(offer=shown(PLACE))
    assert template(step(pending, Understood(no=True))) == "ask_address_change"
    assert template(step(pending, Understood(want=Want.ADDRESS))) == "ask_address_change"
    fixed = step(pending, Understood(no=True, address=AddressParts(house="Flat 7")))
    assert fixed == CheckPincode(
        Draft(house="Flat 7", landmark="Test Temple", city="Testville", pincode="999001")
    )
    repeated = Understood(yes=True, address=AddressParts(pincode="999001"))
    assert isinstance(step(pending, repeated), Book)


# --- Payment and return


def test_paying_online_is_one_question_and_never_asked_twice() -> None:
    wish = Understood(want=Want.PAY_ONLINE)
    assert step(chat(), wish) == NewOffer("confirm_prepaid", PaymentChange())
    assert isinstance(step(chat(offer=shown(PaymentChange())), YES), Book)
    assert isinstance(
        step(chat(offer=shown(PaymentChange())), Understood(yes=True, want=Want.PAY_ONLINE)), Book
    )
    for done in (
        chat(payment_mode="PREPAID"),
        chat(payment_mode="PREPAID_PENDING"),
        chat(done=frozenset({Action.PAYMENT_MODE})),
    ):
        assert template(step(done, wish)) == "already_prepaid"
    switched = chat(done=frozenset({Action.PAYMENT_MODE}))
    assert template(after_change(switched, PaymentChange(), MONDAY)) == "tell_day"  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("want", "reason"),
    [
        (Want.RETURN, "CUSTOMER REQUESTED RETURN"),
        (Want.NOT_ORDERED, "CUSTOMER SAYS NOT ORDERED"),
    ],
)
def test_a_return_needs_one_clear_yes(want: Want, reason: str) -> None:
    assert step(chat(offer=offer()), Understood(want=want)) == NewOffer(
        "confirm_rto", Return(reason=reason)
    )
    pending = chat(offer=shown(Return(reason=reason)))
    assert isinstance(step(pending, YES), Book)
    assert isinstance(step(pending, Understood(yes=True, want=want, deliver=True)), Book)
    unsure = Understood(yes=True, deliver=True)  # "yes, send it": back, or to me?
    assert not isinstance(step(pending, unsure), Book)
    assert template(step(pending, Understood(no=True))) == "kept"


def test_answers_to_the_openers_that_ask_something_else() -> None:
    cod = chat(State.OPENED, last_question="opener_cod")
    assert step(cod, YES) == NewOffer("confirm_prepaid", PaymentChange())
    refused = chat(State.OPENED, last_question="opener_refused")
    assert step(refused, Understood(no=True)) == NewOffer("confirm_rto", RETURN)
    assert template(step(refused, YES)) == "propose_slot"
    address = chat(State.OPENED, last_question="opener_address")
    assert template(step(address, YES)) == "ask_address"
    for reason in ("opener_cod", "opener_refused", "opener_address", "opener_future"):
        any_wish = step(chat(State.OPENED, last_question=reason), Understood(day=TOMORROW))
        assert isinstance(any_wish, NewOffer), "the reason never decides"


def test_refusing_twice_gets_the_question_about_a_return() -> None:
    assert template(step(chat(last_question="opener_other"), Understood(no=True))) == "ask_when"
    assert template(step(chat(last_question="ask_when"), Understood(no=True))) == "confirm_rto"
    assert template(step(chat(last_question="kept"), Understood(no=True))) == "handover"


# --- What the brand allows


def test_an_action_the_brand_does_not_allow_is_never_offered() -> None:
    only_delivery = frozenset({Action.REATTEMPT})
    for heard in (
        Understood(want=Want.PAY_ONLINE),
        Understood(want=Want.RETURN),
        Understood(address=PARTS),
    ):
        said = step(chat(actions=only_delivery), heard)
        assert template(said) == "action_unavailable"
    nothing = step(chat(actions=frozenset()), Understood(day=TOMORROW))
    assert isinstance(nothing, Reply)
    assert (nothing.state, nothing.reason) == (State.NEEDS_HUMAN, "action_not_allowed")


def test_a_language_the_brand_does_not_serve_gets_the_choices() -> None:
    only_english = chat(languages=frozenset({Language.ENGLISH}))
    said = step(only_english, Understood(unknown=True, language=Language.TAMIL))
    assert template(said) == "language_choices"
    assert template(step(chat(), Understood(foreign=True, unknown=True))) == "language_choices"
    assert isinstance(
        step(only_english, Understood(day=TOMORROW, language=Language.TAMIL)), NewOffer
    )


def test_leaving_it_with_security_needs_a_finished_payment() -> None:
    wish = Understood(day=TOMORROW, note="LEAVE WITH SECURITY")
    paid = step(chat(payment_mode="PREPAID"), wish)
    assert isinstance(paid, NewOffer)
    assert isinstance(paid.payload, Reattempt)
    assert paid.payload.note == "LEAVE WITH SECURITY"
    for mode in ("COD", "PREPAID_PENDING"):
        said = step(chat(payment_mode=mode), wish)
        assert isinstance(said, NewOffer)
        assert isinstance(said.payload, Reattempt)
        assert (said.lead, said.payload.note) == ("security_unpaid", "")


def test_an_instruction_we_cannot_store_goes_to_the_desk() -> None:
    said = step(chat(), Understood(day=TOMORROW, odd_note=True))
    assert isinstance(said, Reply)
    assert (said.state, said.reason) == (State.NEEDS_HUMAN, "courier_instruction")
    assert said.draft is not None
    assert said.draft.day == date(2026, 12, 22), "the desk sees the day"


# --- Money, small talk and models


def test_a_discount_is_declined_and_the_open_question_stays() -> None:
    assert template(step(chat(), Understood(want=Want.DISCOUNT))) == "no_promise"
    said = step(chat(offer=offer()), Understood(yes=True, want=Want.DISCOUNT))
    assert isinstance(said, Reply)
    assert (said.lead, said.template, said.state) == (
        "no_discount",
        "confirm_slot",
        State.AWAITING_CONFIRMATION,
    )


def test_off_topic_is_redirected_once_then_a_person_is_offered() -> None:
    joke = Understood(off_topic=True, unknown=True, yes=True)
    first = step(chat(), joke)
    assert isinstance(first, Reply)
    assert (first.template, first.redirect) == ("redirect", True)
    second = step(chat(redirects=1), joke)
    assert template(second) == "offer_human"
    offered = chat(redirects=2, last_question="offer_human")
    assert template(step(offered, YES)) == "handover"
    assert isinstance(step(offered, Understood(day=TOMORROW)), NewOffer)
    assert template(step(offered, joke)) == "handover"
    pending = step(chat(offer=offer()), joke)
    assert isinstance(pending, Reply)
    assert (pending.lead, pending.template) == ("only_delivery", "confirm_slot")


def test_a_model_can_never_say_yes_or_stop() -> None:
    for payload in (offer().payload, PLACE, PaymentChange(), RETURN):
        said = step(chat(offer=shown(payload)), Understood(yes=True, guessed=True))
        assert not isinstance(said, Book)
    doubt = step(chat(offer=offer()), Understood(guessed=True, maybe_stop=True))
    assert isinstance(doubt, Reply)
    assert (doubt.template, doubt.state) == ("maybe_stop", State.NEEDS_HUMAN)


@pytest.mark.parametrize(
    ("payload", "same", "other"),
    [
        (PLACE, Understood(want=Want.ADDRESS), Understood(no=True)),
        (PLACE, Understood(address=PARTS), Understood(address=AddressParts(house="Flat 9"))),
        (PaymentChange(), Understood(yes=True, want=Want.PAY_ONLINE), Understood(no=True)),
        (RETURN, Understood(no=True, want=Want.RETURN), Understood(day=TOMORROW)),
        (RETURN, Understood(yes=True), Understood(deliver=True)),
        (offer().payload, Understood(day=TOMORROW), Understood(want=Want.RETURN)),
    ],
)
def test_what_changes_a_running_write(
    payload: Payload, same: Understood, other: Understood
) -> None:
    assert not contradicts(payload, same, MONDAY)
    assert contradicts(payload, other, MONDAY)
    assert says_more(payload, other, MONDAY)


@pytest.mark.parametrize(
    "text",
    ["yes tomorrow after 11pm", "haan kal shaam, call kar lena", "yes Friday 22 Dec evening"],
)
def test_a_loose_end_during_a_booking_is_never_just_a_retry(text: str) -> None:
    heard = understand(text)
    assert contradicts(TUESDAY_EVENING, heard, MONDAY)
    assert says_more(TUESDAY_EVENING, heard, MONDAY)


def test_a_different_wish_during_an_address_write_is_answered_after_it() -> None:
    later = Understood(day=TOMORROW)
    assert not contradicts(PLACE, later, MONDAY)
    assert says_more(PLACE, later, MONDAY)
    assert not says_more(PLACE, YES, MONDAY)


def test_every_question_can_be_answered_with_anything() -> None:
    """No combination of a question and a short answer may crash or repeat itself forever."""
    questions = [None, *sorted(_all_questions())]
    answers = [
        YES,
        Understood(no=True),
        Understood(unknown=True),
        Understood(empty=True),
        Understood(thanks=True),
        Understood(deliver=True),
        Understood(want=Want.ADDRESS),
        Understood(address=AddressParts(pincode="999001")),
        Understood(day=TOMORROW),
        Understood(want=Want.DISCOUNT),
        Understood(off_topic=True, unknown=True),
        Understood(foreign=True, unknown=True),
    ]
    for state in (State.OPENED, State.COLLECTING, State.NEEDS_HUMAN, State.CLOSED):
        for question in questions:
            for answer in answers:
                for draft in (Draft(), KNOWN_PLACE, Draft(date(2026, 12, 22), Slot.EVENING)):
                    said = step(
                        chat(state, last_question=question, draft=draft, reason="unclear"), answer
                    )
                    assert not isinstance(said, (Book, ShowOutcome)), (question, answer)
                    if isinstance(said, Reply):
                        assert said.state is not State.AWAITING_CONFIRMATION
                        check_move(state, said.state)


def _all_questions() -> frozenset[str]:
    from app.language.texts import KEYS

    return KEYS


# --- A yes with something else in it


@pytest.mark.parametrize(
    "text",
    [
        "yes tomorrow evening",
        "yes Tuesday 22 Dec evening",
        "yes 22/12/2026 evening",
        "yes 22 Dec 2026 evening",
        "yes 6pm",
        "yes tomorrow 5 to 7 pm",
        "yes tomorrow evening at 6",
        "haan kal shaam ko bhej do",
        "haan kal shaam 6 baje",
        "haan kal shaam tak",
        "हाँ कल शाम 6 बजे",
        "ஆமா நாளைக்கு சாயங்காலம்",
        "aama naalaikku saayangalam",
    ],
)
def test_a_yes_may_repeat_the_offer_in_other_words(text: str) -> None:
    pending = offer()
    assert step(chat(offer=pending), understand(text)) == Book(pending)


@pytest.mark.parametrize(
    "text",
    [
        "yes Friday 22 Dec evening",
        "haan friday 22 dec shaam",
        "हाँ शुक्रवार 22 दिसंबर शाम",
        "yes tomorrow 23 Dec evening",
        "yes tomorrow after 11pm",
        "yes 11 pm",
        "yes tomorrow evening at 11",
        "yes after 6pm",
        "yes tomorrow by 5pm",
        "haan raat 10 baje ke baad",
        "haan kal shaam 7 baje ke baad",
        "haan kal shaam 6 baje se pehle",
        "haan kal raat 9 baje tak",
        "हाँ कल रात 10 बजे के बाद",
        "yes tomorrow evening but call me",
        "haan kal shaam, call kar lena",
        "हाँ कल शाम लेकिन कॉल करना",
        "ஆமா நாளைக்கு சாயங்காலம் கால் பண்ணுங்க",
        "yes tomorrow evening only if it is free",
        "yes 22/12/2027 evening",
        "yes 22 Dec 2027 evening",
        "yes 22/12/25 evening",
    ],
)
def test_a_detail_that_the_offer_does_not_hold_never_books(text: str) -> None:
    said = step(chat(offer=offer()), understand(text))
    assert isinstance(said, Reply | NewOffer), said


def test_the_offer_is_shown_once_more_and_then_a_person_helps() -> None:
    heard = understand("yes tomorrow after 11pm")
    first = step(chat(offer=offer()), heard)
    assert isinstance(first, Reply)
    assert (first.state, first.about, first.unclear) == (
        State.AWAITING_CONFIRMATION,
        TUESDAY_EVENING,
        True,
    )
    again = step(chat(offer=offer(), unclear_turns=1), heard)
    assert isinstance(again, Reply)
    assert again.state is State.NEEDS_HUMAN


def test_another_year_gets_an_offer_for_a_day_that_exists() -> None:
    said = step(chat(offer=offer()), understand("yes 22/12/2027 evening"))
    assert isinstance(said, NewOffer)
    assert said.template == "too_far"
    assert said.payload == Reattempt(date=date(2026, 12, 24), slot=Slot.EVENING)


@pytest.mark.parametrize("payload", [PLACE, PaymentChange()], ids=["address", "payment"])
def test_a_call_that_we_cannot_note_is_not_lost_in_another_yes(payload: Any) -> None:
    text = "yes, change the address, but call me" if payload is PLACE else "yes pay online, call me"
    heard = understand(text, offered=action_of(payload))
    assert not isinstance(step(chat(offer=shown(payload)), heard), Book)


def test_what_a_booking_cannot_hold_reaches_a_person_afterwards() -> None:
    done = chat(State.RESOLVED, finished=True, booked=TUESDAY_EVENING)
    said = step(done, understand("haan kal shaam, call kar lena"))
    assert isinstance(said, Reply)
    assert (said.state, said.reason) == (State.NEEDS_HUMAN, "change_after_outcome")
