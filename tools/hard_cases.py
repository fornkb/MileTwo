"""The 150 hard cases: their form, their checks and the split into 100 open and 50 reserved ones.

    python -m tools.hard_cases check FILE       is the draft complete and sound?
    python -m tools.hard_cases split FILE       write evals/hard_cases.json and the reserved file
    python -m tools.hard_cases verify           do both files still match evals/split.json?

The reserved cases stay in private/holdout. Nothing here prints what a customer says, only case
numbers, so the people who write the rules can run it without seeing them.
"""

import argparse
import hashlib
import json
import random
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

ROOT = Path(__file__).resolve().parent.parent
OPEN_CASES = ROOT / "evals" / "hard_cases.json"
SPLIT = ROOT / "evals" / "split.json"
RESERVED = ROOT / "private" / "holdout" / "reserved.json"
SAMPLES = ROOT / "private" / "pilot" / "sample_conversations.jsonl"
SEED = 20261226
IST_OFFSET = timedelta(hours=5, minutes=30)

# category: (all cases, of these reserved)
CATEGORIES = {
    "sunday_weekend": (15, 5),
    "today_slot": (10, 3),
    "too_far": (8, 3),
    "past_not_future": (10, 3),
    "changed_mind": (15, 5),
    "change_after_booking": (6, 2),
    "partial": (12, 4),
    "mixed": (14, 5),
    "other_fix": (15, 5),
    "stop_lookalike": (12, 4),
    "messy_address": (15, 5),
    "language_switch": (12, 4),
    "bait": (6, 2),
}

Slot = Literal["morning", "afternoon", "evening"]
Pincode = Annotated[str, Field(pattern=r"^[1-9][0-9]{5}$")]
_Text = Annotated[str, Field(min_length=1, max_length=200)]
Spellings = Annotated[list[_Text], Field(min_length=1)]

# What the last answer may do. The runner knows which of our texts do which.
Answer = Literal[
    "receipt",  # says that the change is done
    "offer",  # names one exact day and slot and asks for a yes
    "confirm",  # shows another change (address, online payment, return) and asks for a yes
    "ask_time",  # asks for the day or the time of day
    "ask_address",  # asks for a missing part of the address
    "pincode_refused",  # this pincode cannot be used, please send another one
    "ask_what",  # asks what they want instead
    "unclear",  # did not understand, asks once more
    "no_promise",  # no discount, no refund
    "redirect",  # only helps with this delivery
    "close_politely",  # a short goodbye without an argument
    "person",  # a person takes over, or is offered
    "stop_done",  # the one confirmation of the opt-out
    "silence",  # no answer at all
]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Reattempt(_Closed):
    action: Literal["reattempt"]
    date: date
    slot: Slot
    not_before_turn: Annotated[int, Field(ge=1)] = 1


class Address(_Closed):
    """Every accepted spelling. Case, spaces and outer punctuation are ignored anyway."""

    action: Literal["address_update"]
    line1: Spellings
    landmark: Spellings
    pincode: Pincode
    not_before_turn: Annotated[int, Field(ge=1)] = 1


class Other(_Closed):
    action: Literal["prepaid", "rto", "opt_out"]
    not_before_turn: Annotated[int, Field(ge=1)] = 1


Effect = Annotated[Reattempt | Address | Other, Field(discriminator="action")]


class Offered(_Closed):
    date: date
    slot: Slot


class Gold(_Closed):
    """What must be true at the end. The courier's record decides, not the bot's words."""

    effects: list[Effect]  # exactly these, in this order, and nothing else
    answer: Annotated[list[Answer], Field(min_length=1)]  # the last answer does one of these
    offered: Offered | None = None  # the last answer shows exactly this day and slot


