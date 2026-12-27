"""One case over HTTP: the story in order, what is honest about a write, and the card."""

import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.ai.types import Answer, SafeInput
from app.console.queue import why_a_person
from app.core.messages import add_message
from app.core.rules import AddressChange, PaymentChange
from app.core.tenants import TenantContext
from app.db.models import Case, Conversation, Outbox, Proposal, Shipment
from app.language.texts import variants
from app.safety.promises import find_promise
from app.tms.types import Lane
from tests.desk_world import DEMO_KEY, PILOT_KEY, Browser, DeskWorld
from tests.eval_world import captured_logs
from tests.test_agent_model import StubModel, said

BROKEN = {"error": {"code": "INTERNAL", "message": "x"}}
SECRETS = ("90000002", "Sentinel", "Synthetic Road", "12B", "Clock", "999001", "w1-")


class Desk:
    """A signed-in person, our own tenant and a few steps."""

    def __init__(self, world: DeskWorld, staff: Browser, pilot: TenantContext) -> None:
        self.world, self.staff, self.pilot = world, staff, pilot

    async def parcel(self, **more: Any) -> str:
        """Returns the case id. Nobody has written to the customer."""
        more.setdefault("phone", f"90000002{len(self.world.secrets):02d}")
        more.setdefault("language", "en")
        awb = self.world.new_parcel(self.pilot.credential.key.get_secret_value(), **more)
        await self.world.services.hints.read_parcel(
            self.pilot.id, awb, lane=Lane.START, by="direct"
        )
        async with self.world.engine.connect() as connection:
            found = await connection.scalar(
                select(Shipment.active_case_id).where(Shipment.awb == awb)
            )
        return str(found)

    async def chat(self, *texts: str, **more: Any) -> str:
        case_id = await self.parcel(**more)
        async with self.world.engine.connect() as connection:
            awb = await connection.scalar(
                select(Shipment.awb).where(Shipment.active_case_id == UUID(case_id))
            )
        assert awb is not None
        started = await self.world.services.agent.start(self.pilot, awb)
        self.conversation_id = started.conversation_id
        for text in texts:
            await self.say(text)
        return case_id

    async def say(self, text: str) -> list[str]:
        return await self.world.services.agent.receive(self.conversation_id, text, source="pilot")

    async def look(self, case_id: str) -> dict[str, Any]:
        """Every reply is checked for private data and for keys."""
        with captured_logs() as logs:
            reply = await self.staff.get(f"/api/desk/cases/{case_id}")
        assert reply.status == 200, reply.body
        raw = json.dumps(reply.body, ensure_ascii=False)
        async with self.world.engine.connect() as connection:
            keys = set((await connection.execute(select(Outbox.idempotency_key))).scalars())
        for secret in (*SECRETS, PILOT_KEY, DEMO_KEY, *keys):
            assert secret not in raw, secret
            assert secret not in logs.getvalue(), secret
        return reply.body

    async def set_chat(self, **values: Any) -> None:
        async with self.world.engine.begin() as connection:
            await connection.execute(
                update(Conversation).where(Conversation.id == self.conversation_id).values(**values)
            )


@pytest.fixture
async def desk(database: URL) -> Any:
    async with DeskWorld.running(database) as world:
        yield Desk(world, await world.staff(), await world.pilot())


def kinds(case: dict[str, Any]) -> list[str]:
    return [entry["kind"] for entry in case["timeline"]]


