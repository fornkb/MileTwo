"""Settings, numbers and test reports over HTTP: who sees what, and what a save changes."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.api.ops import report_path
from app.db.models import BrandSettings, Case, DeskSession, Event, Tenant
from app.tms.types import Lane
from tests.desk_world import DEMO_KEY, PILOT_KEY, Browser, DeskWorld

PATH = "/api/desk/settings"
BRAND = "Sentinel Brand"


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def tenant_of(desk: DeskWorld, browser: Browser) -> Any:
    """The tenant of this browser's session. Tests create their visitors one by one."""
    assert browser.csrf
    async with desk.engine.connect() as connection:
        rows = await connection.execute(select(DeskSession.id, DeskSession.tenant_id))
        access = desk.services.access
        assert access is not None
        for row in rows:
            if access._keys.csrf_token(row.id) == browser.csrf:
                return row.tenant_id
    raise AssertionError("no such session")


async def parcel(desk: DeskWorld, tenant_id: Any, key: str) -> str:
    awb = desk.new_parcel(key, brand=BRAND)
    await desk.services.hints.read_parcel(tenant_id, awb, lane=Lane.START, by="direct")
    return awb


async def changes(desk: DeskWorld) -> list[tuple[str, str, str, str]]:
    async with desk.engine.connect() as connection:
        rows = await connection.execute(
            select(Event).where(Event.type == "settings_changed").order_by(Event.id)
        )
        return [
            (row.actor, row.data["kind"], row.data["from_state"], row.data["to_state"])
            for row in rows
        ]


async def test_the_defaults_come_from_the_environment(desk: DeskWorld) -> None:
    body = (await (await desk.staff()).get(PATH)).body
    assert (body["source"], body["mode"]) == ("pilot", "autonomous")
    assert body["remind_after_minutes"] == {"value": None, "default": 60}
    assert body["ai"] == {"enabled": True, "allowed_here": False, "in_use": False}
    assert body["quiet_hours"]["window"] is None
    assert any("Test conversations always run" in note for note in body["notes"])


async def test_quiet_hours_are_shown_and_cannot_be_changed(database: URL) -> None:
    async with DeskWorld.running(database, quiet_hours="21:00-11:00") as desk:
        staff, visitor = await desk.staff(), await desk.visitor()
        shown = (await staff.get(PATH)).body["quiet_hours"]
        assert (shown["window"], shown["applies"], shown["quiet_now"]) == (
            "21:00-11:00",
            True,
            True,
        )
        assert (await visitor.get(PATH)).body["quiet_hours"]["applies"] is False
        assert (await staff.patch(PATH, {"quiet_hours": "off"})).status == 422


async def test_a_save_changes_only_what_was_sent_and_leaves_an_event(desk: DeskWorld) -> None:
    staff = await desk.staff()
    first = await staff.patch(PATH, {"mode": "paused", "remind_after_minutes": 15})
    assert first.status == 200
    second = await staff.patch(PATH, {"ai_enabled": False})
    assert second.body["mode"] == "paused"
    assert second.body["remind_after_minutes"]["value"] == 15
    assert second.body["ai"]["enabled"] is False
    third = await staff.patch(PATH, {"remind_after_minutes": None, "mode": "paused"})
    assert third.body["remind_after_minutes"]["value"] is None
    actor = "operator:agent-one"
    assert await changes(desk) == [
        (actor, "mode", "autonomous", "paused"),
        (actor, "remind_after_minutes", "default", "15"),
        (actor, "ai_enabled", "on", "off"),
        (actor, "remind_after_minutes", "15", "default"),
    ]


