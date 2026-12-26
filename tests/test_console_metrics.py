"""The numbers of the desk against small sets that were counted by hand."""

from datetime import UTC, date, datetime, timedelta
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, text, update

from app.console.costs import read_usage
from app.console.metrics import Metrics, Parcel, never_allowed, read_parcels, summarize
from app.console.scope import Kind, Scope
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.rules import AddressChange, PaymentChange, Return
from app.core.tenants import Source, TenantContext
from app.db.engine import short_transaction
from app.db.models import Case, Conversation, Event, OptOut, Outbox, Shipment
from app.jobs.quiet import QuietHours
from app.tms.types import Action
from tests.conftest import FakeClock
from tests.world import Chat, World

NOON = datetime(2026, 12, 22, 6, 30, tzinfo=UTC)  # in India
LATER = NOON + timedelta(hours=8)


def minutes(count: float) -> timedelta:
    return timedelta(minutes=count)


def parcel(contact: float | None = None, **values: Any) -> Parcel:
    """Failed at noon. `contact` and the other times are minutes after that."""
    for name in ("closed_at", "opted_out_at", "final_at", "written_at"):
        if name in values:
            values[name] = NOON + minutes(values[name])
    if "final_at" in values:
        values.setdefault("written_at", values["final_at"])
    known: dict[str, Any] = {
        "shipment_id": uuid4(),
        "source": "pilot",
        "reason": "CUSTOMER_NOT_REACHABLE",
        "language": "en",
        "failed_at": NOON,
        "seen_at": NOON,
        "contacted_at": None if contact is None else NOON + minutes(contact),
    }
    return Parcel(**{**known, **values})


def shares(metrics: Metrics) -> dict[str, tuple[float | None, int | None, int | None]]:
    return {
        name: (each.value, each.numerator, each.denominator)
        for name in ("contacted", "replied", "resolved", "rescued")
        if (each := getattr(metrics, name))
    }


# --- Counting


def test_a_mixed_day_counted_by_hand() -> None:
    # parcel         contacted  replied  resolved  rescued  failed->end  contact->end  ->write
    # booked         10         yes      yes       yes      40           30            40
    # address, book  20         yes      yes       yes      60           40            60
    # returned       30         yes      yes       no       50           20            50
    # stopped        10         yes      yes       no       20           10            -
    # said goodbye   40 (late)  yes      yes       no       100          60            -
    # needs a person 10         yes      no        no
    # unknown write  10         yes      no        no
    # silent         10         no       no        no
    # never written  -          -        no        no
    # total 9        8          7        5         2        median 50    median 30     median 50
    rows = [
        parcel(10, replied=True, state="RESOLVED", rearranged=True, final_at=40),
        parcel(20, replied=True, state="RESOLVED", rearranged=True, written_at=60, final_at=60),
        parcel(30, replied=True, state="RESOLVED", returned=True, final_at=50),
        parcel(10, replied=True, state="OPTED_OUT", opted_out_at=20),
        parcel(40, replied=True, state="CLOSED", closed_at=100),
        parcel(10, replied=True, state="NEEDS_HUMAN"),
        parcel(10, replied=True, state="WRITING", unsettled=True),
        parcel(10, state="OPENED"),
        parcel(),
    ]
    result = summarize(rows, LATER)
    assert result.shipments.value == 9
    assert shares(result) == {
        "contacted": (88.9, 8, 9),
        "replied": (87.5, 7, 8),
        "resolved": (55.6, 5, 9),
        "rescued": (25.0, 2, 8),
    }
    assert result.rescued.label == "Rearranged, delivery unconfirmed"
    assert result.contacted.note is not None
    assert "not prove" in result.contacted.note
    assert result.time_to_resolve.value == 50
    assert result.contact_to_resolve.value == 30
    assert (result.time_to_write.value, result.time_to_write.numerator) == (50, 3)
    # 7 of 9 in 30 minutes, the goodbye was late and one was never written to.
    sla = result.contact_sla
    assert (sla.value, sla.numerator, sla.denominator) == (77.8, 7, 9)
    assert sla.counts == {
        "late": 1,
        "missing": 1,
        "quiet_hours": 0,
        "too_new": 0,
        "opted_out": 0,
        "clock_errors": 0,
    }


