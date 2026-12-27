"""The test process alone consumes no-reply events for opted-in synthetic chats."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.models import Conversation, Outbox, Tenant
from app.jobs.quiet import QuietHours
from app.language.types import Language
from app.outbox.dispatch import Settlement
from app.tms.types import Lane
from fake_tms.faults import Fault
from fake_tms.transport import FakeTransport
from tests import voice
from tests.conftest import FakeClock
from tests.test_agent_desk import say, take
from tests.test_jobs_sleep import HOUR, opened, wake
from tests.voice import Calls
from tests.voice_provider import END, SCRIPTS, TIMES, Simulator, signature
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


async def disturb(calls: Calls, clock: FakeClock, change: str) -> None:
    """What may happen at any moment and takes the call its permission."""
    world, chat = calls.world, calls.chat
    if change == "text":
        await say(world, chat, "yes")
    elif change == "stop":
        await say(world, chat, "STOP")
    elif change == "takeover":
        await take(world, chat)
    elif change == "quiet":
        calls.quiet = QuietHours.parse("19:00-09:00")
    elif change == "expired":
        clock.advance(181)
    elif change == "proposal":
        await world.propose(chat, world.slot(2))
    else:
        async with world.engine.begin() as db:
            await db.execute(
                update(Tenant).values(mode="paused")
                if change == "pause"
                else update(Conversation).values(state="CLOSED")
            )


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
    # The menu names both slots. Only the read-back names the chosen one alone.
    morning, evening = (
        SCRIPTS[language].confirm.format(day="23-12-2026", slot=slot) for slot in TIMES[language]
    )
    assert morning not in menu
    assert evening not in menu
    assert morning in await press(calls, 1, "1")
    changed = await press(calls, 2, "2")
    assert evening in changed
    assert morning not in changed
    assert evening in await press(calls, 3, "7")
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
    await disturb(calls, fake_clock, change)
    assert await press(calls, 2, "5") == END
    assert await world.count(Outbox, Outbox.action == "reattempt") == 0
    assert world.tms.bookings(calls.chat.awb) == 0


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
    assert await press(calls, 1, "1") == END, "the call has ended, this step is not open again"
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


CHANGES = ["text", "takeover", "quiet", "pause", "closed", "stop", "expired", "proposal"]


@pytest.mark.parametrize("change", CHANGES)
async def test_recheck_before_dispatch(world: World, fake_clock: FakeClock, change: str) -> None:
    calls = await handover(world, fake_clock)
    await disturb(calls, fake_clock, change)
    await calls.start()
    assert calls.provider.attempts == 0


@pytest.mark.parametrize("change", CHANGES)
async def test_recheck_between_the_claim_and_the_dial(
    world: World, fake_clock: FakeClock, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = await handover(world, fake_clock)
    entered = 0

    @contextlib.asynccontextmanager
    async def between(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
        nonlocal entered
        entered += 1
        if entered == 2:
            await disturb(calls, fake_clock, change)
        async with short_transaction(engine) as db:
            yield db

    monkeypatch.setattr(voice, "short_transaction", between)
    await calls.start()
    assert entered == 2, "claimed, then checked once more"
    assert calls.provider.attempts == 0


async def test_another_handover_reason_never_calls(world: World, fake_clock: FakeClock) -> None:
    calls = await handover(world, fake_clock)
    async with short_transaction(world.engine) as db:  # stored events never change, so a newer one
        _, row = await calls._lock(db)
        await calls._note(db, row, "handed_over", uuid4(), reason="asked")
    await calls.start()
    assert calls.provider.attempts == 0


async def test_crash_while_dialing_never_redials(world: World, fake_clock: FakeClock) -> None:
    calls = await handover(world, fake_clock)

    def die(request: httpx.Request) -> httpx.Response:
        calls.provider.receive(request)
        raise RuntimeError("the process ends here")

    calls.provider.transport = httpx.MockTransport(die)
    with pytest.raises(RuntimeError):
        await calls.start()
    calls.provider.transport = httpx.MockTransport(calls.provider.receive)
    await Calls(world.restarted(), calls.chat, calls.provider).start()
    assert calls.provider.attempts == 1


def test_signature_matches_the_published_example() -> None:
    """From twilio-python, tests/unit/test_request_validator.py. Ours alone proves nothing."""
    form = {
        "CallSid": "CA1234567890ABCDE",
        "Digits": "1234",
        "From": "+14158675309",
        "To": "+18005551212",
        "Caller": "+14158675309",
    }
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    assert signature(b"12345", url, form) == "RSOYDt4T1cUTdK1PDd93/VVr8B8="


async def test_a_signature_is_valid_for_its_own_step_only(
    world: World, fake_clock: FakeClock
) -> None:
    calls = await handover(world, fake_clock)
    await answer(calls)
    first, form, signed = calls.provider.callback("1", Digits="1")
    await calls.receive(first, form, signed)
    second, _, _ = calls.provider.callback("2", Digits="5")
    assert await calls.receive(second, form, signed) == END
    assert "Gather" in await press(calls, 2, "2"), "the forged request used nothing up"


@pytest.mark.parametrize("over", ["ended", "expired"])
async def test_a_late_stop_still_counts_and_nothing_else(
    world: World, fake_clock: FakeClock, over: str
) -> None:
    """Somebody presses 9 and hangs up. The end of the call may be reported first."""
    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    if over == "ended":
        ended = calls.provider.callback("status", CallStatus="completed", SequenceNumber="0")
        await calls.receive(*ended)
    else:
        fake_clock.advance(181)
    assert await press(calls, 2, "5") == END
    assert await world.count(Outbox) == 0
    for _ in range(2):
        assert await press(calls, 2, "9") == END
    assert (await world.messages(calls.chat)).count(("stop_ack", "delivered")) == 1
    assert await world.count(Outbox, Outbox.action == "opt_out") == 1
    assert (await world.chat_row(calls.chat)).state == "OPTED_OUT"
    assert world.tms.bookings(calls.chat.awb) == 0


@pytest.mark.parametrize(("hours", "bookings"), [(1, 1), (24, 0)])
async def test_a_slot_that_is_over_is_not_booked(
    world: World,
    fake_clock: FakeClock,
    hours: int,
    bookings: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three minutes hide this check. With a longer life of the call it has to hold alone."""
    monkeypatch.setattr(voice, "TTL", timedelta(days=2))
    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    fake_clock.advance(hours * HOUR)
    assert await press(calls, 2, "5") == END
    assert await world.count(Outbox) == bookings
    assert world.tms.bookings(calls.chat.awb) == bookings