async def test_two_people_saving_at_the_same_time_both_keep_their_change(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    await parcel(desk, pilot.id, PILOT_KEY)
    one, two = await desk.staff("agent-one"), await desk.staff("agent-two")
    replies = await asyncio.gather(
        one.patch(PATH, {"mode": "paused", "brands": [{"brand": BRAND, "tone": "formal"}]}),
        two.patch(
            PATH, {"hand_over_after_minutes": 5, "brands": [{"brand": BRAND, "languages": ["ta"]}]}
        ),
    )
    assert [reply.status for reply in replies] == [200, 200]
    body = (await one.get(PATH)).body
    assert (body["mode"], body["hand_over_after_minutes"]["value"]) == ("paused", 5)
    (brand,) = body["brands"]
    assert (brand["tone"], brand["languages"]) == ("formal", ["ta"])
    assert brand["actions"] == body["all_actions"]


async def test_a_switch_does_not_bring_back_what_somebody_else_took_out(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    await parcel(desk, pilot.id, PILOT_KEY)
    one, two = await desk.staff("agent-one"), await desk.staff("agent-two")

    def switch(**what: list[str]) -> dict[str, Any]:
        return {"brands": [{"brand": BRAND, **what}]}

    await one.patch(PATH, switch(turn_off=["ta", "rto"]))
    body = (await two.patch(PATH, switch(turn_off=["hi"]))).body  # their page still shows Tamil
    assert body["brands"][0]["languages"] == ["en", "hi-Latn"]
    assert "rto" not in body["brands"][0]["actions"]
    body = (await two.patch(PATH, switch(turn_on=["ta"]))).body
    assert body["brands"][0]["languages"] == ["en", "hi-Latn", "ta"]
    refused = await one.patch(PATH, switch(turn_off=["en", "hi-Latn", "ta"]))
    assert (refused.status, refused.body["error"]["code"]) == (422, "nothing_left")
    assert (await two.get(PATH)).body == body


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "off"},
        {"brands": [{"brand": BRAND, "turn_on": ["fr"]}]},
        {"mode": None},
        {"ai_enabled": "yes"},
        {"remind_after_minutes": 0},
        {"hand_over_after_minutes": 1441},
        {"remind_after_minutes": 2.5},
        {"openers_enabled": True},
        {"tenant_id": "00000000-0000-0000-0000-000000000000"},
        {"brands": [{"brand": BRAND, "tone": "rude"}]},
        {"brands": [{"brand": BRAND, "languages": []}]},
        {"brands": [{"brand": BRAND, "languages": ["fr"]}]},
        {"brands": [{"brand": BRAND, "actions": ["refund"]}]},
        {"brands": [{"brand": BRAND, "actions": []}]},
        {"brands": [{"brand": BRAND, "operator_contact": "x"}]},
        {"brands": [{"brand": BRAND}, {"brand": BRAND}]},
    ],
)
async def test_other_values_are_refused(desk: DeskWorld, body: dict[str, Any]) -> None:
    staff = await desk.staff()
    assert (await staff.patch(PATH, body)).status == 422
    assert await changes(desk) == []


