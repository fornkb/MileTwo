"""The test process alone consumes no-reply events for opted-in synthetic chats."""

import asyncio

import httpx
import pytest
from sqlalchemy import select, update

from app.core.tenants import Source
from app.db.models import Conversation, Outbox, Tenant
from app.jobs.quiet import QuietHours
from app.language.types import Language
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.test_agent_desk import say, take
from tests.test_jobs_sleep import HOUR, opened, wake
from tests.voice import Calls
from tests.voice_provider import END, SCRIPTS, TIMES, Simulator
from tests.world import World


async def handover(
    world: World,
    clock: FakeClock,
    *,
    source: Source = Source.PILOT,
    consent: bool = True,
    language: Language = Language.ENGLISH,
) -> Calls:
    chat = await opened(world, source=source)
    async with world.engine.begin() as db:
        await db.execute(update(Conversation).values(language=language))
    calls = Calls(world, chat, Simulator())
    if consent:
        await calls.opt_in()
    leader = await world.lead()
    for _ in range(2):
        clock.advance(HOUR)
        await wake(world, leader)
    return calls


async def test_once(world: World, fake_clock: FakeClock) -> None:
    calls = await handover(world, fake_clock)
    await asyncio.gather(calls.start(), calls.start())
    await Calls(world.restarted(), calls.chat, calls.provider).start()
    assert calls.provider.attempts == 1
    assert await world.messages(calls.chat) == [("reminder", "delivered")]
    assert (await world.chat_row(calls.chat)).state == "NEEDS_HUMAN"
    assert await world.count(Outbox) == 0


async def press(calls: Calls, step: int, digit: str) -> str:
    return await calls.receive(*calls.provider.callback(str(step), Digits=digit))


async def answer(calls: Calls) -> str:
    await calls.start()
    return await calls.receive(*calls.provider.callback("answer"))


