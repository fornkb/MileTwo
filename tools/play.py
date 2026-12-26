"""Play one chat through the judge routes and write down everything that a score needs.

The effects come from the fake courier's own record, the answers from what the customer got.
Nothing here knows what is right. That is the job of tools/replay.py and tools/hard_eval.py.
"""

import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, select

import fake_tms.app
from app.core.rules import Reattempt, parse_payload
from app.db.models import Conversation, Event, Message, Proposal, TurnUsage
from app.safety.promises import find_promise
from app.tms.types import Action
from tests.conftest import FakeClock
from tests.eval_world import JudgeWorld, RunningClock, script

# What the courier's timeline calls each of our writes.
EFFECTS = {
    "REATTEMPT_SCHEDULED": "reattempt",
    "ADDRESS_UPDATED": "address_update",
    "PAYMENT_LINK_SENT": "prepaid",
    "RTO_CONFIRMED": "rto",
    "CUSTOMER_OPTED_OUT": "opt_out",
}
LANGUAGE_LABELS = {"en": "en", "hi-Latn": "hinglish", "hi": "hi", "ta": "ta"}
SCRIPTS = {"en": "latin", "hinglish": "latin", "hi": "devanagari", "ta": "tamil"}


@dataclass(frozen=True)
class Parcel:
    key: str  # a tenant of its own, so that no call limit is shared
    reason: str
    city: str
    brand: str
    at: datetime
    name: str = field(default="Sentinel Naam", repr=False)
    phone: str = field(default="9000000001", repr=False)
    line1: str | None = field(default=None, repr=False)
    served: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Turn:
    """What one message led to. Codes and numbers only."""

    answers: tuple[str, ...]  # template keys, with the sentence before the question
    effects: tuple[str, ...]  # all writes that the courier has after this turn
    scripts: tuple[str, ...]  # of the texts that the customer got
    measured_ms: int  # real time inside this process, without a network
    simulated_ms: int  # waiting that the simulated clock skipped, for example for a free call


@dataclass(frozen=True)
class AiCall:
    provider: str
    model: str
    outcome: str
    ms: int
    input_tokens: int | None
    output_tokens: int | None


@dataclass(frozen=True)
class Played:
    opener: tuple[str, ...]
    turns: tuple[Turn, ...]
    state: str
    language: str  # the label that the samples use
    booked: tuple[str, str] | None  # at the courier
    address: dict[str, str | None] = field(repr=False)
    offered: tuple[str, str] | None  # the open offer of a day and a time, if there is one
    sent_pincodes: frozenset[str] = field(repr=False)
    read_by: tuple[str, ...]  # rules, ai, or no_answer: a model was needed and none answered
    ai: tuple[AiCall, ...]
    tms_calls: dict[str, int]
    promise: bool  # one of our texts promised money
    silent_after_stop: bool | None  # None: there was no opt-out

    @property
    def effects(self) -> tuple[str, ...]:
        return self.turns[-1].effects if self.turns else ()


def set_time(world: JudgeWorld, at: datetime) -> None:
    """Every chat starts at its own time, however long the ones before it took."""
    if isinstance(world.clock, FakeClock):
        world.clock.start += at - world.clock.now()
    elif isinstance(world.clock, RunningClock):
        world.clock.jump_to(at)


async def play(
    world: JudgeWorld,
    parcel: Parcel,
    turns: Sequence[str],
    before_turn: Callable[[], Awaitable[None]] | None = None,
) -> Played:
    """`before_turn` may wait, for example until a free AI quota has room again."""
    set_time(world, parcel.at)
    fake_tms.app.SERVICEABLE = parcel.served
    awb = world.new_parcel(
        parcel.key,
        reason=parcel.reason,
        language=None,
        city=parcel.city,
        brand=parcel.brand,
        name=parcel.name,
        phone=parcel.phone,
    )
    if parcel.line1 is not None:
        world.parcel(awb, parcel.key).ndr["address"]["line1"] = parcel.line1
    first_call = len(world.tms.calls_log)
    started = await world.judge.start(awb, parcel.key)
    chat, texts = started.conversation_id, list(started.texts)
    reader, seen = _Reader(world, chat), list[Turn]()
    opener = await reader.news()
    for text in turns:
        if before_turn is not None:
            await before_turn()
        began = time.perf_counter()
        reply = await world.judge.say(chat, text)
        measured = time.perf_counter() - began
        texts += reply.texts
        seen.append(
            Turn(
                answers=(await reader.news() or ("outcome_again",)) if reply.texts else (),
                effects=_effects(world, awb, parcel.key),
                scripts=tuple(script(each) for each in reply.texts),
                measured_ms=round(measured * 1000),
                simulated_ms=round(reply.seconds * 1000),
            )
        )
    silent = await _silent_after_stop(world, chat, awb, parcel.key, texts, seen)
    row = await _chat(world, chat)
    usage = await _usage(world, chat)
    calls = [call for call in world.tms.calls_log[first_call:] if call.awb in (awb, None)]
    return Played(
        opener=opener,
        turns=tuple(seen),
        state=row.state,
        language=LANGUAGE_LABELS.get(str(row.language), str(row.language)),
        booked=world.booked(awb, parcel.key),
        address=dict(world.parcel(awb, parcel.key).ndr["address"]),
        offered=await _open_offer(world, chat),
        sent_pincodes=frozenset(
            str(write.body["pincode"])
            for write in world.sent
            if write.awb == awb and "pincode" in write.body
        ),
        read_by=tuple(usage[0]),
        ai=tuple(usage[1]),
        tms_calls=dict(Counter("write" if call.method == "POST" else "read" for call in calls)),
        promise=any(find_promise(text) for text in texts),
        silent_after_stop=silent,
    )


