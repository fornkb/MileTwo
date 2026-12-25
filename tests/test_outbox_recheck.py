"""A doubtful change is looked at again: by a person, or when a judge's chat asks again."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.db.models import Case, Conversation, Event, OptOut, Outbox
from tests.desk_world import PILOT_KEY
from tests.eval_world import JudgeWorld, Reply
from tests.test_desk_races import Case as DeskCase
from tests.test_desk_races import case, desk

__all__ = ["case", "desk"]  # fixtures
REFUSED = (401, {"error": {"code": "AUTH", "message": "refused"}})


@pytest.fixture
async def judge(database: URL) -> AsyncIterator[JudgeWorld]:
    async with JudgeWorld.running(database) as world:
        yield world


async def write_of(world: JudgeWorld) -> Any:
    async with world.engine.connect() as connection:
        query = select(Outbox).where(Outbox.action != "opt_out")
        return (await connection.execute(query)).one()


def hide_the_result(world: JudgeWorld, *, saved: bool = True, reads: int = 1) -> None:
    """The request ends in a 500, and then the TMS refuses to show the parcel."""
    world.meddle("reattempt", saves=saved, answer=(500, {}))
    for number in range(reads):
        world.meddle("read", skip=int(number == 0), saves=False, answer=REFUSED)


# --- A judge's chat


async def test_one_refused_read_is_looked_at_again_at_once(judge: JudgeWorld) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hide_the_result(judge)

    reply = await judge.judge.say(chat, "yes")

    assert (reply.status, judge.bookings(awb)) == (200, 1)
    assert "evening" in reply.text
    assert await judge.state(chat) == "RESOLVED"
    assert (await write_of(judge)).state == "SUCCEEDED"


async def test_a_judge_gets_a_503_until_the_result_can_be_read(judge: JudgeWorld) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hide_the_result(judge, reads=3)

    assert (await judge.judge.say(chat, "yes")).status == 503
    assert (await write_of(judge)).state == "REVIEW"
    assert (await judge.judge.say(chat, "is it done?")).status == 503

    reply = await judge.judge.say(chat, "yes")

    assert reply.status == 200
    assert "evening" in reply.text
    assert (await judge.judge.say(chat, "yes")).texts == reply.texts
    assert await judge.state(chat) == "RESOLVED"
    assert (judge.traffic(awb).count("reattempt"), judge.bookings(awb)) == (1, 1)


@pytest.mark.parametrize("seconds", [40, 31 * 60])
async def test_later_a_person_gets_it_and_it_stays_locked(judge: JudgeWorld, seconds: int) -> None:
    """The TMS answers again and shows nothing, or half an hour is over."""
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hide_the_result(judge, saved=False, reads=2 if seconds == 40 else 9)
    assert (await judge.judge.say(chat, "yes")).status == 503

    judge.clock.advance(seconds)
    reply = await judge.judge.say(chat, "yes")

    assert reply.status == 200
    assert "evening" not in reply.text
    assert await judge.state(chat) == "NEEDS_HUMAN"
    assert (await write_of(judge)).state == "REVIEW"
    for text in ("day after tomorrow morning", "yes"):
        await judge.judge.say(chat, text)
    assert judge.traffic(awb).count("reattempt") == 1


async def test_a_late_proof_of_a_payment_link_goes_on_to_the_delivery(judge: JudgeWorld) -> None:
    awb = judge.new_parcel(language="en")
    chat = (await judge.judge.start(awb)).conversation_id
    await judge.judge.say(chat, "I will pay online")
    judge.meddle("payment-mode", saves=True, answer=(500, {}))
    for number in range(2):
        judge.meddle("read", skip=int(number == 0), saves=False, answer=REFUSED)
    assert (await judge.judge.say(chat, "yes")).status == 503

    assert (await judge.judge.say(chat, "yes")).status == 200
    offered = await judge.judge.say(chat, "tomorrow evening")
    booked = await judge.judge.say(chat, "yes")

    assert (offered.status, booked.status) == (200, 200)
    assert judge.events(awb) == ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]


async def test_stop_beats_a_late_proof(judge: JudgeWorld) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hide_the_result(judge, reads=2)
    assert (await judge.judge.say(chat, "yes")).status == 503

    assert len((await judge.judge.say(chat, "STOP")).texts) == 1
    assert (await judge.judge.say(chat, "yes")).texts == []


# --- "Verify now" at the desk


async def leave_in_doubt(case: DeskCase, *, saved: bool = True) -> UUID:
    """A person's booking whose result nobody could read."""
    await case.act(case.one, "take-over")
    offer = await case.offer(case.one)
    await case.customer.look()
    await case.customer.say("yes")
    hide_the_result(case.desk, saved=saved)
    reply = await case.act(case.one, "confirm", offer_id=offer)
    assert reply.body.get("result") == "needs_review", reply.body
    return UUID(str((await write_of(case.desk)).id))


