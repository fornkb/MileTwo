"""Behaviour copied from docs/tms-findings.md, observed on 2026-12-22.

It includes the surprising parts on purpose: a reused key replays the first answer even if
the body changed, a second booking is accepted, and RTO is not final. Our own code has to
be safe against those, so the fake must not be stricter than the real service.
Faults and `calls_log` need fake_tms/transport.py: the bare app always works and logs nothing.
"""

import hashlib
from collections import Counter, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.clock import Clock, SystemClock, ist_date
from fake_tms.faults import Fault, FaultPlan, Kind

Json = dict[str, Any]
Deliver = Callable[[str, Json], Awaitable[None]]
PAGE_LIMIT = 50
NOTE_LIMIT = 200
SLOTS = ("morning", "afternoon", "evening")
REASONS = (
    "CUSTOMER_NOT_REACHABLE",
    "ADDRESS_ISSUE",
    "FUTURE_DELIVERY_REQUESTED",
    "CUSTOMER_REFUSED",
    "COD_NOT_READY",
)
SERVICEABLE = frozenset({"999001", "999002"})
PLACEHOLDER_PHONE = "0000000000"
# The list lengths share no factor, so seeded rows mix every combination.
LANGUAGES = (None, "hi", "en", "ta")
CITIES = (
    "Testville",
    "Sampleton",
    "Mockpur",
    "Demonagar",
    "Fakeabad",
    "Stubganj",
    "Exampur",
)
BRANDS = tuple(f"Example Brand {letter}" for letter in "ABCDEFGHIJK")


class TmsError(HTTPException):
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        headers = None if retry_after is None else {"Retry-After": str(retry_after)}
        super().__init__(status, headers=headers)
        self.code, self.message = code, message


@dataclass
class Shipment:
    ndr: Json
    status: str = "NDR"
    ndr_status: str = "open"
    payment_mode: str = "COD"
    payment_link: str | None = None
    next_attempt: Json | None = None
    opted_out: bool = False
    timeline: list[Json] = field(default_factory=list)

    def result(self) -> Json:
        """What every write returns."""
        return {
            "awb": self.ndr["awb"],
            "status": self.status,
            "next_attempt": self.next_attempt,
            "address": self.ndr["address"],
            "payment_mode": self.payment_mode,
            "payment_link": self.payment_link,
            "opted_out": self.opted_out,
        }

    def detail(self) -> Json:
        """What a shipment read returns. The link is absent until one exists."""
        body = {
            **self.result(),
            "brand": self.ndr["brand"],
            "cod_amount": self.ndr["cod_amount"],
            "timeline": self.timeline,
        }
        if self.payment_link is None:
            del body["payment_link"]
        return body


@dataclass
class Call:
    """One request as it arrived. Holds no customer data."""

    method: str
    path: str  # template, such as /v1/shipments/{awb}/reattempt
    awb: str | None
    key: str | None
    fault: Fault | None
    at: float  # monotonic
    status: int | None = None  # None while running, and when the caller got no reply


@dataclass
class Tenant:
    prefix: str
    created: int = 0
    webhook_url: str | None = None
    shipments: dict[str, Shipment] = field(default_factory=dict)
    replies: dict[str, Json] = field(default_factory=dict)
    calls: deque[float] = field(default_factory=deque)


