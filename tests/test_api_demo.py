"""A visitor's own demo: its parcels, its customer links and the shortened wait."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import URL

from app.api.demo import NewCase
from app.console.demo import CUSTOMER_NAME, FIRST_CASES, MAX_CASES
from app.db.models import Case, Conversation, DeskSession, Job, Message, Tenant, TmsCall
from fake_tms.app import REASONS
from fake_tms.faults import Fault
from tests.desk_world import DEMO_KEY, Browser, DeskWorld
from tests.eval_world import Reply, captured_logs

EVERY_REASON = {reason for reason, _ in FIRST_CASES}


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


# --- Helpers, also for test_api_chat.py


def wake(desk: DeskWorld) -> None:
    desk.app.state.worker.wake()


async def pass_time(desk: DeskWorld, seconds: float) -> None:
    """The worker loses its lease in a long pause, so let it take the lease again at once."""
    desk.clock.advance(seconds)
    await desk.app.state.worker.tick()
    wake(desk)


async def tenant_of(desk: DeskWorld, visitor: Browser) -> UUID:
    keys = desk.services.access
    assert keys is not None
    scope = await keys.who(visitor.http.cookies["desk"])
    assert scope is not None
    return scope.tenant_id


async def chats_by_reason(desk: DeskWorld, tenant_id: UUID) -> dict[str, UUID]:
    async with desk.engine.connect() as connection:
        rows = await connection.execute(
            select(Case.reason_code, Conversation.id)
            .join(Conversation, Conversation.case_id == Case.id)
            .where(Case.tenant_id == tenant_id)
        )
        return {row.reason_code: row.id for row in rows}


async def eventually(desk: DeskWorld, condition: Any, what: str) -> None:
    """The real worker runs beside the test, so give it real time."""
    for _ in range(200):
        if await condition():
            return
        wake(desk)
        await asyncio.sleep(0.05)
    raise AssertionError(what)


async def ready(desk: DeskWorld, visitor: Browser) -> dict[str, UUID]:
    """Wait for the first five chats. Returns them by reason of the failed delivery."""
    tenant_id = await tenant_of(desk, visitor)

    async def all_open() -> bool:
        return len(await chats_by_reason(desk, tenant_id)) == len(FIRST_CASES)

    await eventually(desk, all_open, "the first chats did not open")
    return await chats_by_reason(desk, tenant_id)


async def link(visitor: Browser, conversation_id: UUID) -> str:
    """The API path of the customer's page."""
    reply = await visitor.post(f"/api/demo/chats/{conversation_id}/link")
    assert reply.status == 200, reply.body
    assert set(reply.body) == {"path"}
    return "/api" + str(reply.body["path"])


def code(reply: Reply) -> tuple[int, str]:
    return reply.status, reply.body["error"]["code"]


async def status(visitor: Browser) -> dict[str, int]:
    reply = await visitor.get("/api/demo/status")
    assert reply.status == 200, reply.body
    return reply.body


# --- Parcels


def test_the_reasons_are_the_ones_of_the_tms() -> None:
    assert set(REASONS) == EVERY_REASON
    accepted = NewCase.model_json_schema()["properties"]["reason_code"]["enum"]
    assert set(accepted) == EVERY_REASON


async def test_a_new_visitor_gets_five_parcels_with_their_openers(desk: DeskWorld) -> None:
    visitor = await desk.visitor()
    chats = await ready(desk, visitor)
    assert set(chats) == EVERY_REASON
    async with desk.engine.connect() as connection:
        openers = (
            await connection.execute(
                select(Message.template, Conversation.language)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(Message.kind == "opener", Message.delivery_state == "delivered")
            )
        ).all()
        payloads = (
            await connection.scalars(select(Job.payload).where(Job.kind == "demo_case"))
        ).all()
    assert len({row.template for row in openers}) == 5
    assert {row.language for row in openers} == {"en", "hi-Latn", "ta"}
    assert all(set(payload) == {"reason_code", "language"} for payload in payloads)
    expected = {"prepared": 5, "pending": 0, "retrying": 0, "failed": 0, "limit": MAX_CASES}
    assert await status(visitor) == expected
    assert len(desk.tms.tenants[DEMO_KEY].shipments) == 5


async def test_two_visitors_never_meet(desk: DeskWorld) -> None:
    one, two = await desk.visitor(), await desk.visitor()
    ones, twos = await ready(desk, one), await ready(desk, two)
    assert not set(ones.values()) & set(twos.values())
    foreign = twos["ADDRESS_ISSUE"]
    assert code(await one.post(f"/api/demo/chats/{foreign}/link")) == (404, "unknown_chat")
    assert code(await one.post(f"/api/demo/chats/{foreign}/skip-wait")) == (404, "unknown_chat")
    assert code(await one.post(f"/api/demo/chats/{uuid4()}/link")) == (404, "unknown_chat")
    assert (await status(one))["prepared"] == (await status(two))["prepared"] == 5


