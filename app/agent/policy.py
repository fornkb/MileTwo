"""Choose the next step of a chat. Plain rules on plain data: no database, no network, no clock.

The order of the checks is the policy. STOP and human ownership are handled before this.
Only `Book` can lead to a write, and only for the offer that is on the customer's screen.
A model's reading of a message (`heard.guessed`) goes through the same rules and can never
be a yes.
"""

from dataclasses import replace
from datetime import date, datetime

from app.agent.states import State
from app.agent.steps import (
    Book,
    CheckPincode,
    Draft,
    NewOffer,
    Reply,
    ShowOutcome,
    Silence,
    Situation,
    Step,
    known_details,
)
from app.core.rules import SECURITY_NOTE, AddressChange, Payload, PaymentChange, Reattempt, Return
from app.language.address import Asked, city_name
from app.language.dates import Fit, make_offer, names_day, resolve_day
from app.language.types import AddressParts, Language, Understood, Want
from app.tms.types import Action

# The desk was asked only because the chat got stuck. A clear request may still continue it.
PAUSED_REASON = "paused"
_AI_MAY_RESUME = frozenset({"unclear", "no_reply", "too_far", "off_topic", PAUSED_REASON})
_FIT_TEMPLATE = {Fit.SUNDAY: "sunday", Fit.TOO_FAR: "too_far", Fit.SLOT_OVER: "slot_over"}
RETURN_WISHES = {
    Want.RETURN: "CUSTOMER REQUESTED RETURN",
    Want.NOT_ORDERED: "CUSTOMER SAYS NOT ORDERED",
}
_SAME_WISH: dict[type[Payload], frozenset[Want]] = {
    Return: frozenset(RETURN_WISHES),
    AddressChange: frozenset({Want.ADDRESS}),
    PaymentChange: frozenset({Want.PAY_ONLINE}),
}
_ACTION_OF: dict[type[Payload], Action] = {
    Reattempt: Action.REATTEMPT,
    Return: Action.RTO,
    AddressChange: Action.ADDRESS,
    PaymentChange: Action.PAYMENT_MODE,
}
# What our last question asked for, so that a bare "SBI Bank" can be a landmark.
_ASKED: dict[str, Asked] = {
    "opener_address": "all",
    "ask_address": "all",
    "ask_address_change": "all",
    "address_refused": "all",
    "pincode_unserved": "all",
    "offer_human_address": "all",
    "ask_house": "house",
    "ask_landmark": "landmark",
    "ask_pin": "pincode",
    "ask_pincode": "pincode",
    "pincode_unchecked": "pincode",
}
ADDRESS_QUESTIONS = frozenset(_ASKED) | {"confirm_address", "confirm_address_city"}
"""After these a message may hold an address, so no model ever sees it."""
_ONE_PART = frozenset({"ask_house", "ask_landmark", "ask_pin", "ask_pincode"})
_REPEATABLE = _ONE_PART | {
    "ask_address",
    "ask_address_change",
    "address_refused",
    "pincode_unchecked",
}
_ASKS_WHAT_IS_WRONG = frozenset({"ask_address_change", "address_refused"})
_SHOWS_ADDRESS = frozenset({"confirm_address", "confirm_address_city"})
_NEEDS_ANOTHER_PLACE = frozenset({"pincode_unserved", "offer_human_address", "address_refused"})
_OFFERS_A_PERSON = frozenset({"offer_human", "offer_human_address", "action_unavailable"})
_DESK_KNOWS = frozenset({"handover", "noted", "maybe_stop", "change_to_desk", "second_change"})
_NOT_NOW = frozenset({"ask_when", "no_promise", "not_changed_yet"})
_MAX_REFUSED_PINS = 2
_MAX_ASKED_FOR_DAY = 2  # the third time in a row a person takes it


def action_of(payload: Payload) -> Action:
    return _ACTION_OF[type(payload)]


def asked_for(chat: Situation) -> Asked | None:
    """Which address part a bare answer would be."""
    if chat.offer is not None or Action.ADDRESS in chat.done:
        return None
    return asked_by(chat.last_question)