@pytest.mark.parametrize("rows", [[], [parcel()]], ids=["no parcels", "nobody contacted"])
def test_nothing_to_divide_by_is_not_zero_percent(rows: list[Parcel]) -> None:
    result = summarize(rows, LATER)
    for metric in (result.replied, result.rescued, result.time_to_resolve, result.time_to_write):
        assert (metric.value, metric.label, metric.available) == (None, "N/A", True)
        assert metric.denominator == 0


def test_deliveries_and_costs_are_unavailable_and_not_zero() -> None:
    result = summarize([parcel(5, rearranged=True, state="RESOLVED", final_at=9)], LATER)
    for metric in (result.delivered, result.cost):
        assert (metric.value, metric.label, metric.available) == (None, "Unavailable", False)


def test_impossible_and_missing_times_are_counted_and_not_averaged() -> None:
    rows = [
        parcel(10, state="RESOLVED", rearranged=True, final_at=30),
        parcel(10, state="RESOLVED", rearranged=True, final_at=-5),  # ends before it failed
        parcel(-2, state="OPENED"),  # contacted before it failed
        parcel(10, state="OPTED_OUT"),  # stopped on another parcel, nobody noted when here
        parcel(10, state="CLOSED"),
        # An opt-out from long before this failure measures nothing.
        parcel(None, state="OPTED_OUT", opted_out_at=-500),
    ]
    result = summarize(rows, LATER)
    time = result.time_to_resolve
    assert (time.value, time.numerator, time.denominator) == (30, 1, 5)
    assert time.counts == {"missing_times": 3, "clock_errors": 1}
    assert result.contact_sla.counts is not None
    assert result.contact_sla.counts["clock_errors"] == 1


def test_who_counts_for_the_first_contact_target() -> None:
    night = datetime(2026, 12, 21, 16, 30, tzinfo=UTC)  # 22:00 in India
    now = NOON + minutes(29)
    stopped = parcel(failed_at=night, seen_at=night)
    rows = [
        parcel(30, failed_at=NOON - minutes(60), contacted_at=NOON - minutes(30)),  # just in time
        parcel(failed_at=night, seen_at=night),  # missing, in quiet hours
        parcel(failed_at=night, seen_at=night, contacted_at=NOON),  # late, quiet hours
        parcel(failed_at=night, seen_at=night, source="demo"),  # demo messages never wait
        parcel(failed_at=NOON - minutes(120), contacted_at=NOON - minutes(60)),  # just late
        parcel(),  # 29 minutes old, still time
        stopped,
    ]
    sla = summarize(
        rows, now, quiet=QuietHours.parse("21:00-09:00"), suppressed={stopped.shipment_id}
    ).contact_sla
    assert (sla.numerator, sla.denominator, sla.value) == (1, 5, 20.0)
    assert sla.counts == {
        "late": 2,
        "missing": 2,
        "quiet_hours": 2,
        "too_new": 1,
        "opted_out": 1,
        "clock_errors": 0,
    }


def test_open_work_is_never_resolved() -> None:
    done = {"rearranged": True, "final_at": 20}
    open_ones = [
        parcel(5, state="NEEDS_HUMAN", **done),  # changed their mind after the booking
        parcel(5, state="COLLECTING", owner="HUMAN", rearranged=True, written_at=9),
        parcel(5, state="OPTED_OUT", opted_out_at=9, unsettled=True),
        parcel(5, state="CLOSED", closed_by_newer=True),
        parcel(5, state="AWAITING_CONFIRMATION"),
    ]
    assert [each.resolved for each in open_ones] == [False] * 5
    assert parcel(5, state="RESOLVED", owner="HUMAN", **done).resolved
    assert not parcel(None, **done).rescued, "never contacted"
    assert not parcel(5, returned=True, **done).rescued, "came back in the end"


