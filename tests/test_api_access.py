"""Who gets in, how long, and that every console route asks."""

from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from pydantic import SecretStr, ValidationError
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.api import chat, demo, desk_actions, ops, session
from app.api import desk as desk_reads
from app.api.deps import changing, cookie_name, signed_in
from app.config import AppEnv, Settings
from app.console.access import MAX_NEW_DEMOS, MAX_NEW_FROM_ONE, MAX_OPEN_DEMOS
from app.db.models import DeskSession, Tenant
from tests.desk_world import DEMO_KEY, PILOT_KEY, STAFF, DeskWorld
from tests.eval_world import captured_logs

OPEN_ROUTES = {
    "/api/demo/session",
    "/api/staff/session",
    # The customer's page has its own key, the token in the path.
    "/api/chat/{token}",
    "/api/chat/{token}/messages",
}

# Health checks and the judges' hooks, which bring their own key.
NOT_CONSOLE = {
    "/healthz",
    "/readyz",
    "/api/meta",
    "/api/eval/conversations",
    "/api/eval/conversations/{conversation_id}/messages",
}


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def test_every_console_route_checks_the_session(desk: DeskWorld) -> None:
    routers = [each.router for each in (chat, demo, desk_reads, desk_actions, ops, session)]
    routes = [
        route
        for router in (*routers, desk_actions.writes)
        for route in router.routes
        if isinstance(route, APIRoute)
    ]
    assert {route.path for route in routes} >= {"/api/session", "/api/session/end"}
    known = set(desk.app.openapi()["paths"])
    assert known <= {route.path for route in routes} | NOT_CONSOLE, "a router this test misses"
    for route in routes:
        if route.path in OPEN_ROUTES:
            continue
        calls = {dependency.call for dependency in route.dependant.dependencies}
        needed = signed_in if route.methods == {"GET"} else changing
        assert needed in calls, f"{route.methods} {route.path} asks nobody who they are"


async def test_a_visitor_enters_without_a_login_and_keeps_the_demo(desk: DeskWorld) -> None:
    browser = await desk.browser()
    assert (await browser.get("/api/session")).status == 401
    first = await browser.enter("/api/demo/session")
    assert first.status == 201
    assert (first.body["kind"], first.body["operator"]) == ("demo", "visitor")
    again = await browser.enter("/api/demo/session")
    assert again.status == 200
    assert again.body == first.body
    assert (await browser.get("/api/session")).body == first.body
    assert await desk.count(Tenant, Tenant.source == "demo") == 1


async def test_two_visitors_get_two_tenants_and_one_shared_key(desk: DeskWorld) -> None:
    one, two = await desk.visitor(), await desk.visitor()
    assert one.csrf != two.csrf
    async with desk.engine.connect() as connection:
        rows = (await connection.execute(select(Tenant).where(Tenant.source == "demo"))).all()
    assert len({row.id for row in rows}) == 2
    assert len({row.credential_id for row in rows}) == 1
    assert {(row.mode, row.partition) for row in rows} == {("autonomous", "house")}


async def test_the_cookie_is_random_strict_and_stored_only_as_a_digest(desk: DeskWorld) -> None:
    with captured_logs() as logs:
        browser = await desk.browser()
        response = await browser.http.post("/api/demo/session", headers={"Origin": "http://test"})
    header = response.headers["set-cookie"].lower()
    assert "httponly" in header
    assert "samesite=strict" in header
    token = browser.http.cookies["desk"]
    assert len(token) >= 43
    assert token not in logs.getvalue()
    assert token not in response.text
    assert DEMO_KEY not in response.text + logs.getvalue()
    async with desk.engine.connect() as connection:
        stored = (await connection.execute(select(DeskSession))).one()
    assert token not in str(tuple(stored))


def test_a_production_cookie_needs_https(make_settings: Callable[..., Settings]) -> None:
    production = make_settings().model_copy(update={"app_env": AppEnv.PRODUCTION})
    assert cookie_name(production).startswith("__Host-")


async def test_a_session_ends_when_left_or_too_old(desk: DeskWorld) -> None:
    left, old = await desk.visitor(), await desk.visitor()
    token = left.http.cookies["desk"]
    assert (await left.post("/api/session/end")).status == 204
    left.http.cookies.set("desk", token)
    assert (await left.get("/api/session")).status == 401
    desk.clock.advance(timedelta(hours=6, minutes=1).total_seconds())
    assert (await old.get("/api/session")).status == 401


