"""Two made-up brands side by side: tone, actions and languages, and STOP in every policy.

The rules for one brand alone are in tests/test_agent_policy.py, and who may change a policy
is in tests/test_api_settings.py.
"""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL

from app.core.tenants import Source
from app.db.models import ALL_ACTIONS, ALL_LANGUAGES, BrandSettings, Conversation, OptOut, Outbox
from tests.desk_world import DeskWorld
from tests.eval_world import KEY, script
from tests.test_api_chat import phone
from tests.test_api_demo import ready

WARM, STRICT = "Mango Tree Toys", "Granite Office Supply"
POLICIES: dict[str, dict[str, Any]] = {
    WARM: {"tone": "friendly", "languages": ALL_LANGUAGES, "actions": ALL_ACTIONS},
    STRICT: {"tone": "formal", "languages": ["en"], "actions": ["reattempt"]},
}


@pytest.fixture
async def world(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as running:
        for brand, policy in POLICIES.items():
            await allow(running, brand, **policy)
        yield running


async def allow(world: DeskWorld, brand: str, **policy: Any) -> None:
    """Store the policy of a brand for the tenant of the judge's key."""
    if KEY not in world.tms.tenants:
        world.tms.create_tenant(KEY)
    tenant = await world.services.tenants.register(SecretStr(KEY), Source.EVAL)
    values = {
        "tone": "friendly",
        "languages": ALL_LANGUAGES,
        "actions": ALL_ACTIONS,
        **policy,
        "updated_at": world.clock.now(),
    }
    values = {name: list(v) if isinstance(v, tuple) else v for name, v in values.items()}
    async with world.engine.begin() as connection:
        await connection.execute(
            insert(BrandSettings)
            .values(tenant_id=tenant.id, brand=brand, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "brand"], set_=values)
        )


async def start(world: DeskWorld, brand: str, language: str = "en") -> tuple[str, str, str]:
    """AWB, conversation id and opener. In Lucknow Hindi is written in its own script."""
    awb = world.new_parcel(brand=brand, language=language, city="Lucknow")
    reply = await world.judge.start(awb)
    return awb, reply.conversation_id, reply.text


async def why(world: DeskWorld, conversation_id: str) -> str | None:
    async with world.engine.connect() as connection:
        reason: str | None = await connection.scalar(
            select(Conversation.unresolved_reason).where(Conversation.id == UUID(conversation_id))
        )
        return reason


async def writes(world: DeskWorld) -> int:
    return await world.count(Outbox, Outbox.action != "opt_out")


# --- Each brand its own policy


async def test_each_brand_speaks_in_its_own_tone(world: DeskWorld) -> None:
    _, _, warm = await start(world, WARM)
    _, _, strict = await start(world, STRICT)
    assert warm.startswith(f"Hi! We couldn't reach you to deliver your {WARM} order.")
    assert strict.startswith(f"Hello. We couldn't reach you to deliver your {STRICT} order.")


@pytest.mark.parametrize(
    ("wish", "offered"),
    [
        ("please return the order", "return"),
        ("I want to pay online", "online"),
    ],
)
async def test_each_brand_offers_only_its_own_actions(
    world: DeskWorld, wish: str, offered: str
) -> None:
    _, warm, _ = await start(world, WARM)
    _, strict, _ = await start(world, STRICT)
    assert offered in (await world.judge.say(warm, wish)).text.lower()
    assert await world.state(warm) == "AWAITING_CONFIRMATION"
    refusal = (await world.judge.say(strict, wish)).text
    assert refusal.startswith("I can't do that for this order here.")
    assert await world.state(strict) == "COLLECTING"
    await world.judge.say(strict, "yes")
    assert await writes(world) == 0, "a yes to the refusal books nothing"


async def test_the_strict_brand_can_still_do_what_it_allows(world: DeskWorld) -> None:
    awb, strict, _ = await start(world, STRICT)
    await world.judge.say(strict, "tomorrow evening")
    await world.judge.say(strict, "yes")
    assert world.booked(awb) == ("2026-12-22", "evening")