async def test_a_visitor_can_add_parcels_up_to_a_limit(desk: DeskWorld) -> None:
    visitor = await desk.visitor()
    await ready(desk, visitor)
    body = {"reason_code": "COD_NOT_READY", "language": "ta"}
    added = await visitor.post("/api/demo/cases", body)
    assert added.status == 202
    assert added.body["preparing"] == 1
    # All at once, so that the limit has to hold against a race.
    replies = await asyncio.gather(*(visitor.post("/api/demo/cases", body) for _ in range(8)))
    assert sorted(reply.status for reply in replies) == [202] * 6 + [409] * 2
    assert {code(reply) for reply in replies if reply.status == 409} == {(409, "demo_limit")}

    async def prepared() -> bool:
        return (await status(visitor))["prepared"] == MAX_CASES

    await eventually(desk, prepared, "the added parcels did not appear")


@pytest.mark.parametrize(
    "body",
    [
        {"reason_code": "SOMETHING", "language": "en"},
        {"reason_code": "COD_NOT_READY", "language": "xx"},
        {"reason_code": "COD_NOT_READY"},
    ],
)
async def test_only_known_reasons_and_languages(desk: DeskWorld, body: dict[str, str]) -> None:
    visitor = await desk.visitor()
    assert (await visitor.post("/api/demo/cases", body)).status == 422


async def test_trouble_on_the_sandbox_delays_the_parcels_and_is_shown(desk: DeskWorld) -> None:
    desk.tms.faults.outage = Fault.ERROR_BEFORE
    visitor = await desk.visitor()

    async def all_failed_once() -> bool:
        return (await status(visitor))["retrying"] == 5

    await eventually(desk, all_failed_once, "the trouble is not visible")
    found = await status(visitor)
    assert (found["prepared"], found["pending"], found["failed"]) == (0, 5, 0)
    desk.tms.faults.outage = None
    await pass_time(desk, 31)
    await ready(desk, visitor)
    assert (await status(visitor))["prepared"] == 5


async def test_a_lost_reply_leaves_no_double_chat(desk: DeskWorld) -> None:
    desk.tms.faults.next("setup", Fault.DROP_AFTER)
    visitor = await desk.visitor()

    tenant_id = await tenant_of(desk, visitor)

    async def four_ready() -> bool:
        found = await status(visitor)
        # Their chats too: a call that is under way would run out of time when the clock jumps.
        opened = len(await chats_by_reason(desk, tenant_id))
        return (found["prepared"], found["retrying"], opened) == (4, 1, 4)

    await eventually(desk, four_ready, "one lost reply stopped the others")
    await pass_time(desk, 31)
    assert len(await ready(desk, visitor)) == 5
    assert len(desk.tms.tenants[DEMO_KEY].shipments) == 6  # one that nobody uses
    assert await desk.count(Case) == 5


async def test_the_first_chat_of_a_visitor_goes_before_the_other_parcels(desk: DeskWorld) -> None:
    earlier = await desk.visitor()
    await ready(desk, earlier)
    async with desk.engine.begin() as connection:
        key = await connection.scalar(
            select(Tenant.credential_id).where(Tenant.id == await tenant_of(desk, earlier))
        )
        await connection.execute(delete(TmsCall))
        used = {"credential_id": key, "lane": 1, "reserved_at": desk.clock.now()}
        await connection.execute(insert(TmsCall), [used] * 20)  # nothing left for the others
    visitor = await desk.visitor()
    tenant_id = await tenant_of(desk, visitor)

    async def one_open() -> bool:
        return bool(await chats_by_reason(desk, tenant_id))

    await eventually(desk, one_open, "the page of this visitor has no chat")
    assert set(await chats_by_reason(desk, tenant_id)) == {FIRST_CASES[0][0]}
    found = await status(visitor)
    assert (found["prepared"], found["pending"], found["retrying"]) == (1, 4, 0)
    async with desk.engine.connect() as connection:
        count = select(func.count()).select_from(TmsCall).where(TmsCall.credential_id == key)
        assert await connection.scalar(count) == 22, "people who are writing keep their calls"


