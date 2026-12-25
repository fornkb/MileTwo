"""Our real write path against the real TMS sandbox, with parcels it creates for itself.

    python -m tools.tasks write-check --allow-sandbox-writes

It uses the disposable tenant from tools/probe.py, never TMS_API_KEY, and a throwaway local
database. Calls go through the normal limiter, so at most 28 in any minute. Output holds
states, counts and seconds only: no key, parcel number or customer field.

The lost reply in step 2 is simulated on our side. The sandbox sees an ordinary request.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy.engine import URL

from app.clock import SystemClock
from app.config import Settings
from app.core.rules import PaymentChange, Return
from app.core.tenants import Source, TenantContext
from app.crypto import canonical_json
from app.db.engine import create_engine
from app.db.migrate import upgrade_to_head
from app.db.models import Event
from app.db.url import parse_database_url
from app.outbox.enqueue import Refused
from app.services import Services
from app.tms.origin import SANDBOX_ORIGIN
from app.tms.types import Action, Lane
from tests.world import Chat, World, secret_settings
from tools.probe import STATE_DIR, ProbeStopped, State

Json = dict[str, Any]


class CountingTransport(httpx.AsyncBaseTransport):
    """Counts calls by method and status, and can lose one reply after it arrived."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self.counts: Counter[str] = Counter()
        self.lose_next_write = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            response = await self._inner.handle_async_request(request)
        except httpx.TransportError as error:
            self.counts[f"{request.method} {type(error).__name__}"] += 1
            raise
        self.counts[f"{request.method} {response.status_code}"] += 1
        if self.lose_next_write and request.method == "POST":
            self.lose_next_write = False
            await response.aclose()
            raise httpx.ReadError("reply dropped by the check", request=request)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


@asynccontextmanager
async def throwaway_database() -> AsyncIterator[URL]:
    admin = parse_database_url(os.environ["TEST_DATABASE_URL"], production=False)
    if admin.host not in {"localhost", "127.0.0.1"}:
        raise ProbeStopped("TEST_DATABASE_URL must be a server on this machine")
    name = f"check_{uuid4().hex}"
    server = admin.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(server, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            url = admin.set(database=name)
            await asyncio.to_thread(upgrade_to_head, url)
            yield url
        finally:
            connection.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name))
            )