def test_each_parcel_stands_in_one_place() -> None:
    done: dict[str, Any] = {"rearranged": True, "final_at": 9, "state": "RESOLVED"}
    rows = {
        "rearranged": [
            parcel(5, **done),
            parcel(5, **done, opted_out_at=20),  # booked first, then STOP: still booked
            parcel(5, **{**done, "state": "NEEDS_HUMAN"}),
        ],
        "returned": [parcel(5, returned=True, final_at=9, state="RESOLVED")],
        "stopped": [parcel(5, state="OPTED_OUT"), parcel(opted_out_at=1)],
        "person": [
            parcel(5, state="NEEDS_HUMAN"),
            parcel(5, state="COLLECTING", owner="HUMAN"),
            parcel(5, state="NEEDS_HUMAN", unsettled=True),
        ],
        "talking": [parcel(5, state="OPENED"), parcel(5, state="WRITING", unsettled=True)],
        "none": [parcel(), parcel(state="OPENED")],
        "closed": [parcel(5, state="CLOSED", closed_at=9)],
    }
    for place, parcels in rows.items():
        assert [each.place for each in parcels] == [place] * len(parcels), place
    everything = [each for parcels in rows.values() for each in parcels]
    rescued = summarize(everything, LATER).rescued.numerator
    assert rescued == len(rows["rearranged"]), "the headline and the small bills agree"


def test_breakdowns_count_the_same_way() -> None:
    rows = [
        parcel(5, replied=True, rearranged=True, final_at=9),
        parcel(5, language="hi"),
        parcel(reason="WRONG_ADDRESS", language=None),
    ]
    result = summarize(rows, LATER)
    assert [(row.key, row.shipments, row.rescued.value) for row in result.by_reason] == [
        ("CUSTOMER_NOT_REACHABLE", 2, 50.0),
        ("WRONG_ADDRESS", 1, None),
    ]
    assert [(row.key, row.contacted.numerator) for row in result.by_language] == [
        ("en", 1),
        ("hi", 1),
        ("unknown", 0),
    ]


# --- Reading


def staff_of(tenant: TenantContext) -> Scope:
    kind: Kind = "demo" if tenant.source is Source.DEMO else "staff"
    return Scope(uuid4(), kind, "agent-one", tenant.id, NOON + timedelta(days=9))


async def talked(world: World, tenant: TenantContext, *, reply: bool = True) -> Chat:
    """A parcel that failed now, with the opener ten minutes later and perhaps an answer."""
    chat = await world.open_chat(tenant)
    world.clock.advance(600)  # type: ignore[attr-defined]
    await say(world, chat, "ai", "opener")
    if reply:
        await say(world, chat, "customer", "inbound")
    return chat


async def say(world: World, chat: Chat, sender: str, kind: str) -> None:
    async with short_transaction(world.engine) as connection:
        await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
        await add_message(
            connection,
            world.keyring,
            await lock_conversation(connection, chat.tenant.id, chat.conversation_id),
            sender=sender,
            kind=kind,
            text="hello",
            display_text="hello",
            delivery_state="received" if sender == "customer" else "delivered",
            now=world.clock.now(),
        )


async def booked(world: World, chat: Chat, payload: Any = None, action: Any = None) -> UUID:
    write = await world.enqueue(chat, payload or world.slot(), action or Action.REATTEMPT)
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    return write