async def test_a_busy_key_is_no_failure(desk: DeskWorld) -> None:
    desk.tms.faults.next("setup", Fault.RATE_LIMIT)
    visitor = await desk.visitor()

    async def rest_waits() -> bool:
        """No call may be on its way when the clock jumps, or it would miss its deadline."""
        later = Job.due_at > desk.clock.now()
        async with desk.engine.connect() as connection:
            waiting, running = (
                await connection.execute(
                    select(func.count().filter(later), func.count().filter(~later)).where(
                        Job.kind == "demo_case", Job.done_at.is_(None)
                    )
                )
            ).one()
        return bool(waiting) and not running and (await status(visitor))["retrying"] == 0

    await eventually(desk, rest_waits, "nothing waits")
    await pass_time(desk, 20)

    async def nothing_left() -> bool:
        """A first message that found no free call either tries again a little later."""
        async with desk.engine.connect() as connection:
            due = list(
                await connection.scalars(
                    select(Job.due_at).where(
                        Job.done_at.is_(None), Job.kind.in_(("demo_case", "opener"))
                    )
                )
            )
        if due and min(due) > desk.clock.now():
            await pass_time(desk, 20)
        return not due

    await eventually(desk, nothing_left, "a parcel is stuck")
    await ready(desk, visitor)
    assert (await status(visitor))["failed"] == 0


async def test_a_refused_key_is_not_tried_again(desk: DeskWorld) -> None:
    tenant = desk.tms.tenants.pop(DEMO_KEY)
    visitor = await desk.visitor()

    async def given_up() -> bool:
        return (await status(visitor))["failed"] == 5

    await eventually(desk, given_up, "the refusal is not shown")
    calls = len(desk.tms.calls_log)
    await pass_time(desk, 3600)
    await asyncio.sleep(0.3)
    assert len([c for c in desk.tms.calls_log[calls:] if c.path == "/v1/sandbox/ndr"]) == 0
    desk.tms.tenants[DEMO_KEY] = tenant


async def test_a_visitor_whose_parcels_were_all_given_up_can_start_them_again(
    desk: DeskWorld,
) -> None:
    tenant = desk.tms.tenants.pop(DEMO_KEY)
    visitor = await desk.visitor()

    async def given_up() -> bool:
        return (await status(visitor))["failed"] == 5

    await eventually(desk, given_up, "the refusal is not shown")
    desk.tms.tenants[DEMO_KEY] = tenant
    assert (await visitor.post("/api/demo/session")).status == 200
    assert (await status(visitor))["failed"] == 5, "a quick click costs nothing"
    await pass_time(desk, 31)
    assert (await visitor.post("/api/demo/session")).status == 200
    await ready(desk, visitor)
    assert (await status(visitor))["prepared"] == 5
    assert (await visitor.post("/api/demo/session")).status == 200
    found = await status(visitor)
    assert (found["prepared"], found["pending"]) == (5, 0), "what is there stays as it is"


async def test_a_long_outage_does_not_make_a_visitor_wait_for_an_hour(desk: DeskWorld) -> None:
    desk.tms.faults.outage = Fault.ERROR_BEFORE
    visitor = await desk.visitor()
    tenant_id = await tenant_of(desk, visitor)
    longest = timedelta(0)

    async def all_wait_again() -> bool:
        nonlocal longest
        async with desk.engine.connect() as connection:
            query = select(
                func.min(Job.due_at),
                func.max(Job.due_at),
                func.min(Job.attempts),
                func.count(Job.lease_expires_at),
            ).where(Job.tenant_id == tenant_id)
            earliest, latest, tries, running = (await connection.execute(query)).one()
        if earliest <= desk.clock.now() or tries == 0 or running:
            return False
        longest = max(longest, latest - desk.clock.now())
        return True

    for _ in range(8):
        await eventually(desk, all_wait_again, "a parcel is not tried again")
        assert (await status(visitor))["retrying"] == 5, "the page goes on saying so"
        await pass_time(desk, 121)
    assert longest <= timedelta(minutes=2)
    desk.tms.faults.outage = None
    await pass_time(desk, 121)
    await ready(desk, visitor)


async def test_only_an_open_demo_creates_parcels(desk: DeskWorld) -> None:
    """Even a job that should not exist cannot create a parcel for our own tenant."""
    desk.tms.faults.outage = Fault.ERROR_BEFORE
    visitor = await desk.visitor()
    tenant_id, pilot = await tenant_of(desk, visitor), await desk.pilot()

    async def all_failed_once() -> bool:
        return (await status(visitor))["retrying"] == 5

    await eventually(desk, all_failed_once, "the trouble is not visible")
    calls = [call for call in desk.tms.calls_log if call.path == "/v1/sandbox/ndr"]
    async with desk.engine.begin() as connection:
        jobs = list(await connection.scalars(select(Job.id).where(Job.kind == "demo_case")))
        await connection.execute(
            update(Tenant).where(Tenant.id == tenant_id).values(expires_at=desk.clock.now())
        )
        await connection.execute(update(Job).where(Job.id == jobs[0]).values(tenant_id=pilot.id))
    desk.tms.faults.outage = None
    await pass_time(desk, 31)

    async def all_ended() -> bool:
        return await desk.count(Job, Job.result == "not_allowed") == 5

    await eventually(desk, all_ended, "a job is still waiting")
    after = [call for call in desk.tms.calls_log if call.path == "/v1/sandbox/ndr"]
    assert len(after) == len(calls)