async def verify(case: DeskCase, write: UUID, who: Any = None) -> Reply:
    case.desk.clock.advance(11)
    reply: Reply = await (who or case.one).post(f"/api/desk/writes/{write}/verify", {})
    return reply


async def test_verify_proves_a_booking_that_had_worked(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    sent = case.desk.traffic(case.awb).count("reattempt")

    reply = await verify(case, write)

    assert (reply.status, reply.body["finding"]) == (200, "proven")
    row, chat = await write_of(case.desk), await case.row()
    assert (row.state, row.failure, row.receipt["via"]) == ("SUCCEEDED", None, "read")
    # The customer was told that a person looks at it, so now that person has to tell them.
    assert (chat.state, chat.unresolved_reason) == ("NEEDS_HUMAN", "proven_late")
    assert chat.outcome == "reattempt"
    assert case.desk.traffic(case.awb).count("reattempt") == sent
    assert (await verify(case, write)).body["finding"] == "not_in_doubt"


@pytest.mark.parametrize("saved", [True, False])
async def test_verify_unlocks_nothing_without_proof(case: DeskCase, saved: bool) -> None:
    write = await leave_in_doubt(case, saved=saved)
    if saved:  # somebody booked another time by hand
        parcel = case.desk.parcel(case.awb, PILOT_KEY)
        parcel.next_attempt = {"date": "2026-12-23", "slot": "morning"}

    reply = await verify(case, write)

    assert reply.body["finding"] == ("different" if saved else "unchanged")
    view = (await case.one.get(f"/api/desk/cases/{(await case.row()).case_id}")).body
    assert [each["can_verify"] for each in view["writes"]] == [True]
    (entry,) = (e for e in view["timeline"] if e["title"] == "A doubtful change was checked again")
    assert "stays locked" in entry["detail"]
    assert (await write_of(case.desk)).state == "REVIEW"
    change = {"action": "reattempt", "date": "2026-12-23", "slot": "morning"}
    second = await case.act(case.one, "offers", change=change, client_id=uuid4().hex)
    assert (second.status, second.body["error"]["code"]) == (409, "case_not_active")


async def test_a_late_proof_does_not_hide_another_recipient(case: DeskCase) -> None:
    """The change is real, but who is told about it has to be checked first."""
    write = await leave_in_doubt(case)
    async with case.desk.engine.begin() as connection:
        now = case.desk.clock.now()
        await connection.execute(update(Conversation).values(recipient_changed_at=now))

    assert (await verify(case, write)).body["finding"] == "proven"

    chat = await case.row()
    assert (chat.state, chat.unresolved_reason) == ("NEEDS_HUMAN", "recipient_changed")
    view = (await case.one.get(f"/api/desk/cases/{chat.case_id}")).body
    assert (view["chat"]["check_recipient"], view["can_write"]) == (True, False)


async def test_verify_says_when_the_parcel_cannot_be_read(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    for _ in range(2):
        case.desk.meddle("read", saves=False, answer=(500, {}))

    reply = await verify(case, write)

    assert (reply.status, reply.retry_after is not None) == (503, True)
    assert (await write_of(case.desk)).state == "REVIEW"


async def test_verify_learns_of_an_opt_out(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    case.desk.parcel(case.awb, PILOT_KEY).opted_out = True

    await verify(case, write)

    async with case.desk.engine.connect() as connection:
        assert await connection.scalar(select(OptOut.origin).limit(1)) == "tms"
    assert (await case.row()).state == "OPTED_OUT"


async def test_verify_is_limited_and_only_for_the_own_parcels(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    visitor = await case.desk.visitor()
    assert (await verify(case, write, visitor)).status == 404
    assert (await verify(case, uuid4())).status == 404

    first = await verify(case, write)
    second = await case.one.post(f"/api/desk/writes/{write}/verify", {})
    assert (first.status, second.status) == (200, 429)


async def test_every_look_is_on_record(case: DeskCase) -> None:
    write = await leave_in_doubt(case, saved=False)
    await verify(case, write)
    async with case.desk.engine.connect() as connection:
        query = select(Event.actor, Event.data).where(Event.type == "write_checked")
        (event,) = (await connection.execute(query)).all()
    assert event.actor == "operator:agent-one"
    assert event.data["verdict"] == "unchanged"


async def test_a_late_proof_ends_the_case_as_resolved(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    before = await case_status(case)
    await verify(case, write)
    assert (before, await case_status(case)) == ("review", "resolved")


async def case_status(case: DeskCase) -> str:
    async with case.desk.engine.connect() as connection:
        return str(await connection.scalar(select(Case.status)))
