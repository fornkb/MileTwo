"""Only a real, current and allowed yes becomes a write, and it becomes exactly one."""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import Executable, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.locks import lock_shipment
from app.core.rules import PaymentChange, Return, Slot, canonical_payload
from app.core.tenants import Source, TenantRefused
from app.crypto import SealBroken
from app.db.engine import create_engine, short_transaction
from app.db.models import (
    BrandSettings,
    Case,
    Conversation,
    Event,
    Message,
    OptOut,
    Outbox,
    Proposal,
    Tenant,
)
from app.outbox.enqueue import Enqueued, GateFacts, Refused, enqueue_confirmed
from app.tms.types import Action, Lane
from tests.conftest import FakeClock
from tests.world import World


async def refused(world: World, confirmation: object) -> str:
    answer = await world.confirm(confirmation)  # type: ignore[arg-type]
    assert isinstance(answer, Refused), answer
    return answer.reason


async def test_the_yes_must_match_the_offer(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    old = await world.propose(chat, world.slot(1))
    yes = await world.propose(chat, world.slot(2))
    assert await refused(world, old) == "not_pending", "a newer offer replaced it"
    assert await refused(world, replace(yes, digest=old.digest)) == "digest_mismatch"
    assert await refused(world, replace(yes, proposal_id=uuid4())) == "unknown_proposal"
    assert await refused(world, replace(yes, turn=yes.turn - 1)) == "confirmed_before_shown"
    assert await refused(world, replace(yes, actor="operator:op-1")) == "not_owner"
    assert await refused(world, replace(yes, tenant_id=uuid4())) == "unknown_conversation"
    assert isinstance(await world.confirm(yes), Enqueued)
    assert await world.count(Event, Event.type == "write_refused") == 5


async def test_policy_dates_and_the_callers_gate_can_all_refuse(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    chat = await world.open_chat(tenant)
    assert await refused(world, await world.propose(chat, world.slot(0, Slot.AFTERNOON))) == (
        "slot_over"
    )
    assert await refused(world, await world.propose(chat, world.slot(-1))) == "date_past"
    assert await refused(world, await world.propose(chat, world.slot(4))) == "date_too_far"
    fake_clock.advance(2 * 86400)  # Thursday. Sunday is now inside the window
    assert await refused(world, await world.propose(chat, world.slot(3))) == "sunday"

    async def no(facts: GateFacts) -> str | None:
        assert facts.proposal.action == "reattempt"
        return "caller_says_no"

    yes = await world.propose(chat, world.slot(1))
    answer = await enqueue_confirmed(world.engine, world.keyring, fake_clock, yes, no)
    assert answer == Refused("caller_says_no")

    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="paused"))
    assert await refused(world, yes) == "paused"
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="autonomous"))
        brand = await connection.scalar(select(Case.brand))
        await connection.execute(
            insert(BrandSettings).values(
                tenant_id=tenant.id,
                brand=brand,
                languages=["en"],
                actions=["address"],
                tone="formal",
                updated_at=fake_clock.now(),
            )
        )
    assert await refused(world, yes) == "action_not_allowed"
    assert await world.count(Outbox) == 0