def asked_by(question: str | None) -> Asked | None:
    return _ASKED.get(question or "")


def decide(
    chat: Situation, heard: Understood, *, saw: int, received: datetime, now: datetime
) -> Step:
    """The first match wins.

    `saw` is the last turn whose answer the customer can have read before writing this.
    `received` fixes what "tomorrow" meant, and `now` what is still valid.
    """
    if chat.superseded:
        return Reply("already_handled", chat.state, chat.reason)
    if heard.maybe_stop:
        return _maybe_stop(chat, heard, received)
    if chat.finished:
        return _after_outcome(chat, heard, received)
    if chat.state is State.NEEDS_HUMAN and not _resumes(chat, heard):
        told = chat.last_question in _DESK_KNOWS
        return Reply("noted" if told else "handover", State.NEEDS_HUMAN, chat.reason)
    if not chat.case_open:
        ended = chat.state is State.CLOSED
        return Reply(
            "already_handled", State.CLOSED if ended else State.NEEDS_HUMAN, "case_not_open"
        )
    if heard.empty:
        return _ask_again(chat)
    wants_help = heard.plain_yes and chat.offer is None and chat.last_question in _OFFERS_A_PERSON
    if heard.want is Want.HUMAN or wants_help:
        return _to_desk(chat, heard, received, "wants_human")
    if heard.odd_note:
        return _to_desk(chat, heard, received, "courier_instruction")
    if chat.offer is not None and _agrees(chat.offer.payload, heard, received):
        if chat.offer.shown_turn > saw:
            return _ask_again(chat)  # two quick messages: this yes was sent before the offer
        if _not_allowed(chat, heard):
            return _unclear(chat, heard)
        return Book(chat.offer)
    if chat.offer is not None and _agrees(chat.offer.payload, _without_extras(heard), received):
        return _unclear(chat, heard)  # "yes, tomorrow after 11 pm", "yes, Friday 22 Dec"
    if _pays_online_and_more(chat, heard):
        return _prepaid(chat, draft=with_details(chat, heard, received))
    if heard.address is not None or heard.want is Want.ADDRESS:
        return _address(chat, heard, received, now)
    if heard.names_time or (heard.note and heard.want is None) or _doubtful_no(chat, heard):
        return _time_named(chat, heard, received, now)
    if chat.offer is not None and heard.want in _SAME_WISH.get(type(chat.offer.payload), ()):
        return _unclear(chat, heard)  # they repeat what we offer. Without a limit, so would we
    if heard.want is Want.PAY_ONLINE:
        return _prepaid(chat)
    if heard.want in RETURN_WISHES:
        return _return(chat, heard.want)
    if heard.want is Want.DISCOUNT:
        return _with_lead(chat, "no_discount", "no_promise")
    if heard.no and (chat.offer is not None or not heard.abuse):
        return _plain_no(chat, heard, received, now)
    unsure = heard.unknown or heard.off_topic
    if heard.deliver and not unsure:
        return _delivery_wanted(chat, heard, received, now)
    if heard.yes and chat.offer is None and not unsure:
        return _yes_to_a_question(chat, heard, received, now)
    if heard.abuse and not heard.yes:
        if chat.state is State.CLOSED:
            return Silence()  # we already said goodbye
        return Reply("close_politely", State.CLOSED)
    if heard.thanks and not unsure:
        if chat.state is State.CLOSED:
            return Reply("thanks", State.CLOSED)
        return _ask_again(chat)
    if heard.off_topic:
        return _off_topic(chat)
    if (
        heard.only_past
        and chat.offer is None
        and asked_for(chat) is None
        and not chat.unclear_turns
    ):
        # A complaint is understood well enough. The next one in a row goes to a person.
        return Reply("ask_when", State.COLLECTING, unclear=True)
    return _unclear(chat, heard)


def offer_of(chat: Situation, payload: Payload) -> NewOffer:
    """The question that asks for a yes to exactly this payload."""
    return NewOffer(_question(chat, payload), payload)