async def test_saturday_offers_monday(world: World, fake_clock: FakeClock) -> None:
    fake_clock.advance(4 * 24 * HOUR)
    calls = await handover(world, fake_clock)
    assert "28-12-2026" in await answer(calls)
    await press(calls, 1, "1")
    fake_clock.advance(3 * 24 * HOUR)
    assert await press(calls, 2, "5") == END
    assert await world.count(Outbox) == 0


@pytest.mark.parametrize("change", ["stop", "takeover"])
@pytest.mark.parametrize("moment", ["before", "during", "after"])
async def test_change_around_the_courier_request(
    world: World,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    moment: str,
    change: str,
) -> None:
    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    seen: list[str] = []

    async def interrupt(now: str) -> None:
        if now == moment and not seen:
            seen.append(now)
            await disturb(calls, fake_clock, change)

    dispatch, outcome = World.dispatch, World.outcome
    request = FakeTransport.handle_async_request

    async def before(
        self: World, outbox_id: UUID, *, seconds: float = 15, lane: Lane = Lane.INTERACTIVE
    ) -> Settlement:
        await interrupt("before")
        return await dispatch(self, outbox_id, seconds=seconds, lane=lane)

    async def during(self: FakeTransport, sent: httpx.Request) -> httpx.Response:
        answered = await request(self, sent)  # saved there, and we do not know it yet
        if sent.url.path.endswith("/reattempt"):
            await interrupt("during")
        return answered

    async def after(self: World, outbox_id: UUID) -> str | None:
        await interrupt("after")
        return await outcome(self, outbox_id)

    monkeypatch.setattr(World, "dispatch", before)
    monkeypatch.setattr(FakeTransport, "handle_async_request", during)
    monkeypatch.setattr(World, "outcome", after)
    await press(calls, 2, "5")
    assert seen == [moment]
    assert await world.count(Outbox, Outbox.action == "reattempt") == 1
    assert world.tms.bookings(calls.chat.awb) == (0 if moment == "before" else 1)
    sent = await world.messages(calls.chat)
    assert ("outcome", "delivered") not in sent
    assert sent.count(("stop_ack", "delivered")) == (1 if change == "stop" else 0)


async def test_takeover_and_confirmation_together(world: World, fake_clock: FakeClock) -> None:
    """Whoever takes the lock first wins."""
    calls = await handover(world, fake_clock)
    await answer(calls)
    await press(calls, 1, "1")
    results = await asyncio.gather(
        press(calls, 2, "5"), take(world, calls.chat), return_exceptions=True
    )
    assert results[0] == END
    booked = world.tms.bookings(calls.chat.awb)
    told = (await world.messages(calls.chat)).count(("outcome", "delivered"))
    assert booked <= 1
    assert booked <= await world.count(Outbox, Outbox.action == "reattempt") <= 1
    assert told <= booked, "no success without evidence"
