"""Builds the parts that need a database, our secrets and a TMS address, once per process.

Without the three storage secrets nothing here is built. The app then still answers health
checks, and stores no customer data at all.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Self

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.orchestrator import Orchestrator
from app.agent.store import ChatStore
from app.agent.wording import outcome_text, reminder_text
from app.clock import Clock
from app.config import Settings
from app.core.tenants import Source, TenantContext, Tenants
from app.crypto import Keyring
from app.db.lease import LeaseToken
from app.ingest.evidence import EvidenceCheck
from app.ingest.hints import REREAD, Hints
from app.ingest.scan import Scanner
from app.jobs.runner import JobRunner
from app.jobs.silence import HANDOVER, REMINDER, SilenceJobs
from app.outbox.dispatch import Dispatcher
from app.outbox.reconcile import Reconciler
from app.tms.client import TmsClient, build_http
from app.tms.limiter import TmsLimiter
from app.tms.origin import resolve_tms_origin
from app.tms.pincodes import Pincodes
from app.worker import Duty


@dataclass(slots=True)
class Services:
    settings: Settings
    engine: AsyncEngine
    keyring: Keyring
    clock: Clock
    http: httpx.AsyncClient
    client: TmsClient
    tenants: Tenants
    dispatcher: Dispatcher
    reconciler: Reconciler
    scanner: Scanner
    hints: Hints
    pincodes: Pincodes
    jobs: JobRunner
    agent: Orchestrator
    pilot: TenantContext | None = None

    @classmethod
    def build(
        cls,
        settings: Settings,
        engine: AsyncEngine,
        clock: Clock,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> Self | None:
        keyring = Keyring.from_settings(settings)
        if keyring is None:
            return None
        origin = resolve_tms_origin(
            settings.tms_base_url, allow_loopback=not settings.is_production
        )
        http = build_http(origin, transport=transport)
        client = TmsClient(http, TmsLimiter(engine, clock), clock)
        house = [settings.tms_api_key] if settings.tms_api_key is not None else []
        tenants = Tenants(engine, keyring, clock, house_keys=house)
        dispatcher = Dispatcher(engine, client, keyring, clock, text=outcome_text)
        hints = Hints(engine, client, tenants, keyring, clock)
        silence = SilenceJobs(
            engine,
            keyring,
            clock,
            handover_after=timedelta(minutes=settings.handover_after_minutes),
            text=reminder_text,
        )
        store = ChatStore(
            engine,
            keyring,
            clock,
            ops_contact=settings.ops_contact,
            remind_after=timedelta(minutes=settings.reminder_after_minutes),
        )
        evidence = EvidenceCheck(engine, client, tenants, keyring, clock)
        return cls(
            settings=settings,
            engine=engine,
            keyring=keyring,
            clock=clock,
            http=http,
            client=client,
            tenants=tenants,
            dispatcher=dispatcher,
            reconciler=Reconciler(engine, client, tenants, keyring, clock, dispatcher),
            scanner=Scanner(
                engine,
                client,
                keyring,
                clock,
                full_sweep_every=timedelta(minutes=settings.tms_full_sweep_minutes),
            ),
            hints=hints,
            pincodes=Pincodes(engine, client, keyring, clock),
            jobs=JobRunner(
                engine,
                clock,
                {
                    REREAD: hints.reread,
                    "verify_failure": evidence.verify,
                    REMINDER: silence.remind,
                    HANDOVER: silence.hand_over,
                },
                repeatable={REREAD},
            ),
            agent=Orchestrator(
                engine,
                keyring,
                clock,
                client,
                tenants,
                dispatcher,
                store,
                budget_seconds=settings.write_budget_seconds,
            ),
        )

    async def pilot_tenant(self) -> TenantContext | None:
        """Our own tenant, or None when TMS_API_KEY is not set."""
        if self.pilot is None and self.settings.tms_api_key is not None:
            self.pilot = await self.tenants.register(self.settings.tms_api_key, Source.PILOT)
        return self.pilot

    def duties(self) -> list[Duty]:
        return [
            Duty("writes", self._writes),
            Duty("jobs", self._jobs),
            Duty("scan", self._scan),
        ]

    async def close(self) -> None:
        await self.http.aclose()

    async def _writes(self, leader: LeaseToken) -> float:
        if await self.reconciler.run_due(leader):
            return 5
        await self.reconciler.sample_drift(leader)
        return 60

    async def _jobs(self, leader: LeaseToken) -> float:
        return 0 if await self.jobs.run_due(leader) else 15

    async def _scan(self, leader: LeaseToken) -> float:
        tenant = await self.pilot_tenant()
        if tenant is None:
            return 3600
        await self.scanner.ensure(tenant)
        return min(60.0, await self.scanner.step(tenant, leader))