async def test_a_change_needs_the_csrf_token_and_our_own_page(desk: DeskWorld) -> None:
    one, two = await desk.visitor(), await desk.visitor()
    path = "/api/session/end"
    assert (await one.post(path, X_CSRF_Token="")).body["error"]["code"] == "csrf"
    assert (await one.post(path, X_CSRF_Token=two.csrf)).body["error"]["code"] == "csrf"
    assert (await one.post(path, X_CSRF_Token="Ã©")).body["error"]["code"] == "csrf"
    foreign = await one.post(path, Origin="https://elsewhere.example")
    assert foreign.body["error"]["code"] == "wrong_origin"
    assert (await one.post(path, Origin="null")).status == 403
    assert (await one.post(path, Sec_Fetch_Site="cross-site")).status == 403
    assert (await one.get("/api/session")).status == 200
    assert (await one.post("/api/demo/session", Origin="https://elsewhere.example")).status == 403


async def test_staff_sign_in_with_an_own_code(desk: DeskWorld) -> None:
    browser = await desk.browser()
    reply = await browser.enter(
        "/api/staff/session", {"name": "agent-one", "code": STAFF["agent-one"]}
    )
    assert (reply.status, reply.body["kind"], reply.body["operator"]) == (201, "staff", "agent-one")
    assert (await browser.get("/api/session")).body["operator"] == "agent-one"
    assert STAFF["agent-one"] not in str(reply.body)
    pilot = await desk.pilot()
    async with desk.engine.connect() as connection:
        session = (await connection.execute(select(DeskSession))).one()
    assert session.tenant_id == pilot.id


async def test_wrong_codes_look_alike_and_are_limited(desk: DeskWorld) -> None:
    browser = await desk.browser()
    attempts = [
        {"name": "agent-one", "code": STAFF["agent-two"]},
        {"name": "nobody", "code": STAFF["agent-one"]},
        {"name": "agent-one", "code": "x"},
        {"name": "agent-one", "code": PILOT_KEY},
        {"name": "agent-one", "code": "Ã©"},
    ]
    replies = [await browser.enter("/api/staff/session", body) for body in attempts]
    assert {(reply.status, str(reply.body)) for reply in replies} == {
        (401, str(replies[0].body)),
    }
    refused = await browser.enter("/api/staff/session", attempts[0])
    assert refused.status == 429
    right = {"name": "agent-one", "code": STAFF["agent-one"]}
    entered = await (await desk.browser()).enter("/api/staff/session", right)
    assert entered.status == 201, "a stranger cannot lock out the staff"
    assert refused.retry_after
    desk.clock.advance(refused.retry_after)
    assert (await browser.enter("/api/staff/session", attempts[0])).status == 401


async def test_a_new_code_ends_the_sessions_of_the_old_one(database: URL) -> None:
    async with DeskWorld.running(database) as before:
        browser = await before.staff("agent-one")
        token = browser.http.cookies["desk"]
    changed = f"agent-one:{STAFF['agent-two']}"
    async with DeskWorld.running(database, staff_access=changed) as after:
        old = await after.browser()
        old.http.cookies.set("desk", token)
        assert (await old.get("/api/session")).status == 401


async def test_removed_staff_are_out_at_once(database: URL) -> None:
    async with DeskWorld.running(database) as before:
        browser = await before.staff("agent-two")
        token = browser.http.cookies["desk"]
    only_one = f"agent-one:{STAFF['agent-one']}"
    async with DeskWorld.running(database, staff_access=only_one) as after:
        old = await after.browser()
        old.http.cookies.set("desk", token)
        assert (await old.get("/api/session")).status == 401


async def test_too_many_demos_wait_for_their_turn(desk: DeskWorld) -> None:
    for _ in range(MAX_NEW_DEMOS):
        await desk.visitor()
    refused = await (await desk.browser()).enter("/api/demo/session")
    assert (refused.status, refused.body["error"]["code"]) == (429, "demo_full")
    assert refused.retry_after
    desk.clock.advance(refused.retry_after + 1)
    await desk.visitor()