class FakeTms:
    def __init__(
        self,
        clock: Clock,
        *,
        seeded: int,
        calls_per_minute: int | None,
        faults: FaultPlan | None = None,
        deliver: Deliver | None = None,
    ) -> None:
        self.clock = clock
        self.tenants: dict[str, Tenant] = {}
        self.faults = faults or FaultPlan()
        self.calls_log: list[Call] = []
        self.deliveries: list[tuple[str, Json]] = []
        # Brand and city of the parcels made over /v1/sandbox/ndr, in turn.
        self.sandbox_places: tuple[tuple[str, str], ...] = (("Example Brand", "Testville"),)
        self._deliver = deliver
        self._seeded = seeded
        self._calls_per_minute = calls_per_minute

    def create_tenant(self, key: str | None = None, *, seeded: int | None = None) -> Json:
        """The same key and size always give the same NDRs, relative to the clock."""
        key = key or f"fake-{uuid4().hex}"
        if key in self.tenants:
            raise ValueError("this key already has a tenant")
        count = self._seeded if seeded is None else seeded
        digest = hashlib.sha256(key.encode()).hexdigest()
        tenant = Tenant(prefix=f"T{digest[:5].upper()}")
        self.tenants[key] = tenant
        for index in range(count):
            self.add_ndr(
                tenant,
                REASONS[index % len(REASONS)],
                LANGUAGES[index % len(LANGUAGES)],
                f"Seed {index}",
                f"1{index:09d}",
                brand=BRANDS[index % len(BRANDS)],
                city=CITIES[index % len(CITIES)],
                attempt_no=1 + index % 3 // 2,
                cod_amount=199 + index % 13 * 100,
                at=self.clock.now() - timedelta(minutes=index * 7 % 30),
            )
        return {"tenant_id": str(UUID(digest[:32])), "api_key": key, "ndr_events": count}

    def add_ndr(
        self,
        tenant: Tenant,
        reason: str,
        language: str | None,
        name: str,
        phone: str,
        *,
        brand: str = "Example Brand",
        city: str = "Testville",
        attempt_no: int = 1,
        cod_amount: int = 899,
        at: datetime | None = None,
    ) -> Json:
        ndr_id, number = self._next_ndr_id(tenant)
        attempted_at = (at or self.clock.now()).isoformat()
        awb = f"FAKE{tenant.prefix}{number:06d}"
        ndr: Json = {
            "ndr_id": ndr_id,
            "awb": awb,
            "brand": brand,
            "reason_code": reason,
            "courier_remark": "Synthetic remark",
            "attempt_no": attempt_no,
            "attempted_at": attempted_at,
            "payment_mode": "COD",
            "cod_amount": cod_amount,
            "customer": {"name": name, "phone": phone, "preferred_language": language},
            "address": {"line1": "1 Synthetic Road", "city": city, "pincode": "999001"},
            "items": [{"sku": "SKU-1", "name": "Synthetic item", "qty": 1}],
        }
        shipment = Shipment(ndr)
        shipment.timeline.append({"at": attempted_at, "event": "DELIVERY_FAILED", "detail": reason})
        tenant.shipments[awb] = shipment
        return ndr

    async def fail_again(
        self, awb: str, *, at: datetime, reason: str = "CUSTOMER_NOT_REACHABLE"
    ) -> Json:
        """A later attempt failed too. Provisional: never observed on the sandbox."""
        tenant, shipment = self._find(awb)
        ndr_id, _ = self._next_ndr_id(tenant)
        shipment.ndr = {
            **shipment.ndr,
            "ndr_id": ndr_id,
            "reason_code": reason,
            "attempt_no": shipment.ndr["attempt_no"] + 1,
            "attempted_at": at.isoformat(),
        }
        shipment.status, shipment.ndr_status, shipment.next_attempt = "NDR", "open", None
        shipment.timeline.append(
            {"at": at.isoformat(), "event": "DELIVERY_FAILED", "detail": reason}
        )
        # New NDRs go last (E12).
        tenant.shipments[awb] = tenant.shipments.pop(awb)
        await self.announce(tenant, shipment.ndr)
        return shipment.ndr

    async def announce(self, tenant: Tenant, ndr: Json) -> None:
        """Send ndr.created. Provisional: the real payload was not observed (E13)."""
        if tenant.webhook_url is None:
            return
        fault = self.faults.choose("webhook", None, ndr["awb"])
        copies = 1
        if fault is Fault.WEBHOOK_DROP:
            copies = 0
        elif fault is Fault.WEBHOOK_DUP:
            copies = self.faults.duplicates
        payload = {"event": "ndr.created", "data": {"awb": ndr["awb"], "ndr_id": ndr["ndr_id"]}}
        for _ in range(copies):
            self.deliveries.append((tenant.webhook_url, payload))
            if self._deliver is not None:
                await self._deliver(tenant.webhook_url, payload)

    def effects(self, awb: str) -> Counter[str]:
        """How often each timeline event happened to a shipment."""
        return Counter(entry["event"] for entry in self._find(awb)[1].timeline)

    def bookings(self, awb: str) -> int:
        return self.effects(awb)["REATTEMPT_SCHEDULED"]

    def receive(self, method: str, path: str, awb: str | None, key: str | None) -> Call:
        """Log a call on arrival and choose its fault."""
        kind: Kind = "setup"
        action: str | None = None
        match path.strip("/").split("/"):
            case ["v1", "shipments", awb, action] if method == "POST":
                kind, path = "write", f"/v1/shipments/{{awb}}/{action}"
            case ["v1", "shipments", awb]:
                kind, action, path = "read", "shipment", "/v1/shipments/{awb}"
            case ["v1", "pincodes", _]:
                kind, action, path = "read", "pincode", "/v1/pincodes/{pincode}"
            case ["v1", "ndr"]:
                kind, action = "read", "ndr"
        fault = self.faults.choose(kind, action, awb)
        call = Call(method, path, awb, key, fault, self.clock.monotonic())
        self.calls_log.append(call)
        return call

    def _find(self, awb: str) -> tuple[Tenant, Shipment]:
        for tenant in self.tenants.values():
            if awb in tenant.shipments:
                return tenant, tenant.shipments[awb]
        raise KeyError(awb)

    def _next_ndr_id(self, tenant: Tenant) -> tuple[str, int]:
        tenant.created += 1
        return f"NDR-{tenant.prefix}-{tenant.created}", tenant.created

    def authenticate(self, request: Request) -> Tenant:
        scheme, _, key = request.headers.get("Authorization", "").partition(" ")
        tenant = self.tenants.get(key) if scheme == "Bearer" else None
        if tenant is None:
            raise TmsError(401, "UNAUTHORIZED", "Provisional: not observed on the sandbox")
        self._count_call(tenant)
        return tenant

    def _count_call(self, tenant: Tenant) -> None:
        if self._calls_per_minute is None:
            return
        now = self.clock.monotonic()
        while tenant.calls and tenant.calls[0] <= now - 60:
            tenant.calls.popleft()
        if len(tenant.calls) >= self._calls_per_minute:
            wait = int(tenant.calls[0] + 60 - now) + 1
            raise TmsError(429, "RATE_LIMITED", "Provisional shape, see E11", retry_after=wait)
        tenant.calls.append(now)

    def write(self, tenant: Tenant, awb: str, action: str, body: Json, key: str | None) -> Json:
        if key is not None and key in tenant.replies:
            return tenant.replies[key]
        shipment = tenant.shipments.get(awb)
        if shipment is None:
            raise TmsError(404, "NOT_FOUND", "No such shipment")
        if shipment.opted_out and action != "opt-out":
            raise TmsError(409, "OPTED_OUT", "Customer opted out of messages")
        handlers = {
            "reattempt": self._reattempt,
            "address": self._address,
            "payment-mode": self._payment,
            "rto": self._rto,
            "opt-out": self._opt_out,
        }
        if action not in handlers:
            raise TmsError(404, "NOT_FOUND", "No such route")
        event, detail = handlers[action](shipment, body)
        shipment.timeline.append(
            {"at": self.clock.now().isoformat(), "event": event, "detail": detail}
        )
        reply = shipment.result()
        if key is not None:
            tenant.replies[key] = reply
        return reply

    def _reattempt(self, shipment: Shipment, body: Json) -> tuple[str, str]:
        today = ist_date(self.clock.now())
        last = today + timedelta(days=3)
        try:
            day = date.fromisoformat(str(body.get("date")))
        except ValueError:
            day = date.min
        if not today <= day <= last:
            raise TmsError(422, "BAD_DATE", f"date must be between {today} and {last}")
        if day.weekday() == 6:
            raise TmsError(422, "SUNDAY", "No deliveries on Sunday")
        slot = body.get("slot")
        if slot not in SLOTS:
            raise TmsError(422, "BAD_SLOT", "slot must be morning, afternoon or evening")
        shipment.next_attempt = {"date": day.isoformat(), "slot": slot}
        shipment.status, shipment.ndr_status = "REATTEMPT_SCHEDULED", "closed"
        note = str(body.get("note") or "")[:NOTE_LIMIT]
        return "REATTEMPT_SCHEDULED", f"{day} {slot}: {note}"

    def _address(self, shipment: Shipment, body: Json) -> tuple[str, str]:
        pincode = str(body.get("pincode") or "")
        if len(pincode) != 6 or not pincode.isdigit():
            raise TmsError(422, "BAD_PINCODE", "pincode must be 6 digits")
        if pincode not in SERVICEABLE:
            raise TmsError(422, "NOT_SERVICEABLE", "We do not deliver to this pincode")
        fields = ("line1", "landmark", "city", "pincode")
        shipment.ndr["address"] = {name: body.get(name) for name in fields}
        return "ADDRESS_UPDATED", ""

    def _payment(self, shipment: Shipment, _body: Json) -> tuple[str, str]:
        shipment.payment_mode = "PREPAID_PENDING"
        shipment.payment_link = f"https://pay.example.test/{shipment.ndr['awb']}"
        return "PAYMENT_LINK_SENT", shipment.payment_link

    def _rto(self, shipment: Shipment, body: Json) -> tuple[str, str]:
        shipment.status, shipment.ndr_status = "RTO_CONFIRMED", "closed"
        shipment.next_attempt = None
        return "RTO_CONFIRMED", str(body.get("reason") or "")

    def _opt_out(self, shipment: Shipment, _body: Json) -> tuple[str, str]:
        shipment.opted_out = True
        return "CUSTOMER_OPTED_OUT", ""