def reoffer(chat: Situation, expired: Reattempt, now: datetime) -> NewOffer:
    """The confirmed time passed while we were talking. Offer the next one, never book it."""
    offer = make_offer(expired.date, expired.slot, now)
    payload = expired.model_copy(update={"date": offer.date, "slot": offer.slot})
    return NewOffer("slot_over", payload)


def after_pincode(chat: Situation, checked: Draft, served: bool | None) -> Reply | NewOffer:
    """`served` is None when the TMS could not tell. That must never sound like a no."""
    pincode = checked.pincode or ""
    if served is None:
        return Reply("pincode_unchecked", State.COLLECTING, draft=checked)
    if not served:
        refused = checked.refused_pins + 1
        rest = replace(checked, pincode=None, refused_pins=refused)
        if refused >= _MAX_REFUSED_PINS:
            return Reply("offer_human_address", State.COLLECTING, draft=rest)
        return Reply("pincode_unserved", State.COLLECTING, draft=rest, pincode=pincode)
    city = checked.city
    if city is None or (chat.city is not None and _same_city(city, chat.city)):
        city = chat.city  # as the TMS spells it
    if city is None:
        return Reply("handover", State.NEEDS_HUMAN, "city_unknown", draft=checked)
    payload = AddressChange(
        line1=checked.house or "", landmark=checked.landmark or "", city=city, pincode=pincode
    )
    return NewOffer(_question(chat, payload), payload, draft=checked)


def after_change(
    chat: Situation, changed: Payload, now: datetime
) -> Reply | NewOffer | CheckPincode | None:
    """A new address or payment mode books no delivery (E6, E7). Ask for that separately."""
    if chat.finished or not chat.case_open or chat.state is not State.COLLECTING:
        return None
    place = _place_first(chat, chat.draft)
    if place is not None:
        return place
    if chat.draft.names_time and Action.REATTEMPT in chat.actions:
        step = _offer(chat, Understood(), now, now)
        return step if isinstance(step, NewOffer) else None
    if isinstance(changed, PaymentChange):
        return Reply("tell_day", State.COLLECTING)
    return None  # the text about the new address already says this


def contradicts(payload: Payload, heard: Understood, received: datetime) -> bool:
    """The message may want something else than this write.

    In doubt the answer is yes. Then we ask again, which is better than a booking that was
    refused. "Tomorrow evening, not morning" repeats a booking for tomorrow evening.
    """
    if heard.maybe_stop or heard.condition:
        return True
    same_wish = heard.want in _SAME_WISH.get(type(payload), ())
    other_wish = heard.want not in (None, Want.DISCOUNT) and not same_wish
    if isinstance(payload, Reattempt):
        same_time = _same_time(payload, heard, received)
        repeated = same_time and heard.day is not None and heard.slot is not None
        other_note = heard.note is not None and heard.note != payload.note
        refused = (heard.no and not repeated) or heard.day_unclear
        return not same_time or other_note or other_wish or refused or heard.address is not None
    if isinstance(payload, Return):
        wants_it = heard.names_time or heard.deliver or heard.note or heard.address is not None
        wants_it = wants_it or heard.day_unclear or heard.time_left_out
        return bool(wants_it or other_wish or (heard.no and not same_wish))
    if heard.no or heard.want in RETURN_WISHES:
        return True
    return isinstance(payload, AddressChange) and not _same_place(payload, heard.address)


def says_more(payload: Payload, heard: Understood, received: datetime) -> bool:
    """Is there more in it than a yes, a nudge or a retry of the message behind this write?"""
    if contradicts(payload, heard, received):
        return True
    other_wish = heard.want is not None and heard.want not in _SAME_WISH.get(type(payload), ())
    place = heard.address is not None and not isinstance(payload, AddressChange)
    return heard.names_time or heard.note is not None or heard.odd_note or other_wish or place


_HINDI = frozenset({Language.HINDI, Language.HINGLISH})


def ends_offer(payload: Payload, heard: Understood, received: datetime) -> bool:
    """After this message nobody may use the offer any more, whatever the customer says next."""
    return (
        contradicts(payload, heard, received)
        or heard.odd_note
        or (heard.reserved and heard.unknown)  # "yes, but" and then words we cannot place
    )