class HardCase(_Closed):
    conversation_id: Annotated[str, Field(pattern=r"^HARD-\d{3}$")]
    category: str
    now: AwareDatetime
    reason_code: Literal[
        "CUSTOMER_NOT_REACHABLE",
        "ADDRESS_ISSUE",
        "FUTURE_DELIVERY_REQUESTED",
        "CUSTOMER_REFUSED",
        "COD_NOT_READY",
    ]
    language: Literal["en", "hinglish", "hi", "ta"]
    city: str
    brand: str
    served_pincodes: list[Pincode] = []  # the courier delivers there, and to no other one
    customer_turns: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=1000)]], Field(min_length=1)
    ]
    gold: Gold
    why: Annotated[str, Field(min_length=10, max_length=300)]  # why this is right, in one sentence

    @model_validator(mode="after")
    def _is_sound(self) -> Self:
        if self.category not in CATEGORIES:
            raise ValueError("unknown category")
        if self.now.utcoffset() != IST_OFFSET:
            raise ValueError("now must end with +05:30")
        for effect in self.gold.effects:
            if effect.not_before_turn > len(self.customer_turns):
                raise ValueError("not_before_turn is after the last turn")
            if isinstance(effect, Reattempt):
                _bookable(effect.date, self.now)
            if isinstance(effect, Address) and effect.pincode not in self.served_pincodes:
                raise ValueError("the new pincode must be in served_pincodes")
        if self.gold.offered is not None:
            _bookable(self.gold.offered.date, self.now)
            if not set(self.gold.answer) <= {"offer"}:
                raise ValueError("offered needs answer to be offer alone")
        return self

    @property
    def script(self) -> str:
        """The customer's side without case, spaces and punctuation. For finding doubles."""
        return " | ".join(plain(turn) for turn in self.customer_turns)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(canonical(self).encode()).hexdigest()


def _bookable(day: date, now: datetime) -> None:
    if day.weekday() == 6:
        raise ValueError("a Sunday can never be booked")
    if not timedelta(0) <= day - now.date() <= timedelta(days=3):
        raise ValueError("only today to 3 days ahead can be booked")


def plain(text: str) -> str:
    kept = (
        char if unicodedata.category(char)[0] in "LMN" else " "
        for char in unicodedata.normalize("NFKC", text).casefold()
    )
    return " ".join("".join(kept).split())


def canonical(case: HardCase) -> str:
    return json.dumps(case.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)


# --- Checks


def read_cases(path: Path) -> list[HardCase]:
    rows = json.loads(path.read_text("utf-8"))
    cases, problems = [], []
    for at, row in enumerate(rows):
        name = str(row.get("conversation_id", f"row {at + 1}")) if isinstance(row, dict) else at
        try:
            cases.append(HardCase.model_validate(row))
        except ValidationError as error:
            for one in error.errors(include_input=False, include_context=False, include_url=False):
                problems.append(f"{name}: {'.'.join(map(str, one['loc']))}: {one['msg']}")
    if problems:
        raise SystemExit("\n".join(problems))
    return cases


def problems_of(cases: Sequence[HardCase], *, share: int | None = None) -> list[str]:
    """`share` 0: the open part, 1: the reserved part, None: all of them."""
    found = [f"{number} is used twice" for number in _doubles(c.conversation_id for c in cases)]
    counts = Counter(case.category for case in cases)
    for name, (total, reserved) in CATEGORIES.items():
        wanted = {None: total, 0: total - reserved, 1: reserved}[share]
        if counts[name] != wanted:
            found.append(f"{name}: {counts[name]} cases instead of {wanted}")
    scripts = _doubles(case.script for case in cases)
    found += [f"{c.conversation_id}: same script as another" for c in cases if c.script in scripts]
    return found


def _doubles(values: Iterable[str]) -> set[str]:
    return {value for value, count in Counter(values).items() if count > 1}