class Check:
    def __init__(self, world: World, tenant: TenantContext, transport: CountingTransport) -> None:
        self.world = world
        self.tenant = tenant
        self.transport = transport

    async def parcel(self) -> Chat:
        """A new synthetic NDR. Each one is used for one step only."""
        services = self.world.services
        await services.client._limiter.acquire(self.tenant.credential.id, Lane.START)
        reply = await services.http.post(
            "/v1/sandbox/ndr",
            content=canonical_json(
                {
                    "reason_code": "CUSTOMER_NOT_REACHABLE",
                    "language": "en",
                    "customer_name": "Synthetic Check",
                }
            ),
            headers={
                "Authorization": f"Bearer {self.tenant.credential.key.get_secret_value()}",
                "Content-Type": "application/json",
                "Idempotency-Key": f"check-{uuid4()}",
            },
        )
        if reply.status_code not in (200, 201):
            raise ProbeStopped(f"could not create a test NDR, status {reply.status_code}")
        return await self.world.open_chat(self.tenant, str(reply.json()["awb"]))

    async def write(self, chat: Chat, payload: Any, action: Action) -> tuple[Any, Json]:
        write = await self.world.enqueue(chat, payload, action)
        return write, await self.send(write)

    async def send(self, write: Any) -> Json:
        started, before = time.monotonic(), Counter(self.transport.counts)
        done = await self.world.dispatch(write)
        row = await self.world.write_row(write)
        proof = (
            {key: row.receipt.get(key) for key in ("via", "next_attempt")} if row.receipt else {}
        )
        return {
            "state": done.state,
            "reason": done.reason,
            "seconds": round(time.monotonic() - started, 2),
            "calls": dict(self.transport.counts - before),
            "ever_uncertain": row.ever_uncertain,
            "receipt": {key: value for key, value in proof.items() if value is not None},
        }

    async def timeline(self, chat: Chat) -> Json:
        view = await self.world.services.client.shipment(
            self.tenant.credential, chat.awb, lane=Lane.INTERACTIVE
        )
        return dict(Counter(event.event for event in view.timeline))

    async def run(self) -> Json:
        world, result = self.world, dict[str, Json]()
        day = next(n for n in (1, 2) if world.slot(n).date.weekday() != 6)

        chat = await self.parcel()
        await world.read(self.tenant, chat.awb)
        write, outcome = await self.write(chat, world.slot(day), Action.REATTEMPT)
        again = await self.send(write)
        result["1 booking"] = {
            **outcome,
            "second_attempt_calls": again["calls"],
            "timeline": await self.timeline(chat),
            "row_same_in_two_reads": not await world.count(Event, Event.type == "case_updated"),
            "message": "stored" if await world.outcome(write) else "missing",
        }

        chat = await self.parcel()
        write = await world.enqueue(chat, world.slot(day), Action.REATTEMPT)
        self.transport.lose_next_write = True
        result["2 booking, reply lost"] = {
            **await self.send(write),
            "timeline": await self.timeline(chat),
        }

        chat = await self.parcel()
        _, outcome = await self.write(chat, PaymentChange(), Action.PAYMENT_MODE)
        result["3 prepaid link"] = outcome
        stopped = await world.stop(chat)
        result["4 STOP"] = {
            "acknowledge": stopped.acknowledge,
            **await self.send(stopped.opt_out_id),
            "booking_after_stop": await self.refusal(chat, world.slot(day), Action.REATTEMPT),
        }

        chat = await self.parcel()
        _, outcome = await self.write(chat, Return(reason="CUSTOMER_REFUSED"), Action.RTO)
        result["5 return"] = {
            **outcome,
            "booking_after_return": await self.refusal(chat, world.slot(day), Action.REATTEMPT),
        }
        return result

    async def refusal(self, chat: Chat, payload: Any, action: Action) -> str:
        """Our own refusal. Nothing is sent."""
        answer = await self.world.confirm(await self.world.propose(chat, payload, action))
        return answer.reason if isinstance(answer, Refused) else "NOT REFUSED"


async def main_async(inner: httpx.AsyncBaseTransport | None = None) -> int:
    state = State.load(STATE_DIR / "sandbox-tenant.json")
    if not state.key:
        raise ProbeStopped("no disposable tenant yet. Run tools.probe first")
    async with throwaway_database() as url:
        engine, clock, transport = (
            create_engine(url),
            SystemClock(),
            CountingTransport(inner or httpx.AsyncHTTPTransport()),
        )
        local = World.build(engine, clock)
        settings = Settings(
            _env_file=None, app_env="test", **secret_settings(tms_base_url=SANDBOX_ORIGIN)
        )
        services = Services.build(settings, engine, clock, transport=transport)
        assert services is not None  # noqa: S101
        world = World(engine, clock, local.tms, local.app, services)
        try:
            tenant = await services.tenants.register(SecretStr(state.key), Source.DEMO)
            result = await Check(world, tenant, transport).run()
        finally:
            await services.close()
            await local.services.close()
            await engine.dispose()
    report = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "calls": dict(transport.counts),
        "steps": result,
    }
    text = json.dumps(report, indent=2)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / f"write-check-{datetime.now(UTC):%Y%m%d%H%M%S}.json").write_text(text, "utf-8")
    print(text)
    return 0 if all(step["state"] == "SUCCEEDED" for step in result.values()) else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-sandbox-writes", action="store_true", required=True)
    parser.parse_args(argv)
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        return asyncio.run(main_async(), loop_factory=loop)
    except ProbeStopped as stopped:
        print(f"Stopped: {stopped}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