def only_refuses(payload: Payload, heard: Understood) -> bool:
    """A no that asks for nothing else instead. A doubtful STOP is one too."""
    same_wish = heard.want in _SAME_WISH.get(type(payload), ())
    instead = (
        *(heard.names_time, heard.deliver, heard.note, heard.odd_note, heard.address),
        *(heard.condition, heard.reserved, heard.want is not None and not same_wish),
    )
    return heard.maybe_stop or (heard.no and not any(instead))


def with_details(chat: Situation, heard: Understood, received: datetime) -> Draft:
    """What we know, with everything this message adds to it."""
    known = _with_time(known_details(chat), heard, received)
    return known if heard.address is None else _with_place(chat, known, heard.address)


# --- Agreement


def _agrees(payload: Payload, heard: Understood, received: datetime) -> bool:
    """A yes that changes nothing.

    "Yes, tomorrow evening" is still a yes when that is exactly what we offered. "Yes, send it"
    is no yes to a return, because it can also mean that they want the parcel.
    """
    if isinstance(payload, Reattempt):
        rest = replace(heard, day=None, slot=None)
        return rest.plain_yes and _same_time(payload, heard, received)
    if heard.want in _SAME_WISH[type(payload)]:
        heard = replace(heard, want=None, deliver=False)
    if isinstance(payload, AddressChange) and heard.address is not None:
        if not _same_place(payload, heard.address):
            return False
        heard = replace(heard, address=None)
    return heard.plain_yes and not (isinstance(payload, Return) and heard.deliver)


def _without_extras(heard: Understood) -> Understood:
    """The yes that would be left if we dropped what our offer does not say. We never do."""
    return replace(heard, condition=False, other_days=())


def _same_time(payload: Reattempt, heard: Understood, received: datetime) -> bool:
    """True also when no time is named at all."""
    same_day = heard.day is None or resolve_day(heard.day, received) == payload.date
    fits = all(names_day(other, payload.date, received) for other in heard.other_days)
    return same_day and fits and heard.slot in (None, payload.slot)


def _same_place(payload: AddressChange, parts: AddressParts | None) -> bool:
    if parts is None:
        return True
    pairs = (
        (parts.house, payload.line1),
        (parts.landmark, payload.landmark),
        (parts.pincode, payload.pincode),
    )
    return (
        not parts.bad_pincode
        and (parts.city is None or _same_city(parts.city, payload.city))
        and all(new is None or new.casefold() == shown.casefold() for new, shown in pairs)
    )


def _same_city(one: str, other: str) -> bool:
    """Bangalore, Bengaluru and the name in Hindi script are one city."""
    first, second = (city_name(city) or city.strip().casefold() for city in (one, other))
    return first == second


# --- A time


def _time_named(chat: Situation, heard: Understood, received: datetime, now: datetime) -> Step:
    """Usually a new offer. While an address or a payment is open, the time only gets noted."""
    known = known_details(chat)
    remembered = _with_time(known, heard, received)
    if heard.no and _shows_address(chat) and not _doubtful_no(chat, heard):
        return Reply("ask_address_change", State.COLLECTING, draft=remembered)
    offered = chat.offer.payload if chat.offer is not None else None
    paying = heard.yes or heard.want is Want.PAY_ONLINE
    waits = isinstance(offered, AddressChange) or (isinstance(offered, PaymentChange) and paying)
    if not heard.no and (waits or _open_place(chat, known)):
        if remembered == known:
            return _unclear(chat, heard)  # said before, and our question is still open
        if waits:
            return replace(_ask_again(chat), draft=remembered)
    return _offer(chat, heard, received, now)


def _with_time(known: Draft, heard: Understood, received: datetime) -> Draft:
    refused = {resolve_day(day, received) for day in heard.refused_days}
    # Never fall back on a day that they refused, or left without a clear new one.
    day = None if heard.day_unclear or known.day in refused else known.day
    if heard.day is not None:
        day = resolve_day(heard.day, received)
    return replace(known, day=day, slot=heard.slot or known.slot, note=heard.note or known.note)