async def test_one_address_cannot_take_all_the_demos(database: URL) -> None:
    async with DeskWorld.running(database, client_ip_header="X-Real-Address") as desk:

        async def enter(address: str) -> int:
            browser = await desk.browser()
            return (await browser.post("/api/demo/session", X_Real_Address=address)).status

        assert [await enter("192.0.2.1") for _ in range(MAX_NEW_FROM_ONE)] == [201] * 3
        with captured_logs() as logs:
            assert await enter("192.0.2.1") == 429
        assert await enter("192.0.2.2") == 201
        one_home = [f"2001:db8:0:1::{number}" for number in range(1, 5)]
        assert [await enter(address) for address in one_home] == [201, 201, 201, 429]
        assert "192.0.2.1" not in logs.getvalue()


async def test_without_a_trusted_header_the_address_is_ignored(desk: DeskWorld) -> None:
    """A visitor can write any header, so only the one that the host sets may count."""
    for _ in range(MAX_NEW_FROM_ONE + 1):
        browser = await desk.browser()
        reply = await browser.post("/api/demo/session", X_Forwarded_For="192.0.2.1")
        assert reply.status == 201


async def test_a_demo_that_somebody_left_makes_room(desk: DeskWorld) -> None:
    visitor, staff = await desk.visitor(), await desk.staff()
    assert (await visitor.post("/api/session/end")).status == 204
    assert (await staff.post("/api/session/end")).status == 204
    now = desk.clock.now()
    assert await desk.count(Tenant, Tenant.source == "demo", Tenant.expires_at <= now) == 1
    assert await desk.count(Tenant, Tenant.source == "pilot", Tenant.expires_at.is_(None)) == 1


async def test_a_session_can_change_only_so_much_in_a_minute(desk: DeskWorld) -> None:
    one, two = await desk.visitor(), await desk.visitor()
    path = f"/api/desk/chats/{uuid4()}/take-over"
    codes = [(await one.post(path, {"version": 1})).status for _ in range(61)]
    assert codes == [404] * 60 + [429]
    assert (await one.get("/api/session")).status == 200, "reading goes on"
    assert (await two.post(path, {"version": 1})).status == 404
    desk.clock.advance(60)
    assert (await one.post(path, {"version": 1})).status == 404


async def test_open_demos_have_an_upper_limit(desk: DeskWorld) -> None:
    await desk.visitor()
    async with desk.engine.begin() as connection:
        tenant = (await connection.execute(select(Tenant).where(Tenant.source == "demo"))).one()
        long_ago = tenant.created_at - timedelta(hours=1)
        await connection.execute(
            update(Tenant).where(Tenant.id == tenant.id).values(created_at=long_ago)
        )
    demos = desk.services.tenants
    async with desk.services.engine.begin() as connection:
        for _ in range(MAX_OPEN_DEMOS - 1):
            await demos.add_visitor(connection, SecretStr(DEMO_KEY), expires_at=tenant.expires_at)
        await connection.execute(
            update(Tenant).where(Tenant.source == "demo").values(created_at=long_ago)
        )
    refused = await (await desk.browser()).enter("/api/demo/session")
    assert refused.body["error"]["code"] == "demo_full"
    desk.clock.advance(timedelta(hours=6, minutes=1).total_seconds())
    await desk.visitor()


async def test_without_the_keys_there_is_no_demo_and_no_staff(database: URL) -> None:
    async with DeskWorld.running(
        database, tms_api_key=None, demo_tms_api_key=None, staff_access=None
    ) as desk:
        browser = await desk.browser()
        demo = await browser.enter("/api/demo/session")
        assert (demo.status, demo.body["error"]["code"]) == (503, "demo_unavailable")
        code = {"name": "agent-one", "code": STAFF["agent-one"]}
        assert (await browser.enter("/api/staff/session", code)).status == 401


@pytest.mark.parametrize(
    "value",
    [
        "agent-one",
        "agent-one:short",
        "Agent One:code-of-agent-one-abcdefghijkl",
        "agent-one:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "a-one:code-of-agent-one-abcdefghijkl,a-one:code-of-agent-two-abcdefghijkl",
        "a-one:code-of-agent-one-abcdefghijkl,a-two:code-of-agent-one-abcdefghijkl",
        "",
    ],
)
def test_a_weak_staff_list_does_not_start(
    make_settings: Callable[..., Settings], value: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        make_settings(staff_access=value or ",")
    assert "code-of" not in str(caught.value)


def test_the_demo_may_not_use_our_own_key(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValidationError) as caught:
        make_settings(tms_api_key="same-key", demo_tms_api_key="same-key")
    assert "same-key" not in str(caught.value)
