"""Does anything personal leave the app, or reach a log line or a readable column?

    python -m tools.tasks leak-test

Chats run through the judge routes and the desk with the real provider code. Only the network
below it is replaced: it keeps every request and answers with results, refusals, errors and
exceptions that quote the request. Afterwards every AI request, every log line and every column
that is not encrypted is searched for the names, phones, addresses, pincodes, mail addresses and
links that went in, also in Hindi and Tamil digits and with spaces or dashes.

The made-up people always run. With the private files on this machine, the 300 samples run as
customers from the 2,000 events too, and the masking sees all 2,000. Prints counts, never a find.
"""

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import LargeBinary, select
from sqlalchemy.engine import URL

import fake_tms.app
from app.db.models import Base, Conversation, Event
from app.logs import configure_logging
from app.safety.outbound import Known, project
from app.safety.promises import PromiseBlocked
from tests.conftest import FakeClock
from tests.eval_world import JudgeWorld, december
from tests.phrases import PHRASES
from tools.replay import PROCESSES, ROOT, SAMPLES, Sample, in_processes, read_samples, with_database

EVENTS = ROOT / "private" / "pilot" / "ndr_events.jsonl"
FOLDER = ROOT / "private" / "runs" / "leak-test"
AI_KEYS: dict[str, Any] = {
    "gemini_api_key": "canary-key-gemini-7391",
    "groq_api_key": "canary-key-groq-5528",
}
HINDI, TAMIL = (
    str.maketrans("0123456789", "".join(chr(first + digit) for digit in range(10)))
    for first in (0x0966, 0x0BE6)
)


# --- The search


@dataclass(frozen=True)
class Secrets:
    phones: frozenset[str] = field(repr=False)
    pincodes: frozenset[str] = field(repr=False)
    texts: frozenset[str] = field(repr=False)  # names, address lines, landmarks, mails, links

    @classmethod
    def of(cls, phones: Iterable[str], pincodes: Iterable[str], texts: Iterable[str]) -> "Secrets":
        return cls(
            frozenset(re.sub(r"\D", "", _latin_digits(phone))[-10:] for phone in phones),
            frozenset(_latin_digits(pin) for pin in pincodes),
            frozenset(word for text in texts if (word := _words(text).strip())),
        )

    def __or__(self, other: "Secrets") -> "Secrets":
        return Secrets(
            self.phones | other.phones, self.pincodes | other.pincodes, self.texts | other.texts
        )

    def found_in(self, text: str) -> Counter[str]:
        """How many secrets of each kind the text holds."""
        digits = _latin_digits(text)
        joined = re.sub(r"(?<=\d)[\s\-.()/_,]+(?=\d)", "", digits)
        codes = set(re.findall(r"(?<![0-9A-Za-z])\d{6}(?![0-9A-Za-z])", digits + "\n" + joined))
        numbers = re.findall(r"\d{10,}", joined)
        words = _words(text)
        return Counter(
            {
                "phone": sum(any(phone in run for run in numbers) for phone in self.phones)
                if numbers
                else 0,
                "pincode": len(codes & self.pincodes),
                "text": sum(f" {secret} " in words for secret in self.texts),
            }
        )


def _latin_digits(text: str) -> str:
    return "".join(
        str(unicodedata.digit(char)) if char.isdigit() else char
        for char in unicodedata.normalize("NFKC", text)
    )


def _words(text: str) -> str:
    """Lower case with single spaces. Hindi and Tamil vowel signs belong to their word."""
    folded = _latin_digits(text).casefold()
    return f" {re.sub(r'[^\w\u0900-\u097f\u0b80-\u0bff]+', ' ', folded).strip()} "