async def failed_again(world: World, chat: Chat, at: datetime) -> Chat:
    """The stored state after a proven second failure, see app/ingest/evidence.py."""
    async with world.engine.begin() as connection:
        old = (
            await connection.execute(select(Case).where(Case.shipment_id == chat.shipment_id))
        ).one()
        new = {**old._mapping, "id": uuid4(), "ndr_id": f"N-{uuid4().hex[:8]}", "status": "open"}
        new |= {"attempted_at": at, "first_seen_at": at, "attempt_no": old.attempt_no + 1}
        await connection.execute(insert(Case).values(**new))
        await connection.execute(update(Case).where(Case.id == old.id).values(status="superseded"))
        await connection.execute(
            update(Shipment).where(Shipment.id == chat.shipment_id).values(active_case_id=new["id"])
        )
        await connection.execute(
            update(Outbox)
            .where(Outbox.shipment_id == chat.shipment_id)
            .values(guard_released_at=at)
        )
        now, conversation_id = world.clock.now(), uuid4()
        await connection.execute(
            insert(Conversation).values(
                id=conversation_id,
                tenant_id=chat.tenant.id,
                shipment_id=chat.shipment_id,
                case_id=new["id"],
                source=chat.tenant.source,
                state="OPENED",
                owner="AI",
                version=1,
                turns=1,
                unclear_turns=0,
                redirects=0,
                created_at=now,
                updated_at=now,
            )
        )
    return Chat(chat.tenant, chat.shipment_id, conversation_id, chat.awb)


async def numbers(
    world: World,
    tenant: TenantContext,
    first: date = date(2026, 12, 22),
    last: date = date(2026, 12, 22),
    sources: list[Source] | None = None,
) -> Metrics:
    async with short_transaction(world.engine) as connection:
        parcels = await read_parcels(connection, staff_of(tenant), sources, first, last)
        suppressed = await never_allowed(connection, parcels)
    return summarize(parcels, world.clock.now(), suppressed=suppressed)


async def test_stored_parcels_counted_by_hand(world: World, fake_clock: FakeClock) -> None:
    # parcel            contacted  replied  resolved  rescued
    # booked, 2 events  yes        yes      yes       yes
    # address, booked   yes        yes      yes       yes, once
    # prepaid only      yes        yes      yes       yes
    # returned          yes        yes      yes       no
    # result unknown    yes        yes      no        no
    # stopped           yes        yes      yes       no
    # silent            yes        no       no        no
    # not contacted     no         no       no        no
    # total 8           7          6        5         3
    tenant = await world.tenant()
    first = await talked(world, tenant)
    await booked(world, first)
    async with world.engine.begin() as connection:  # the same event a second time
        row = (await connection.execute(select(Event).where(Event.type == "write_succeeded"))).one()
        again = {key: value for key, value in row._mapping.items() if key not in ("id", "tx")}
        await connection.execute(insert(Event).values(**again))
    both = await talked(world, tenant)
    fix = AddressChange(
        line1="2 Synthetic Road", landmark="Test Gate", city="Testville", pincode="999001"
    )
    await booked(world, both, fix, Action.ADDRESS)
    await booked(world, both)
    await booked(world, await talked(world, tenant), PaymentChange(), Action.PAYMENT_MODE)
    await booked(world, await talked(world, tenant), Return(reason="CUSTOMER REFUSED"), Action.RTO)
    unknown = await talked(world, tenant)
    write = await world.enqueue(unknown, world.slot())
    async with world.engine.begin() as connection:
        await connection.execute(
            update(Outbox).where(Outbox.id == write).values(state="UNCERTAIN", ever_uncertain=True)
        )
    await world.stop(await talked(world, tenant))
    await talked(world, tenant, reply=False)
    await world.open_chat(tenant)
    fake_clock.advance(3600)

    result = await numbers(world, tenant)
    assert shares(result) == {
        "contacted": (87.5, 7, 8),
        "replied": (85.7, 6, 7),
        "resolved": (62.5, 5, 8),
        "rescued": (42.9, 3, 7),
    }
    assert result.time_to_write.numerator == 4
    assert result.contact_sla.numerator == 7
    assert result.contact_sla.counts is not None
    assert result.contact_sla.counts["missing"] == 1


