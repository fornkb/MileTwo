"""The real app for a browser: throwaway database, our own fake courier, made-up people.

    python -m tests.desk_server --port 8101 [--at 2026-12-21T14:20]

The app listens on --port. The next port is the control: it does what only the world outside
can do, such as a courier who gives no clear answer, a customer of a staff parcel, or an hour
that passes. Both listen on this machine only. Nothing here reaches the real sandbox, and none
of it is part of the app or its image.
"""

import argparse
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import uvicorn
from fastapi import Body, FastAPI, HTTPException
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.clock import IST
from app.config import Settings
from app.console import access
from app.core.tenants import Source
from app.crypto import SessionKeys
from app.db.engine import create_engine
from app.db.models import Conversation
from app.main import create_app
from app.services import Services
from fake_tms.app import Shipment, create_fake_tms
from fake_tms.faults import Fault
from fake_tms.transport import FakeTransport
from tests.desk_world import DEMO_KEY, PILOT_KEY, STAFF
from tests.eval_world import RunningClock
from tests.world import secret_settings
from tools.tasks import LOCAL_TEST_DATABASE_URL
from tools.write_check import throwaway_database

DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
Text = Annotated[str, Body(embed=True)]
Number = Annotated[float, Body(embed=True)]
# Made-up brands. In most of these cities the app greets in Hinglish, in Varanasi in Hindi.
PLACES = (
    ("Neem & Co", "Pune"),
    ("Dhaga Studio", "Delhi"),
    ("Kaveri Kitchen", "Madurai"),
    ("Tulsi Home", "Varanasi"),
    ("Paperboat Toys", "Jaipur"),
)


class Outside:
    """The world around the app."""

    def __init__(self, database: URL, start: datetime, latency: float) -> None:
        self.clock = RunningClock(start)
        fake = create_fake_tms(self.clock, seeded=0, calls_per_minute=None)
        self.tms = fake.state.tms
        self.tms.sandbox_places = PLACES
        for key in (PILOT_KEY, DEMO_KEY):
            self.tms.create_tenant(key)
        self.engine = create_engine(database)
        values = secret_settings(
            database_url=database.render_as_string(hide_password=False),
            tms_base_url="http://127.0.0.1:9",  # nothing listens there, whatever goes wrong
            tms_api_key=PILOT_KEY,
            demo_tms_api_key=DEMO_KEY,
            staff_access=",".join(f"{name}:{code}" for name, code in STAFF.items()),
            openers_enabled=True,
            ai_enabled=False,
        )
        self.settings = Settings(_env_file=None, app_env="test", **values)
        self.app = create_app(
            self.settings,
            clock=self.clock,
            web_dist=DIST,
            tms_transport=FakeTransport(fake, latency=latency),
        )

    @property
    def services(self) -> Services:
        services = self.app.state.services
        assert isinstance(services, Services)
        return services

    def parcel(self, awb: str) -> Shipment:
        for tenant in self.tms.tenants.values():
            if awb in tenant.shipments:
                found: Shipment = tenant.shipments[awb]
                return found
        raise HTTPException(404, "no such parcel")

    async def link(self, conversation_id: UUID) -> str:
        """A link to any chat. A pilot channel would send it, here the test does."""
        secret = self.settings.demo_session_secret
        assert secret is not None
        keys = SessionKeys(secret)
        token = keys.new_token()
        async with self.engine.begin() as connection:
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(chat_token_hash=keys.chat_digest(token))
            )
        return token


