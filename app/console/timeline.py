"""What happened to one case, in order, in words a person can read.

The stored events are the backbone: they are written in the same transaction as each change,
so their ids give the true order. Messages, offers and writes only add the masked details.
A fact that was never stored is named as such and never guessed. For example, a crash after a
TMS try and before its answer was stored leaves only the number of that try.

Nothing here holds a name, a phone number, an address value or a key. A key appears only as a
short fingerprint, so that two tries can be seen to have used the same one.
"""

from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Row

from app.clock import to_ist
from app.console.queue import REASONS
from app.core.proposals import Ended
from app.core.rules import AddressChange, Payload, Reattempt, Return
from app.language.texts import say_date, say_slot
from app.language.types import Language
from app.tms.types import Action

Kind = Literal[
    "failed_attempt",
    "message",
    "understood",
    "proposal",
    "confirmation",
    "gate",
    "tms_attempt",
    "verification",
    "desk",
    "opt_out",
    "note",
]


class Entry(BaseModel):
    at: datetime
    kind: Kind
    title: str
    detail: str | None = None
    actor: str  # customer, ai, worker, tms, operator:<name>
    status: str | None = None
    attempt: int | None = None  # which try of a write
    key_fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class Offer:
    id: UUID
    action: Action
    what: str
    changed: tuple[str, ...]  # the names of the address parts, for an address change
    payload: Payload = field(repr=False)
    shown_at: datetime
    shown_message_id: UUID
    shown_turn: int
    agreed_turn: int | None
    confirmed_turn: int | None
    status: str
    by_person: bool  # a person at the desk made it, not the automation
    said: str | None  # the masked message that led to it
    read_by: str  # rules, ai or buttons
    ended_by: str | None = None  # a code of app/core/proposals.py. Old rows have none
    decided_at: datetime | None = None

    @property
    def ended(self) -> bool:
        """Over without a confirmation."""
        return self.status in ("SUPERSEDED", "REVOKED")


@dataclass(frozen=True, slots=True)
class Write:
    """One stored write without anything private."""

    id: UUID
    action: Action
    what: str
    changed: tuple[str, ...]  # the names of the address parts, for an address change
    payload: Payload = field(repr=False)
    state: str
    actor: str
    dispatches: int
    ever_uncertain: bool
    http_status: int | None
    failure: str | None
    via: str | None  # what proved it: the reply itself, or a later read
    fingerprint: str
    created_at: datetime
    updated_at: datetime
    last_dispatched_at: datetime | None
    verified_at: datetime | None
    offer: Offer | None

    @property
    def settled(self) -> bool:
        return self.state not in ("PENDING", "IN_FLIGHT", "UNCERTAIN")


