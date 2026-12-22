"""Validate the private pilot JSONL files and reproduce the published counts.

Only aggregates leave this module. Failures are reported as line number, field path and
failure kind. Labels taken from the data are shown only when they are on a known list, or
occur often enough and do not look like contact details. Everything else is bucketed.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

PRIVATE_ROOT = Path(__file__).resolve().parent.parent / "private"

MAX_ERRORS = 10
MIN_CELL = 5
MAX_LABEL_LENGTH = 80
MAX_LABEL_DIGITS = 5
MAX_ATTEMPT = 99
MAX_COD = 10_000_000

NOT_SET = "not_set"
OTHER_RARE = "other_rare"
WITHHELD = "withheld_label"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_MISSING = 2
EXIT_BAD_OUT = 3

REASONS = frozenset(
    {
        "CUSTOMER_NOT_REACHABLE",
        "ADDRESS_ISSUE",
        "FUTURE_DELIVERY_REQUESTED",
        "CUSTOMER_REFUSED",
        "COD_NOT_READY",
    }
)
LANGUAGES = {
    "hi": "hindi",
    "hin": "hindi",
    "hindi": "hindi",
    "en": "english",
    "eng": "english",
    "english": "english",
    "ta": "tamil",
    "tam": "tamil",
    "tamil": "tamil",
}
KNOWN_LANGUAGES = frozenset(LANGUAGES.values()) | {NOT_SET}
KNOWN_PAYMENT_MODES = frozenset({"COD", "PREPAID"})
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

Profile = dict[str, Any]


@dataclass(frozen=True)
class Failure:
    """Where a row is wrong and how, never what it contained."""

    line: int
    field: str
    kind: str


@dataclass(frozen=True)
class Claim:
    name: str
    expected: Any
    observed: Any
    passed: bool


class _Row:
    """Typed access to one JSON object, collecting failures instead of raising."""

    def __init__(self, line: int, data: Mapping[str, Any]) -> None:
        self.line = line
        self.data = data
        self.failures: list[Failure] = []

    def fail(self, field: str, kind: str) -> None:
        self.failures.append(Failure(self.line, field, kind))

    def _get(self, parent: Mapping[str, Any], key: str, path: str) -> Any:
        if key not in parent:
            self.fail(path, "missing")
            return None
        value = parent[key]
        if value is None:
            self.fail(path, "null")
        return value

    def text(
        self, parent: Mapping[str, Any], key: str, prefix: str = "", *, required: bool = False
    ) -> str:
        path = prefix + key
        value = self._get(parent, key, path)
        if value is None:
            return ""
        if not isinstance(value, str):
            self.fail(path, "wrong_type")
            return ""
        if required and not value.strip():
            self.fail(path, "empty")
        return value

    def optional_text(self, parent: Mapping[str, Any], key: str, prefix: str = "") -> str:
        value = parent.get(key)
        if value is None:
            return ""
        if not isinstance(value, str):
            self.fail(prefix + key, "wrong_type")
            return ""
        return value

    def integer(
        self, parent: Mapping[str, Any], key: str, prefix: str = "", *, high: int | None = None
    ) -> int:
        path = prefix + key
        value = self._get(parent, key, path)
        if value is None:
            return 0
        if isinstance(value, bool) or not isinstance(value, int):
            self.fail(path, "wrong_type")
            return 0
        if value < 1 or (high is not None and value > high):
            self.fail(path, "out_of_range")
            return 0
        return value

    def amount(self, parent: Mapping[str, Any], key: str) -> int | float:
        value = self._get(parent, key, key)
        if value is None:
            return 0
        if isinstance(value, bool) or not isinstance(value, int | float):
            self.fail(key, "wrong_type")
            return 0
        if not (0 <= value <= MAX_COD) or not math.isfinite(value):
            self.fail(key, "out_of_range")
            return 0
        return value

    def mapping(self, key: str) -> Mapping[str, Any] | None:
        value = self._get(self.data, key, key)
        if value is None:
            return None
        if not isinstance(value, dict):
            self.fail(key, "wrong_type")
            return None
        return value

    def sequence(self, key: str) -> list[Any]:
        value = self._get(self.data, key, key)
        if value is None:
            return []
        if not isinstance(value, list):
            self.fail(key, "wrong_type")
            return []
        return value


def _read_rows(path: Path) -> Iterator[_Row]:
    """Yield one row per non-blank line. A line that cannot be read has a failure set."""
    with path.open("rb") as handle:
        for number, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            data: Any = {}
            kind = ""
            try:
                data = json.loads(raw.decode("utf-8-sig" if number == 1 else "utf-8"))
            except UnicodeDecodeError:
                kind = "invalid_utf8"
            except (ValueError, RecursionError):
                kind = "malformed_json"
            if not kind and not isinstance(data, dict):
                kind = "not_an_object"
            row = _Row(number, {} if kind else data)
            if kind:
                row.fail("$", kind)
            yield row


def _is_safe_label(value: str) -> bool:
    """Reject labels that could carry a phone, pincode, email or long free text."""
    digits = len(re.findall(r"\d", value))
    return (
        0 < len(value) <= MAX_LABEL_LENGTH
        and value.isprintable()
        and digits <= MAX_LABEL_DIGITS
        and "@" not in value
    )


def _labels(
    counts: Mapping[str, int], known: frozenset[str] | set[str] = frozenset()
) -> dict[str, str]:
    """Map each raw value to the label that may be shown for it."""
    result: dict[str, str] = {}
    for value, count in counts.items():
        if value in known:
            result[value] = value
        elif count < MIN_CELL:
            result[value] = OTHER_RARE
        else:
            result[value] = value if _is_safe_label(value) else WITHHELD
    return result


def _relabel(counts: Mapping[str, int], labels: Mapping[str, str]) -> dict[str, int]:
    shown: Counter[str] = Counter()
    for value, count in counts.items():
        shown[labels[value]] += count
    return dict(shown)


def _shown(
    counts: Mapping[str, int], known: frozenset[str] | set[str] = frozenset()
) -> dict[str, int]:
    return _relabel(counts, _labels(counts, known))


def _language(value: str) -> str:
    cleaned = value.strip().casefold()
    if not cleaned:
        return NOT_SET
    base = re.sub(r"[-_]in$", "", cleaned)
    return LANGUAGES.get(base, cleaned)


def _phone_key(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    return digits[-10:] if digits else value


def _int_keys(counts: Mapping[int, int]) -> dict[str, int]:
    return {str(key): counts[key] for key in sorted(counts)}


def _summary(total: int, invalid: int, failures: list[Failure]) -> Profile:
    return {
        "total_rows": total,
        "valid_rows": total - invalid,
        "invalid_rows": invalid,
        "failures": [asdict(failure) for failure in failures[:MAX_ERRORS]],
    }


def profile_events(path: Path) -> Profile:
    """Aggregate the NDR events. Aggregates cover valid rows only."""
    total = invalid = 0
    failures: list[Failure] = []
    ndr_ids: set[str] = set()
    awbs: set[str] = set()
    phone_awbs: dict[str, set[str]] = {}
    reasons: Counter[str] = Counter()
    remarks: dict[str, Counter[str]] = {}
    languages: Counter[str] = Counter()
    crosstab: Counter[tuple[str, str]] = Counter()
    attempts: Counter[int] = Counter()
    payments: Counter[str] = Counter()
    brands: Counter[str] = Counter()
    cities: Counter[str] = Counter()
    weekdays: Counter[str] = Counter()
    hours: Counter[int] = Counter()
    offsets: Counter[str] = Counter()
    amounts: list[int | float] = []

    for row in _read_rows(path):
        total += 1
        if not row.failures:
            data = row.data
            ndr_id = row.text(data, "ndr_id", required=True)
            awb = row.text(data, "awb", required=True)
            brand = row.text(data, "brand", required=True)
            reason = row.text(data, "reason_code", required=True)
            remark = row.text(data, "courier_remark")
            attempt = row.integer(data, "attempt_no", high=MAX_ATTEMPT)
            attempted_at = row.text(data, "attempted_at", required=True)
            payment = row.text(data, "payment_mode", required=True).strip().upper()
            amount = row.amount(data, "cod_amount")
            phone = language = city = ""
            customer = row.mapping("customer")
            if customer is not None:
                row.text(customer, "name", "customer.")
                phone = row.text(customer, "phone", "customer.", required=True)
                language = _language(row.optional_text(customer, "preferred_language", "customer."))
            address = row.mapping("address")
            if address is not None:
                row.text(address, "line1", "address.")
                city = row.text(address, "city", "address.", required=True)
                row.text(address, "pincode", "address.")
            for index, item in enumerate(row.sequence("items")):
                prefix = f"items[{index}]"
                if not isinstance(item, dict):
                    row.fail(prefix, "wrong_type")
                    continue
                row.text(item, "sku", f"{prefix}.")
                row.text(item, "name", f"{prefix}.")
                row.integer(item, "qty", f"{prefix}.")
        if row.failures:
            invalid += 1
            failures.extend(row.failures[: MAX_ERRORS - len(failures)])
            continue

        ndr_ids.add(ndr_id)
        awbs.add(awb)
        phone_awbs.setdefault(_phone_key(phone), set()).add(awb)
        reasons[reason] += 1
        remarks.setdefault(reason, Counter())[remark] += 1
        languages[language] += 1
        crosstab[language, reason] += 1
        attempts[attempt] += 1
        payments[payment] += 1
        brands[brand] += 1
        cities[city] += 1
        amounts.append(amount)
        try:
            moment = datetime.fromisoformat(attempted_at)
        except ValueError:
            offsets["unparsed"] += 1
        else:
            offsets["naive" if moment.utcoffset() is None else "with_offset"] += 1
            weekdays[WEEKDAYS[moment.weekday()]] += 1
            hours[moment.hour] += 1

    shared = [group for group in phone_awbs.values() if len(group) > 1]
    reason_labels = _labels(reasons, REASONS)
    language_labels = _labels(languages, KNOWN_LANGUAGES)
    remark_counts: dict[str, Counter[str]] = {}
    remark_sizes: dict[str, list[int]] = {}
    for reason, counts in remarks.items():
        label = reason_labels[reason]
        remark_counts.setdefault(label, Counter()).update(_shown(counts))
        remark_sizes.setdefault(label, []).extend(counts.values())
    table: dict[str, Counter[str]] = {}
    for (language, reason), count in crosstab.items():
        table.setdefault(language_labels[language], Counter())[reason_labels[reason]] += count

    return _summary(total, invalid, failures) | {
        "unique_ndr_ids": len(ndr_ids),
        "unique_awbs": len(awbs),
        "phones_shared_by_multiple_awbs": len(shared),
        "awbs_sharing_a_phone": len(set().union(*shared)),
        "reason_codes": _relabel(reasons, reason_labels),
        "courier_remarks_by_reason": {key: dict(value) for key, value in remark_counts.items()},
        "courier_remark_sizes_by_reason": {
            key: sorted(value, reverse=True) for key, value in remark_sizes.items()
        },
        "languages": _relabel(languages, language_labels),
        "language_by_reason": {key: dict(value) for key, value in table.items()},
        "attempt_numbers": _int_keys(attempts),
        "payment_modes": _shown(payments, KNOWN_PAYMENT_MODES),
        "cod_amount": {
            "min": min(amounts, default=None),
            "median": statistics.median(amounts) if amounts else None,
            "max": max(amounts, default=None),
        },
        "distinct_brands": len(brands),
        "brands": _shown(brands),
        "distinct_cities": len(cities),
        "cities": _shown(cities),
        "timestamps": {key: offsets[key] for key in ("with_offset", "naive", "unparsed")},
        "attempts_by_weekday": dict(weekdays),
        "attempts_by_hour_as_written": {f"{hour:02d}": hours[hour] for hour in sorted(hours)},
    }


def profile_conversations(path: Path) -> Profile:
    """Aggregate the sample conversations. Aggregates cover valid rows only."""
    total = invalid = no_turns = rejecting = 0
    failures: list[Failure] = []
    ids: set[str] = set()
    languages: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    actions: Counter[str] = Counter()
    turn_counts: Counter[int] = Counter()

    for row in _read_rows(path):
        total += 1
        if not row.failures:
            data = row.data
            conversation_id = row.text(data, "conversation_id", required=True)
            reason = row.text(data, "reason_code", required=True)
            language = _language(row.optional_text(data, "language"))
            row.text(data, "city")
            row.text(data, "brand")
            turns = row.sequence("customer_turns")
            for index, turn in enumerate(turns):
                if not isinstance(turn, str):
                    row.fail(f"customer_turns[{index}]", "wrong_type")
            action = ""
            must_reject = False
            gold = row.mapping("gold")
            if gold is not None:
                action = row.text(gold, "action", "gold.", required=True)
                for key in ("line1", "landmark", "pincode"):
                    row.optional_text(gold, key, "gold.")
                must_reject = bool(gold.get("must_reject_pincode"))
        if row.failures:
            invalid += 1
            failures.extend(row.failures[: MAX_ERRORS - len(failures)])
            continue

        ids.add(conversation_id)
        reasons[reason] += 1
        languages[language] += 1
        actions[action] += 1
        turn_counts[len(turns)] += 1
        no_turns += not turns
        rejecting += must_reject

    return _summary(total, invalid, failures) | {
        "unique_conversation_ids": len(ids),
        "languages": _shown(languages, KNOWN_LANGUAGES),
        "reason_codes": _shown(reasons, REASONS),
        "gold_actions": _shown(actions),
        "empty_customer_turns": no_turns,
        "turn_count_distribution": _int_keys(turn_counts),
        "must_reject_pincode": rejecting,
    }


def check_claims(events: Profile, conversations: Profile) -> list[Claim]:
    """Compare the profiles with the counts published in the brief."""
    reasons = events["reason_codes"]
    sizes = events["courier_remark_sizes_by_reason"]
    languages = events["languages"]
    attempts = events["attempt_numbers"]
    cod = events["cod_amount"]
    pairs: list[tuple[str, Any, Any]] = [
        ("events total", 2000, events["total_rows"]),
        ("reason CUSTOMER_NOT_REACHABLE", 757, reasons.get("CUSTOMER_NOT_REACHABLE", 0)),
        ("reason ADDRESS_ISSUE", 462, reasons.get("ADDRESS_ISSUE", 0)),
        ("reason FUTURE_DELIVERY_REQUESTED", 270, reasons.get("FUTURE_DELIVERY_REQUESTED", 0)),
        ("reason CUSTOMER_REFUSED", 266, reasons.get("CUSTOMER_REFUSED", 0)),
        ("reason COD_NOT_READY", 245, reasons.get("COD_NOT_READY", 0)),
        ("remark sizes ADDRESS_ISSUE", [176, 151, 135], sizes.get("ADDRESS_ISSUE", [])),
        ("remark sizes CUSTOMER_REFUSED", [136, 130], sizes.get("CUSTOMER_REFUSED", [])),
        ("language hindi", 675, languages.get("hindi", 0)),
        ("language not set", 613, languages.get(NOT_SET, 0)),
        ("language english", 452, languages.get("english", 0)),
        ("language tamil", 260, languages.get("tamil", 0)),
        ("first attempts", 985, attempts.get("1", 0)),
        ("second attempts", 1015, attempts.get("2", 0)),
        ("payment modes", {"COD": 2000}, events["payment_modes"]),
        ("cod minimum", 199, cod["min"]),
        ("cod median", 899, cod["median"]),
        ("cod maximum", 1649, cod["max"]),
        ("distinct brands", 10, events["distinct_brands"]),
        ("distinct cities", 10, events["distinct_cities"]),
        ("sample conversations", 300, conversations["total_rows"]),
    ]
    return [
        Claim(name, expected, observed, expected == observed) for name, expected, observed in pairs
    ]


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    pilot = PRIVATE_ROOT / "pilot"
    parser = argparse.ArgumentParser(description="Profile the pilot data as aggregates only.")
    parser.add_argument("--events", type=Path, default=pilot / "ndr_events.jsonl")
    parser.add_argument("--conversations", type=Path, default=pilot / "sample_conversations.jsonl")
    parser.add_argument("--out", type=Path, default=pilot / "profile.json")
    return parser.parse_args(argv)


def _run(events_path: Path, conversations_path: Path, out: Path) -> int:
    events = profile_events(events_path)
    conversations = profile_conversations(conversations_path)
    claims = check_claims(events, conversations)
    report = {
        "events": events,
        "conversations": conversations,
        "claims": [asdict(claim) for claim in claims],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    out.write_text(text + "\n", encoding="utf-8")

    # ASCII output keeps Windows consoles with a legacy code page from failing.
    print(json.dumps({"events": events, "conversations": conversations}, indent=2, sort_keys=True))
    print("Claims")
    for claim in claims:
        status = "PASS" if claim.passed else "FAIL"
        observed = json.dumps(claim.observed, sort_keys=True)
        print(f"{status} {claim.name}: expected {json.dumps(claim.expected)}, observed {observed}")
    passed = sum(claim.passed for claim in claims)
    invalid = events["invalid_rows"] + conversations["invalid_rows"]
    print(f"{passed}/{len(claims)} claims pass, {invalid} invalid rows")
    return EXIT_OK if passed == len(claims) and invalid == 0 else EXIT_FAILED


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    events_path: Path = args.events
    conversations_path: Path = args.conversations
    out: Path = args.out.resolve()
    if not out.is_relative_to(PRIVATE_ROOT.resolve()) or out.suffix != ".json":
        print("refused: --out must be a .json file inside private/", file=sys.stderr)
        return EXIT_BAD_OUT
    if out in (events_path.resolve(), conversations_path.resolve()):
        print("refused: --out must not overwrite an input file", file=sys.stderr)
        return EXIT_BAD_OUT
    if not events_path.is_file() or not conversations_path.is_file():
        print("pilot data unavailable, results pending", file=sys.stderr)
        return EXIT_MISSING
    try:
        return _run(events_path, conversations_path, out)
    except Exception as error:
        # The message or traceback of an unexpected error could quote a row.
        print(f"profiling failed: {type(error).__name__}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
