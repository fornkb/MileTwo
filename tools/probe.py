"""Repeatable sandbox probe for experiments E1 to E16.

Safety:
- The key goes only to the permitted origin and redirects are not followed.
- At most 28 calls in any rolling minute, retries included, remembered between runs.
- Writes need --allow-sandbox-writes and only touch shipments this tool created.
- Output is masked: field names, types, enum values and counts. Raw responses are never kept.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import statistics
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from app.clock import SystemClock, ist_date, to_ist
from app.tms.budget import RollingBudget
from app.tms.origin import SANDBOX_ORIGIN, resolve_tms_origin
from tools.masking import scrub_message, shape

STATE_DIR = Path(__file__).resolve().parent.parent / "private" / "probe"
MAX_ATTEMPTS = 5
Json = dict[str, Any]


class ProbeStopped(Exception):
    """Safe to print."""


@dataclass
class State:
    """Key and call times for the disposable tenant. Lives only under private/."""

    path: Path
    key: str = ""
    calls: list[float] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "State":
        if not path.is_file():
            return cls(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(path, key=data["key"], calls=data["calls"])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"key": self.key, "calls": self.calls}), encoding="utf-8")
        self.path.chmod(0o600)


@dataclass(frozen=True)
class Reply:
    status: int
    body: Any
    attempts: int
    retry_after: str | None

    def describe(self) -> Json:
        summary: Json = {"status": self.status, "attempts": self.attempts, "body": shape(self.body)}
        if self.retry_after is not None:
            summary["retry_after"] = self.retry_after
        return summary


class ProbeClient:
    def __init__(
        self, http: httpx.AsyncClient, state: State, budget: RollingBudget, *, allow_writes: bool
    ) -> None:
        self._http = http
        self._state = state
        self._budget = budget
        self._allow_writes = allow_writes
        self.samples: list[tuple[str, str, float]] = []

    async def create_tenant(self) -> Json:
        if not self._allow_writes:
            raise ProbeStopped("creating a tenant needs --allow-sandbox-writes")
        name = f"probe-{secrets.token_hex(4)}"
        reply = await self._send(
            "POST", "/v1/sandbox/tenants", body={"name": name}, authorize=False
        )
        body = reply.body if isinstance(reply.body, dict) else {}
        found = [str(body[name]) for name in ("api_key", "key", "token") if body.get(name)]
        if not found:
            raise ProbeStopped(f"no key in tenant response, status {reply.status}")
        self._state.key = found[0]
        self._state.save()
        return reply.describe()

    async def get(self, path: str, **params: str | int) -> Reply:
        return await self._send("GET", path, params=params)

    async def post(self, path: str, body: Json, *, key: str | None = None) -> Reply:
        """key defaults to a fresh one, because a retried write without a key can duplicate."""
        if not self._allow_writes:
            raise ProbeStopped("this experiment writes. Add --allow-sandbox-writes")
        return await self._send("POST", path, body=body, key=key or f"probe-{uuid4()}")

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        body: Json | None = None,
        key: str | None = None,
        authorize: bool = True,
    ) -> Reply:
        headers = {"Authorization": f"Bearer {self._state.key}"} if authorize else {}
        if key is not None:
            headers["Idempotency-Key"] = key
        can_retry = method == "GET" or key is not None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            await self._budget.acquire()
            self._state.calls = self._budget.history
            self._state.save()
            started = time.monotonic()
            status = 0
            response: httpx.Response | None = None
            label = ""
            try:
                response = await self._http.request(
                    method, path, params=params, json=body, headers=headers
                )
                status = response.status_code
                label = str(status)
            except httpx.TransportError as exc:
                label = type(exc).__name__
            self.samples.append((method, label, time.monotonic() - started))
            retry_after = response.headers.get("Retry-After") if response is not None else None
            if status == 429:
                seconds = float(retry_after) if retry_after and retry_after.isdigit() else 60.0
                self._budget.cool_down(seconds)
            transient = status in (0, 429) or status >= 500
            if not transient or not can_retry or attempt == MAX_ATTEMPTS:
                return Reply(status, _parse(response), attempt, retry_after)
            await asyncio.sleep(min(8.0, 0.5 * 2**attempt))
        raise AssertionError("unreachable")


def _parse(response: httpx.Response | None) -> Any:
    if response is None:
        return None
    try:
        return response.json()
    except ValueError:
        return {"non_json_body": response.headers.get("Content-Type", "unknown")}


def find(value: Any, *names: str) -> Any:
    """First non-null field with one of these names, at any depth."""
    if isinstance(value, dict):
        for name in names:
            if value.get(name) is not None:
                return value[name]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            if (hit := find(item, *names)) is not None:
                return hit
    return None


def items(body: Any) -> list[Json]:
    if isinstance(body, dict):
        for value in body.values():
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def allowed_dates(today: date) -> list[date]:
    """Published rule: today to three days ahead, never Sunday."""
    window = (today + timedelta(days=offset) for offset in range(4))
    return [day for day in window if day.weekday() != 6]


class Probe:
    def __init__(self, client: ProbeClient, today: date) -> None:
        self.client = client
        self.today = today
        self.later = [day for day in allowed_dates(today) if day > today]

    async def fixture(self, reason: str = "CUSTOMER_NOT_REACHABLE") -> str:
        return str(find(await self._create(reason), "awb"))

    async def _create(self, reason: str, language: str = "en") -> Any:
        reply = await self.client.post(
            "/v1/sandbox/ndr",
            {
                "reason_code": reason,
                "language": language,
                "customer_name": f"Probe Person {secrets.token_hex(3)}",
            },
        )
        if find(reply.body, "awb") is None:
            raise ProbeStopped(f"could not create a test NDR, status {reply.status}")
        return reply.body

    async def shipment(self, awb: str) -> Any:
        return (await self.client.get(f"/v1/shipments/{awb}")).body

    async def book(self, awb: str, day: date, slot: str, key: str, note: str = "probe") -> Reply:
        body = {"date": day.isoformat(), "slot": slot, "note": note}
        return await self.client.post(f"/v1/shipments/{awb}/reattempt", body, key=key)

    async def summary(self, awb: str) -> Json:
        """Shipment state as enums and counts only."""
        body = await self.shipment(awb)
        rows = items((await self.client.get("/v1/ndr", awb=awb)).body)
        return {
            "status": body.get("status"),
            "payment_mode": body.get("payment_mode"),
            "opted_out": body.get("opted_out"),
            "next_attempt": self._booking(body),
            "timeline": [str(entry.get("event")) for entry in body.get("timeline", [])],
            "ndr_status": [row.get("status") for row in rows],
        }

    def _booking(self, shipment: Json) -> Any:
        """The dates here are ones this probe chose, shown relative to today."""
        booking = shipment.get("next_attempt")
        if not isinstance(booking, dict):
            return booking
        days = (date.fromisoformat(str(booking["date"])) - self.today).days
        return {"fields": sorted(booking), "slot": booking.get("slot"), "days_ahead": days}

    async def serviceable_pincode(self) -> str:
        """Borrow one from the seeded rows. The value itself is never reported."""
        rows = items((await self.client.get("/v1/ndr", status="open", page=1)).body)
        for pin in list(dict.fromkeys(str(find(row, "pincode")) for row in rows))[:8]:
            reply = await self.client.get(f"/v1/pincodes/{pin}")
            if find(reply.body, "serviceable") is True:
                return pin
        raise ProbeStopped("no serviceable pincode found in the first eight seeded ones")

    async def e1(self) -> Json:
        listing = await self.client.get("/v1/ndr", status="open", page=1, per_page=50)
        awb = str(find(listing.body, "awb"))
        closed = await self.client.get("/v1/ndr", status="closed", page=1, per_page=50)
        return {
            "ndr_list": listing.describe(),
            "closed_list_length": len(items(closed.body)),
            "shipment": (await self.client.get(f"/v1/shipments/{awb}")).describe(),
            "ndr_by_awb": (await self.client.get("/v1/ndr", awb=awb)).describe(),
            "unknown_awb": (await self.client.get(f"/v1/shipments/{awb}9")).describe(),
            "malformed_awb": (await self.client.get("/v1/shipments/NOPE-0")).describe(),
        }

    async def e2(self) -> Json:
        awb, key = await self.fixture(), f"probe-{uuid4()}"
        before = await self.summary(awb)
        first = await self.book(awb, self.later[0], "morning", key)
        second = await self.book(awb, self.later[0], "morning", key)
        return {
            "before": before,
            "first": first.describe(),
            "second": second.describe(),
            "bodies_equal": first.body == second.body,
            "after": await self.summary(awb),
            "shipment": shape(await self.shipment(awb)),
        }

    async def e3(self) -> Json:
        awb, key = await self.fixture(), f"probe-{uuid4()}"
        first = await self.book(awb, self.later[0], "morning", key)
        changed = await self.book(awb, self.later[-1], "evening", key)
        return {
            "first": first.describe(),
            "changed_body_same_key": changed.describe(),
            "bodies_equal": first.body == changed.body,
            "after": await self.summary(awb),
        }

    async def e4(self) -> Json:
        awb = await self.fixture()
        first = await self.book(awb, self.later[0], "morning", f"probe-{uuid4()}")
        middle = await self.summary(awb)
        second = await self.book(awb, self.later[-1], "evening", f"probe-{uuid4()}")
        return {
            "first": first.describe(),
            "after_first": middle,
            "second_key_and_date": second.describe(),
            "after_second": await self.summary(awb),
        }

    async def e5(self) -> Json:
        awb = await self.fixture()
        sunday = self.today + timedelta(days=(6 - self.today.weekday()) % 7 or 7)
        in_window = (sunday - self.today).days <= 3
        cases = {
            f"sunday_{'inside' if in_window else 'outside'}_window": (sunday, "morning"),
            "four_days_ahead": (self.today + timedelta(days=4), "morning"),
            "yesterday": (self.today - timedelta(days=1), "morning"),
            "bad_slot": (self.later[0], "midnight"),
        }
        result: Json = {
            name: (await self.book(awb, day, slot, f"probe-{uuid4()}")).describe()
            for name, (day, slot) in cases.items()
        }
        malformed = {"date": "31-12-2026", "slot": "morning"}
        result["malformed_date"] = (
            await self.client.post(f"/v1/shipments/{awb}/reattempt", malformed)
        ).describe()
        result["after_rejections"] = await self.summary(awb)
        for slot in ("morning", "evening"):
            other = await self.fixture()
            reply = await self.book(other, self.today, slot, f"probe-{uuid4()}")
            result[f"today_{slot}"] = {**reply.describe(), "after": await self.summary(other)}
        return result

    async def e6(self) -> Json:
        awb = await self.fixture("ADDRESS_ISSUE")
        before = await self.summary(awb)
        address = {
            "line1": "1 Test Street",
            "landmark": "Test Tower",
            "city": "Bengaluru",
            "pincode": await self.serviceable_pincode(),
        }
        path = f"/v1/shipments/{awb}/address"
        unserved = await self.client.post(path, {**address, "pincode": "999999"})
        partial = await self.client.post(path, {"landmark": "Test Tower"})
        updated = await self.client.post(path, address)
        after = await self.summary(awb)
        stored = find(await self.shipment(awb), "address")
        booked = await self.book(awb, self.later[0], "morning", f"probe-{uuid4()}")
        return {
            "before": before,
            "update": updated.describe(),
            "after": after,
            "stored_address": {
                "fields": sorted(stored),
                "matches_sent": {
                    name: stored.get(name) == value for name, value in address.items()
                },
            },
            "unserved_pincode": unserved.describe(),
            "landmark_only": partial.describe(),
            "reattempt_afterwards": booked.describe(),
            "after_reattempt": await self.summary(awb),
        }

    async def e7(self) -> Json:
        awb = await self.fixture("COD_NOT_READY")
        before = await self.summary(awb)
        path = f"/v1/shipments/{awb}/payment-mode"
        switched = await self.client.post(path, {"mode": "prepaid"})
        after = await self.shipment(awb)
        repeated = await self.client.post(path, {"mode": "prepaid"})
        booked = await self.book(awb, self.later[0], "morning", f"probe-{uuid4()}")
        return {
            "before": before,
            "switch": switched.describe(),
            "after": await self.summary(awb),
            "shipment": shape(after),
            "link_field_on_shipment": bool(re.search(r"https?://", json.dumps(after))),
            "link_field_in_response": bool(re.search(r"https?://", json.dumps(switched.body))),
            "second_switch_new_key": repeated.describe(),
            "reattempt_afterwards": booked.describe(),
        }

    async def e8(self) -> Json:
        awb = await self.fixture("CUSTOMER_REFUSED")
        returned = await self.client.post(f"/v1/shipments/{awb}/rto", {"reason": "probe"})
        after = await self.summary(awb)
        booked = await self.book(awb, self.later[0], "morning", f"probe-{uuid4()}")
        return {
            "rto": returned.describe(),
            "after_rto": after,
            "reattempt_after_rto": booked.describe(),
            "after_reattempt": await self.summary(awb),
        }

    async def e9(self) -> Json:
        awb = await self.fixture()
        path = f"/v1/shipments/{awb}/opt-out"
        opted = await self.client.post(path, {})
        after = await self.summary(awb)
        again = await self.client.post(path, {})
        booked = await self.book(awb, self.later[0], "morning", f"probe-{uuid4()}")
        others = {
            "address": {
                "line1": "1 Test Street",
                "landmark": "Test Tower",
                "city": "Bengaluru",
                "pincode": await self.serviceable_pincode(),
            },
            "payment-mode": {"mode": "prepaid"},
            "rto": {"reason": "probe"},
        }
        return {
            "opt_out": opted.describe(),
            "after_opt_out": after,
            "opt_out_again_new_key": again.describe(),
            "reattempt_after_opt_out": booked.describe(),
            "other_writes_after_opt_out": {
                name: (await self.client.post(f"/v1/shipments/{awb}/{name}", body)).describe()
                for name, body in others.items()
            },
            "final": await self.summary(awb),
        }

    async def e10(self) -> Json:
        cases = {
            "serviceable": await self.serviceable_pincode(),
            "unserved": "999999",
            "leading_zero": "012345",
            "five_digits": "56000",
            "letters": "ABCDEF",
        }
        return {
            name: (await self.client.get(f"/v1/pincodes/{pin}")).describe()
            for name, pin in cases.items()
        }

    async def e12(self) -> Json:
        pages = [
            await self.client.get("/v1/ndr", status="open", page=number, per_page=50)
            for number in (1, 2)
        ]
        first_page = items(pages[0].body)
        stamps = [str(row.get("attempted_at")) for page in pages for row in items(page.body)]
        total = find(pages[0].body, "total", "total_count", "count")
        last = -(-int(total) // 50) if total is not None else 40
        awb = await self.fixture()
        after = await self.client.get("/v1/ndr", status="open", page=1, per_page=50)
        tail = [
            await self.client.get("/v1/ndr", status="open", page=number, per_page=50)
            for number in (last, last + 1)
        ]
        awbs = [row.get("awb") for row in items(after.body)]
        oversized = await self.client.get("/v1/ndr", status="open", page=1, per_page=200)
        return {
            "page_envelope": {
                key: shape(value, key)
                for key, value in pages[0].body.items()
                if not isinstance(value, list)
            },
            "oldest_first": stamps == sorted(stamps),
            "newest_first": stamps == sorted(stamps, reverse=True),
            "last_page_assumed": last,
            "tail": [
                {"length": len(items(page.body)), "next_page": shape(find(page.body, "next_page"))}
                for page in tail
            ],
            "new_event_index_on_page_1": awbs.index(awb) if awb in awbs else None,
            "new_event_on_tail_pages": [
                awb in [row.get("awb") for row in items(page.body)] for page in tail
            ],
            "page_1_otherwise_unchanged": [row.get("awb") for row in first_page][:49]
            == [value for value in awbs if value != awb][:49],
            "per_page_200_returns": len(items(oversized.body)),
        }

    async def e14(self) -> Json:
        result: Json = {}
        hindi = "कृपया शाम को आइए"
        notes = {"300_characters": "n" * 300, "hindi": hindi, "long_hindi": hindi * 20}
        for name, note in notes.items():
            awb = await self.fixture()
            reply = await self.book(awb, self.later[0], "morning", f"probe-{uuid4()}", note)
            stored = json.dumps(await self.shipment(awb), ensure_ascii=False)
            kept = next(size for size in range(len(note), -1, -1) if note[:size] in stored)
            result[name] = {"status": reply.status, "sent": len(note), "characters_kept": kept}
        return result

    async def e15(self) -> Json:
        reads = [sample for sample in self.client.samples if sample[0] == "GET"]
        while len(reads) < 50:
            await self.client.get("/v1/pincodes/560001")
            reads = [sample for sample in self.client.samples if sample[0] == "GET"]
        writes = [sample for sample in self.client.samples if sample[0] == "POST"]
        return {"reads": timing(reads), "writes": timing(writes)}

    async def e16(self) -> Json:
        """Compare phones by keyed digest in memory. The random key dies with this call."""
        hash_key = secrets.token_bytes(32)
        digests: list[bytes] = []
        ids: list[bool] = []
        stable: list[bool] = []
        reasons = ("CUSTOMER_NOT_REACHABLE", "COD_NOT_READY", "ADDRESS_ISSUE", "CUSTOMER_REFUSED")
        for reason, language in zip(reasons, ("en", "hi", "ta", "en"), strict=True):
            awb = str(find(await self._create(reason, language), "awb"))
            reads = [(await self.client.get("/v1/ndr", awb=awb)).body for _ in range(2)]
            phones = [re.sub(r"\D", "", str(find(body, "phone") or ""))[-10:] for body in reads]
            stable.append(phones[0] == phones[1])
            ids.append(find(reads[0], "customer_id") is not None)
            if phones[0]:
                digests.append(hmac.digest(hash_key, phones[0].encode(), hashlib.sha256))
        seeded = items((await self.client.get("/v1/ndr", status="open", page=3)).body)
        seeded_phones = {
            hmac.digest(
                hash_key,
                re.sub(r"\D", "", str(find(row, "phone") or ""))[-10:].encode(),
                hashlib.sha256,
            )
            for row in seeded
        }
        return {
            "distinct_synthetic_customers": len(reasons),
            "with_phone": len(digests),
            "distinct_phone_digests": len(set(digests)),
            "with_customer_id": sum(ids),
            "phone_stable_across_reads": all(stable),
            "seeded_rows": len(seeded),
            "distinct_seeded_phone_digests": len(seeded_phones),
        }


def timing(samples: list[tuple[str, str, float]]) -> Json:
    if not samples:
        return {"calls": 0}
    seconds = sorted(sample[2] for sample in samples)
    return {
        "calls": len(samples),
        "statuses": dict(Counter(sample[1] for sample in samples)),
        "median_ms": round(statistics.median(seconds) * 1000),
        "p95_ms": round(seconds[int(0.95 * (len(seconds) - 1))] * 1000),
        "max_ms": round(seconds[-1] * 1000),
        "slower_than_3s": sum(value > 3 for value in seconds),
    }


EXPERIMENTS: dict[str, Callable[[Probe], Awaitable[Json]]] = {
    "E1": Probe.e1,
    "E2": Probe.e2,
    "E3": Probe.e3,
    "E4": Probe.e4,
    "E5": Probe.e5,
    "E6": Probe.e6,
    "E7": Probe.e7,
    "E8": Probe.e8,
    "E9": Probe.e9,
    "E10": Probe.e10,
    "E12": Probe.e12,
    "E14": Probe.e14,
    "E15": Probe.e15,
    "E16": Probe.e16,
}
NOT_AUTOMATED = {
    "E11": "429 behaviour is observed when it happens and simulated in tests, never provoked.",
    "E13": "Webhooks need an authorized public HTTPS endpoint. Deferred to phase 2.",
}


async def run(names: list[str], http: httpx.AsyncClient, state: State, allow_writes: bool) -> Json:
    clock = SystemClock()
    budget = RollingBudget(now=time.time, history=state.calls)
    client = ProbeClient(http, state, budget, allow_writes=allow_writes)
    report: Json = {"started_ist": to_ist(clock.now()).isoformat(timespec="seconds")}
    if not state.key:
        report["tenant"] = await client.create_tenant()
    probe = Probe(client, ist_date(clock.now()))
    for name in names:
        try:
            report[name] = await EXPERIMENTS[name](probe)
        except ProbeStopped as exc:
            report[name] = {"stopped": str(exc)}
        except Exception as exc:
            # Response-derived errors can quote values, so only a scrubbed type is shown.
            report[name] = {"failed": scrub_message(type(exc).__name__)}
        print(f"{name} done, {len(client.samples)} calls so far", file=sys.stderr, flush=True)
    report["finished_ist"] = to_ist(clock.now()).isoformat(timespec="seconds")
    report["calls"] = timing(client.samples)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.probe", description=__doc__)
    parser.add_argument("experiments", nargs="*", help="E1 to E16. Default: all automated ones")
    parser.add_argument("--allow-sandbox-writes", action="store_true")
    options = parser.parse_args(argv)

    names = [name.upper() for name in options.experiments] or list(EXPERIMENTS)
    for name in [name for name in names if name in NOT_AUTOMATED]:
        print(f"{name}: {NOT_AUTOMATED[name]}")
        names.remove(name)
    if unknown := [name for name in names if name not in EXPERIMENTS]:
        parser.error(f"unknown experiment: {', '.join(unknown)}")
    if not names:
        return 0

    origin = resolve_tms_origin(
        os.environ.get("TMS_BASE_URL") or SANDBOX_ORIGIN, allow_loopback=True
    )
    # A separate file per origin: a sandbox key must never be offered to another server.
    label = "sandbox" if origin == SANDBOX_ORIGIN else "local"
    state = State.load(STATE_DIR / f"{label}-tenant.json")

    async def session() -> Json:
        timeout = httpx.Timeout(20, connect=5)
        async with httpx.AsyncClient(
            base_url=origin, timeout=timeout, follow_redirects=False
        ) as http:
            return await run(names, http, state, options.allow_sandbox_writes)

    try:
        report = asyncio.run(session())
    except ProbeStopped as exc:
        print(f"Probe stopped: {exc}", file=sys.stderr)
        return 1
    text = json.dumps(report, indent=1, ensure_ascii=False)
    stamp = re.sub(r"\D", "", report["started_ist"])[:14]
    (STATE_DIR / f"{label}-{stamp}.json").write_text(text, encoding="utf-8")
    print(text)
    failed = [name for name in names if {"failed", "stopped"} & report[name].keys()]
    if failed:
        print(f"Incomplete: {', '.join(failed)}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