def _render_error(_request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, TmsError):
        error = {"code": exc.code, "message": exc.message}
        return JSONResponse({"error": error}, exc.status_code, headers=exc.headers)
    if isinstance(exc, RequestValidationError):
        return JSONResponse({"error": {"code": "BAD_REQUEST", "message": "Provisional"}}, 422)
    return JSONResponse({"error": {"code": "NOT_FOUND", "message": "No such route"}}, 404)


def create_fake_tms(
    clock: Clock | None = None,
    *,
    seeded: int = 120,
    calls_per_minute: int | None = 30,
    faults: FaultPlan | None = None,
    deliver: Deliver | None = None,
) -> FastAPI:
    tms = FakeTms(
        clock or SystemClock(),
        seeded=seeded,
        calls_per_minute=calls_per_minute,
        faults=faults,
        deliver=deliver,
    )
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.tms = tms
    app.add_exception_handler(HTTPException, _render_error)
    app.add_exception_handler(RequestValidationError, _render_error)

    @app.post("/v1/sandbox/tenants", status_code=201)
    async def tenants(_body: Json) -> Json:
        return tms.create_tenant()

    @app.post("/v1/sandbox/ndr", status_code=201)
    async def sandbox_ndr(request: Request, body: Json) -> Json:
        tenant = tms.authenticate(request)
        # Every NDR created here shares one phone, as E16 found on the real sandbox.
        name = str(body.get("customer_name") or "Synthetic")
        brand, city = tms.sandbox_places[tenant.created % len(tms.sandbox_places)]
        reason, language = str(body.get("reason_code")), body.get("language")
        ndr = tms.add_ndr(tenant, reason, language, name, PLACEHOLDER_PHONE, brand=brand, city=city)
        await tms.announce(tenant, ndr)
        return ndr

    @app.post("/v1/webhooks")
    async def webhooks(request: Request, body: Json) -> Json:
        tenant = tms.authenticate(request)
        tenant.webhook_url = str(body.get("url"))
        return {"url": tenant.webhook_url}  # Provisional: the reply was not observed

    @app.get("/v1/ndr")
    async def ndr(
        request: Request,
        status: str | None = None,
        page: int = 1,
        per_page: int = PAGE_LIMIT,
        awb: str | None = None,
    ) -> Json:
        tenant = tms.authenticate(request)
        matching = [
            item
            for item in tenant.shipments.values()
            if (status is None or item.ndr_status == status)
            and (awb is None or item.ndr["awb"] == awb)
        ]
        size = min(per_page, PAGE_LIMIT)
        end = page * size
        return {
            "data": [
                {**item.ndr, "payment_mode": item.payment_mode, "status": item.ndr_status}
                for item in matching[end - size : end]
            ],
            "page": page,
            "per_page": size,
            "total": len(matching),
            "next_page": page + 1 if end < len(matching) else None,
        }

    @app.get("/v1/shipments/{awb}")
    async def shipment(request: Request, awb: str) -> Json:
        found = tms.authenticate(request).shipments.get(awb)
        if found is None:
            raise TmsError(404, "NOT_FOUND", "No such shipment")
        return found.detail()

    @app.post("/v1/shipments/{awb}/{action}")
    async def write(request: Request, awb: str, action: str, body: Json) -> Json:
        tenant = tms.authenticate(request)
        return tms.write(tenant, awb, action, body, request.headers.get("Idempotency-Key"))

    @app.get("/v1/pincodes/{pincode}")
    async def pincodes(request: Request, pincode: str) -> Json:
        tms.authenticate(request)
        if not pincode.isdigit():
            raise TmsError(404, "NOT_FOUND", "No such route")
        serviceable = pincode in SERVICEABLE
        return {"pincode": pincode, "valid": len(pincode) == 6, "serviceable": serviceable}

    return app