def control(world: Outside) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/staff-parcel")
    async def staff_parcel(
        reason: Text = "CUSTOMER_NOT_REACHABLE",
        language: Text = "en",
        brand: Text = "Neem & Co",
        city: Text = "Pune",
        attempt: Annotated[int, Body(embed=True)] = 1,
        phone: Text = "",
    ) -> dict[str, str]:
        """A failed delivery that the staff see, with an open chat and its customer's link."""
        tms = world.tms
        own = tms.tenants[PILOT_KEY]
        phone = phone or f"90000{own.created:05d}"  # made up, and another one for each parcel
        ndr = tms.add_ndr(
            own, reason, language, "Test Naam", phone, brand=brand, city=city, attempt_no=attempt
        )
        tenant = await world.services.tenants.register(SecretStr(PILOT_KEY), Source.PILOT)
        started = await world.services.agent.start(tenant, ndr["awb"])
        async with world.engine.connect() as connection:
            query = select(Conversation.case_id).where(Conversation.id == started.conversation_id)
            case_id = await connection.scalar(query)
        return {
            "awb": ndr["awb"],
            "case_id": str(case_id),
            "conversation_id": str(started.conversation_id),
            "token": await world.link(started.conversation_id),
        }

    @app.post("/link/{conversation_id}")
    async def link(conversation_id: UUID) -> dict[str, str]:
        return {"token": await world.link(conversation_id)}

    @app.post("/faults")
    async def faults(
        faults: Annotated[list[Fault | None], Body()],
        kind: Annotated[str, Body()] = "write",
        action: Annotated[str | None, Body()] = None,
    ) -> dict[str, bool]:
        """What goes wrong with the next calls to the courier. null lets one call through."""
        world.tms.faults.next(kind, *faults, action=action)
        return {"ok": True}

    @app.post("/outage")
    async def outage(fault: Annotated[Fault | None, Body(embed=True)] = None) -> dict[str, bool]:
        """Every call fails like this, until null ends it."""
        world.tms.faults.outage = fault
        return {"ok": True}

    @app.post("/courier/{awb}")
    async def courier(awb: str, change: Annotated[dict[str, Any], Body()]) -> dict[str, bool]:
        """Somebody else changed the courier's record: next_attempt, opted_out or phone."""
        parcel = world.parcel(awb)
        if "next_attempt" in change:
            parcel.next_attempt = change["next_attempt"]
            parcel.status, parcel.ndr_status = "REATTEMPT_SCHEDULED", "closed"
        if "opted_out" in change:
            parcel.opted_out = change["opted_out"]
        if "phone" in change:
            parcel.ndr = {
                **parcel.ndr,
                "customer": {**parcel.ndr["customer"], "phone": change["phone"]},
            }
        return {"ok": True}

    @app.post("/fail-again/{awb}")
    async def fail_again(awb: str) -> dict[str, bool]:
        await world.tms.fail_again(awb, at=world.clock.now())
        return {"ok": True}

    @app.get("/courier/{awb}")
    async def record(awb: str) -> dict[str, Any]:
        """What the courier did, to prove that nothing was booked twice."""
        parcel = world.parcel(awb)
        return {
            "bookings": world.tms.bookings(awb),
            "next_attempt": parcel.next_attempt,
            "opted_out": parcel.opted_out,
            "status": parcel.status,
        }

    @app.post("/clock")
    async def move(seconds: Number) -> dict[str, str]:
        """Time passes for the app and the courier. The browser's own clock stays."""
        world.clock.advance(seconds)
        worker = world.app.state.worker
        if worker is not None:
            await worker.tick()  # its lease ended in the jump, and here nobody waits for the next
            worker.wake()
        return {"now": world.clock.now().astimezone(IST).isoformat()}

    return app


async def serve(port: int, start: datetime, latency: float) -> None:
    os.environ.setdefault("TEST_DATABASE_URL", LOCAL_TEST_DATABASE_URL)
    # Many tests come from one machine. The real limits have their own tests.
    access.MAX_NEW_DEMOS = access.MAX_OPEN_DEMOS = 100_000
    async with throwaway_database() as database:
        world = Outside(database, start, latency)
        servers = [
            uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=number, access_log=False, ws="none")
            )
            for app, number in ((world.app, port), (control(world), port + 1))
        ]
        try:
            await asyncio.gather(*(server.serve() for server in servers))
        finally:
            await world.engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8101)
    parser.add_argument("--at", type=datetime.fromisoformat, help="date and time in India")
    parser.add_argument("--latency", type=float, default=0.25, help="seconds per courier call")
    given = parser.parse_args()
    start = given.at.replace(tzinfo=IST) if given.at else datetime.now(IST)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(serve(given.port, start, given.latency), loop_factory=loop_factory)


if __name__ == "__main__":
    main()