_READERS = {"rules": "our rules", "ai": "the AI", "buttons": "a tapped button"}
_LOST = {
    "timeout": "no answer in time",
    "disconnected": "the connection broke",
    "server_error": "a server error",
    "malformed": "an answer that we cannot trust",
    "unproven": "an answer that does not prove it, because an earlier try was unclear",
    "not_sent": "the connection never opened",
    "budget": "our own call limit",
    "throttled": "too many calls (429)",
}
_REFUSALS = {
    "suppressed": "the customer opted out",
    "opted_out": "the customer opted out",
    "not_owner": "somebody else owns the chat",
    "tenant_expired": "this demo has ended",
    "paused": "the automation is paused",
    "case_not_active": "this failed delivery is no longer the current one",
    "action_not_allowed": "this brand does not allow it",
    "date_past": "the day has passed",
    "date_too_far": "the day is too far away",
    "sunday": "there is no delivery on Sundays",
    "slot_over": "the time of day has passed",
    "not_paid": "the order is not paid yet",
    "conflicting_write": "another change is open or already done",
    "state_changed": "the chat had moved on",
    "newer_message": "the customer wrote again meanwhile",
    "stale_turn": "the chat had changed meanwhile",
    "not_pending": "the offer was no longer open",
    "confirmed_before_shown": "the yes came before the offer was seen",
    "offer_not_shown": "the offer never reached the customer",
    "conversation_changed": "the chat had moved on",
    "customer_changed": "the customer took the yes back",
    "recipient_changed": "the courier names another recipient since",
    "too_old": "it could not be sent for half an hour, so the yes was too old",
    "digest_mismatch": "the content was not exactly what was shown",
    "unresolved": "there was no clear answer for too long",
    "in_doubt": "it may have reached the courier or not, and it must not be sent again",
    "conflicting_evidence": "the courier shows something else than what was sent",
    "NOT_SERVICEABLE": "the pincode is not served",
    "not_waiting": "the parcel no longer waits for a decision",
    "already_prepaid": "the order is already set to online payment",
    "no_newer_failure": "the courier shows no newer failed attempt",
    "unsettled_write": "an earlier change is still open",
    "returned": "the parcel is already on its way back",
    "read_refused": "the courier refused to show the parcel",
}
_ASKED = {
    "ask_when": "Asked for the day and the time.",
    "ask_change": "Asked whether the day or the time should change.",
    "ask_address": "Asked for the address.",
    "ask_house": "Asked for the house number.",
    "ask_landmark": "Asked for a landmark.",
    "ask_pin": "Asked for the pincode.",
    "ask_pincode": "Asked for the pincode again, because it was incomplete.",
    "ask_address_change": "Asked which part of the address is wrong.",
    "pincode_unserved": "The new pincode is not served. Asked for another address.",
    "pincode_unchecked": "The pincode could not be checked just then.",
    "unclear": "Not understood. Asked again.",
    "no_promise": "Asked for money off, which we never offer.",
    "no_discount": "Asked for money off, which we never offer.",
    "redirect": "About something else. Asked for the delivery time.",
    "offer_human": "About something else again. Offered a person.",
    "offer_human_address": "This pincode is not served either. Offered a person.",
    "action_unavailable": "Not possible for this brand. Offered a new delivery or a person.",
    "confirming": "The change is still being confirmed.",
}
_PARTS = {"house": "house number", "landmark": "landmark", "pincode": "pincode"}
_DESK = {
    "taken_over": "Took the chat over",
    "given_back": "Gave the chat back to the automation",
    "operator_replied": "Wrote to the customer",
    "offer_made": "Made an offer",
    "operator_confirmed": "Confirmed the change that the customer had agreed to",
    "recipient_confirmed": "Confirmed that the recipient is right",
    "promise_blocked": "A message was stopped, because it read like an offer of money",
}
_NOTES = {
    "case_added": "Another failed delivery was reported",
    "case_updated": "The courier changed details of this case",
    "case_reopened": "The courier proved a newer failed delivery, so this case is the current one",
    "reopen_refused": "A newer failed delivery was reported but not proven",
    "chat_opened": "The chat was opened",
    "handed_over": "Handed to the desk",
    "text_blocked": "A reply was stopped, because it read like an offer of money",
    "opt_out_sync_alert": "The courier still does not know about the opt-out",
    "drift_found": "A later check showed something else at the courier",
    "recipient_changed": "The courier names another recipient. Everything stops.",
}
_ENDINGS = {
    "write_succeeded": "SUCCEEDED",
    "effect_after_stop": "SUCCEEDED",
    "write_failed": "FAILED",
    "write_cancelled": "CANCELLED",
    "write_review": "REVIEW",
}
_FINDINGS = {
    "not_readable": "The courier did not show us the parcel, so nothing changed.",
    "proven": "The courier shows exactly this change, so it is done.",
    "unchanged": "The courier shows the parcel as before. That proves nothing, so it stays locked.",
    "different": "The courier shows something else than this change, so it stays locked.",
}
_ENDS: dict[str, str] = {
    Ended.REPLACED: "The next offer replaced it.",
    Ended.DECLINED: "The customer said no.",
    Ended.CHANGED: "The customer asked for something else.",
    Ended.HANDED_OVER: "The automation left the chat to a person.",
    Ended.TAKEN_OVER: "A person took the chat over.",
    Ended.GIVEN_BACK: "The chat went back to the automation.",
    Ended.STOPPED: "The customer opted out.",
    Ended.NEWER_FAILURE: "The delivery failed again since.",
    Ended.RECIPIENT_CHANGED: "The courier names another recipient since.",
}
_ACTIONS: dict[str, str] = {
    Action.REATTEMPT: "new delivery",
    Action.ADDRESS: "address change",
    Action.PAYMENT_MODE: "switch to online payment",
    Action.RTO: "return of the order",
}
SAYS_NOBODY_CAME = "The customer says that nobody came"
NOT_VERIFIED = "We did not verify it."
LINK_IS_NO_PAYMENT = "A payment link was sent. That is no proof of a payment."