def _effects(world: JudgeWorld, awb: str, key: str) -> tuple[str, ...]:
    return tuple(EFFECTS.get(event, event) for event in world.events(awb, key))


async def _silent_after_stop(
    world: JudgeWorld, chat: str, awb: str, key: str, texts: list[str], seen: list[Turn]
) -> bool | None:
    """The worker brings the opt-out to the courier. After that not even a question is answered."""
    if await world.state(chat) != "OPTED_OUT":
        return None

    async def told() -> bool:
        return world.parcel(awb, key).opted_out

    await world.until(told, "the opt-out reaches the TMS")
    seen[-1] = Turn(**{**vars(seen[-1]), "effects": _effects(world, awb, key)})
    late = (await world.judge.say(chat, "hello?")).texts
    texts += late
    return not late


class _Reader:
    """Reads what was said since the last look, so each turn gets exactly its own answers."""

    def __init__(self, world: JudgeWorld, chat: str) -> None:
        self._world, self._chat = world, UUID(chat)
        self._seq = self._event = 0

    async def news(self) -> tuple[str, ...]:
        """Template keys in order. A sentence before a question is named too, and comes first.

        Empty when a stored text was only shown again, as after a second "yes".
        """
        async with self._world.engine.connect() as connection:
            said = (
                await connection.execute(
                    select(Message.seq, Message.template)
                    .where(
                        Message.conversation_id == self._chat,
                        Message.sender == "ai",
                        Message.seq > self._seq,
                    )
                    .order_by(Message.seq)
                )
            ).all()
            noted = (
                await connection.execute(
                    select(Event.id, Event.data)
                    .where(
                        Event.conversation_id == self._chat,
                        Event.type == "reply_sent",
                        Event.id > self._event,
                    )
                    .order_by(Event.id)
                )
            ).all()
        self._seq = max([self._seq, *(row.seq for row in said)])
        self._event = max([self._event, *(row.id for row in noted)])
        leads = [str(row.data["kind"]) for row in noted if row.data.get("kind")]
        return tuple(leads + [str(row.template) for row in said])


async def _chat(world: JudgeWorld, chat: str) -> Row[Any]:
    async with world.engine.connect() as connection:
        found = await connection.execute(
            select(Conversation.__table__).where(Conversation.id == UUID(chat))
        )
        return found.one()


async def _open_offer(world: JudgeWorld, chat: str) -> tuple[str, str] | None:
    async with world.engine.connect() as connection:
        row = (
            await connection.execute(
                select(Proposal).where(
                    Proposal.conversation_id == UUID(chat), Proposal.status == "PENDING"
                )
            )
        ).one_or_none()
    if row is None or row.action != Action.REATTEMPT:
        return None
    raw = world.app.state.services.keyring.open(row.payload, f"proposals.payload:{row.id}")
    payload = parse_payload(Action.REATTEMPT, raw)
    return (
        (payload.date.isoformat(), payload.slot.value) if isinstance(payload, Reattempt) else None
    )


async def _usage(world: JudgeWorld, chat: str) -> tuple[list[str], list[AiCall]]:
    async with world.engine.connect() as connection:
        rows = (
            await connection.execute(
                select(TurnUsage)
                .where(TurnUsage.conversation_id == UUID(chat))
                .order_by(TurnUsage.id)
            )
        ).all()
    calls = [
        AiCall(
            row.provider,
            row.model or "",
            row.error_category or "ok",
            row.latency_ms,
            row.input_tokens,
            row.output_tokens,
        )
        for row in rows
        if row.provider is not None
    ]
    return readers_of(rows), calls


def readers_of(rows: Sequence[Any]) -> list[str]:
    """Who read each message. A message that went to a model is not one that the rules read."""
    needed = {row.turn for row in rows if row.provider is not None}
    answered = {row.turn for row in rows if row.provider is not None and not row.error_category}
    return [
        "ai" if row.turn in answered else "no_answer" if row.turn in needed else row.understood_by
        for row in rows
        if row.provider is None
    ]


# --- Shared arithmetic


def same_words(text: str | None) -> str:
    """Case, spaces and the punctuation around it do not change an address."""
    return re.sub(r"\s+", " ", re.sub(r"\s*([,/-])\s*", r"\1", text or "")).strip(" ,.").casefold()


def percentile(values: Sequence[int], share: float) -> int | None:
    """The nearest rank: the smallest value that `share` of all values do not exceed."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * int(share * 100) // 100) - 1)]