@pytest.mark.parametrize("language", list(Language))
async def test_confirm_only_after_exact_readback(
    world: World, fake_clock: FakeClock, language: Language, monkeypatch: pytest.MonkeyPatch
) -> None:
    def network_forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("no telephony network")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", network_forbidden)
    calls = await handover(world, fake_clock, language=language)
    menu = await answer(calls)
    wire = calls.provider.fields
    assert wire["To"].startswith("client:synthetic")
    assert wire["From"] == "client:localdesk"
    assert wire["StatusCallbackEvent"] == "completed"
    assert wire["StatusCallback"].endswith("/status")
    assert wire["Method"] == wire["StatusCallbackMethod"] == "POST"
    assert 'numDigits="1"' in menu
    assert SCRIPTS[language].options in menu
    assert "23-12-2026" in menu
    assert SCRIPTS[language].locale in menu
    assert calls.chat.awb not in menu
    assert TIMES[language][0] in await press(calls, 1, "1")
    readback = await press(calls, 2, "2")
    assert "23-12-2026" in readback
    assert TIMES[language][1] in readback
    assert TIMES[language][1] in await press(calls, 3, "7")
    assert await world.count(Outbox) == 0
    world.tms.faults.next("write", Fault.DROP_AFTER)
    restarted = Calls(world.restarted(), calls.chat, calls.provider)
    await asyncio.gather(press(calls, 4, "5"), press(restarted, 4, "5"))
    assert world.tms.bookings(calls.chat.awb) == 1
    assert world.traffic(calls.chat.awb) == ["read", "reattempt", "read"]
    async with world.engine.connect() as db:
        row = (await db.execute(select(Outbox))).one()
    assert row.state == "SUCCEEDED"
    assert row.receipt["via"] == "read"
    assert row.receipt["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    assert (await world.messages(calls.chat)).count(("outcome", "delivered")) == 1


@pytest.mark.parametrize("source", list(Source))
async def test_no_consent_or_not_isolated(
    world: World, fake_clock: FakeClock, source: Source
) -> None:
    calls = await handover(world, fake_clock, source=source, consent=source != Source.PILOT)
    await calls.start()
    assert calls.provider.attempts == 0


@pytest.mark.parametrize(
    "change", ["text", "takeover", "quiet", "pause", "closed", "stop", "expired", "proposal"]
)
async def test_lost_eligibility(world: World, fake_clock: FakeClock, change: str) -> None:
    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    chat = calls.chat
    if change == "text":
        await say(world, chat, "yes")
    elif change == "takeover":
        await take(world, chat)
    elif change == "quiet":
        calls.quiet = QuietHours.parse("19:00-09:00")
    elif change == "expired":
        fake_clock.advance(181)
    elif change == "proposal":
        await world.propose(chat, world.slot(2))
    elif change == "stop":
        await say(world, chat, "STOP")
    else:
        async with world.engine.begin() as db:
            await db.execute(
                update(Tenant).values(mode="paused")
                if change == "pause"
                else update(Conversation).values(state="CLOSED")
            )
    assert await press(calls, 2, "5") == END
    assert await world.count(Outbox, Outbox.action == "reattempt") == 0
    assert world.tms.bookings(chat.awb) == 0


@pytest.mark.parametrize("before", ["pause", "human"])
async def test_keypad_stop_wins(world: World, fake_clock: FakeClock, before: str) -> None:
    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    if before == "human":
        await take(world, calls.chat)
    else:
        async with world.engine.begin() as db:
            await db.execute(update(Tenant).values(mode="paused"))
    await asyncio.gather(press(calls, 2, "9"), press(calls, 2, "9"))
    assert await press(calls, 2, "5") == END
    assert await say(world, calls.chat, "hello") == []
    assert (await world.messages(calls.chat)).count(("stop_ack", "delivered")) == 1
    assert await world.count(Outbox, Outbox.action == "opt_out") == 1
    assert world.tms.bookings(calls.chat.awb) == 0


@pytest.mark.parametrize("status", ["busy", "no-answer", "canceled", "failed", "completed"])
async def test_end(world: World, fake_clock: FakeClock, status: str) -> None:
    calls = await handover(world, fake_clock)
    await calls.start()
    done = calls.provider.callback("status", CallStatus=status, SequenceNumber="0")
    await calls.receive(*done)
    await calls.receive(*done)
    assert await answer(calls) == END
    assert (await world.chat_row(calls.chat)).state == "NEEDS_HUMAN"
    assert calls.provider.attempts == 1
    assert await world.count(Outbox) == 0


@pytest.mark.parametrize("digit", ["", "8", "0"])
async def test_empty_or_exit(world: World, fake_clock: FakeClock, digit: str) -> None:
    calls = await handover(world, fake_clock)
    await answer(calls)
    assert await press(calls, 1, digit) == END
    assert await press(calls, 2, "5") == END
    assert (await world.chat_row(calls.chat)).state == "NEEDS_HUMAN"
    assert await world.count(Outbox) == 0


async def test_invalid_reordered_and_replayed(world: World, fake_clock: FakeClock) -> None:
    calls = await handover(world, fake_clock)
    await answer(calls)
    assert await press(calls, 2, "1") == END
    url, form, signed = calls.provider.callback("1", Digits="1")
    assert await calls.receive(url, form, "") == END
    assert await calls.receive(url, {**form, "Digits": "9"}, signed) == END
    for field in ("CallSid", "AccountSid", "To", "From"):
        assert (
            await calls.receive(*calls.provider.callback("1", Digits="1", **{field: "other"}))
            == END
        )
    assert "Gather" in await press(calls, 1, "5")
    assert await calls.receive(url, form, signed) == END
    for step in range(2, 5):
        assert "Gather" in await press(calls, step, "3")
    assert await press(calls, 5, "3") == END
    assert await world.count(Outbox) == 0


async def test_unknown_attempt_not_retried(world: World, fake_clock: FakeClock) -> None:
    calls = await handover(world, fake_clock)

    def timeout(request: httpx.Request) -> httpx.Response:
        calls.provider.receive(request)
        raise httpx.ReadTimeout("unknown")

    calls.provider.transport = httpx.MockTransport(timeout)
    await calls.start()
    assert await answer(calls) == END
    assert calls.provider.attempts == 1
    assert await world.count(Outbox) == 0


async def test_no_early_or_late_call(world: World, fake_clock: FakeClock) -> None:
    chat = await opened(world)
    calls = Calls(world, chat, Simulator())
    await calls.opt_in()
    leader = await world.lead()
    for _ in range(2):
        await calls.start()
        fake_clock.advance(HOUR)
        await wake(world, leader)
    await take(world, chat)
    await calls.start()
    assert calls.provider.attempts == 0


@pytest.mark.parametrize("reason", ["quiet", "answered", "stop", "expired"])
async def test_recheck_before_dispatch(world: World, fake_clock: FakeClock, reason: str) -> None:
    calls = await handover(world, fake_clock)
    if reason == "quiet":
        calls.quiet = QuietHours.parse("19:00-08:00")
    elif reason == "expired":
        fake_clock.advance(181)
    else:
        await say(world, calls.chat, "STOP" if reason == "stop" else "hello")
    await calls.start()
    assert calls.provider.attempts == 0


async def test_saturday_offers_monday(world: World, fake_clock: FakeClock) -> None:
    fake_clock.advance(4 * 24 * HOUR)
    calls = await handover(world, fake_clock)
    assert "28-12-2026" in await answer(calls)
    await press(calls, 1, "1")
    fake_clock.advance(3 * 24 * HOUR)
    assert await press(calls, 2, "5") == END
    assert await world.count(Outbox) == 0


@pytest.mark.parametrize("stop", [True, False])
async def test_change_just_before_courier(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch, stop: bool
) -> None:
    from uuid import UUID

    from app.outbox.dispatch import Settlement
    from app.tms.types import Lane

    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    send = World.dispatch

    async def interrupt(
        self: World, outbox_id: UUID, *, seconds: float = 15, lane: Lane = Lane.INTERACTIVE
    ) -> Settlement:
        if stop:
            await say(world, calls.chat, "STOP")
        else:
            await take(world, calls.chat)
        return await send(self, outbox_id, seconds=seconds, lane=lane)

    monkeypatch.setattr(World, "dispatch", interrupt)
    await press(calls, 2, "5")
    assert world.tms.bookings(calls.chat.awb) == 0
    assert ("outcome", "delivered") not in await world.messages(calls.chat)