async def test_many_copies_of_one_yes_make_one_booking(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    yes = await world.propose(chat, world.slot())
    answers = await asyncio.gather(*(world.confirm(yes) for _ in range(20)))
    ids = {answer.outbox_id for answer in answers if isinstance(answer, Enqueued)}
    assert len(ids) == 1
    assert sum(isinstance(a, Enqueued) and a.created for a in answers) == 1
    (write,) = ids
    await asyncio.gather(*(world.dispatch(write, seconds=600) for _ in range(6)))
    assert (await world.write_row(write)).state == "SUCCEEDED"
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert world.tms.bookings(chat.awb) == 1


async def test_a_booking_and_a_return_at_the_same_moment(world: World) -> None:
    """Two processes, two different offers, one parcel: only one may win."""
    tenant = await world.tenant()
    for _ in range(4):
        chat = await world.open_chat(tenant)
        booking = await world.propose(chat, world.slot())
        # The second offer replaces the first one, unless the first yes is already stored.
        returned, booked = await asyncio.gather(
            _propose_and_confirm_return(world, chat), world.confirm(booking)
        )
        writes = await world.count(Outbox, Outbox.shipment_id == chat.shipment_id)
        assert writes == 1, (returned, booked)


async def _propose_and_confirm_return(world: World, chat: object) -> object:
    offer = await world.propose(chat, Return(reason="CUSTOMER_REFUSED"), Action.RTO)  # type: ignore[arg-type]
    return await world.confirm(offer)


async def violated(world: World, statement: Executable) -> str | None:
    """The name of the constraint that stops this statement."""
    with pytest.raises(IntegrityError) as caught:
        async with short_transaction(world.engine) as connection:
            await connection.execute(statement)
    name: str | None = caught.value.orig.diag.constraint_name  # type: ignore[union-attr]
    return name


async def test_the_database_refuses_what_the_code_should_never_try(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    chat = await world.open_chat(tenant)
    write = await world.write_row(await world.enqueue(chat, world.slot()))
    other = await world.open_chat(await world.tenant(Source.EVAL, key="fake-judge"))

    def copy(**changes: object) -> dict[str, object]:
        row = {**write._mapping, "id": uuid4(), "idempotency_key": uuid4().hex, **changes}
        return {key: value for key, value in row.items() if key != "baseline"}

    attempts = {
        "fk_outbox_exact_proposal": copy(state="FAILED", revision=9),
        "ck_outbox_only_opt_out_skips_proposal": copy(proposal_id=None, action="rto"),
        "fk_outbox_tenant_id_shipment_id_case_id_cases": copy(
            action="opt_out", proposal_id=None, shipment_id=other.shipment_id
        ),
        "ck_outbox_success_has_evidence": copy(state="SUCCEEDED"),
        "ck_outbox_uncertainty_is_sticky": copy(state="UNCERTAIN"),
    }
    # Three indexes stop a second booking. Postgres reports whichever it checks first.
    second = await violated(world, insert(Outbox).values(copy(revision=2)))
    guards = ("uq_outbox_same_action", "uq_outbox_one_final_outcome", "uq_outbox_one_unsettled")
    assert second in guards
    for constraint, values in attempts.items():
        assert await violated(world, insert(Outbox).values(values)) == constraint

    await world.stop(chat)
    fixed = [
        update(Outbox).values(payload=b"x"),
        update(Outbox).values(idempotency_key="x"),
        update(Proposal).values(digest="x"),
        update(Message).values(body=b"x"),
        update(Event).values(type="x"),
        update(OptOut).values(subject="x"),
    ]
    for statement in fixed:
        with pytest.raises(IntegrityError, match="rows are fixed"):
            async with short_transaction(world.engine) as connection:
                await connection.execute(statement)
    with pytest.raises(IntegrityError, match="rows are fixed"):
        async with short_transaction(world.engine) as connection:
            await connection.execute(OptOut.__table__.delete())  # type: ignore[attr-defined]


async def test_one_final_outcome_holds_across_the_ndrs_of_a_parcel(world: World) -> None:
    """The guard is on the parcel, not on the case. Checked in the database itself."""
    chat = await world.open_chat(await world.tenant())
    first = await world.write_row(await world.enqueue(chat, world.slot()))
    assert (await world.dispatch(first.id)).state == "SUCCEEDED"
    async with world.engine.begin() as connection:
        await connection.execute(update(Conversation).values(state="COLLECTING"))
    offer = await world.propose(chat, Return(reason="CUSTOMER_REFUSED"), Action.RTO)
    proposal = select(Proposal).where(Proposal.id == offer.proposal_id)
    async with world.engine.connect() as connection:
        rto = (await connection.execute(proposal)).one()
    row = {**first._mapping, "id": uuid4(), "idempotency_key": "k", "state": "PENDING"}
    row |= {"action": "rto", "revision": rto.revision, "digest": rto.digest, "proposal_id": rto.id}
    del row["baseline"], row["receipt"]
    assert await violated(world, insert(Outbox).values(row)) == "uq_outbox_one_final_outcome"


async def test_a_judge_key_and_our_key_never_mix(world: World) -> None:
    ours = await world.tenant(Source.PILOT, key="fake-ours")
    demo = await world.tenant(Source.DEMO, key="fake-ours")
    judge = await world.tenant(Source.EVAL, key="fake-judge")
    assert ours.id != demo.id
    assert ours.credential.id == demo.credential.id, "one key has one call budget"
    with pytest.raises(TenantRefused, match="key_in_other_partition"):
        await world.tenant(Source.EVAL, key="fake-ours")
    with pytest.raises(TenantRefused, match="key_in_other_partition"):
        await world.tenant(Source.PILOT, key="fake-judge")
    reserved = World.build(world.engine, world.clock, tms_api_key="fake-reserved")
    with pytest.raises(TenantRefused, match="reserved_key"):
        await reserved.tenant(Source.EVAL, key="fake-reserved")
    assert "fake-judge" not in repr(judge)
    weaker = update(Tenant).where(Tenant.id == ours.id).values(identity_policy="shipment")
    assert await violated(world, weaker) == "ck_tenants_identity_policy_follows_source"
    moved = (
        update(Tenant).where(Tenant.id == ours.id).values(source="eval", identity_policy="shipment")
    )
    assert await violated(world, moved) == "ck_tenants_partition_follows_source"


async def test_an_expired_judge_tenant_can_no_longer_write(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant(Source.EVAL, key="fake-judge"))
    write = await world.enqueue(chat, PaymentChange(), Action.PAYMENT_MODE)
    fake_clock.advance(15 * 86400)
    done = await world.dispatch(write, lane=Lane.RECONCILE)
    assert (done.state, done.reason) == ("CANCELLED", "tenant_expired")


async def test_sealed_payloads_do_not_open_elsewhere(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.write_row(await world.enqueue(chat, world.slot()))
    raw = world.keyring.open(write.payload, f"outbox.payload:{write.id}")
    assert raw == canonical_payload(world.slot())
    for sealed, context in (
        (write.payload, f"outbox.payload:{uuid4()}"),
        (write.payload[:-1] + bytes([write.payload[-1] ^ 1]), f"outbox.payload:{write.id}"),
        (b"\x02" + write.payload[1:], f"outbox.payload:{write.id}"),
        (b"", f"outbox.payload:{write.id}"),
    ):
        with pytest.raises(SealBroken):
            world.keyring.open(sealed, context)


async def test_an_abandoned_transaction_stores_nothing(world: World, engine: AsyncEngine) -> None:
    """The yes, its event and the write are one unit."""
    chat = await world.open_chat(await world.tenant())
    yes = await world.propose(chat, world.slot())

    async def crash(_facts: GateFacts) -> str | None:
        raise RuntimeError("process died here")

    with pytest.raises(RuntimeError):
        await enqueue_confirmed(world.engine, world.keyring, world.clock, yes, crash)
    assert await world.count(Outbox) == 0
    assert await world.count(Proposal, Proposal.status == "PENDING") == 1

    second = create_engine(engine.url)
    try:
        async with short_transaction(second) as connection:  # its locks are gone as well
            await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
    finally:
        await second.dispose()
    assert (await world.chat_row(chat)).state == "AWAITING_CONFIRMATION"
    assert await world.count(Conversation, Conversation.state == "WRITING") == 0