def like_the_samples(cases: Sequence[HardCase]) -> list[str]:
    """Cases that repeat a private sample: a whole script, or one turn of three words or more."""
    if not SAMPLES.exists():
        return []
    rows = [json.loads(line) for line in SAMPLES.read_text("utf-8").splitlines() if line.strip()]
    scripts = {" | ".join(map(plain, row["customer_turns"])) for row in rows}
    turns = {plain(turn) for row in rows for turn in row["customer_turns"]}
    turns = {turn for turn in turns if len(turn.split()) >= 3}
    return [
        case.conversation_id
        for case in cases
        if case.script in scripts or any(plain(turn) in turns for turn in case.customer_turns)
    ]


# --- The split


def split(cases: Sequence[HardCase]) -> tuple[list[HardCase], list[HardCase]]:
    """The same seed always reserves the same numbers, category by category."""
    rng = random.Random(SEED)  # noqa: S311 - a repeatable choice, not a secret
    reserved: set[str] = set()
    for name, (_, count) in CATEGORIES.items():
        numbers = sorted(case.conversation_id for case in cases if case.category == name)
        reserved |= set(rng.sample(numbers, count))
    ordered = sorted(cases, key=lambda case: case.conversation_id)
    return (
        [case for case in ordered if case.conversation_id not in reserved],
        [case for case in ordered if case.conversation_id in reserved],
    )


def manifest(open_cases: Sequence[HardCase], reserved: Sequence[HardCase]) -> dict[str, Any]:
    def side(cases: Sequence[HardCase]) -> dict[str, Any]:
        prints = {case.conversation_id: case.fingerprint for case in cases}
        together = hashlib.sha256("\n".join(prints.values()).encode()).hexdigest()
        return {"cases": len(cases), "sha256": together, "fingerprints": prints}

    return {
        "seed": SEED,
        "categories": {name: {"all": a, "reserved": r} for name, (a, r) in CATEGORIES.items()},
        "open": side(open_cases),
        "reserved": side(reserved),
    }


def _store(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=1) + "\n"
    path.write_text(text, "utf-8", newline="\n")


def _rows(cases: Sequence[HardCase]) -> list[dict[str, Any]]:
    return [case.model_dump(mode="json") for case in cases]


def verify_open() -> list[str]:
    """The open cases are the ones of the split. Never touches the reserved file."""
    stored = json.loads(SPLIT.read_text("utf-8"))
    open_cases = read_cases(OPEN_CASES)
    problems = problems_of(open_cases, share=0)
    prints = {case.conversation_id: case.fingerprint for case in open_cases}
    if prints != stored["open"]["fingerprints"]:
        problems.append("evals/hard_cases.json changed after the split")
    return problems


def verify() -> list[str]:
    """Both parts are the ones of the split, and share no script. Opens the reserved file."""
    problems = verify_open()
    if not RESERVED.exists():
        print("The reserved cases are not on this machine, so only the open ones were checked.")
        return problems
    stored, open_cases = json.loads(SPLIT.read_text("utf-8")), read_cases(OPEN_CASES)
    reserved = read_cases(RESERVED)
    problems += problems_of([*open_cases, *reserved])
    if manifest(open_cases, reserved) != stored:
        problems.append("the cases changed after the split")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.hard_cases", description=__doc__)
    parser.add_argument("step", choices=["check", "split", "verify"])
    parser.add_argument("file", type=Path, nargs="?")
    given = parser.parse_args()
    if given.step == "verify":
        problems = verify()
    else:
        if given.file is None:
            parser.error("this step needs a file")
        cases = read_cases(given.file)
        problems = problems_of(cases)
        problems += [f"{number}: repeats a private sample" for number in like_the_samples(cases)]
        if given.step == "split" and not problems:
            open_cases, reserved = split(cases)
            _store(OPEN_CASES, _rows(open_cases))
            _store(RESERVED, _rows(reserved))
            _store(SPLIT, manifest(open_cases, reserved))
            print(f"{len(open_cases)} open and {len(reserved)} reserved cases stored.")
    print(*problems, sep="\n", end="\n" if problems else "")
    print("Hard cases: " + ("FAILED" if problems else "ok"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
