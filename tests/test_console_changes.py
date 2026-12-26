"""The change feed: ordered, complete and never somebody else's."""

import asyncio

import pytest
from sqlalchemy import text, true
from sqlalchemy.ext.asyncio import AsyncConnection

from app.console.changes import BadCursor, Cursor, changes_after, current_cursor
from app.core.events import record_event
from app.core.tenants import Source, TenantContext
from app.db.models import Event
from tests.world import World


async def happen(world: World, connection: AsyncConnection, tenant: TenantContext) -> None:
    await record_event(
        connection, "chat_opened", tenant_id=tenant.id, actor="ai", at=world.clock.now()
    )


async def older_ones_ended(world: World) -> None:
    """Transactions of the whole server count, so another test can hold the feed back."""
    async with world.engine.connect() as connection:
        newest = await connection.scalar(text("SELECT max(tx) FROM recovery.events"))
        async with asyncio.timeout(30):
            while (await current_cursor(connection)).tx <= newest:
                await connection.rollback()
                await asyncio.sleep(0.05)


async def test_every_change_arrives_once_and_in_order(world: World) -> None:
    tenant = await world.tenant()
    async with world.engine.connect() as connection:
        start = await current_cursor(connection)
    for _ in range(5):
        async with world.engine.begin() as connection:
            await happen(world, connection, tenant)
            await happen(world, connection, tenant)
    await older_ones_ended(world)
    seen, cursor = [], start
    async with world.engine.connect() as connection:
        while True:
            page = await changes_after(connection, cursor, Event.tenant_id == tenant.id, limit=3)
            seen += [event.id for event in page.events]
            cursor = Cursor.parse(str(page.cursor))
            if not page.more:
                break
    assert len(seen) == 10
    assert seen == sorted(seen)
    async with world.engine.connect() as connection:
        again = await changes_after(connection, cursor, Event.tenant_id == tenant.id)
    assert (again.events, again.cursor, again.more) == ([], cursor, False)


async def test_a_slow_transaction_holds_back_what_came_after_it(world: World) -> None:
    """Ids alone would show the second change first, and then the first one never."""
    tenant = await world.tenant()
    mine = Event.tenant_id == tenant.id
    async with world.engine.connect() as reader:
        start = await current_cursor(reader)
    async with world.engine.connect() as slow:
        await happen(world, slow, tenant)  # its id is lower, but it is not committed yet
        async with world.engine.begin() as fast:
            await happen(world, fast, tenant)
        async with world.engine.connect() as reader:
            early = await changes_after(reader, start, mine)
        assert early.events == []
        await slow.commit()
    await older_ones_ended(world)
    async with world.engine.connect() as reader:
        late = await changes_after(reader, early.cursor, mine)
    assert len(late.events) == 2


async def test_a_cursor_taken_first_misses_nothing_that_was_still_open(world: World) -> None:
    tenant = await world.tenant()
    async with world.engine.connect() as slow:
        await happen(world, slow, tenant)
        async with world.engine.connect() as reader:
            cursor = await current_cursor(reader)
        await slow.commit()
    await older_ones_ended(world)
    async with world.engine.connect() as reader:
        page = await changes_after(reader, cursor, Event.tenant_id == tenant.id)
    assert len(page.events) == 1


async def test_the_condition_keeps_other_tenants_out(world: World) -> None:
    one = await world.tenant()
    other = await world.tenant(Source.EVAL, key="other-key")
    async with world.engine.connect() as connection:
        start = await current_cursor(connection)
    async with world.engine.begin() as connection:
        await happen(world, connection, other)
    await older_ones_ended(world)
    async with world.engine.connect() as connection:
        assert (await changes_after(connection, start, Event.tenant_id == one.id)).events == []


@pytest.mark.parametrize("raw", ["", "1", "1.", "1.2.3", "-1.2", "1.2 ", "a.b", "9" * 30 + ".1"])
def test_a_broken_cursor_is_refused(raw: str) -> None:
    with pytest.raises(BadCursor):
        Cursor.parse(raw)


async def test_a_cursor_that_is_ahead_of_the_database_is_refused(world: World) -> None:
    """The database was restored from a copy. Nothing would ever come after this cursor."""
    async with world.engine.connect() as connection:
        now = await current_cursor(connection)
        assert not (await changes_after(connection, now, true())).events
        with pytest.raises(BadCursor):
            # Far ahead: transactions of the whole server count, also those of other databases.
            await changes_after(connection, Cursor(now.tx + 1_000_000, 0), true())
