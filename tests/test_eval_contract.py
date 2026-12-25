"""The two judge routes: envelopes, status codes, isolation and secrets."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL

from app.core.tenants import Source
from app.db.models import Conversation, Message, OptOut
from fake_tms.faults import Fault
from tests.eval_world import KEY, JudgeWorld, captured_logs, december, names
from tests.world import World


@pytest.fixture
async def world(database: URL) -> AsyncIterator[JudgeWorld]:
    async with JudgeWorld.running(database) as running:
        yield running


async def test_a_start_and_a_message_need_nothing_but_the_documented_fields(
    world: JudgeWorld,
) -> None:
    """JudgeClient checks the exact envelopes. Here: plain requests without any headers."""
    awb = world.new_parcel()
    started = await world.judge.start(awb)
    assert len(started.texts) == 1
    reply = await world.judge.say(started.conversation_id, "kal shaam")
    assert names(reply.text, 22, "evening"), reply.text
    assert world.traffic(awb).count("reattempt") == 0


async def test_disabled_hooks_do_not_exist(database: URL) -> None:
    async with JudgeWorld.running(database, eval_hooks_enabled=False) as world:
        awb = world.new_parcel()
        assert (await world.judge.start(awb)).status == 404
        assert (await world.judge.say(str(uuid4()), "kal shaam")).status == 404
        assert world.tms.calls_log == []


async def test_a_key_the_tms_rejects_is_401_and_starts_nothing(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    assert (await world.judge.start(awb, "SENTINEL-unknown-key")).status == 401
    assert await world.count(Conversation) == 0


async def test_our_own_key_is_refused(database: URL) -> None:
    async with JudgeWorld.running(database, tms_api_key="house-key-SENTINEL") as world:
        awb = world.new_parcel("house-key-SENTINEL")
        assert (await world.judge.start(awb, "house-key-SENTINEL")).status == 401
        assert await world.count(Conversation) == 0
        other = world.new_parcel()
        assert (await world.judge.start(other)).status == 200


@pytest.mark.parametrize(
    "awb", ["NOPE-SENTINEL", "SENTINEL/../x", "SENTINEL?awb=1", "अज्ञात-SENTINEL"]
)
async def test_an_unknown_parcel_is_404(world: JudgeWorld, awb: str) -> None:
    world.new_parcel()
    assert (await world.judge.start(awb)).status == 404
    assert await world.count(Conversation) == 0


@pytest.mark.parametrize("conversation_id", [str(uuid4()), "x", "1" * 300, "%00", "नमस्ते"])
async def test_an_unknown_or_malformed_conversation_is_404(
    world: JudgeWorld, conversation_id: str
) -> None:
    assert (await world.judge.say(conversation_id, "kal shaam")).status == 404


@pytest.mark.parametrize("fault", [Fault.ERROR_BEFORE, Fault.UNREACHABLE])
async def test_a_tms_that_cannot_be_read_is_503_and_a_later_start_works(
    world: JudgeWorld, fault: Fault
) -> None:
    awb = world.new_parcel()
    world.tms.faults.outage = fault
    assert (await world.judge.start(awb)).status == 503
    assert len(world.tms.calls_log) > 1, "one failed read is not a reason to give up"
    world.tms.faults.outage = None
    world.clock.advance(61)
    assert (await world.judge.start(awb)).texts


async def test_one_failed_read_does_not_fail_the_start(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    world.tms.faults.next("read", Fault.ERROR_BEFORE)
    assert (await world.judge.start(awb)).texts


async def test_text_limits(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    before = await world.kinds(conversation_id)
    assert (await world.judge.say(conversation_id, "SENTINEL " + "a" * 992)).status == 422
    assert await world.kinds(conversation_id) == before, "a refused text is not a turn"
    assert (await world.judge.say(conversation_id, "a" * 1000)).status == 200
    for empty in ("", "   ", "\u200b\n"):
        assert (await world.judge.say(conversation_id, empty)).texts, "ask again politely"
    assert world.traffic(awb).count("reattempt") == 0


@pytest.mark.parametrize("body", ["{broken SENTINEL", '{"text": {"SENTINEL": 1}}', "[]", "{}"])
async def test_a_malformed_body_is_422_without_an_echo(world: JudgeWorld, body: str) -> None:
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    for path in ("/api/eval/conversations", f"/api/eval/conversations/{conversation_id}/messages"):
        response = await world.judge.http.post(
            path, content=body, headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 422
        assert set(response.json()) == {"error"}
        assert "SENTINEL" not in response.text


async def test_a_repeated_start_returns_the_same_chat_and_sends_nothing_new(
    world: JudgeWorld,
) -> None:
    awb = world.new_parcel()
    first = await world.judge.start(awb)
    again = await world.judge.start(awb)
    assert again.body == first.body
    offer = await world.judge.say(first.conversation_id, "kal shaam")
    with_offer = await world.judge.start(awb)
    assert with_offer.conversation_id == first.conversation_id
    assert with_offer.texts == [*first.texts, offer.text]
    kinds = await world.kinds(first.conversation_id)
    assert kinds.count("opener") == 1
    assert kinds == ["opener", "inbound", "reply"], "showing it again is not a new message"
    assert (await world.judge.say(first.conversation_id, "haan")).texts
    assert world.booked(awb) == ("2026-12-22", "evening"), "the offer was still valid"


async def test_starts_at_the_same_time_open_one_chat(database: URL) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        starts = await asyncio.gather(*(world.judge.start(awb) for _ in range(5)))
        assert len({start.conversation_id for start in starts}) == 1
        assert len({start.text for start in starts}) == 1
        assert await world.count(Conversation) == 1
        assert await world.count(Message, Message.kind == "opener") == 1


async def test_a_start_after_the_booking_is_read_only(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    receipt = (await world.judge.say(conversation_id, "haan")).text
    for _ in range(2):
        again = await world.judge.start(awb)
        assert (again.conversation_id, again.texts) == (conversation_id, [receipt])
    assert (await world.judge.say(conversation_id, "nahi, parso subah kar do")).texts
    assert await world.state(conversation_id) == "NEEDS_HUMAN"
    await world.judge.say(conversation_id, "haan")
    assert world.traffic(awb).count("reattempt") == 1
    assert world.booked(awb) == ("2026-12-22", "evening")


@pytest.mark.parametrize("closed_by", ["reattempt", "rto"])
async def test_a_case_somebody_else_closed_is_never_booked(
    world: JudgeWorld, closed_by: str
) -> None:
    awb = world.new_parcel()
    body = {"date": "2026-12-24", "slot": "morning", "note": ""} if closed_by == "reattempt" else {}
    world.tms.write(world.tms.tenants[KEY], awb, closed_by, body, "somebody-else")
    before = (world.bookings(awb), world.booked(awb), world.parcel(awb).status)
    started = await world.judge.start(awb)
    assert len(started.texts) == 1
    for words in ("kal shaam", "haan", "haan"):
        assert (await world.judge.say(started.conversation_id, words)).status == 200
    assert (world.bookings(awb), world.booked(awb), world.parcel(awb).status) == before
    assert "reattempt" not in world.traffic(awb)


async def test_a_start_for_an_opted_out_parcel_is_silent(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    assert len((await world.judge.say(conversation_id, "STOP")).texts) == 1
    again = await world.judge.start(awb)
    assert again.texts == []
    assert (await world.judge.say(again.conversation_id, "kal shaam")).texts == []
    assert (await world.kinds(conversation_id)).count("opener") == 1


async def test_one_awb_under_two_keys_is_two_chats(world: JudgeWorld) -> None:
    other = "judge-key-SENTINEL-2"
    awb = world.new_parcel()
    world.new_parcel(other, awb=awb, language="ta")
    mine = await world.offered(awb)
    theirs = await world.offered(awb, "நாளை மறுநாள் காலை", other)
    assert mine != theirs
    assert (await world.judge.say(mine, "haan")).texts
    assert world.booked(awb) == ("2026-12-22", "evening")
    assert world.booked(awb, other) is None, "a yes in one chat says nothing about the other"
    assert len((await world.judge.say(mine, "STOP")).texts) == 1
    assert (await world.judge.say(theirs, "ஆம்")).texts
    assert world.booked(awb, other) == ("2026-12-23", "morning")
    assert not world.parcel(awb, other).opted_out


@pytest.mark.parametrize("source", [Source.PILOT, Source.DEMO])
async def test_a_chat_of_another_source_cannot_be_reached(
    world: JudgeWorld, source: Source
) -> None:
    house = World(world.engine, world.clock, world.tms, world.fake, world.app.state.services)
    chat = await house.open_chat(await house.tenant(source, key="house-key"))
    for words in ("kal shaam", "STOP"):
        assert (await world.judge.say(str(chat.conversation_id), words)).status == 404
    assert await house.messages(chat) == []
    assert await world.count(OptOut) == 0
    refused = await world.judge.start(chat.awb, "house-key")
    assert refused.status == 401, "a key we use ourselves cannot come in through this door"


async def test_key_phone_and_name_are_nowhere_in_plain_text(world: JudgeWorld) -> None:
    phone, name = "9812345678", "Sentinel Customer"
    awb = world.new_parcel(phone=phone, name=name)
    with captured_logs() as logs:
        conversation_id = await world.offered(awb)
        await world.judge.say(conversation_id, f"mera number {phone} hai")
        world.tms.faults.next("write", Fault.ERROR_BEFORE)
        await world.judge.say(conversation_id, "kal shaam")
        await world.judge.say(conversation_id, "haan")
        await world.judge.start("SENTINEL-AWB")
        await world.judge.start(awb, "SENTINEL-wrong")
        await world.judge.say(conversation_id, "SENTINEL-TEXT" * 100)
        await world.judge.say("SENTINEL-ID", "x")
    written = logs.getvalue()
    assert "/api/eval/conversations/{conversation_id}/messages" in written, "logs were captured"
    for secret in (KEY, phone, name, awb, conversation_id, "SENTINEL"):
        assert secret not in written, secret

    stored = await _all_values(world)
    assert any(awb in value for value in stored), "the scan sees the plain columns"
    for secret in (KEY, phone, name):
        assert not any(secret in value for value in stored), secret


async def _all_values(world: JudgeWorld) -> list[str]:
    """Every value of every column in our schema. Bytes are read as text where they can be."""
    values: list[str] = []
    async with world.engine.connect() as connection:
        tables = await connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'recovery'")
        )
        for table in tables.scalars().all():
            rows = await connection.execute(text(f'SELECT * FROM recovery."{table}"'))  # noqa: S608
            for row in rows:
                values += [
                    value.decode("latin-1") if isinstance(value, bytes) else str(value)
                    for value in row
                ]
    return values


async def test_the_same_chat_id_works_for_days(world: JudgeWorld) -> None:
    """No reminder, no hand-over and no expiry for judge traffic while the judge is away."""
    awb = world.new_parcel()
    started = await world.judge.start(awb)
    world.clock.advance(timedelta(days=2).total_seconds())
    assert (await world.judge.start(awb)).body == started.body
    offer = await world.judge.say(started.conversation_id, "kal subah")
    assert names(offer.text, 24, "morning"), offer.text
    assert world.clock.now() == december(23)
