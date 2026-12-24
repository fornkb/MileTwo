"""The change feed over HTTP: in order, once, only one's own, and only safe fields."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy.engine import URL

from tests.desk_world import Browser, DeskWorld
from tests.test_console_case import Desk

PATH = "/api/desk/changes"


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[Desk]:
    async with DeskWorld.running(database) as world:
        yield Desk(world, await world.staff(), await world.pilot())


async def feed(browser: Browser, **params: Any) -> dict[str, Any]:
    reply = await browser.get(PATH, **params)
    assert reply.status == 200, reply.body
    return reply.body


async def until(browser: Browser, cursor: str, last: str, **params: Any) -> list[dict[str, Any]]:
    """Read on from the cursor until this type arrives. Other databases can hold it back."""
    seen: list[dict[str, Any]] = []
    async with asyncio.timeout(30):
        while not any(change["type"] == last for change in seen):
            page = await feed(browser, after=cursor, **params)
            cursor, seen = page["cursor"], seen + page["changes"]
            if not page["changes"]:
                await asyncio.sleep(0.05)
    return seen


async def test_changes_arrive_in_order_and_once(desk: Desk) -> None:
    case_id = await desk.chat()
    start = (await desk.look(case_id))["cursor"]
    await desk.say("tomorrow evening")
    await desk.say("yes")
    seen = await until(desk.staff, start, "outcome_delivered", case_id=case_id)
    types = [change["type"] for change in seen if change["type"] not in ("case_opened",)]
    assert types[-6:] == [
        "message_received",
        "offer_shown",
        "message_received",
        "write_enqueued",
        "write_succeeded",
        "outcome_delivered",
    ]
    assert len({change["cursor"] for change in seen}) == len(seen)
    assert {change["case_id"] for change in seen} == {case_id}, "also for events of the chat only"
    assert set(seen[0]) == {"cursor", "at", "type", "case_id", "conversation_id", "awb"}
    raw = json.dumps(seen)
    for secret in ("Sentinel", "90000002", "tomorrow", "Synthetic"):
        assert secret not in raw

    # A page that lost its connection goes on from the last change it has seen.
    middle = next(change for change in seen if change["type"] == "write_enqueued")
    again = await feed(desk.staff, after=middle["cursor"], case_id=case_id)
    assert [change["type"] for change in again["changes"]] == types[-2:]
    end = await feed(desk.staff, after=again["cursor"], case_id=case_id)
    assert (end["changes"], end["more"], end["cursor"]) == ([], False, again["cursor"])


async def test_without_a_cursor_it_only_says_where_it_stands(desk: Desk) -> None:
    await desk.chat()
    now = await feed(desk.staff)
    assert (now["changes"], now["more"]) == ([], False)
    await desk.say("I want to talk to a person")
    seen = await until(desk.staff, now["cursor"], "reply_sent")
    assert seen[-1]["awb"].startswith("FAKE")


async def test_nobody_hears_about_the_parcels_of_others(desk: Desk) -> None:
    visitor = await desk.world.visitor()
    start = (await feed(visitor))["cursor"]
    case_id = await desk.chat("tomorrow evening")
    assert await until(desk.staff, start, "offer_shown")
    theirs = await feed(visitor, after=start)
    assert case_id not in {change["case_id"] for change in theirs["changes"]}
    assert (await (await desk.world.browser()).get(PATH)).status == 401


async def test_staff_hear_of_the_demo_only_when_they_ask(desk: Desk) -> None:
    start = (await feed(desk.staff))["cursor"]
    visitor = await desk.world.visitor()
    await until(visitor, start, "chat_opened")
    assert (await feed(desk.staff, after=start))["changes"] == []
    assert await until(desk.staff, start, "chat_opened", source="demo")


@pytest.mark.parametrize("cursor", ["", "abc", "1", "1.2.3", "-1.0"])
async def test_a_broken_cursor_is_refused(desk: Desk, cursor: str) -> None:
    reply = await desk.staff.get(PATH, after=cursor)
    assert (reply.status, reply.body["error"]["code"]) == (422, "bad_cursor")