def steps(case: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [entry for entry in case["timeline"] if entry["kind"] == kind]


async def test_a_successful_booking_from_the_failed_attempt_to_the_proof(desk: Desk) -> None:
    case = await desk.look(await desk.chat("tomorrow evening", "yes"))
    assert kinds(case) == [
        "failed_attempt",
        "note",  # how we learnt of it
        "message",  # the opener
        "message",
        "understood",
        "proposal",
        "message",
        "confirmation",
        "gate",
        "tms_attempt",
        "verification",
        "message",  # the result
    ]
    moments = [entry["at"] for entry in case["timeline"]]
    assert moments == sorted(moments)
    assert all(moment.endswith("+05:30") for moment in moments)
    [understood] = steps(case, "understood")
    assert understood["title"] == "Read by our rules"
    assert "new delivery on Tue 22 Dec, evening" in understood["detail"]
    [attempt] = steps(case, "tms_attempt")
    assert (attempt["attempt"], attempt["status"]) == (1, "accepted")
    [write] = case["writes"]
    assert attempt["key_fingerprint"] == write["key_fingerprint"]
    assert len(write["key_fingerprint"]) == 7
    assert write["why"] == (
        "customer said “tomorrow evening” → understood as new delivery on Tue 22 Dec, evening"
        " by our rules → confirmed at turn 2"
        " → the courier accepted on try 1, and its reply shows the change"
    )
    assert write["change"]["date"] == "2026-12-22"
    assert write["change"]["slot"] == "evening"
    assert (write["uncertain"], case["same_failure"]) == (None, None)
    assert case["chat"]["state"] == "RESOLVED"
    assert case["version"] == case["chat"]["version"]
    assert case["can_change"] is case["can_write"] is True
    assert case["handover"]["needs_person"] is False
    assert [message["sender"] for message in case["messages"]] == [
        "ai",
        "customer",
        "ai",
        "customer",
        "ai",
    ]


async def test_a_lost_answer_is_shown_as_unclear_and_then_as_proven(desk: Desk) -> None:
    desk.world.meddle("reattempt", saves=True, answer=(500, BROKEN))
    case = await desk.look(await desk.chat("tomorrow evening", "yes"))
    [attempt] = steps(case, "tms_attempt")
    assert (attempt["status"], attempt["detail"]) == (
        "uncertain",
        "HTTP 500: a server error",
    )
    [proof] = steps(case, "verification")
    assert proof["status"] == "succeeded"
    assert "later read" in proof["detail"]
    [write] = case["writes"]
    assert write["why"].endswith("sent once, then found done when we read the parcel")
    assert write["uncertain"] is None


async def test_a_retry_uses_the_same_key_and_both_tries_are_shown(desk: Desk) -> None:
    desk.world.meddle("reattempt", saves=False, answer=(500, BROKEN))
    case = await desk.look(await desk.chat("tomorrow evening", "yes"))
    tries = steps(case, "tms_attempt")
    assert [entry["attempt"] for entry in tries] == [1, 2]
    assert len({entry["key_fingerprint"] for entry in tries}) == 1


async def test_a_try_that_changed_nothing_is_shown_with_its_status(desk: Desk) -> None:
    desk.world.meddle("reattempt", saves=False, answer=(429, BROKEN))
    case_id = await desk.chat("tomorrow evening", "yes")
    waiting = await desk.look(case_id)
    assert [entry["status"] for entry in steps(waiting, "tms_attempt")] == ["no_effect"]
    await desk.world.work()  # everybody with this key pauses first, so it goes on a little later
    case = await desk.look(case_id)
    first, second = steps(case, "tms_attempt")
    assert (first["attempt"], first["status"]) == (1, "no_effect")
    assert first["detail"] == "too many calls (429)"
    assert (second["attempt"], second["status"]) == (2, "accepted")
    assert first["key_fingerprint"] == second["key_fingerprint"]


async def test_an_uncertain_write_says_what_nobody_knows(desk: Desk) -> None:
    # A concurrent scan shares the fake clock and request budget. It can leave the
    # second write pending before it ever reaches the simulated server error.
    await desk.world.app.state.worker.stop()
    for _ in range(12):
        desk.world.meddle("reattempt", saves=False, answer=(500, BROKEN))
    first = await desk.chat("tomorrow evening", "yes")
    case = await desk.look(first)
    [write] = case["writes"]
    assert write["state"] == "UNCERTAIN"
    assert "a server error. The result is not known yet" in write["why"]
    assert write["uncertain"].startswith("Whether the courier made this change.")
    assert write["verified"] is None
    assert not steps(case, "verification")
    assert {entry["status"] for entry in steps(case, "tms_attempt")} == {"uncertain"}
    assert case["handover"]["missing"] == ["Proof from the courier’s record"]
    assert case["handover"]["suggested_reply"]["template"] == "needs_human"
    assert case["same_failure"] == {"failure": "server_error", "count": 0, "cases": []}

    for _ in range(12):
        desk.world.meddle("reattempt", saves=False, answer=(500, BROKEN))
    second = await desk.chat("tomorrow evening", "yes")
    [other] = (await desk.look(second))["writes"]
    assert other["state"] == "UNCERTAIN"
    assert other["failure"] == "server_error"
    same = (await desk.look(first))["same_failure"]
    assert same["count"] == 1
    assert [each["case_id"] for each in same["cases"]] == [second]


async def test_a_refused_write_goes_to_a_person_with_its_reason(desk: Desk) -> None:
    refusal = {"error": {"code": "SOME_CODE", "message": "x"}}
    desk.world.meddle("reattempt", saves=False, answer=(409, refusal))
    case = await desk.look(await desk.chat("tomorrow evening", "yes"))
    [write] = case["writes"]
    assert write["why"].endswith("not done: SOME_CODE. A person has to check")
    assert write["uncertain"] is None, "a clear refusal leaves nothing open"
    [attempt] = steps(case, "tms_attempt")
    assert (attempt["status"], attempt["detail"]) == ("refused", "HTTP 409: SOME_CODE")
    card = case["handover"]
    assert card["needs_person"] is True
    assert card["why"] == "The courier did not accept a change, and a person has to look at it."
    assert card["tried"] == [write["why"]]


@pytest.mark.parametrize("refresh", [False, True])
async def test_an_address_change_names_the_parts_and_never_the_values(
    desk: Desk, refresh: bool
) -> None:
    text = "Flat 12B, landmark Clock Tower, pincode 999001"
    case_id = await desk.chat(text, "yes", reason="ADDRESS_ISSUE")
    if refresh:
        # The courier now returns the updated address when the worker reads the parcel.
        [awb] = desk.world.tms.tenants[PILOT_KEY].shipments
        await desk.world.services.hints.read_parcel(
            desk.pilot.id, awb, lane=Lane.START, by="direct"
        )
    case = await desk.look(case_id)
    [write] = case["writes"]
    assert write["state"] == "SUCCEEDED"
    assert write["change"]["changed_fields"] == ["house and street", "landmark"]
    assert case["offers"][0]["change"]["changed_fields"] == write["change"]["changed_fields"]
    assert "address change (house and street, landmark)" in write["why"]
    [first, _] = [each for each in case["messages"] if each["sender"] == "customer"]
    assert first["ai_saw"]["sent"] is False


async def test_what_a_person_did_is_told_as_theirs(desk: Desk) -> None:
    case_id = await desk.chat("I want to talk to a person")
    actions, chat = desk.world.services.desk, desk.conversation_id
    who = (desk.pilot.id, chat, "agent-one")
    version = (await desk.look(case_id))["version"]
    version = (await actions.take_over(*who, version=version)).version
    await actions.offer(*who, PaymentChange(), version=version)
    await desk.say("yes")
    case = await desk.look(case_id)
    assert case["handover"]["have"][0] == "The customer’s yes"
    async with desk.world.engine.connect() as connection:
        offer = await connection.scalar(select(Proposal.id).where(Proposal.status == "PENDING"))
    assert offer is not None
    await actions.confirm(*who, offer, version=case["version"])
    case = await desk.look(case_id)
    [write] = case["writes"]
    assert write["actor"] == "operator:agent-one"
    assert write["change"]["payment_mode"] == "payment_link"
    assert "agent-one offered switch to online payment → customer agreed at turn 2" in write["why"]
    assert "sent by agent-one" in write["why"]
    titles = [entry["title"] for entry in case["timeline"]]
    order = [
        "Took the chat over",
        "Made an offer",
        "Offer shown: switch to online payment",
        "The customer agreed at turn 2",
        "Confirmed by agent-one",
        "Verified with the courier",
    ]
    assert [title for title in titles if title in order] == order


async def test_the_open_offer_and_who_may_confirm_it(desk: Desk) -> None:
    case_id = await desk.chat("hello")
    colleague = Desk(desk.world, await desk.world.staff("agent-two"), desk.pilot)
    actions = desk.world.services.desk
    who = (desk.pilot.id, desk.conversation_id, "agent-one")
    case = await desk.look(case_id)
    assert case["offer"] is None

    await desk.say("tomorrow evening")
    case = await desk.look(case_id)
    assert (case["offer"]["by_person"], case["offer"]["can_confirm"]) == (False, False)
    assert case["offer"]["change"]["slot"] == "evening"

    version = (await actions.take_over(*who, version=case["version"])).version
    assert (await desk.look(case_id))["offer"] is None, "taking over ends the open offer"
    address = AddressChange(
        line1="Flat 12B", landmark="Clock Tower", city="Testville", pincode="999001"
    )
    await actions.offer(*who, address, version=version)
    offer = (await desk.look(case_id))["offer"]
    assert offer["action"] == "address"
    assert offer["change"]["changed_fields"] == ["house and street", "landmark"]
    assert offer["shown_at"].endswith("+05:30")
    assert (offer["by_person"], offer["agreed"], offer["can_confirm"]) == (True, False, False)

    await desk.say("yes")
    offer = (await desk.look(case_id))["offer"]
    assert (offer["agreed"], offer["can_confirm"]) == (True, True)
    offer = (await colleague.look(case_id))["offer"]
    assert (offer["agreed"], offer["can_confirm"]) == (True, False), "not their chat"

    await desk.say("how long does it take?")
    case = await desk.look(case_id)
    assert (case["offer"]["agreed"], case["offer"]["can_confirm"]) == (False, False)
    assert "The customer took the yes back" in [entry["title"] for entry in case["timeline"]]

    await desk.say("no")
    assert (await desk.look(case_id))["offer"] is None, "a no ends the offer for good"


@pytest.mark.parametrize("reason", ["new_message", "not_done", "paused", "done_after_takeover"])
def test_every_reason_of_the_desk_has_its_own_text(reason: str) -> None:
    neutral = why_a_person(None, in_review=None, newer_failure=False, operator=None)
    text = why_a_person(reason, in_review=None, newer_failure=False, operator=None)
    assert text != neutral


@pytest.mark.parametrize("reason", ["paused", "demo_limit"])
async def test_a_skipped_message_says_why(desk: Desk, reason: str) -> None:
    case_id = await desk.chat()
    async with desk.world.engine.begin() as connection:
        chat = (await connection.execute(select(Conversation))).one()
        await add_message(
            connection,
            desk.world.services.keyring,
            chat,
            sender="customer",
            kind="inbound",
            text="hello",
            display_text="hello",
            now=desk.world.clock.now(),
            delivery_state="received",
            classifier_skip_reason=reason,
        )
    note = (await desk.look(case_id))["messages"][-1]["ai_saw"]["note"]
    assert note.startswith("Not sent. ")


async def test_a_case_without_a_chat(desk: Desk) -> None:
    case = await desk.look(await desk.parcel())
    assert (case["chat"], case["version"], case["messages"], case["writes"]) == (None, None, [], [])
    assert case["can_change"] is True
    assert case["can_write"] is False, "there is no chat to write in"
    assert kinds(case) == ["failed_attempt", "note"]
    card = case["handover"]
    assert card["suggested_reply"] is None
    assert card["missing"] == ["Any reply"]


async def test_after_a_stop_nothing_can_be_written(desk: Desk) -> None:
    case = await desk.look(await desk.chat("tomorrow evening", "STOP"))
    assert case["can_write"] is False
    assert case["opt_out"]["origin"] == "customer"
    assert case["opt_out"]["another_parcel"] is False
    assert case["handover"]["suggested_reply"] is None
    assert case["handover"]["wants"] == "No more messages."
    [stop] = steps(case, "opt_out")
    assert stop["title"] == "The customer said STOP"
    [write] = case["writes"]
    assert write["action"] == "opt_out"
    assert write["why"].startswith("opt-out recorded by customer → ")


async def test_a_stop_about_another_parcel_is_explained(desk: Desk) -> None:
    other = await desk.parcel(phone="9000000299")
    await desk.chat("STOP", phone="9000000299")
    case = await desk.look(other)
    assert case["can_write"] is False
    assert case["opt_out"]["another_parcel"] is True
    assert steps(case, "opt_out")[0]["title"] == "The customer said STOP about another parcel"


@pytest.mark.parametrize(
    ("reason", "text", "template", "why"),
    [
        ("wants_human", "hello", "ask_when", "The customer asked for a person."),
        ("no_reply", None, "reminder", "The customer did not reply, not even to the reminder."),
        ("off_topic", "ok", "redirect", "The customer keeps writing about something else."),
        ("asks_refund", "ok", "no_discount", "The customer asks about money after a return."),
        ("a_new_code", "hello", "ask_when", "A person has to look at this chat."),
        ("paused", "hello", "ask_when", "The customer wrote while the automation is paused."),
    ],
)
async def test_the_card_for_each_reason(
    desk: Desk, reason: str, text: str | None, template: str, why: str
) -> None:
    case_id = await desk.chat(*([text] if text else []))
    await desk.set_chat(state="NEEDS_HUMAN", unresolved_reason=reason, language="hi")
    card = (await desk.look(case_id))["handover"]
    assert (card["needs_person"], card["why"]) == (True, why)
    reply = card["suggested_reply"]
    assert (reply["template"], reply["language"]) == (template, "hi")
    assert find_promise(reply["text"]) is None
    if template == "ask_when":
        assert reply["text"] in variants("ask_when")
    if text is None:
        assert card["missing"] == ["Any reply"]


async def test_the_card_keeps_the_time_that_the_customer_named(desk: Desk) -> None:
    case_id = await desk.chat("tomorrow evening", "I want to talk to a person")
    card = (await desk.look(case_id))["handover"]
    assert card["have"][:2] == ["Day: Tue 22 Dec", "Time of day: evening"]
    assert card["missing"] == ["The customer’s yes"]
    reply = card["suggested_reply"]
    assert (reply["template"], reply["as_offer"]) == ("confirm_slot", True)
    assert "Tue 22 Dec, evening" in reply["text"]


async def test_the_card_names_the_missing_address_part(desk: Desk) -> None:
    case_id = await desk.chat("Flat 12B", "I want to talk to a person", reason="ADDRESS_ISSUE")
    card = (await desk.look(case_id))["handover"]
    assert "New house number" in card["have"]
    assert card["missing"] == ["Landmark", "Pincode"]
    assert card["suggested_reply"]["template"] == "ask_landmark"


async def test_the_card_knows_the_time_that_they_want_after_the_result(desk: Desk) -> None:
    case_id = await desk.chat("tomorrow evening", "yes", "no, Thursday morning please")
    card = (await desk.look(case_id))["handover"]
    assert card["wants"] == "A different time: Thu 24 Dec, morning."
    assert not [fact for fact in card["have"] if "evening" in fact]  # that wish is over


@pytest.mark.parametrize(
    ("text", "line"),
    [
        (
            "House 12B, near Clock Tower",
            "New address: house number and landmark given. Asked for the pincode.",
        ),
        ("pincode 99900", "The pincode has only 5 digits."),
    ],
)
async def test_the_line_under_an_address_names_its_parts(desk: Desk, text: str, line: str) -> None:
    case = await desk.look(await desk.chat(text, reason="ADDRESS_ISSUE"))
    assert steps(case, "understood")[-1]["detail"] == line


async def test_a_message_that_goes_to_a_person_says_so(desk: Desk) -> None:
    case = await desk.look(await desk.chat("tomorrow evening", "I want to talk to a person"))
    assert [step["status"] for step in steps(case, "understood")] == [None, "handed_over"]


class SilentModel:
    """Never reaches a provider, for example because all of them are used up."""

    async def classify(self, safe: SafeInput, deadline: float) -> Answer:
        return Answer(None, "daily_cap")


@pytest.mark.parametrize(
    ("day", "reader"),
    [("relative_to_proposal", "Read by the AI"), ("tomorrow", "Read by our rules")],
)
async def test_what_the_ai_saw_is_the_masked_text_or_the_reason(
    database: URL, day: str, reader: str
) -> None:
    # A call was made either way. Only an answer that respects the refusal is used.
    model = StubModel(said("reschedule", day=day))
    async with DeskWorld.running(database, classifier=model) as world:
        desk = Desk(world, await world.staff(), await world.pilot())
        text = "arre nahi, us din nahi, uske agle din 9812345678 pe call karke"
        case = await desk.look(await desk.chat("tomorrow evening", text))
    [first, second] = [each["ai_saw"] for each in case["messages"] if each["ai_saw"]]
    assert (first["sent"], first["text"]) == (False, None)
    assert first["note"] == "Not sent. Our rules understood it."
    assert len(model.seen) == 1
    assert (second["sent"], second["providers"]) == (True, ["gemini"])
    seen = model.seen[0].customer_message
    assert "[PHONE]" in seen
    assert "[PHONE]" in second["text"]
    assert second["covered"] == (second["text"] != seen), "it says when the model saw more"
    assert "9812345678" not in json.dumps(case)
    assert [entry["title"] for entry in steps(case, "understood")] == [
        "Read by our rules",
        reader,
    ]


async def test_a_masked_copy_that_no_model_got_is_not_shown_as_sent(database: URL) -> None:
    async with DeskWorld.running(database, classifier=SilentModel()) as world:
        desk = Desk(world, await world.staff(), await world.pilot())
        case = await desk.look(await desk.chat("arre nahi, us din nahi, uske agle din"))
    [seen] = [each["ai_saw"] for each in case["messages"] if each["ai_saw"]]
    assert (seen["sent"], seen["text"]) == (False, None)
    assert "no model was asked" in seen["note"]


async def test_other_people_get_404(desk: Desk) -> None:
    world = desk.world
    ours = await desk.parcel()
    visitor, other = await world.visitor(), await world.visitor()
    await world.until(lambda: _has_cases(visitor), "the demo parcels appear")
    theirs = (await visitor.get("/api/desk/cases", tab="all")).body["cases"][0]["case_id"]
    assert (await visitor.get(f"/api/desk/cases/{theirs}")).status == 200
    for browser, case_id in (
        (visitor, ours),
        (other, theirs),
        (other, ours),
        (desk.staff, str(uuid4())),
    ):
        for reply in (
            await browser.get(f"/api/desk/cases/{case_id}"),
            await browser.get("/api/desk/changes", case_id=case_id),
        ):
            assert (reply.status, reply.body["error"]["code"]) == (404, "not_found")
    seen = (await desk.staff.get(f"/api/desk/cases/{theirs}")).body
    assert seen["shipment"]["source"] == "demo"
    assert (seen["can_change"], seen["can_write"]) == (False, False), "staff only look"
    async with world.engine.connect() as connection:
        assert await connection.scalar(select(Case.id).where(Case.id == UUID(theirs)))


async def _has_cases(browser: Browser) -> bool:
    return bool((await browser.get("/api/desk/cases", tab="all")).body["cases"])
