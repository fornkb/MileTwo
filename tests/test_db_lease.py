"""The lease must give one leader, and a stale leader must be unable to write."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.engine import create_engine, short_transaction
from app.db.lease import LeaseLost, LeaseStore, LeaseToken, assert_fence
from app.worker import LeaderWorker
from tests.conftest import FakeClock

LONG = timedelta(seconds=30)
EXPIRE = text("UPDATE recovery.worker_leases SET expires_at = clock_timestamp()")


async def acquired(store: LeaseStore) -> LeaseToken:
    token = await store.acquire(uuid4())
    assert token is not None
    return token


async def expire(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(EXPIRE)


async def test_one_holder_at_a_time(engine: AsyncEngine) -> None:
    store = LeaseStore(engine, ttl=LONG)
    token = await acquired(store)
    assert token.fence == 1
    assert await store.acquire(uuid4()) is None
    assert await store.renew(token)


async def test_simultaneous_starters_get_exactly_one_leader(database: URL) -> None:
    engines = [create_engine(database) for _ in range(6)]
    try:
        for expected_fence in (1, 2, 3):
            results = await asyncio.gather(
                *(
                    LeaseStore(engine, ttl=LONG).acquire(uuid4())
                    for engine in engines
                    for _ in range(4)
                )
            )
            winners = [token for token in results if token is not None]
            assert [token.fence for token in winners] == [expected_fence]
            await expire(engines[0])
    finally:
        await asyncio.gather(*(engine.dispose() for engine in engines))


async def test_takeover_fences_out_the_old_leader(engine: AsyncEngine) -> None:
    store = LeaseStore(engine, ttl=LONG)
    old = await acquired(store)
    await expire(engine)
    assert not await store.renew(old), "an expired lease must not be revived"
    new = await acquired(store)
    assert new.fence == old.fence + 1
    assert not await store.renew(old)
    assert not await store.release(old)
    with pytest.raises(LeaseLost):
        async with short_transaction(engine) as connection:
            await assert_fence(connection, old)
    async with short_transaction(engine) as connection:
        await assert_fence(connection, new)


async def test_release_lets_a_successor_start_at_once(engine: AsyncEngine) -> None:
    store = LeaseStore(engine, ttl=LONG)
    assert await store.release(await acquired(store))
    assert (await acquired(store)).fence == 2


async def test_a_lost_acquire_reply_does_not_lock_us_out(engine: AsyncEngine) -> None:
    store, holder = LeaseStore(engine, ttl=LONG), uuid4()
    unseen = await store.acquire(holder)
    token = await store.acquire(holder)
    assert unseen is not None
    assert token is not None
    assert token.fence == unseen.fence + 1
    assert not await store.renew(unseen)
    assert await store.acquire(uuid4()) is None


async def test_fenced_work_finishes_before_a_takeover(engine: AsyncEngine) -> None:
    store = LeaseStore(engine, ttl=timedelta(milliseconds=300))
    token = await acquired(store)
    async with short_transaction(engine) as connection:
        await assert_fence(connection, token)
        await asyncio.sleep(0.4)
        successor = asyncio.create_task(store.acquire(uuid4()))
        await asyncio.sleep(0.3)
        assert not successor.done(), "takeover must wait for the leader's open transaction"
    taken = await successor
    assert taken is not None
    assert taken.fence == token.fence + 1


async def test_worker_holds_renews_and_recovers_the_lease(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    worker = LeaderWorker(engine, fake_clock)
    assert worker.leadership is None
    await worker.tick()
    first = worker.leadership
    assert first is not None
    await worker.tick()
    assert worker.leadership == first

    fake_clock.advance(31)
    assert worker.leadership is None, "without a renewal we must stop trusting the lease"

    await expire(engine)
    await worker.tick()
    assert worker.leadership is not None
    assert worker.leadership.fence == first.fence + 1


async def test_standby_takes_over_when_the_leader_stops(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    leader, standby = (LeaderWorker(engine, fake_clock) for _ in range(2))
    await leader.tick()
    await standby.tick()
    assert standby.leadership is None
    await leader.stop()
    assert leader.leadership is None
    await standby.tick()
    assert standby.leadership is not None


async def test_worker_survives_a_failing_tick(
    engine: AsyncEngine, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = LeaderWorker(engine, fake_clock, heartbeat_seconds=0.01)
    attempts = 0

    async def unstable() -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(worker, "tick", unstable)
    worker.start()
    async with asyncio.timeout(5):
        while attempts < 3:
            await asyncio.sleep(0.02)
    await worker.stop()