def _offer(chat: Situation, heard: Understood, received: datetime, now: datetime) -> Step:
    """Every new detail makes a new offer from what we already know."""
    if Action.REATTEMPT not in chat.actions:
        return _to_desk(chat, heard, received, "action_not_allowed")
    known = _with_time(known_details(chat), heard, received)
    place = _place_first(chat, known)
    if place is not None:
        return place
    refused = heard.day_unclear or heard.refused_days or chat.last_question == "ask_change"
    if known.day is None and refused:
        # They refused a day now or in the last message, or named two. We must not pick one.
        if chat.unclear_turns >= _MAX_ASKED_FOR_DAY:
            return _to_desk(chat, heard, received, "unclear")
        return Reply("ask_when", State.COLLECTING, draft=known, unclear=True)
    lead = None
    if known.note == SECURITY_NOTE and not chat.paid:
        known, lead = replace(known, note=None), "security_unpaid"
    beyond = heard.day is not None and heard.day.beyond
    offer = make_offer(known.day, known.slot, now, beyond=beyond)
    if offer.fit is Fit.TOO_FAR and heard.day is not None and chat.last_question == "too_far":
        return Reply("handover", State.NEEDS_HUMAN, "too_far")  # the customer insists
    complete = known.day is not None and known.slot is not None and offer.fit is Fit.AS_ASKED
    template = _FIT_TEMPLATE.get(offer.fit, "confirm_slot" if complete else "propose_slot")
    payload = Reattempt(date=offer.date, slot=offer.slot, note=known.note or "")
    return NewOffer(template, payload, lead=lead)


def _doubtful_no(chat: Situation, heard: Understood) -> bool:
    return chat.taken_back and heard.no and heard.unknown  # "don't cancel", "no reply?"


# --- An address


def _address(chat: Situation, heard: Understood, received: datetime, now: datetime) -> Step:
    """Ask only for the part that is missing. The pincode is checked before anything is shown."""
    known, parts = known_details(chat), heard.address
    if Action.ADDRESS in chat.done:
        if parts is None and (heard.names_time or heard.deliver or heard.yes):
            return _offer(chat, heard, received, now)  # "the address is fine, come tomorrow"
        return _to_desk(chat, heard, received, "second_change", template="second_change")
    if Action.ADDRESS not in chat.actions:
        return _not_offered(chat, heard, received)
    known = _with_time(known, heard, received)
    if parts is None:
        ask = "ask_address_change" if known.place_complete else "ask_address"
        return Reply(ask, State.COLLECTING, draft=known)
    known = _with_place(chat, known, parts)
    if parts.bad_pincode:
        return Reply("ask_pincode", State.COLLECTING, draft=known)
    if not known.names_place:
        return Reply("ask_address", State.COLLECTING, draft=known)
    return _next_part(known)


def _next_part(known: Draft) -> Reply | CheckPincode:
    if known.place_complete:
        return CheckPincode(known)
    missing = "ask_house" if not known.house else "ask_landmark"
    if known.house and known.landmark:
        missing = "ask_pin"
    return Reply(missing, State.COLLECTING, draft=known)


def _open_place(chat: Situation, known: Draft) -> bool:
    """A new address that is neither saved nor given up."""
    return known.names_place and Action.ADDRESS in chat.actions - chat.done


def _place_first(chat: Situation, known: Draft) -> Reply | CheckPincode | None:
    """Every offer of a time asks this first. A booking ends the case, so it would lose the
    address, and the courier would go to the old one."""
    if not _open_place(chat, known):
        return None
    if chat.offer is None and chat.last_question in _ASKS_WHAT_IS_WRONG:
        return Reply(chat.last_question or "", State.COLLECTING, draft=known)
    if chat.offer is None and chat.last_question in _NEEDS_ANOTHER_PLACE:
        return Reply("ask_address", State.COLLECTING, draft=known.without_place())
    return _next_part(known)


