"""The free models seen from outside: who is asked, in which order, with what, and life without.

Requests are counted below the real provider code, where the internet would begin. Bookings and
addresses are read from the fake TMS.
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import URL

from app.db.models import Conversation
from tests.desk_world import DEMO_KEY, PILOT_KEY, DeskWorld
from tests.eval_world import BUDGET, JudgeWorld, captured_logs, names
from tests.phrases import PHRASES
from tests.test_agent_model import SLANG
from tests.test_ai_classifier import (
    FORM,
    GEMINI_KEY,
    GROQ_KEY,
    KEYS,
    Providers,
    Stub,
    fails,
    gemini,
    groq,
)
from tests.test_api_chat import opened
from tests.test_matrix_tenants import linked

type Record = Callable[[str, object], None]
TOMORROW = {**FORM, "day": "tomorrow", "slot": "evening"}


def status(code: int, **headers: str) -> Stub:
    return lambda _: httpx.Response(code, headers=headers, json={"error": "x"})


def answers(make: Callable[..., httpx.Response]) -> Stub:
    return lambda _: make(TOMORROW)


# --- Both keys absent


@pytest.mark.parametrize("ai_enabled", [True, False], ids=["no-keys", "switched-off"])
async def test_everything_works_without_a_model(database: URL, ai_enabled: bool) -> None:
    """Judge routes, demo by buttons, and the desk. Switched off, even with keys, asks nobody."""
    providers = Providers()
    keys: dict[str, Any] = {} if ai_enabled else KEYS
    async with DeskWorld.running(
        database, ai_enabled=ai_enabled, ai_transport=httpx.MockTransport(providers), **keys
    ) as desk:
        for language, say in PHRASES.items():
            key = f"NO_AI_KEY_{language}"
            awb = desk.new_parcel(key, reason="CUSTOMER_REFUSED")
            chat = (await desk.judge.start(awb, key)).conversation_id
            assert (await desk.judge.say(chat, SLANG)).texts, "an answer to what nobody can read"
            for words in (say.time, say.yes):
                assert (await desk.judge.say(chat, words)).texts
            assert desk.booked(awb, key) == ("2026-12-22", "evening"), language

        page = await opened(desk)
        await page.tap(page.days[0])
        assert desk.bookings(page.awb, DEMO_KEY) == 0, "a day alone books nothing"
        assert len(await page.tap("yes")) == 1
        assert desk.bookings(page.awb, DEMO_KEY) == 1

        staff, awb = await desk.staff(), desk.new_parcel(PILOT_KEY, phone="9000000061")
        started = await desk.services.agent.start(await desk.pilot(), awb)
        customer = await linked(desk, started.conversation_id)
        path = f"/api/desk/chats/{started.conversation_id}"

        async def act(action: str, **body: Any) -> dict[str, Any]:
            version = await _version(desk, started.conversation_id)
            reply = await staff.post(f"{path}/{action}", {"version": version, **body})
            assert reply.status == 200, reply.body
            return reply.body

        await act("take-over")
        change = {"action": "reattempt", "date": "2026-12-23", "slot": "morning"}
        await act("offers", change=change, client_id=uuid4().hex)
        offer = (await customer.look()).body["offer_id"]
        await customer.say("haan")
        assert (await act("confirm", offer_id=offer))["result"] == "done"
        assert desk.booked(awb, PILOT_KEY) == ("2026-12-23", "morning")
        for screen in ("cases", "facets", "changes", "metrics", "settings"):
            assert (await staff.get(f"/api/desk/{screen}")).status == 200, screen
    assert providers.asked == []


async def _version(desk: DeskWorld, chat: Any) -> int:
    async with desk.engine.connect() as connection:
        found = await connection.scalar(select(Conversation.version).where(Conversation.id == chat))
    assert found is not None
    return int(found)


# --- Order and number of calls


@dataclass(frozen=True, slots=True)
class Case:
    gemini: Stub
    groq: Stub
    asked: list[str]
    understood: bool = True
    keys: tuple[str, ...] = ("gemini_api_key", "groq_api_key")


OK_GEMINI, OK_GROQ = answers(gemini), answers(groq)
CASES = {
    "the first answers": Case(OK_GEMINI, OK_GROQ, ["gemini"]),
    "the first has an error": Case(status(500), OK_GROQ, ["gemini", "groq"]),
    "the first is out of quota": Case(status(429), OK_GROQ, ["gemini", "groq"]),
    "the first times out": Case(fails(httpx.ReadTimeout("slow")), OK_GROQ, ["gemini", "groq"]),
    "the first talks nonsense": Case(lambda _: gemini("sure!"), OK_GROQ, ["gemini", "groq"]),
    "both fail": Case(status(500), status(503), ["gemini", "groq"], understood=False),
    "only the second has a key": Case(OK_GEMINI, OK_GROQ, ["groq"], keys=("groq_api_key",)),
    "only the first has a key": Case(
        status(500), OK_GROQ, ["gemini"], understood=False, keys=("gemini_api_key",)
    ),
}


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
async def test_who_is_asked_in_which_order_and_how_often(
    database: URL, case: Case, record_property: Record
) -> None:
    providers = Providers()
    providers.gemini, providers.groq = case.gemini, case.groq
    keys: dict[str, Any] = {name: value for name, value in KEYS.items() if name in case.keys}
    async with JudgeWorld.running(
        database, ai_transport=httpx.MockTransport(providers), **keys
    ) as world:
        awb = world.new_parcel()
        chat = (await world.judge.start(awb)).conversation_id
        assert providers.asked == [], "nobody is asked for a first message"
        reply = await world.judge.say(chat, SLANG)
        assert providers.asked == case.asked, "each at most once, the first one first"
        assert reply.seconds <= BUDGET
        assert names(reply.texts[0], 22, "evening") is case.understood, reply.texts
        assert world.sent == [], "the reading of a model is only an offer"

        for words in ("kal shaam", "haan"):  # the rules read these alone
            assert (await world.judge.say(chat, words)).texts
        assert providers.asked == case.asked
        assert world.booked(awb) == ("2026-12-22", "evening")
        assert len((await world.judge.say(chat, "STOP")).texts) == 1
        assert (await world.judge.say(chat, SLANG)).texts == []
        assert providers.asked == case.asked, "nobody reads for a customer who said STOP"
    record_property("model_requests", len(providers.asked))


async def test_a_used_up_quota_moves_on_and_then_ends_without_a_call(
    database: URL, record_property: Record
) -> None:
    providers = Providers()
    settings: dict[str, Any] = {**KEYS, "gemini_max_per_day": 2, "groq_max_per_day": 1}
    async with JudgeWorld.running(
        database, ai_transport=httpx.MockTransport(providers), **settings
    ) as world:
        for number in range(5):
            key = f"QUOTA_KEY_{number}"
            chat = (await world.judge.start(world.new_parcel(key), key)).conversation_id
            assert (await world.judge.say(chat, SLANG)).texts, "every customer gets an answer"
            if number == 3:
                world.clock.advance(60)
                await world.restart()  # a new process remembers what the day has used
                await asyncio.sleep(0.5)
    assert providers.asked == ["gemini", "gemini", "groq"]
    record_property("model_requests", len(providers.asked))


# --- What leaves


async def test_unusual_words_reach_the_model_and_an_address_only_the_tms(
    database: URL, record_property: Record
) -> None:
    providers = Providers()
    keys: dict[str, Any] = dict(KEYS)
    house, landmark, pincode = "Flat 71Q", "Ombrix Clock Tower", "999002"
    with captured_logs() as logs:
        async with JudgeWorld.running(
            database, ai_transport=httpx.MockTransport(providers), **keys
        ) as world:
            awb = world.new_parcel(name="Zarnavi Quellmore", phone="9812340001")
            world.parcel(awb).ndr["address"]["line1"] = "418 Canary Lines"
            chat = (await world.judge.start(awb)).conversation_id
            said = f"{SLANG}, main Zarnavi Quellmore, 98123 40001"
            assert (await world.judge.say(chat, said)).texts

            moved = world.new_parcel(reason="ADDRESS_ISSUE", phone="9812340002")
            second = (await world.judge.start(moved)).conversation_id
            for words in (house, f"near {landmark}", f"{SLANG} {pincode}", pincode, "haan"):
                assert (await world.judge.say(second, words)).texts

            # The TMS holds the full address, and only in the one call that changes it.
            (write,) = world.sent
            assert (write.awb, write.action) == (moved, "address")
            assert house in write.body["line1"]
            assert landmark in write.body["landmark"]
            assert write.body["pincode"] == pincode

    bodies = [json.dumps(json.loads(r.content), ensure_ascii=False) for r in providers.requests]
    assert providers.requests, "or this proves nothing"
    for word in ("jugaad", "purana", "bhaiya"):
        assert word in bodies[0], "harmless words arrive as they were written"
    private = ["71Q", "Ombrix", "Clock Tower", pincode, "Zarnavi", "Quellmore", "98123", "40001"]
    private += ["418", "Canary", awb, moved, chat, second, "SENTINEL_KEY"]
    sent = "\n".join(f"{r.url} {b}" for r, b in zip(providers.requests, bodies, strict=True))
    found = [word for word in private if word in sent]
    # Request ids are random hex, so a short number alone would sometimes be found there.
    found += [w for w in (*private, GEMINI_KEY, GROQ_KEY) if len(w) > 5 and w in logs.getvalue()]
    record_property("leaks", len(found))
    record_property("model_requests", len(providers.requests))
    assert found == []
