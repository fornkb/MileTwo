"""Behaviour copied from docs/tms-findings.md, observed on 2026-12-22.

It includes the surprising parts on purpose: a reused key replays the first answer even if
the body changed, a second booking is accepted, and RTO is not final. Our own code has to
be safe against those, so the fake must not be stricter than the real service.
Phase 2 adds fault injection and webhooks.
"""

import hashlib
import itertools
from collections import deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from app.clock import Clock, SystemClock, ist_date

Json = dict[str, Any]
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
class Tenant:
    prefix: str
    shipments: dict[str, Shipment] = field(default_factory=dict)
    replies: dict[str, Json] = field(default_factory=dict)
    calls: deque[float] = field(default_factory=deque)


class FakeTms:
    def __init__(self, clock: Clock, *, seeded: int, calls_per_minute: int | None) -> None:
        self.clock = clock
        self.tenants: dict[str, Tenant] = {}
        self._seeded = seeded
        self._calls_per_minute = calls_per_minute
        self._numbers = itertools.count(1)

    def create_tenant(self) -> Json:
        key = f"fake-{uuid4().hex}"
        tenant = Tenant(prefix=f"T{hashlib.sha256(key.encode()).hexdigest()[:5].upper()}")
        self.tenants[key] = tenant
        for index in range(self._seeded):
            language = (None, "hi", "en", "ta")[index % 4]
            self.add_ndr(tenant, REASONS[index % 5], language, f"Seed {index}", f"1{index:09d}")
        return {"tenant_id": str(uuid4()), "api_key": key, "ndr_events": self._seeded}

    def add_ndr(
        self, tenant: Tenant, reason: str, language: str | None, name: str, phone: str
    ) -> Json:
        number = next(self._numbers)
        at = self.clock.now().isoformat()
        awb = f"FAKE{tenant.prefix}{number:06d}"
        ndr: Json = {
            "ndr_id": f"NDR-{tenant.prefix}-{number}",
            "awb": awb,
            "brand": "Example Brand",
            "reason_code": reason,
            "courier_remark": "Synthetic remark",
            "attempt_no": 1,
            "attempted_at": at,
            "payment_mode": "COD",
            "cod_amount": 899,
            "customer": {"name": name, "phone": phone, "preferred_language": language},
            "address": {"line1": "1 Synthetic Road", "city": "Testville", "pincode": "999001"},
            "items": [{"sku": "SKU-1", "name": "Synthetic item", "qty": 1}],
        }
        shipment = Shipment(ndr)
        shipment.timeline.append({"at": at, "event": "DELIVERY_FAILED", "detail": reason})
        tenant.shipments[awb] = shipment
        return ndr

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
            raise TmsError(422, "BAD_DATE", "Provisional: Sunday inside the window, see E5")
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
    clock: Clock | None = None, *, seeded: int = 120, calls_per_minute: int | None = 30
) -> FastAPI:
    tms = FakeTms(clock or SystemClock(), seeded=seeded, calls_per_minute=calls_per_minute)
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
        return tms.add_ndr(
            tenant, str(body.get("reason_code")), body.get("language"), name, PLACEHOLDER_PHONE
        )

    @app.get("/v1/ndr")
    async def ndr(
        request: Request,
        status: str | None = None,
        page: int = 1,
        per_page: int = PAGE_LIMIT,
        awb: str | None = None,
    ) -> Json:
        tenant = tms.authenticate(request)
        rows = [
            {**item.ndr, "payment_mode": item.payment_mode, "status": item.ndr_status}
            for item in tenant.shipments.values()
            if (status is None or item.ndr_status == status)
            and (awb is None or item.ndr["awb"] == awb)
        ]
        size = min(per_page, PAGE_LIMIT)
        end = page * size
        return {
            "data": rows[end - size : end],
            "page": page,
            "per_page": size,
            "total": len(rows),
            "next_page": page + 1 if end < len(rows) else None,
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