def _shows_address(chat: Situation) -> bool:
    """The last thing they saw is an address that is not saved yet."""
    if chat.offer is not None:
        return isinstance(chat.offer.payload, AddressChange)
    return chat.last_question in _SHOWS_ADDRESS and Action.ADDRESS not in chat.done


def _with_place(chat: Situation, known: Draft, parts: AddressParts) -> Draft:
    another = chat.last_question in _NEEDS_ANOTHER_PLACE
    if another and parts.house and parts.house != known.house:
        known = replace(known, house=None, landmark=None, city=None)  # a different address
    return replace(
        known,
        house=parts.house or known.house,
        landmark=parts.landmark or known.landmark,
        city=parts.city or known.city,
        pincode=None if parts.bad_pincode else parts.pincode or known.pincode,
    )


# --- Payment and return


def _pays_online_and_more(chat: Situation, heard: Understood) -> bool:
    """ "Online payment, and come tomorrow": a draft can hold the time and the address, but not
    the payment. So the payment is asked about first."""
    if heard.want is not Want.PAY_ONLINE or chat.payment_mode != "COD":
        return False
    if chat.offer is not None and isinstance(chat.offer.payload, PaymentChange):
        return False
    possible = chat.actions - chat.done
    if heard.address is not None and Action.ADDRESS not in possible:
        return False  # the desk has to know about that address
    more = heard.names_time or heard.note is not None or heard.address is not None
    return more and Action.PAYMENT_MODE in possible


def _prepaid(chat: Situation, *, draft: Draft | None = None) -> Step:
    if chat.payment_mode != "COD" or Action.PAYMENT_MODE in chat.done:
        return Reply("already_prepaid", State.COLLECTING)
    if Action.PAYMENT_MODE not in chat.actions:
        return _not_offered(chat)
    return NewOffer("confirm_prepaid", PaymentChange(), draft=draft)


def _return(chat: Situation, want: Want) -> Step:
    """One short question. No persuasion."""
    if Action.RTO not in chat.actions:
        return _not_offered(chat)
    return NewOffer("confirm_rto", Return(reason=RETURN_WISHES[want]))


def _not_offered(
    chat: Situation, heard: Understood | None = None, received: datetime | None = None
) -> Reply:
    """The brand does not allow this action. A new delivery or a person may still help."""
    if Action.REATTEMPT not in chat.actions:
        return Reply("handover", State.NEEDS_HUMAN, "action_not_allowed")
    draft = known_details(chat)
    if heard is not None and received is not None:
        draft = _with_time(draft, heard, received)
    return Reply("action_unavailable", State.COLLECTING, draft=draft)


# --- Short answers


def _plain_no(chat: Situation, heard: Understood, received: datetime, now: datetime) -> Step:
    if chat.offer is not None:
        payload = chat.offer.payload
        if isinstance(payload, Reattempt):
            rest = _with_time(known_details(chat), heard, received)  # without a refused day
            return Reply("ask_change", State.COLLECTING, draft=rest)
        if isinstance(payload, Return) and heard.yes:
            return _unclear(chat, heard)  # "aama venda": yes to the return, or no to it?
        if not isinstance(payload, AddressChange):
            return _place_first(chat, chat.draft) or Reply("kept", State.COLLECTING)
    if _shows_address(chat):
        return Reply("ask_address_change", State.COLLECTING)
    last, given_up = chat.last_question, known_details(chat).without_place()
    if last == "opener_refused":  # "do you still want it?"
        return _return(chat, Want.RETURN)
    if last in _ONE_PART or last == "ask_address_change":
        return _unclear(chat, heard)  # "no landmark": we do need one
    if last in ("ask_address", "opener_address", "address_refused", *_OFFERS_A_PERSON):
        return Reply("not_changed_yet", State.COLLECTING, draft=given_up)
    if last == "pincode_unserved":
        return replace(_not_offered(chat), draft=given_up)
    if last == "ask_change" and chat.draft.names_time and not heard.refused_days:
        return _offer(chat, Understood(), received, now)  # nothing to change after all
    if last in (*_NOT_NOW, "kept") and heard.unknown:
        return _unclear(chat, heard)
    if last == "kept":
        return _to_desk(chat, heard, received, "unclear")
    if last in _NOT_NOW and not heard.refused_days:
        return _return(chat, Want.RETURN)  # they refuse again, so ask it plainly
    if chat.unclear_turns >= _MAX_ASKED_FOR_DAY:
        return _to_desk(chat, heard, received, "unclear")
    rest = _with_time(chat.draft, heard, received)
    ask = "ask_change" if rest.names_time else "ask_when"
    asked_before = chat.unclear_turns > 0 or last in ("ask_change", "ask_when")
    return Reply(ask, State.COLLECTING, draft=rest, unclear=asked_before)


