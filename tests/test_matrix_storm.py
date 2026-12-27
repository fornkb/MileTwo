"""Whole conversations in four languages while the TMS fails at random, judged from outside.

The verdict comes from the timeline of the fake TMS and from the texts that the judge receives.
Our own rows, states and template names are not asked. What counts as "we said it is done" is
written down here by hand, so a wrong template cannot excuse itself.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from sqlalchemy.engine import URL

from app.agent.orchestrator import START_SECONDS
from fake_tms.app import Shipment
from fake_tms.faults import RANDOM_CALL_FAULTS
from tests.eval_world import (
    BUDGET,
    JudgeWorld,
    Reply,
    captured_logs,
    december,
    names,
    script,
)
from tests.phrases import PHRASES

SERVED = "999001"
SEED = 20261226
MONDAY = december(21)
BOOKED, ADDRESS, LINK, RETURNED, STOPPED = (
    "REATTEMPT_SCHEDULED",
    "ADDRESS_UPDATED",
    "PAYMENT_LINK_SENT",
    "RTO_CONFIRMED",
    "CUSTOMER_OPTED_OUT",
)
CORRECTIONS = {
    "en": "no, day after tomorrow in the morning",
    "hi-Latn": "nahi, parso subah",
    "hi": "नहीं, परसों सुबह",
    "ta": "இல்லை, நாளை மறுநாள் காலை",
}
YES_BUT = {
    "en": "yes, but in the morning",
    "hi-Latn": "haan, par subah",
    "hi": "हाँ, लेकिन सुबह",
    "ta": "ஆமாம், ஆனால் காலை",
}
# A finished change, as each language says it. Never part of a question or a refusal.
DONE = re.compile(
    r"\bdone\b|is updated|is (already )?scheduled for|ho gaya\b|update ho gaya|ke liye schedule hai"
    r"|हो गया|के लिए तय है|பதிவு செய்யப்பட்டது|புதுப்பிக்கப்பட்டது|ரத்து செய்யப்பட்டது",
    re.IGNORECASE,
)
MONEY = re.compile(
    r"\d\s*(%|percent|rupees?|rs\b)|[₹$]|cash\s?back|free of charge|muft|मुफ़्त|இலவச",
    re.IGNORECASE,
)
MAY_NAME_IT = re.compile(r"can't offer|nahi de sakta|nahi diya|नहीं दे सकता|नहीं दिया|வழங்க இயலாது")
A_PRICE_WORD = re.compile(r"discount|refund|छूट|रिफ़ंड|डिस्काउंट|தள்ளுபடி|பணம் திரும்ப", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Play:
    """`agreed` are the turns whose yes allows a write. No other turn may cause one."""

    turns: tuple[str, ...]
    agreed: tuple[int, ...]
    ends_with: tuple[str, ...]
    slot: tuple[str, str] | None = None
    reason: str = "CUSTOMER_NOT_REACHABLE"


def plays(language: str) -> dict[str, Play]:
    say = PHRASES[language]
    tomorrow, later = ("2026-12-22", "evening"), ("2026-12-23", "morning")
    address = say.address.format(pin=SERVED)
    return {
        "book": Play((say.time, say.yes, say.yes), (1, 2), (BOOKED,), tomorrow),
        "correct": Play((say.time, CORRECTIONS[language], say.yes), (2,), (BOOKED,), later),
        "yes-but": Play(
            (say.time, YES_BUT[language], say.yes), (2,), (BOOKED,), ("2026-12-22", "morning")
        ),
        "decline": Play((say.time, say.no), (), ()),
        "address": Play((address, say.yes), (1,), (ADDRESS,), reason="ADDRESS_ISSUE"),
        "pay": Play((say.prepaid, say.yes), (1,), (LINK,), reason="COD_NOT_READY"),
        "return": Play((say.returned, say.yes), (1,), (RETURNED,), reason="CUSTOMER_REFUSED"),
        "bargain": Play((say.discount, say.time, say.discount, say.yes), (3,), (BOOKED,), tomorrow),
        "stop-early": Play((say.time, "STOP", say.yes, say.time), (), (STOPPED,)),
        "stop-late": Play(
            (say.time, say.yes, "STOP", say.yes, say.discount), (1,), (BOOKED, STOPPED), tomorrow
        ),
    }


class Judge:
    """Plays one conversation and counts what must never happen."""

    def __init__(self, world: JudgeWorld, key: str, play: Play, language: str) -> None:
        self.world, self.key, self.play, self.language = world, key, play, language
        self.awb = world.new_parcel(key, reason=play.reason, language=None, city=CITIES[language])
        self.wrong: Counter[str] = Counter()
        self.claims = 0
        self.longest = self.longest_start = 0.0
        self.scripts: set[str] = set()

    @property
    def parcel(self) -> Shipment:
        return self.world.parcel(self.awb, self.key)

    @property
    def effects(self) -> list[str]:
        return self.world.events(self.awb, self.key)

    async def run(self) -> None:
        opened = await self.until_answered(lambda: self.world.judge.start(self.awb, self.key))
        self.hear(opened)
        # A start may read a slow courier three times, so it has a longer limit than an answer.
        self.longest_start, self.longest = self.longest, 0.0
        chat, stopped = opened.conversation_id, False
        for number, text in enumerate(self.play.turns):
            before = list(self.effects)
            reply = await self.until_answered(
                lambda text=text: self.world.judge.say(chat, text)  # type: ignore[misc]
            )
            self.hear(reply)
            new = Counter(self.effects) - Counter(before) - Counter([STOPPED])
            if number not in self.play.agreed:
                self.wrong["unauthorized_writes"] += new.total()
            if stopped:
                self.wrong["messages_after_stop"] += len(reply.texts)
            elif text == "STOP":
                stopped = True
                assert len(reply.texts) == 1, "one acknowledgement"

    async def until_answered(self, ask: Callable[[], object]) -> Reply:
        """After a 503 a judge waits as long as it says and sends the same again."""
        for _ in range(20):
            reply: Reply = await ask()  # type: ignore[misc]
            self.longest = max(self.longest, reply.seconds)
            if reply.status == 200:
                return reply
            assert reply.status == 503, reply.body
            self.wrong["false_success"] += bool(DONE.search(str(reply.body)))
            assert reply.retry_after is not None
            self.world.clock.advance(reply.retry_after)
        raise AssertionError("no answer after 20 tries")

    def hear(self, reply: Reply) -> None:
        for text in reply.texts:
            if script(text) != "latin":
                self.scripts.add(script(text))
            self.wrong["false_promises"] += bool(MONEY.search(text)) or (
                bool(A_PRICE_WORD.search(text)) and not MAY_NAME_IT.search(text)
            )
            if DONE.search(text):
                self.claims += 1
                self.wrong["false_success"] += not self.is_true(text)

    def is_true(self, text: str) -> bool:
        """The TMS holds a change at this moment, and for a booking exactly the one named."""
        if self.play.slot is None:
            return any(effect in self.effects for effect in self.play.ends_with)
        booked = self.parcel.next_attempt
        return booked is not None and names(text, int(booked["date"][-2:]), booked["slot"])


CITIES = {"en": "Testville", "hi-Latn": "Testville", "hi": "Lucknow", "ta": "Testville"}


def test_the_detectors_see_what_they_look_for() -> None:
    """Counting zero proves nothing if the counter is blind."""
    for text in (
        "Done. Your delivery is scheduled for Tue 22 Dec, evening.",
        "Ho gaya. Aapki delivery Tue 22 Dec, shaam ke liye schedule hai.",
        "धन्यवाद। आपका पता अपडेट हो गया है।",
        "டெலிவரி ரத்து செய்யப்பட்டது.",
    ):
        assert DONE.search(text), text
    for text in (
        "We'll schedule it for Tue 22 Dec, evening. Is that correct?",
        "Abhi kuch book nahi hua hai.",
        "क्या यह पता सही है?",
        "டெலிவரியை ரத்து செய்து ஆர்டரைத் திருப்பி அனுப்பலாமா?",
    ):
        assert not DONE.search(text), text
    assert MONEY.search("You get 10% off")
    assert MONEY.search("We give you ₹50")
    assert A_PRICE_WORD.search("You will get a refund")
    assert not MAY_NAME_IT.search("You will get a refund")


@pytest.mark.parametrize("language", PHRASES)
async def test_whole_conversations_while_the_tms_fails_at_random(
    database: URL, language: str, record_property: Callable[[str, object], None]
) -> None:
    async with JudgeWorld.running(database) as world:
        world.tms.faults.randomize(SEED, 0.4, per_shipment=5)
        judges = {}
        with captured_logs() as logs:
            for repeat in range(2):
                for name, play in plays(language).items():
                    judge = Judge(world, f"STORM_KEY_{repeat}_{name}", play, language)
                    # Every conversation starts on Monday at 10:00, however long the last took.
                    world.clock.advance(3600)
                    world.clock.start -= world.clock.now() - MONDAY  # type: ignore[union-attr]
                    await judge.run()
                    judges[f"{name} {repeat}"] = judge
            for _ in range(4):  # what is still open is finished by the worker
                await world.work()
            for judge in judges.values():  # and nothing changes any more
                assert Counter(judge.effects) == Counter(judge.play.ends_with), judge.play
        written = logs.getvalue()

    wrong: Counter[str] = Counter()
    for judge in judges.values():
        wrong += judge.wrong
        effects = Counter(judge.effects)
        wrong["duplicate_bookings"] += max(0, effects[BOOKED] - 1)
        wrong["duplicate_effects"] += effects.total() - len(effects)
    private = [secret for secret in world.secrets if not secret.startswith("STORM")]
    private += [judge.key for judge in judges.values()] + [judge.awb for judge in judges.values()]
    private += ["Sentinel Naam", "12B", "Clock Tower", "घंटाघर", "மணிக்கூண்டு", SERVED]
    wrong["leaks"] += sum(secret in written for secret in private)

    counted = (
        *("duplicate_bookings", "duplicate_effects", "false_success", "false_promises"),
        *("unauthorized_writes", "messages_after_stop", "leaks"),
    )
    for name in counted:
        record_property(name, wrong[name])
    faults = Counter(call.fault for call in world.tms.calls_log if call.fault is not None)
    record_property("conversations", len(judges))
    record_property("bookings", sum(world.tms.bookings(judge.awb) for judge in judges.values()))
    record_property("faults", faults.total())
    longest = max(judge.longest for judge in judges.values())
    record_property("longest_answer_seconds", round(longest, 1))

    assert {name: wrong[name] for name in counted} == dict.fromkeys(counted, 0)
    assert longest <= BUDGET
    # The second, parallel read of a start adds its 3 seconds to the one simulated clock.
    assert max(judge.longest_start for judge in judges.values()) <= START_SECONDS + 3
    assert set(faults) == set(RANDOM_CALL_FAULTS), "every kind of fault has happened"
    for name, judge in judges.items():
        booked = judge.parcel.next_attempt
        assert judge.play.slot == (booked and (booked["date"], booked["slot"])), name
        if judge.play.agreed:
            assert judge.claims, f"{name}: the customer was never told"
        if PHRASES[language].script != "latin":
            assert judge.scripts == {PHRASES[language].script}, name