async def test_brands_of_other_people_are_unknown_and_nothing_is_saved(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    await parcel(desk, pilot.id, PILOT_KEY)
    visitor = await desk.visitor()
    assert BRAND not in str((await visitor.get(PATH)).body)
    reply = await visitor.patch(
        PATH, {"mode": "paused", "brands": [{"brand": BRAND, "tone": "formal"}]}
    )
    assert (reply.status, reply.body["error"]["code"]) == (422, "unknown_brand")
    assert (await visitor.get(PATH)).body["mode"] == "autonomous"
    assert await desk.count(BrandSettings) == 0


async def test_nobody_changes_the_settings_of_somebody_else(desk: DeskWorld) -> None:
    staff, one, two = await desk.staff(), await desk.visitor(), await desk.visitor()
    assert (await one.patch(PATH, {"mode": "paused"})).status == 200
    assert (await two.get(PATH)).body["mode"] == "autonomous"
    assert (await staff.get(PATH)).body["mode"] == "autonomous"
    assert await desk.count(Tenant, Tenant.mode == "paused") == 1
    assert (await (await desk.browser()).get(PATH)).status == 401
    one.csrf = two.csrf
    assert (await one.patch(PATH, {"mode": "autonomous"})).status == 403


# --- Numbers


async def test_the_numbers_of_a_visitor_are_their_own(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    for _ in range(2):
        await parcel(desk, pilot.id, PILOT_KEY)
    staff, visitor = await desk.staff(), await desk.visitor()
    await parcel(desk, await tenant_of(desk, visitor), DEMO_KEY)
    reply = await staff.get("/api/desk/metrics")
    assert reply.status == 200, reply.body
    assert (reply.body["from_day"], reply.body["to_day"]) == ("2026-12-15", "2026-12-21")
    assert reply.body["sources"] == ["pilot"]
    assert reply.body["metrics"]["shipments"]["value"] == 2
    assert reply.body["metrics"]["rescued"]["label"] == "N/A"
    other = await visitor.get("/api/desk/metrics", source=["pilot", "eval"])
    assert other.body["metrics"]["shipments"]["value"] == 0
    async with desk.engine.connect() as connection:
        own = await connection.scalars(
            select(Case.shipment_id).where(Case.tenant_id == await tenant_of(desk, visitor))
        )
        expected = len(set(own))
    mine = (await visitor.get("/api/desk/metrics")).body["metrics"]["shipments"]["value"]
    assert mine >= expected >= 1  # the first parcels of the demo may still arrive


async def test_ranges_that_make_no_sense_are_refused(desk: DeskWorld) -> None:
    staff, path = await desk.staff(), "/api/desk/metrics"
    good = {"from": "2026-09-21", "to": "2026-12-21"}  # 92 days
    assert (await staff.get(path, **good)).status == 200
    for bad in (
        {**good, "from": "2026-09-20"},
        {"from": "2026-12-22", "to": "2026-12-21"},
        {"from": "0001-01-01", "to": "0001-01-02"},
        {"to": "9999-12-31"},
        {"from": "yesterday"},
        {"source": "real"},
    ):
        assert (await staff.get(path, **bad)).status == 422, bad
    assert (await (await desk.browser()).get(path)).status == 401


async def test_the_day_filter_works_over_http(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    await parcel(desk, pilot.id, PILOT_KEY)
    async with desk.engine.begin() as connection:
        await connection.execute(update(Case).values(attempted_at=desk.clock.now().replace(day=1)))
    path = "/api/desk/metrics"
    assert (await staff.get(path)).body["metrics"]["shipments"]["value"] == 0
    day = {"from": "2026-12-01", "to": "2026-12-01"}
    assert (await staff.get(path, **day)).body["metrics"]["shipments"]["value"] == 1


# --- Test reports


def tally(total: int, passed: int) -> dict[str, Any]:
    return {
        "total": total,
        "passed": passed,
        "by_language": [{"name": "hi-Latn", "total": total, "passed": passed}],
        "by_outcome": [{"name": "reattempt", "total": total, "passed": passed}],
    }


async def test_a_report_is_shown_only_when_there_is_a_sound_one(
    desk: DeskWorld, tmp_path: Path
) -> None:
    file = tmp_path / "latest.json"
    desk.app.dependency_overrides[report_path] = lambda: file
    staff, path = await desk.staff(), "/api/desk/tests"
    assert (await (await desk.browser()).get(path)).status == 401
    nothing = (await staff.get(path)).body
    assert (nothing["available"], nothing["reason"]) == (False, "No test report yet.")

    report = {
        "generated_at": "2026-12-21T10:00:00+05:30",
        "revision": "abc123",
        "source": "synthetic",
        "rules": tally(10, 7),
        "ai": None,
    }
    file.write_text(json.dumps(report), encoding="utf-8")
    shown = (await staff.get(path)).body
    assert shown["available"] is True
    assert shown["report"]["rules"]["by_language"][0]["passed"] == 7
    assert shown["report"]["ai"] is None

    for broken in (
        "{",
        json.dumps({**report, "transcript": "SENTINEL"}),
        json.dumps({**report, "rules": tally(1, 2)}),
        json.dumps({**report, "generated_at": "2026-12-21T10:00:00"}),
    ):
        file.write_text(broken, encoding="utf-8")
        reply = (await staff.get(path)).body
        assert (reply["available"], reply["report"]) == (False, None)
        assert "SENTINEL" not in str(reply)