def _yes_to_a_question(
    chat: Situation, heard: Understood, received: datetime, now: datetime
) -> Step:
    """There is no offer that a yes could confirm. Turn it into the most likely one."""
    if chat.state is State.CLOSED:
        return Reply("thanks", State.CLOSED)
    last = chat.last_question
    if last == "opener_cod":
        return _prepaid(chat)
    if last == "ask_change":
        return Reply("ask_when", State.COLLECTING, unclear=True)  # "day or time?" "yes"
    if last == "pincode_unchecked" and chat.draft.place_complete:
        return CheckPincode(chat.draft)
    if last in _ONE_PART:
        return _unclear(chat, heard)
    if last in _ASKED and Action.ADDRESS not in chat.done:
        return Reply("ask_address", State.COLLECTING, draft=chat.draft.without_place())
    return _offer(chat, heard, received, now)


def _delivery_wanted(chat: Situation, heard: Understood, received: datetime, now: datetime) -> Step:
    """ "Send it" names no time. It is not the yes to an exact offer, so we ask for that yes."""
    if chat.offer is None or isinstance(chat.offer.payload, (Return, PaymentChange)):
        return _offer(chat, heard, received, now)
    if chat.unclear_turns >= 1:
        return _to_desk(chat, heard, received, "unclear")
    return replace(_ask_again(chat), unclear=True)


def _off_topic(chat: Situation) -> Reply:
    if chat.redirects == 0:
        return replace(_with_lead(chat, "only_delivery", "redirect"), redirect=True)
    if chat.redirects == 1:
        return Reply("offer_human", State.COLLECTING, redirect=True)
    return Reply("handover", State.NEEDS_HUMAN, "off_topic")


def _unclear(chat: Situation, heard: Understood) -> Reply:
    """Ask once. The second time in a row a person takes it."""
    if chat.unclear_turns >= 1:
        return Reply("handover", State.NEEDS_HUMAN, "unclear")
    if heard.foreign or _not_allowed(chat, heard):
        return replace(_with_lead(chat, "language_choices", "language_choices"), unclear=True)
    return replace(_with_lead(chat, "not_understood", "unclear"), unclear=True)


def _not_allowed(chat: Situation, heard: Understood) -> bool:
    """Clearly written in a language that this brand does not serve. "Ok" and a button are not.

    The language in which we speak to them counts too, because the brand can change its list
    in the middle of a chat. Hindi in Latin letters is Hindi as well.
    """
    served = {*chat.languages, chat.language}
    if served & _HINDI:
        served |= _HINDI
    return heard.language is not None and heard.language not in served


def _ask_again(chat: Situation) -> Reply:
    if chat.offer is not None:
        payload = chat.offer.payload
        return Reply(_question(chat, payload), State.AWAITING_CONFIRMATION, about=payload)
    if chat.last_question in _REPEATABLE:
        return Reply(chat.last_question, State.COLLECTING)
    if chat.last_question in _ASKED and Action.ADDRESS not in chat.done:
        return Reply("ask_address", State.COLLECTING)
    return Reply("ask_when", State.COLLECTING)


def _with_lead(chat: Situation, lead: str, alone: str) -> Reply:
    """One sentence before the open question, or a complete text when nothing is open."""
    if chat.offer is not None or chat.last_question in _REPEATABLE:
        return replace(_ask_again(chat), lead=lead)
    return Reply(alone, State.COLLECTING)