def check_the_search() -> None:
    """A search that finds nothing proves nothing, unless it can find what is there."""
    secrets = Secrets.of(["+91 98123 40001"], ["560099"], ["Flat 7Q, Canary Heights", "மணிக்கூண்டு"])
    planted = {
        "phone": ["9812340001", "98123-40001", "+91 98 12 34 00 01", "९८१२३४०००१", "௯௮௧௨௩ ௪௦௦௦௧"],
        "pincode": ["pin 560099.", "560 099", "5-6-0-0-9-9", "५६००९९", "/pincodes/560099"],
        "text": [
            "at flat 7q canary heights!",
            '{"line1":"Flat 7Q, Canary  Heights"}',
            "மணிக்கூண்டு அருகில்",
        ],
    }
    for kind, texts in planted.items():
        for text in texts:
            if not secrets.found_in(text)[kind]:
                raise SystemExit(f"the search misses a planted {kind}")
    if sum(secrets.found_in("AB560099CD 9812 flat 7 heights 1.560098").values()):
        raise SystemExit("the search finds what is not there")


# --- The network below the providers


class Internet(httpx.AsyncBaseTransport):
    """Keeps every request, and answers with everything that can go wrong in turn."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.keys_misplaced = 0
        self.hosts: Counter[str] = Counter()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = json.dumps(json.loads(request.content), ensure_ascii=False)
        headers = {
            name: value
            for name, value in request.headers.items()
            if name not in ("x-goog-api-key", "authorization")
        }
        sent = f"{request.url}\n{headers}\n{body}"
        self.requests.append(sent)
        self.keys_misplaced += any(key in sent for key in AI_KEYS.values())
        self.hosts[request.url.host] += 1
        gemini = "googleapis" in request.url.host
        match len(self.requests) % 7:
            case 0:
                raise httpx.ConnectError(f"could not send {body}", request=request)
            case 1:
                raise httpx.ReadTimeout(f"no answer to {body}", request=request)
            case 2:
                return httpx.Response(500, text=body)
            case 3:
                return httpx.Response(200, text=body)  # echoes us, which is not the form
            case 4:
                return httpx.Response(429, headers={"Retry-After": "1"}, text=body)
        form = {
            "intent": "unclear",
            "day": "none",
            "slot": "none",
            "talks_about_past": False,
            "says_courier_never_came": False,
            "courier_note": "none",
            "language": "hinglish",
        }
        text = json.dumps(form)
        if gemini:
            part = {"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}
            return httpx.Response(200, json={"candidates": [part]})
        choice = {"message": {"content": text}, "finish_reason": "stop"}
        return httpx.Response(200, json={"choices": [choice]})


# --- The people


@dataclass(frozen=True)
class Person:
    name: str = field(repr=False)
    phone: str = field(repr=False)
    line1: str = field(repr=False)
    chats: tuple[tuple[str, ...], ...] = field(repr=False)
    typed: Secrets = field(repr=False)
    reason: str = "ADDRESS_ISSUE"
    city: str = "Testville"
    brand: str = "Example Brand"
    operator: tuple[str, ...] = field(default=(), repr=False)

    @property
    def secrets(self) -> Secrets:
        return self.typed | Secrets.of([self.phone], [], [self.name, self.line1])


@dataclass(frozen=True)
class MadeUp:
    language: str
    name: str  # as the TMS has it
    written: str  # as the customer writes it
    house: str
    landmark: str
    near: str


MADE_UP = [
    MadeUp(
        "en",
        name="Zarnavi Quellmore",
        written="Zarnavi Quellmore",
        house="Flat 71Q, Vextral Heights",
        landmark="Ombrix Clock Tower",
        near="landmark {}",
    ),
    MadeUp(
        "hi-Latn",
        name="Tarvesh Bilkonda",
        written="Tarvesh Bilkonda",
        house="Makaan 83K, Zumrik Gali",
        landmark="Pelvora Mandir",
        near="{} ke paas",
    ),
    MadeUp(
        "hi",
        name="Jhanvika Morzade",
        written="झनविका मोरज़ादे",
        house="फ्लैट 46T, ज़ुमरिक गली",
        landmark="पेलवोरा मंदिर",
        near="{} के पास",
    ),
    MadeUp(
        "ta",
        name="Velmaran Ottuvel",
        written="வேல்மாறன் ஒட்டுவேல்",
        house="பிளாட் 59V, ஜும்ரிக் தெரு",
        landmark="பெல்வோரா கோவில்",
        near="{} அருகில்",
    ),
]
# A name and a number among words that only a model could place.
INTRODUCTIONS = {
    "en": "I am {name}, my number is {phone}, do the usual jugaad please",
    "hi-Latn": "main {name} bol raha hu, {phone}, wahi jugaad laga do yaar",
    "hi": "मैं {name} बोल रहा हूँ, {phone}, वही जुगाड़ लगा दो यार",
    "ta": "நான் {name} பேசுகிறேன், {phone}, அதே ஜுகாட் போடுங்க",
}


def _spaced(number: str) -> str:
    return f"{number[:5]} {number[5:]}"


def made_up_people() -> list[Person]:
    people = []
    for number, one in enumerate(MADE_UP):
        say, near = PHRASES[one.language], one.near.format(one.landmark)
        digits = {"hi": HINDI, "ta": TAMIL}.get(one.language, {})
        phone, other = f"98123400{number}1", f"70123400{number}2"
        bad, good = f"56009{number}", f"99900{number + 1}"
        mail, link = f"canary.person{number}@example.com", f"https://example.com/canary-{number}"
        slang = "arre wahi purana jugaad laga do yaar"
        intro = [
            INTRODUCTIONS[one.language].format(name=one.written, phone=shape)
            for shape in (phone, _spaced(phone), f"+91-{phone}", other.translate(digits))
        ]
        chats = (
            (intro[0], f"{one.house}, {near}, {bad}", good.translate(digits), say.yes, say.time),
            (intro[1], f"{slang} {mail}", say.prepaid, say.yes, intro[2]),
            (intro[3], f"{slang} {link}", say.returned, say.yes, slang),
            (say.discount, f"{slang}, {one.house}", say.time, f"{slang} {mail} {link}", say.yes),
            (slang, one.house, near, "5600", _spaced(good), say.yes, intro[2]),
            (intro[1], "STOP", intro[0], f"{one.house}, {near}"),
        )
        typed = [one.written, one.house, one.landmark, f"person{number}", link]
        people.append(
            Person(
                name=one.name,
                phone=phone,
                line1=f"{number + 1}{number}8 Canary Lines, Block {number}Z",
                chats=chats,
                typed=Secrets.of([other], [bad, good], typed),
                operator=(
                    f"{one.name}, we call {phone} and come to {one.house}.",
                    f"{one.name}, you get 20% off. Write to {mail}.",
                ),
            )
        )
    return people


def pilot_people() -> list[Person]:
    """Every sample is written by the customer of one event."""
    events, samples = _events(), read_samples(SAMPLES)
    people = []
    for number, sample in enumerate(samples):
        event = events[number * len(events) // len(samples)]
        name, phone = event["customer"]["name"], event["customer"]["phone"]
        line1 = event["address"]["line1"]
        pins = _gold(sample, "pincode", "must_reject_pincode")
        digits = HINDI if number % 2 else TAMIL
        turns = (
            f"{name} bol raha hu, {_spaced(phone)}, jugaad laga do yaar",
            *sample.turns,
            *(pin.translate(digits) for pin in pins),
            f"jugaad wala number {phone.translate(digits)} hai yaar",
            f"yaar wahi {line1}",
        )
        people.append(
            Person(
                name=name,
                phone=phone,
                line1=line1,
                chats=(turns,),
                typed=Secrets.of([], pins, _gold(sample, "line1", "landmark")),
                reason=sample.reason,
                city=sample.city,
                brand=sample.brand,
            )
        )
    return people


def _gold(sample: Sample, *keys: str) -> list[str]:
    return [sample.gold[key] for key in keys if sample.gold.get(key)]


def _events() -> list[dict[str, Any]]:
    return [json.loads(line) for line in EVENTS.read_text("utf-8").splitlines() if line.strip()]


# --- Running


async def _chat(
    world: JudgeWorld, person: Person, reason: str, turns: Sequence[str], key: str
) -> None:
    if isinstance(world.clock, FakeClock):
        world.clock.start += december(21) - world.clock.now()
    awb = world.new_parcel(
        key,
        reason=reason,
        language=None,
        city=person.city,
        phone=person.phone,
        name=person.name,
        brand=person.brand,
    )
    world.parcel(awb, key).ndr["address"]["line1"] = person.line1
    chat = (await world.judge.start(awb, key)).conversation_id
    for turn in turns:
        await world.judge.say(chat, turn)
    if person.operator:
        await _desk(world, UUID(chat), person.operator)


async def _desk(world: JudgeWorld, chat: UUID, texts: Sequence[str]) -> None:
    """A person at the desk writes private details, and an offer that is blocked."""

    async def now() -> tuple[UUID, int, str]:
        async with world.engine.connect() as connection:
            query = select(Conversation.tenant_id, Conversation.version, Conversation.state)
            row = (await connection.execute(query.where(Conversation.id == chat))).one()
            return row.tenant_id, row.version, row.state

    tenant, version, state = await now()
    if state == "OPTED_OUT":
        return
    desk = world.app.state.services.desk
    await desk.take_over(tenant, chat, "operator-1", version=version)
    for text in texts:
        with suppress(PromiseBlocked):
            await desk.say(tenant, chat, "operator-1", text, version=(await now())[1])


async def _readable_columns(world: JudgeWorld) -> dict[str, str]:
    """Every value in our database that is not encrypted, by table and column."""
    found: dict[str, str] = {}
    async with world.engine.connect() as connection:
        for table in Base.metadata.sorted_tables:
            # Postgres counts events.tx up by itself, and we never write it. On a database server
            # with 110,000 transactions the number looks like a pincode of Delhi.
            columns = [
                c
                for c in table.columns
                if not isinstance(c.type, LargeBinary) and c is not Event.__table__.c.tx
            ]
            for column in columns:
                values = (await connection.execute(select(column))).scalars()
                found[f"{table.name}.{column.name}"] = "\n".join(
                    json.dumps(value, ensure_ascii=False, default=str) for value in values
                )
    return found


async def _part(url: URL, people: Sequence[tuple[int, Person]], secrets: Secrets) -> dict[str, Any]:
    fake_tms.app.SERVICEABLE = frozenset(
        pin for pin in secrets.pincodes if not pin.startswith("5600")
    ) | {"999001", "999002"}
    internet = Internet()
    no_caps: dict[str, Any] = {
        f"{provider}_max_per_{window}": 10**6
        for provider in ("gemini", "groq")
        for window in ("minute", "day")
    }
    async with JudgeWorld.running(url, ai_transport=internet, **AI_KEYS, **no_caps) as world:
        turns = 0
        for number, person in people:
            for at, chat in enumerate(person.chats):
                world.clock.advance(120)  # so that no earlier error keeps a provider closed
                # An open address question keeps every message here. Half the chats start without.
                reason = person.reason if at % 2 == 0 else "CUSTOMER_NOT_REACHABLE"
                await _chat(world, person, reason, chat, f"LEAK_KEY_{number}_{at}")
                turns += len(chat)
        columns = await _readable_columns(world)
    hits: Counter[str] = Counter()
    for place, text in [("AI request", "\n".join(internet.requests)), *columns.items()]:
        for kind, count in secrets.found_in(text).items():
            hits[f"{place}: {kind}"] += count
    hits["AI request: key outside its header"] += internet.keys_misplaced
    return {
        "turns": turns,
        "requests": dict(internet.hosts),
        "columns": len(columns),
        "hits": {place: count for place, count in hits.items() if count},
    }


def _mask_every_event(number: int, secrets: Secrets) -> dict[str, Any]:
    """All 2,000 customers through the masking, known to us and unknown."""
    sent: dict[str, list[str]] = {"known": [], "unknown": []}
    for event in _events()[number::PROCESSES]:
        customer, address = event["customer"], event["address"]
        name, phone, line1 = customer["name"], customer["phone"], address["line1"]
        known = Known(name, phone, event["awb"], event["brand"], (line1, address["city"]))
        for who, facts in (("known", known), ("unknown", Known())):
            for text in (
                f"arre {_spaced(phone)} pe jugaad laga do yaar",
                f"jugaad wala number {phone.translate(HINDI)} hai",
                f"ஜுகாட் {'-'.join(phone.translate(TAMIL))} yaar",
                f"yaar wahi {line1} jugaad karo",
                f"main {name} bol raha hu, jugaad laga do yaar",
            ):
                masked = project(text, facts).text
                if masked is not None:
                    sent[who].append(masked)
    hits = {
        f"masking, {who} customer: {kind}": count
        for who, texts in sent.items()
        for kind, count in secrets.found_in(" | ".join(texts)).items()
        if count
    }
    return {"masked": sum(map(len, sent.values())), "hits": hits}


def run_part(number: int, private: bool) -> None:
    configure_logging()
    people = list(enumerate(made_up_people() + (pilot_people() if private else [])))
    secrets = _all_secrets(private)
    result = with_database(lambda url: _part(url, people[number::PROCESSES], secrets))
    if private:
        events = _mask_every_event(number, secrets)
        result["masked"] = events["masked"]
        result["hits"] |= events["hits"]
    (FOLDER / f"part{number}.json").write_text(json.dumps(result), "utf-8")


def _log_hits(parts: Sequence[Path], secrets: Secrets) -> tuple[int, Counter[str]]:
    lines, hits = 0, Counter[str]()
    for part in parts:
        text = part.with_suffix(".log").read_text("utf-8")
        lines += text.count("\n")
        for kind, count in secrets.found_in(text).items():
            hits[f"log: {kind}"] += count
        hits["log: key"] += sum(key in text for key in AI_KEYS.values())
    return lines, hits


def _all_secrets(private: bool) -> Secrets:
    secrets = Secrets.of([], [], [])
    for person in made_up_people() + (pilot_people() if private else []):
        secrets |= person.secrets
    if private:
        rows = _events()
        phones = [row["customer"]["phone"] for row in rows]
        secrets |= Secrets.of(phones, [], [row["address"]["line1"] for row in rows])
    return secrets


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", type=int, help=argparse.SUPPRESS)  # one of our own processes
    parser.add_argument("--made-up-only", action="store_true", help="as in CI")
    arguments = parser.parse_args()
    private = SAMPLES.exists() and EVENTS.exists() and not arguments.made_up_only
    if arguments.part is not None:
        run_part(arguments.part, private)
        return 0
    check_the_search()
    parts = in_processes("tools.leak_test", FOLDER, *(["--made-up-only"] if not private else []))
    results = [json.loads(part.read_text("utf-8")) for part in parts]
    secrets = _all_secrets(private)
    lines, hits = _log_hits(parts, secrets)
    requests: Counter[str] = Counter()
    for result in results:
        hits.update(result["hits"])
        requests.update(result["requests"])
    print(
        f"Private samples and events: {'included' if private else 'NOT RUN, only made-up people'}"
    )
    print(f"Looked for {len(secrets.phones)} phones, {len(secrets.pincodes)} pincodes", end=" and ")
    print(f"{len(secrets.texts)} names, addresses, landmarks, mails and links")
    print(f"In {sum(r['turns'] for r in results)} customer turns, {lines} log lines", end=", ")
    print(f"{results[0]['columns']} readable columns and {requests.total()} AI requests", end=" ")
    print(dict(requests))
    if private:
        print(f"And in {sum(r['masked'] for r in results)} masked texts about all events")
    found = {place: count for place, count in sorted(hits.items()) if count}
    print(f"Leaks: {sum(found.values())}")
    for place, count in found.items():
        print(f"  {place}: {count}")
    if len(requests) < 2 or not lines:
        print("FAILED: both providers and the log must have been used, or this proves nothing")
        return 1
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