async def test_a_return_after_a_booking_is_not_a_rescue(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    chat = await talked(world, tenant)
    await booked(world, chat)
    assert (await numbers(world, tenant)).rescued.value == 100
    fake_clock.advance(86400)
    again = await failed_again(world, chat, fake_clock.now())
    await say(world, again, "ai", "opener")
    # Both days: the latest attempt counts, and nothing has happened to it yet.
    both = await numbers(world, tenant, last=date(2026, 12, 23))
    assert (both.shipments.value, both.rescued.numerator, both.resolved.numerator) == (1, 0, 0)
    # The first day alone still shows its own attempt.
    first = await numbers(world, tenant)
    assert (first.shipments.value, first.rescued.numerator) == (1, 1)

    await returned(world, again)
    both = await numbers(world, tenant, last=date(2026, 12, 23))
    assert (both.rescued.numerator, both.resolved.numerator) == (0, 1)
    assert (await numbers(world, tenant)).rescued.numerator == 0, "the parcel went back"


async def returned(world: World, chat: Chat) -> None:
    """The return itself. The fake TMS still holds the first booking, so store the result."""
    write = await world.enqueue(chat, Return(reason="CUSTOMER REFUSED"), Action.RTO)
    now = world.clock.now()
    async with world.engine.begin() as connection:
        await connection.execute(
            update(Outbox).where(Outbox.id == write).values(state="SUCCEEDED", verified_at=now)
        )
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.conversation_id)
            .values(state="RESOLVED", outcome="rto", resolved_at=now)
        )


async def test_the_range_is_in_indian_days(world: World) -> None:
    tenant = await world.tenant()
    chats = [await world.open_chat(tenant) for _ in range(3)]
    midnight = datetime(2026, 12, 21, 18, 30, tzinfo=UTC)  # the 22nd starts in India
    for chat, moment in zip(
        chats, (midnight - minutes(1), midnight, midnight + minutes(1439)), strict=True
    ):
        async with world.engine.begin() as connection:
            await connection.execute(
                update(Case).where(Case.shipment_id == chat.shipment_id).values(attempted_at=moment)
            )
    assert (await numbers(world, tenant)).shipments.value == 2
    assert (await numbers(world, tenant, first=date(2026, 12, 21))).shipments.value == 3


async def test_sources_stay_apart(world: World) -> None:
    pilot = await world.tenant()
    demo = await world.tenant(Source.DEMO, key="demo-key")
    judge = await world.tenant(Source.EVAL, key="eval-key")
    for tenant in (pilot, demo, demo, judge, judge, judge):
        await talked(world, tenant)
    counts = [
        (await numbers(world, pilot, sources=sources)).shipments.value
        for sources in (None, [Source.DEMO], [Source.EVAL], [Source.PILOT, Source.DEMO])
    ]
    assert counts == [1, 2, 3, 3]
    assert (await numbers(world, demo)).shipments.value == 2
    assert (await numbers(world, demo, sources=[Source.PILOT, Source.EVAL])).shipments.value == 0