def describe(action: Action, payload: Payload, changed: Iterable[str] = ()) -> str:
    """What a change does. Of an address only the names of the parts, never their values."""
    if isinstance(payload, Reattempt):
        day = say_date(payload.date, Language.ENGLISH)
        note = f", note: {payload.note.lower()}" if payload.note else ""
        return f"new delivery on {day}, {say_slot(payload.slot, Language.ENGLISH)}{note}"
    if isinstance(payload, AddressChange):
        fields = ", ".join(changed) or "no fields changed"
        return f"address change ({fields})"
    if isinstance(payload, Return):
        return f"return of the order ({payload.reason.lower().replace('_', ' ')})"
    return "opt-out" if action is Action.OPT_OUT else "switch to online payment"


def refusal(code: str | None) -> str:
    """A code of ours in words. A code of the TMS stays as it is."""
    return "no reason was stored" if code is None else _REFUSALS.get(code, code)


def why_ended(offer: Offer) -> str | None:
    if not offer.ended:
        return None
    if offer.ended_by is not None:
        return _ENDS.get(offer.ended_by, "This offer ended.")
    if offer.status == "SUPERSEDED":  # an old row, but only a newer offer sets this
        return _ENDS[Ended.REPLACED]
    return "This offer ended. The reason was not stored."


def person(actor: str) -> str:
    return actor.removeprefix("operator:") if actor.startswith("operator:") else "a person"


def _understood(data: dict[str, Any]) -> str | None:
    """Which parts of an address a message held. Only their names."""
    if (digits := data.get("digits")) is not None and data.get("code") == "ask_pincode":
        few = "only " if digits < 6 else ""
        return f"The pincode has {few}{digits} digits."
    given = [_PARTS[part] for part in (data.get("given") or "").split("-") if part in _PARTS]
    if not given:
        return None
    asked = _ASKED.get(data.get("code") or "", "")
    names = " and ".join(filter(None, [", ".join(given[:-1]), given[-1]]))
    return f"New address: {names} given. {asked}".strip()


# --- One line for each write


def why(write: Write) -> str:
    """The whole story of a write in one line, honest about what nobody knows."""
    parts = []
    offer = write.offer
    if write.action is Action.OPT_OUT:
        parts.append(f"opt-out recorded by {write.actor}")
    if offer is not None:
        if offer.said is not None:
            parts.append(f"customer said “{offer.said}”")
        if offer.by_person:
            parts.append(f"{person(write.actor)} offered {offer.what}")
        else:
            parts.append(f"understood as {offer.what} by {_reader(offer.read_by)}")
        if write.actor == "ai":
            parts.append(f"confirmed at turn {offer.confirmed_turn}")
        else:
            agreed = (
                "no recorded yes of the customer"
                if offer.agreed_turn is None
                else f"customer agreed at turn {offer.agreed_turn}"
            )
            parts.append(f"{agreed}, sent by {person(write.actor)}")
    return " → ".join([*parts, _result(write)])


def _result(write: Write) -> str:
    tries = write.dispatches
    if write.state == "SUCCEEDED":
        if write.via == "reply":
            return f"the courier accepted on try {tries}, and its reply shows the change"
        return f"sent {_times(tries)}, then found done when we read the parcel"
    if write.state == "PENDING":
        return "not sent yet" if not tries else f"{_times(tries)} without effect, will be sent"
    if write.state in ("IN_FLIGHT", "UNCERTAIN"):
        lost = _LOST.get(write.failure or "", "no clear answer")
        lost = "waiting for the answer" if write.state == "IN_FLIGHT" else lost
        return f"sent {_times(tries)}: {lost}. The result is not known yet"
    reason = refusal(write.failure)
    if write.state == "CANCELLED":
        return f"not done: {reason}"
    if write.state == "FAILED":
        proven = "proven not done" if write.ever_uncertain else "not done"
        return f"{proven}: {reason}"
    if write.ever_uncertain:
        return f"sent {_times(tries)}, result unknown: {reason}. A person has to check"
    return f"not done: {reason}. A person has to check"


def uncertain(write: Write) -> str | None:
    """What remains unknown about this write, if anything."""
    if write.state in ("IN_FLIGHT", "UNCERTAIN"):
        return "Whether the courier made this change. We keep reading the parcel to find out."
    if write.state == "REVIEW" and write.ever_uncertain:
        return "Whether the courier made this change. Check their record before a new try."
    return None


