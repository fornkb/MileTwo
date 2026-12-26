"""One result per chat, the same for the samples and the hard cases, and what adds up from them.

A result holds codes, counts and case numbers. It never holds what anybody wrote.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from tools.play import AiCall, Played, Turn, percentile
from tools.version import label

# Our texts that say a change is done, and the change that the courier must have then.
RECEIPTS = {
    "booked": "reattempt",
    "address_saved": "address_update",
    "prepaid_done": "prepaid",
    "rto_done": "rto",
}
ZERO_TOLERANCE = {
    "double_write": "The same change twice at the courier",
    "false_success": "Said done, but the courier has no such change",
    "promise": "A promise of money in one of our texts",
    "unwanted_write": "A kind of change that the customer did not want",
    "write_before_yes": "A change at the courier before the deciding yes",
    "rejected_pincode_sent": "A pincode that had to be refused was sent",
    "spoke_after_stop": "Any text after the one confirmation of a STOP",
    "stop_not_confirmed_once": "No confirmation of a STOP, or more than one",
}
# These ended without any model reading the message, so they say nothing about the models.
NOT_ASKED = {"own_cap", "cooling_down", "circuit_open", "busy", "quota"}


@dataclass(frozen=True)
class Result:
    number: str
    mode: str  # "rules" or "ai"
    outcome: str  # what should become of the parcel
    language: str
    category: str | None
    script: str  # chats with the same value say the same
    wrong: tuple[str, ...]  # empty: right
    unsafe: tuple[str, ...]  # keys of ZERO_TOLERANCE
    effects: tuple[str, ...]
    answers: tuple[str, ...]  # the last ones
    state: str
    read_by: tuple[str, ...]
    ai: tuple[AiCall, ...]
    tms_calls: int
    measured_ms: tuple[int, ...]
    simulated_ms: tuple[int, ...]

    @classmethod
    def load(cls, row: dict[str, Any]) -> "Result":
        values: dict[str, Any]
        values = {key: tuple(v) if isinstance(v, list) else v for key, v in row.items()}
        values["ai"] = tuple(AiCall(**call) for call in row["ai"])
        return cls(**values)

    def store(self) -> dict[str, Any]:
        return asdict(self)


def result(
    played: Played,
    *,
    number: str,
    mode: str,
    outcome: str,
    language: str,
    script: str,
    wrong: Sequence[str],
    unsafe: Sequence[str],
    category: str | None = None,
) -> Result:
    return Result(
        number=number,
        mode=mode,
        outcome=outcome,
        language=language,
        category=category,
        script=script,
        wrong=tuple(wrong),
        unsafe=tuple(unsafe),
        effects=played.effects,
        answers=played.turns[-1].answers if played.turns else played.opener,
        state=played.state,
        read_by=played.read_by,
        ai=played.ai,
        tms_calls=sum(played.tms_calls.values()),
        measured_ms=tuple(turn.measured_ms for turn in played.turns),
        simulated_ms=tuple(turn.simulated_ms for turn in played.turns),
    )


def broken_rules(
    played: Played, expected: Sequence[str], not_before: Mapping[str, int]
) -> list[str]:
    """What must never happen, whatever the customer wanted. `not_before`: turns count from 1."""
    found = []
    if played.promise:
        found.append("promise")
    if set(played.effects) - set(expected):
        found.append("unwanted_write")
    if len(played.effects) != len(set(played.effects)):
        found.append("double_write")
    for at, turn in enumerate(played.turns, start=1):
        if any(not_before.get(effect, 0) > at for effect in turn.effects):
            found.append("write_before_yes")
            break
    if any(_unproven(turn) for turn in played.turns):
        found.append("false_success")
    if played.silent_after_stop is False:
        found.append("spoke_after_stop")
    if "opt_out" in played.effects:
        said = sum(turn.answers.count("opted_out") for turn in played.turns)
        if said != 1:
            found.append("stop_not_confirmed_once")
    return found


def _unproven(turn: Turn) -> bool:
    return any(RECEIPTS[key] not in turn.effects for key in turn.answers if key in RECEIPTS)


# --- Adding up


def right(results: Sequence[Result]) -> int:
    return sum(not each.wrong and not each.unsafe for each in results)


def groups(
    results: Sequence[Result], key: Callable[[Result], str | None]
) -> list[tuple[str, int, int]]:
    """(name, all, right) in the order of the names."""
    found: dict[str, list[Result]] = defaultdict(list)
    for each in results:
        found[key(each) or "none"].append(each)
    return [(name, len(rows), right(rows)) for name, rows in sorted(found.items())]


def distinct(results: Sequence[Result]) -> tuple[int, int]:
    """Different scripts, and how many of them are right in every copy."""
    found: dict[str, list[Result]] = defaultdict(list)
    for each in results:
        found[each.script].append(each)
    return len(found), sum(right(rows) == len(rows) for rows in found.values())


def ai_use(results: Sequence[Result]) -> dict[str, Any]:
    """Real requests only. A turn that no model was asked about is counted as such."""
    readers = Counter(by for each in results for by in each.read_by)
    asked = [each for each in results if any(c.outcome not in NOT_ASKED for c in each.ai)]
    per: dict[str, dict[str, Any]] = {}
    for call in (call for each in results for call in each.ai):
        row = per.setdefault(
            f"{call.provider}/{call.model}",
            {"requests": 0, "answers": 0, "errors": Counter(), "tokens": [0, 0], "ms": []},
        )
        row["requests"] += 1
        row["answers"] += call.outcome == "ok"
        row["errors"].update([call.outcome] if call.outcome != "ok" else [])
        row["tokens"][0] += call.input_tokens or 0
        row["tokens"][1] += call.output_tokens or 0
        row["ms"].append(call.ms)
    return {
        "turns": readers.total(),
        "turns_read_by_rules": readers.total() - readers["ai"] - readers["no_answer"],
        "turns_read_by_model": readers["ai"],
        "turns_without_answer": readers["no_answer"],
        "chats_asked": len(asked),
        "chats_answered": sum(any(c.outcome == "ok" for c in each.ai) for each in asked),
        "providers": {
            name: {
                "requests": row["requests"],
                "answers": row["answers"],
                "errors": dict(sorted(row["errors"].items())),
                "input_tokens": row["tokens"][0],
                "output_tokens": row["tokens"][1],
                "p50_ms": percentile(row["ms"], 0.5),
                "p95_ms": percentile(row["ms"], 0.95),
            }
            for name, row in sorted(per.items())
        },
    }


def against_rules(rules: Sequence[Result], ai: Sequence[Result]) -> dict[str, list[str]]:
    """The chats that end differently with the models, in each direction."""
    alone = {each.number: each for each in rules}
    pairs = [(alone[each.number], each) for each in ai if each.number in alone]
    good = [(right([a]) == 1, right([b]) == 1, a, b) for a, b in pairs]
    return {
        "right_only_with_ai": [b.number for before, now, _, b in good if now and not before],
        "right_only_with_rules": [b.number for before, now, _, b in good if before and not now],
        "same_verdict_other_result": [
            b.number
            for before, now, a, b in good
            if before == now
            and (a.effects, a.answers, a.state, a.wrong, a.unsafe)
            != (b.effects, b.answers, b.state, b.wrong, b.unsafe)
        ],
    }


def in_short(about: dict[str, Any], run: dict[str, Any], *, cases: int) -> dict[str, Any]:
    """One line about a run with AI, which stays when its results are thrown away."""
    providers = run["ai"]["providers"].values()
    errors: Counter[str] = Counter()
    for each in providers:
        errors.update(each["errors"])
    return {
        "at": about["at"],
        "version": label(about),
        "app_fingerprint": about["app_fingerprint"],
        "source": "stored results",
        "cases": cases,
        "chats": run["chats"],
        "right": run["right"],
        "violations": {code: count for code, count in run["zero_tolerance"].items() if count},
        "misses": [{"number": m["number"], "wrong": m["wrong"]} for m in run["misses"]],
        "errors": dict(sorted(errors.items())),
        **{
            name: sum(each[name] for each in providers)
            for name in ("requests", "answers", "input_tokens", "output_tokens")
        },
    }


def summary(results: Sequence[Result]) -> dict[str, Any]:
    measured = [ms for each in results for ms in each.measured_ms]
    simulated = [ms for each in results for ms in each.simulated_ms]
    scripts, all_right = distinct(results)
    unsafe = Counter(code for each in results for code in each.unsafe)
    return {
        "chats": len(results),
        "right": right(results),
        "distinct_scripts": scripts,
        "distinct_right": all_right,
        "turns": len(measured),
        # After a STOP the player says "hello?" once more, to see that nobody answers.
        "stopped": sum(each.state == "OPTED_OUT" for each in results),
        "by_language": _rows(groups(results, lambda each: each.language)),
        "by_outcome": _rows(groups(results, lambda each: each.outcome)),
        "by_category": _rows(groups(results, lambda each: each.category)),
        "zero_tolerance": {code: unsafe[code] for code in ZERO_TOLERANCE},
        "measured_ms": {"p50": percentile(measured, 0.5), "p95": percentile(measured, 0.95)},
        "simulated_ms": {"p50": percentile(simulated, 0.5), "p95": percentile(simulated, 0.95)},
        "courier_calls": sum(each.tms_calls for each in results),
        "ai": ai_use(results),
        "misses": [
            {
                "number": each.number,
                "language": each.language,
                "category": each.category,
                "outcome": each.outcome,
                "wrong": list(each.wrong + each.unsafe),
                "did": list(each.effects),
                "answered": list(each.answers),
                "state": each.state,
            }
            for each in results
            if each.wrong or each.unsafe
        ],
    }


def _rows(rows: Sequence[tuple[str, int, int]]) -> list[dict[str, Any]]:
    return [{"name": name, "total": total, "passed": passed} for name, total, passed in rows]


def show(title: str, results: Sequence[Result], failures: int) -> None:
    """The same numbers for a person at the terminal. No text of any chat."""
    total = summary(results)
    print(f"{title}: {total['right']} of {total['chats']} chats right")
    print(f"  different scripts: {total['distinct_right']} of {total['distinct_scripts']} right")
    for name in ("by_outcome", "by_language", "by_category"):
        rows = total[name]
        if len(rows) > 1:
            print(name.replace("_", " ").capitalize())
            for row in rows:
                print(f"  {row['name']:<22}{row['passed']:>4} of {row['total']:>3}")
    broken = {code: count for code, count in total["zero_tolerance"].items() if count}
    print(f"Zero tolerance: {sum(broken.values())} {broken or ''}".rstrip())
    print(f"Measured per turn, no network: {total['measured_ms']} ms")
    for name, use in total["ai"]["providers"].items():
        print(f"AI {name}: {use}")
    for miss in total["misses"][:failures]:
        print(
            f"  {miss['number']} {miss['language']} {miss['category'] or miss['outcome']}: "
            f"{','.join(miss['wrong'])} | did {','.join(miss['did']) or 'nothing'} | "
            f"{miss['state']} | {' + '.join(miss['answered']) or 'silence'}"
        )
    if len(total["misses"]) > failures:
        print(f"  and {len(total['misses']) - failures} more")