# --- Links


async def test_a_new_link_replaces_the_old_one(desk: DeskWorld) -> None:
    visitor = await desk.visitor()
    chat = (await ready(desk, visitor))["COD_NOT_READY"]
    phone = await desk.browser()
    first = await link(visitor, chat)
    assert (await phone.get(first)).status == 200
    second = await link(visitor, chat)
    assert first != second
    assert code(await phone.get(first)) == (404, "unknown_chat")
    message = {"client_id": uuid4().hex, "text": "hello"}
    assert code(await phone.post(f"{first}/messages", message)) == (404, "unknown_chat")
    assert (await phone.get(second)).status == 200


async def test_the_token_is_nowhere_but_in_the_link(desk: DeskWorld) -> None:
    with captured_logs() as logs:
        visitor = await desk.visitor()
        chat = (await ready(desk, visitor))["COD_NOT_READY"]
        phone = await desk.browser()
        old, path = await link(visitor, chat), await link(visitor, chat)
        tokens = [each.rsplit("/", 1)[1] for each in (old, path)]
        said = {"client_id": uuid4().hex, "text": "hello there"}
        replies = [
            await phone.get(path),
            await phone.get(old),
            await phone.get(path, after="x"),
            await phone.post(f"{path}/messages", said),
            await phone.post(f"{path}/messages", {**said, "text": ""}),
            await phone.post(f"{path}/messages", said, Origin="https://elsewhere.example"),
            await phone.post(f"{old}/messages", said),
            await phone.get(f"{path}/nothing"),
        ]
    assert all(len(token) >= 43 for token in tokens)
    async with desk.engine.connect() as connection:
        stored = "".join(
            [
                str((await connection.execute(select(table))).all())
                for table in Tenant.metadata.sorted_tables
            ]
        )
    for token in tokens:
        assert token not in logs.getvalue()
        assert token not in stored
        assert all(token not in str(reply.body) for reply in replies)
    assert "/api/chat/{token}" in logs.getvalue()
    assert CUSTOMER_NAME not in logs.getvalue()


async def test_staff_cannot_act_as_a_customer(desk: DeskWorld) -> None:
    visitor, staff = await desk.visitor(), await desk.staff()
    chat = (await ready(desk, visitor))["COD_NOT_READY"]
    new = {"reason_code": "COD_NOT_READY", "language": "en"}
    for reply in (
        await staff.post(f"/api/demo/chats/{chat}/link"),
        await staff.post(f"/api/demo/chats/{uuid4()}/link"),
        await staff.post(f"/api/demo/chats/{chat}/skip-wait"),
        await staff.post("/api/demo/cases", new),
        await staff.get("/api/demo/status"),
    ):
        assert code(reply) == (403, "demo_only")
    async with desk.engine.connect() as connection:
        hashes = list(await connection.scalars(select(Conversation.chat_token_hash)))
    assert set(hashes) == {None}


async def test_every_tool_needs_the_session_and_its_csrf_token(desk: DeskWorld) -> None:
    visitor, nobody = await desk.visitor(), await desk.browser()
    chat = (await ready(desk, visitor))["COD_NOT_READY"]
    for path in (f"/api/demo/chats/{chat}/link", f"/api/demo/chats/{chat}/skip-wait"):
        assert (await nobody.post(path)).status == 401
        assert code(await visitor.post(path, X_CSRF_Token="")) == (403, "csrf")
    assert (await nobody.get("/api/demo/status")).status == 401


# --- The wait


async def test_skipping_the_wait_brings_the_reminder_and_then_the_desk(desk: DeskWorld) -> None:
    visitor = await desk.visitor()
    chat = (await ready(desk, visitor))["CUSTOMER_NOT_REACHABLE"]
    path = f"/api/demo/chats/{chat}/skip-wait"
    assert (await visitor.post(path)).body == {"moved": True}

    async def reminded() -> bool:
        return await desk.kinds(str(chat)) == ["opener", "reminder"]

    await eventually(desk, reminded, "no reminder")
    assert (await visitor.post(path)).body == {"moved": True}

    async def handed_over() -> bool:
        return await desk.state(str(chat)) == "NEEDS_HUMAN"

    await eventually(desk, handed_over, "no handover")
    assert (await visitor.post(path)).body == {"moved": False}
    others = await desk.count(Message, Message.kind == "reminder")
    assert others == 1


async def test_the_session_and_the_tools_end_together(desk: DeskWorld) -> None:
    visitor = await desk.visitor()
    await ready(desk, visitor)
    desk.clock.advance(6 * 3600 + 1)
    assert (await visitor.get("/api/demo/status")).status == 401
    assert await desk.count(DeskSession) == 1