@pytest.mark.parametrize(
    ("language", "words", "written_in"),
    [("ta", "நாளை மாலை", "tamil"), ("hi", "कल शाम", "devanagari")],
)
async def test_each_brand_answers_only_in_its_languages(
    world: DeskWorld, language: str, words: str, written_in: str
) -> None:
    _, warm, first = await start(world, WARM, language)
    _, strict, other = await start(world, STRICT, language)
    assert (script(first), script(other)) == (written_in, "latin")
    assert script((await world.judge.say(warm, words)).text) == written_in
    answer = (await world.judge.say(strict, words)).text
    assert answer.isascii(), "understood, and answered in the one language of this brand"
    assert await world.state(strict) == "AWAITING_CONFIRMATION"


# --- A change between the offer and the yes


@pytest.mark.parametrize(
    ("wish", "left"),
    [
        ("please return the order", ["reattempt"]),
        ("I want to pay online", ["reattempt", "rto"]),
        ("tomorrow evening", ["address"]),
    ],
)
async def test_a_policy_that_changes_before_the_yes_wins(
    world: DeskWorld, wish: str, left: list[str]
) -> None:
    awb, chat, _ = await start(world, WARM)
    await world.judge.say(chat, wish)
    assert await world.state(chat) == "AWAITING_CONFIRMATION"
    world.sent.clear()
    await allow(world, WARM, actions=left)
    answer = (await world.judge.say(chat, "yes")).text
    assert "our team" in answer.lower(), answer
    assert (await world.state(chat), await why(world, chat)) == (
        "NEEDS_HUMAN",
        "action_not_allowed",
    )
    assert (world.sent, await writes(world), world.booked(awb)) == ([], 0, None)
    await world.work()
    assert (world.sent, world.events(awb)) == ([], []), "and nothing follows later"


async def test_another_brand_is_not_touched_by_the_change(world: DeskWorld) -> None:
    awb, chat, _ = await start(world, WARM)
    await world.judge.say(chat, "tomorrow evening")
    await allow(world, STRICT, actions=["address"])
    await world.judge.say(chat, "yes")
    assert world.booked(awb) == ("2026-12-22", "evening")


# --- No policy can switch STOP off


@pytest.mark.parametrize("words", ["STOP", "मैसेज बंद करो", "செய்திகளை நிறுத்து"])
@pytest.mark.parametrize(
    "policy",
    [
        POLICIES[STRICT],
        {"tone": "formal", "languages": ["ta"], "actions": ["address"]},
        # The settings page refuses this. A row like it must do no harm either.
        {"tone": "unknown", "languages": [], "actions": []},
    ],
    ids=["one of each", "only tamil", "nothing at all"],
)
async def test_stop_works_under_every_policy(
    world: DeskWorld, words: str, policy: dict[str, Any]
) -> None:
    awb, chat, _ = await start(world, WARM)
    await world.judge.say(chat, "tomorrow evening")
    await allow(world, WARM, **policy)
    assert len((await world.judge.say(chat, words)).texts) == 1
    assert await world.state(chat) == "OPTED_OUT"
    for later in ("yes", "tomorrow evening", words):
        assert (await world.judge.say(chat, later)).texts == []
    assert await world.count(OptOut, OptOut.scope == "shipment") == 1
    assert (await writes(world), world.booked(awb)) == (0, None)


async def test_stop_works_in_a_pause_with_a_narrow_policy_and_no_ai(world: DeskWorld) -> None:
    """The customer's own page, and the settings as a person saves them."""
    visitor = await world.visitor()
    page = await phone(world, visitor, await ready(world, visitor), "CUSTOMER_NOT_REACHABLE")
    await page.type("tomorrow evening")
    offer_id = page.view["offer_id"]
    assert offer_id is not None
    brand = {"brand": page.view["brand"], "languages": ["hi"], "actions": ["address"]}
    saved = await visitor.patch(
        "/api/desk/settings", {"mode": "paused", "ai_enabled": False, "brands": [brand]}
    )
    assert saved.status == 200, saved.body
    reply = await page.post(button="yes", offer_id=offer_id)
    assert page._new(reply) == [], "the pause is on"
    assert len(await page.type("STOP")) == 1
    assert (page.view["status"], page.view["closed"]) == ("opted_out", True)
    assert await page.type("STOP") == []
    assert await writes(world) == 0