async def test_unproven_failures_and_foreign_ones_are_left_out(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    waiting, elsewhere = await world.open_chat(tenant), await world.open_chat(tenant)
    chat = await talked(world, tenant)
    async with world.engine.begin() as connection:
        for each, status in ((waiting, "awaiting_evidence"), (elsewhere, "closed")):
            await connection.execute(
                update(Case).where(Case.shipment_id == each.shipment_id).values(status=status)
            )
    assert (await numbers(world, tenant)).shipments.value == 1
    # A second failure that stays unproven does not replace the first one.
    fake_clock.advance(60)
    async with world.engine.begin() as connection:
        first = (
            await connection.execute(select(Case).where(Case.shipment_id == chat.shipment_id))
        ).one()
        for status in ("awaiting_evidence", "review"):
            other = {"id": uuid4(), "ndr_id": f"N-{status}", "status": status}
            other["attempted_at"] = fake_clock.now()
            await connection.execute(insert(Case).values(**{**first._mapping, **other}))
    result = await numbers(world, tenant)
    assert (result.shipments.value, result.contacted.numerator) == (1, 1)


async def test_a_goodbye_is_timed_by_its_event(world: World, fake_clock: FakeClock) -> None:
    tenant = await world.tenant()
    chat = await talked(world, tenant)
    fake_clock.advance(300)
    closed = fake_clock.now()
    async with world.engine.begin() as connection:
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.conversation_id)
            .values(state="CLOSED")
        )
        for at, before in ((closed, "COLLECTING"), (closed + minutes(50), "CLOSED")):
            await connection.execute(
                insert(Event).values(
                    tenant_id=tenant.id,
                    shipment_id=chat.shipment_id,
                    conversation_id=chat.conversation_id,
                    actor="ai",
                    type="reply_sent",
                    data={"from_state": before, "to_state": "CLOSED"},
                    at=at,
                )
            )
    result = await numbers(world, tenant)
    assert result.contact_to_resolve.value == 5
    assert result.time_to_write.denominator == 0


async def test_a_stop_before_any_contact_is_resolved_and_not_a_missed_contact(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    chat = await world.open_chat(tenant)
    await world.stop(chat)
    fake_clock.advance(7200)
    result = await numbers(world, tenant)
    assert await world.count(OptOut, OptOut.scope == "shipment") == 1
    assert result.resolved.numerator == 1
    assert result.contact_sla.denominator == 0
    assert result.contact_sla.counts is not None
    assert result.contact_sla.counts["opted_out"] == 1


async def test_a_large_cohort_is_read_in_time(world: World, fake_clock: FakeClock) -> None:
    """5,000 parcels with a chat each, copied inside the database."""
    tenant = await world.tenant()
    chat = await talked(world, tenant)
    await booked(world, chat)
    fake_clock.advance(3600)
    async with world.engine.begin() as connection:
        await connection.execute(text("SET LOCAL session_replication_role = replica"))
        await connection.execute(
            text(
                "CREATE TEMP TABLE n AS SELECT i, gen_random_uuid() s, gen_random_uuid() c,"
                " gen_random_uuid() v FROM generate_series(1, 5000) i"
            )
        )
        for table, changed in {
            "shipments": {"id": "s", "awb": "'COPY' || i", "active_case_id": "c"},
            "cases": {"id": "c", "shipment_id": "s", "ndr_id": "'COPY' || i"},
            "conversations": {"id": "v", "shipment_id": "s", "case_id": "c"},
            "messages": {"id": "gen_random_uuid()", "conversation_id": "v", "outbox_id": "NULL"},
        }.items():
            await copy_rows(connection, table, changed)
    started = perf_counter()
    result = await numbers(world, tenant)
    assert result.shipments.value == 5001
    assert result.contacted.numerator == 5001
    async with short_transaction(world.engine) as connection:
        day = date(2026, 12, 22)
        parcels = await read_parcels(connection, staff_of(tenant), None, day, day)
        assert (await read_usage(connection, parcels)).openers == 5001
    assert perf_counter() - started < 5


async def copy_rows(connection: Any, table: str, changed: dict[str, str]) -> None:
    names = [column.name for column in Case.metadata.tables[f"recovery.{table}"].columns]
    values = ", ".join(changed.get(name, f"t.{name}") for name in names)
    only = " WHERE t.kind IN ('opener', 'inbound')" if table == "messages" else ""
    await connection.execute(
        text(
            f"INSERT INTO recovery.{table} ({', '.join(names)})"  # noqa: S608 - our own names
            f" SELECT {values} FROM recovery.{table} t CROSS JOIN n{only}"
        )
    )