def _question(chat: Situation, payload: Payload) -> str:
    """The text that asks for a yes to exactly this payload."""
    if isinstance(payload, AddressChange):
        same_city = chat.city is None or _same_city(payload.city, chat.city)
        return "confirm_address" if same_city else "confirm_address_city"
    if isinstance(payload, PaymentChange):
        return "confirm_prepaid"
    return "confirm_rto" if isinstance(payload, Return) else "confirm_slot"


# --- The desk


def _to_desk(
    chat: Situation,
    heard: Understood,
    received: datetime,
    reason: str,
    *,
    template: str = "handover",
) -> Reply:
    """Whoever takes over finds every detail that the customer already gave."""
    known = with_details(chat, heard, received)
    return Reply(template, State.NEEDS_HUMAN, reason, draft=known)


def _maybe_stop(chat: Situation, heard: Understood, received: datetime) -> Reply:
    """At any time, also after a booking. The text says how to opt out for certain."""
    if chat.state is State.NEEDS_HUMAN and chat.last_question == "maybe_stop":
        return Reply("noted", State.NEEDS_HUMAN, chat.reason)
    return _to_desk(chat, heard, received, "maybe_opt_out", template="maybe_stop")


def _resumes(chat: Situation, heard: Understood) -> bool:
    if chat.reason not in _AI_MAY_RESUME:
        return False
    if chat.reason == "no_reply" and not heard.unknown:
        return True  # they were only slow
    request = heard.want is not None and heard.want is not Want.DISCOUNT
    return request or heard.names_time or heard.address is not None or heard.deliver


def _after_outcome(chat: Situation, heard: Understood, received: datetime) -> Step:
    """Nothing here may start a second booking. The TMS would accept one (E4)."""
    if heard.want is Want.HUMAN:
        return _desk_again(chat, "handover", "wants_human")
    if heard.want is Want.DISCOUNT:
        if isinstance(chat.booked, Return):
            return _desk_again(chat, "handover", "asks_refund")
        return Reply("no_discount", chat.state, chat.reason)
    lost_time = heard.unknown and (heard.time_left_out or heard.day_unclear)
    # A receipt of the old booking would hide a wish that we only half understood.
    if heard.odd_note or heard.condition or lost_time or _asks_for_change(chat, heard, received):
        wish = _with_time(Draft(), heard, received)  # only for the person who has to answer
        if isinstance(chat.booked, Reattempt):
            told = _desk_again(chat, "change_to_desk", "change_after_outcome", about=chat.booked)
        else:
            told = _desk_again(chat, "handover", "change_after_outcome")
        return replace(told, wish=wish)
    if heard.abuse:
        return Reply("close_politely", chat.state, chat.reason)
    if heard.thanks and not (heard.yes or heard.unknown):
        return Reply("thanks", chat.state, chat.reason)
    if chat.state is State.NEEDS_HUMAN and chat.last_question in _DESK_KNOWS and not heard.empty:
        return Reply("noted", State.NEEDS_HUMAN, chat.reason)  # the old receipt would confuse
    return ShowOutcome()


def _desk_again(
    chat: Situation, template: str, reason: str, *, about: Payload | None = None
) -> Reply:
    if chat.state is State.NEEDS_HUMAN and chat.last_question in _DESK_KNOWS:
        return Reply("noted", State.NEEDS_HUMAN, chat.reason or reason)
    return Reply(template, State.NEEDS_HUMAN, reason, about=about)


def _asks_for_change(chat: Situation, heard: Understood, received: datetime) -> bool:
    if heard.no_thanks:
        return False  # the booking stands, and nothing else is needed
    if chat.booked is not None:
        return contradicts(chat.booked, heard, received)
    return heard.names_time or heard.note is not None or heard.no or heard.want is not None


def known_day(chat: Situation) -> date | None:
    """The day on the customer's screen, for "the day after that"."""
    if chat.offer is not None and isinstance(chat.offer.payload, Reattempt):
        return chat.offer.payload.date
    return chat.draft.day