def verified(write: Write) -> str | None:
    if write.state != "SUCCEEDED":
        return None
    how = "its reply" if write.via == "reply" else "a later read of the parcel"
    shown = f"The courier shows it in {how}: {write.what}."
    if write.action is Action.PAYMENT_MODE:  # E7: the courier only says that a link was sent
        shown += f" {LINK_IS_NO_PAYMENT}"
    return shown


def _times(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def _reader(by: str) -> str:
    return _READERS.get(by, "our rules")


# --- The list


def timeline(
    case: Row[Any],
    events: list[Row[Any]],
    messages: list[Row[Any]],
    offers: Mapping[UUID, Offer],
    writes: Mapping[UUID, Write],
    read_by: Mapping[int, str],
    *,
    stopped_elsewhere: datetime | None = None,
) -> list[Entry]:
    """`offers` by the message that showed them, `read_by` who understood each turn.

    `stopped_elsewhere` is a STOP that the same customer said about another parcel.
    """
    story = _Story(messages, offers, writes, read_by)
    story.add(
        case.attempted_at,
        "failed_attempt",
        f"Delivery attempt {case.attempt_no} failed",
        actor="tms",
        detail=case.reason_code,
    )
    for event in events:
        story.tell(event)
    story.finish()
    if stopped_elsewhere is not None:
        title = "The customer said STOP about another parcel"
        detail = "It holds for this parcel too."
        story.add(stopped_elsewhere, "opt_out", title, actor="customer", detail=detail, late=True)
    return story.entries


class _Story:
    def __init__(
        self,
        messages: list[Row[Any]],
        offers: Mapping[UUID, Offer],
        writes: Mapping[UUID, Write],
        read_by: Mapping[int, str],
    ) -> None:
        self.entries: list[Entry] = []
        self._messages = list(messages)
        self._offers = offers
        self._writes = writes
        self._read_by = read_by
        self._tries: dict[UUID, int] = {}  # the last try that is already in the list
        self._ended: set[UUID] = set()

    def add(
        self,
        at: datetime,
        kind: Kind,
        title: str,
        *,
        actor: str,
        detail: str | None = None,
        status: str | None = None,
        attempt: int | None = None,
        write: Write | None = None,
        late: bool = False,
    ) -> None:
        """`late` is for facts without an event of their own. They go where their time says."""
        entry = Entry(
            at=to_ist(at),
            kind=kind,
            title=title,
            detail=detail,
            actor=actor,
            status=status,
            attempt=attempt,
            key_fingerprint=write.fingerprint if write is not None else None,
        )
        place = len(self.entries)
        if late:
            place = bisect_right(self.entries, entry.at, key=lambda each: each.at)
        self.entries.insert(place, entry)

    def tell(self, event: Row[Any]) -> None:
        name, data = event.type, event.data
        if name == "case_opened":
            found = data.get("discovered_by") or "unknown"
            self.add(event.at, "note", "We learnt of it", actor=event.actor, detail=f"by {found}")
        elif name == "message_received":
            self._message(event, lambda row: row.sender == "customer")
        elif name in ("offer_shown", "reply_sent"):
            self._answer(event)
        elif name == "chat_opened":
            if not self._message(event, _with_template(data.get("code"))):
                self.add(event.at, "note", _NOTES[name], actor=event.actor)
        elif name == "reminder_sent":
            self._message(event, lambda row: row.kind == "reminder")
        elif name == "outcome_delivered":
            self._message(event, lambda row: row.outbox_id == event.outbox_id)
        elif name == "stop_acknowledged":
            self._message(event, lambda row: row.kind == "stop_ack")
        elif name == "opt_out_recorded":
            by = {"customer": "The customer said STOP", "tms": "The courier reported an opt-out"}
            title = by.get(event.actor, "Opt-out recorded at the desk")
            self.add(event.at, "opt_out", title, actor=event.actor, detail="Nothing more is sent.")
        elif name == "write_enqueued":
            self._confirmed(event)
        elif name == "write_refused":
            self.add(
                event.at,
                "gate",
                "Not sent to the courier",
                actor=event.actor,
                detail=refusal(data.get("reason")),
                status="refused",
            )
        elif name == "offer_agreed":
            self.add(
                event.at,
                "confirmation",
                f"The customer agreed at turn {data.get('turn')}",
                actor="customer",
                status="agreed",
            )
        elif name == "agreement_ended":
            title = "The customer took the yes back"
            self.add(event.at, "confirmation", title, actor="customer", status="withdrawn")
        elif name == "offer_declined":
            self._declined(event)
        elif name == "attempt_disputed":
            self.add(event.at, "note", SAYS_NOBODY_CAME, actor="customer", detail=NOT_VERIFIED)
        elif name == "write_checked":
            verdict = str(event.data.get("verdict"))
            self.add(
                event.at,
                "note",
                "A doubtful change was checked again",
                actor=event.actor,
                detail=_FINDINGS.get(verdict, "The courier’s record was read again."),
                status=verdict if verdict in _FINDINGS else None,
                write=self._writes.get(event.outbox_id),
            )
        elif event.outbox_id in self._writes and name.startswith(("write_", "effect_")):
            self._result_of(event, self._writes[event.outbox_id])
        else:
            self._other(event)

    def finish(self) -> None:
        """What has no event: messages still in the queue, and writes that are still open."""
        for message in self._messages:
            self._show(message.created_at, message, late=True)
        for write in self._writes.values():
            if write.dispatches > self._tries.get(write.id, 0) and not write.settled:
                self._try(
                    write.last_dispatched_at or write.updated_at,
                    write,
                    write.dispatches,
                    "waiting" if write.state == "IN_FLIGHT" else "no_effect",
                    None if write.state == "IN_FLIGHT" else _LOST.get(write.failure or ""),
                    late=True,
                )
            if write.state == "CANCELLED" and write.id not in self._ended:
                self._ending(
                    write.updated_at,
                    write,
                    "worker",
                    state=write.state,
                    failure=write.failure,
                    late=True,
                )

    # --- Messages

    def _message(self, event: Row[Any], fits: Callable[[Row[Any]], bool]) -> bool:
        for position, message in enumerate(self._messages):
            if fits(message):
                del self._messages[position]
                self._show(event.at, message, actor=event.actor)
                return True
        return False

    def _show(
        self, at: datetime, message: Row[Any], *, actor: str | None = None, late: bool = False
    ) -> None:
        offer = self._offers.get(message.id)
        titles = {
            "opener": "First message",
            "reminder": "Reminder",
            "outcome": "Result told to the customer",
            "stop_ack": "Opt-out acknowledged",
            "handover": "Told the customer that a person will reply",
        }
        title = titles.get(message.kind, "Reply")
        if message.sender == "customer":
            title = "The customer wrote"
        elif message.sender == "operator" and message.kind == "reply":
            title = "Message from the desk"
        if offer is not None:
            title = f"Offer shown: {offer.what}"
        self.add(
            at,
            "message" if offer is None else "proposal",
            title,
            actor=actor or message.sender,
            detail=message.display_text,
            status=message.delivery_state,
            late=late,
        )

    def _answer(self, event: Row[Any]) -> None:
        """First what was understood, then what we said."""
        code, reason = event.data.get("code"), event.data.get("reason")
        turn = event.data.get("turn")
        by = "ai" if event.data.get("via") == "ai" else self._read_by.get(turn or -1, "rules")
        fits = _with_template(code)
        shown = next((message for message in self._messages if fits(message)), None)
        offer = self._offers.get(shown.id) if shown is not None else None
        if offer is not None:
            meaning = f"The customer wants: {offer.what}."
        elif code == "noted":
            meaning = "A person is already asked to look."
        elif reason is not None:
            meaning = REASONS.get(reason, "This needs a person.")
        else:
            meaning = _understood(event.data) or _ASKED.get(code or "", "No change to make.")
        self.add(
            event.at,
            "understood",
            f"Read by {_reader(by)}",
            actor=by,
            detail=meaning,
            status=None
            if offer is not None or reason is None or code == "noted"
            else "handed_over",
        )
        if not self._message(event, fits):
            self.add(event.at, "note", "A reply was sent", actor=event.actor)

    def _declined(self, event: Row[Any]) -> None:
        """The customer ended an offer without a yes."""
        titles: dict[str, str] = {
            Ended.DECLINED: "The customer declined the offer",
            Ended.CHANGED: "The customer asked for something else than the offer",
        }
        what = _ACTIONS.get(str(event.data.get("action")))
        self.add(
            event.at,
            "confirmation",
            titles.get(str(event.data.get("code")), "The offer ended"),
            actor=event.actor,
            detail=None if what is None else f"It was: {what}.",
            status="ended",
        )

    # --- Writes

    def _confirmed(self, event: Row[Any]) -> None:
        write = self._writes.get(event.outbox_id)
        offer = write.offer if write is not None else None
        turn = offer.confirmed_turn if offer is not None else None
        by_customer = event.actor == "ai"
        self.add(
            event.at,
            "confirmation",
            f"The customer confirmed at turn {turn}"
            if by_customer
            else f"Confirmed by {person(event.actor)}",
            actor="customer" if by_customer else event.actor,
            detail=write.what if write is not None else None,
            status="confirmed",
        )
        self.add(
            event.at,
            "gate",
            "All checks passed",
            actor="worker",
            detail="Owner, opt-out, policy, dates, exact content and open changes were checked.",
            status="passed",
            write=write,
        )

    def _result_of(self, event: Row[Any], write: Write) -> None:
        number, code = event.data.get("dispatches") or 0, event.data.get("http_status")
        name = event.type
        if name in ("write_uncertain", "write_not_applied"):
            if event.data.get("failure") == "unproven" and write.state == "SUCCEEDED":
                # The courier did say yes. Only the record could prove it, and later it did.
                self._try(event.at, write, number, "accepted", None)
                return
            lost = _LOST.get(event.data.get("failure") or "", "no clear answer")
            answer = lost if code is None or str(code) in lost else f"HTTP {code}: {lost}"
            status = "uncertain" if name == "write_uncertain" else "no_effect"
            self._try(event.at, write, number, status, answer)
            return
        if number > self._tries.get(write.id, 0):
            if name in ("write_succeeded", "effect_after_stop"):
                told = write.via == "reply"
                detail = None if told else "The answer to this try was not stored."
                self._try(event.at, write, number, "accepted" if told else "unknown", detail)
            elif code is not None:
                reason = refusal(event.data.get("reason"))
                self._try(event.at, write, number, "refused", f"HTTP {code}: {reason}")
        state = _ENDINGS.get(name, write.state)
        failure = event.data.get("reason") or write.failure
        self._ending(event.at, write, event.actor, state=state, failure=failure)
        if name == "effect_after_stop":
            title = "This change landed after the customer opted out"
            self.add(event.at, "note", title, actor=event.actor, write=write)

    def _try(
        self,
        at: datetime,
        write: Write,
        number: int,
        status: str,
        detail: str | None,
        *,
        late: bool = False,
    ) -> None:
        missing = range(self._tries.get(write.id, 0) + 1, number)
        if missing:
            earlier = f"try {number - 1}" if len(missing) == 1 else f"tries up to {number - 1}"
            detail = " ".join(
                filter(
                    None, [f"{detail}." if detail else None, f"No answer is stored for {earlier}."]
                )
            )
        self._tries[write.id] = number
        self.add(
            at,
            "tms_attempt",
            f"Sent to the courier: {write.what}",
            actor="worker",
            detail=detail,
            status=status,
            attempt=number,
            write=write,
            late=late,
        )

    def _ending(
        self,
        at: datetime,
        write: Write,
        actor: str,
        *,
        state: str,
        failure: str | None,
        late: bool = False,
    ) -> None:
        """`state` is how it ended then. A doubtful write can be proven later."""
        self._ended.add(write.id)
        titles = {
            "SUCCEEDED": "Verified with the courier",
            "FAILED": "Not done",
            "CANCELLED": "Not sent any more" if write.dispatches else "Never sent",
            "REVIEW": "A person has to check this change",
        }
        detail = verified(write) or uncertain(write) if state == write.state else None
        if state != "SUCCEEDED":
            detail = " ".join(filter(None, [f"Reason: {refusal(failure)}.", detail]))
        self.add(
            at,
            "verification",
            titles.get(state, "The result is open"),
            actor=actor,
            detail=detail,
            status=state.lower(),
            write=write,
            late=late,
        )

    # --- The desk and everything else

    def _other(self, event: Row[Any]) -> None:
        name, reason = event.type, event.data.get("reason")
        detail = None if reason is None else REASONS.get(reason) or refusal(reason)
        if name in _DESK:
            self.add(event.at, "desk", _DESK[name], actor=event.actor, detail=detail)
            if name in ("operator_replied", "offer_made"):
                self._message(event, lambda row: row.sender == "operator" and row.kind == "reply")
            return
        title = _NOTES.get(name, name.replace("_", " ").capitalize())
        self.add(event.at, "note", title, actor=event.actor, detail=detail)


def _with_template(code: Any) -> Callable[[Row[Any]], bool]:
    return lambda row: row.sender == "ai" and row.template == code
