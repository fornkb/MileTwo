"""Builds the parts that need a database, our secrets and a TMS address, once per process.

Without the three storage secrets nothing here is built. The app then still answers health
checks, and stores no customer data at all.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Self

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.desk import Desk
from app.agent.opening import Openings
from app.agent.orchestrator import Orchestrator
from app.agent.store import ChatStore
from app.agent.wording import outcome_text, reminder_text
from app.ai.classifier import FreeClassifier, build_classifier
from app.ai.types import Classifier
from app.clock import Clock
from app.config import Settings
from app.console.access import Access
from app.console.demo import DEMO_CASE, DemoCases
from app.console.sync import DEMO_SYNC, Syncs
from app.core.tenants import Source, TenantContext, Tenants
from app.crypto import Keyring, SessionKeys
from app.db.engine import short_transaction
from app.db.lease import LeaseToken
from app.db.models import TurnUsage
from app.ingest.cases import OPENER
from app.ingest.evidence import EvidenceCheck
from app.ingest.hints import REREAD, Hints
from app.ingest.scan import Scanner
from app.jobs.quiet import QuietHours
from app.jobs.runner import JobRunner
from app.jobs.silence import HANDOVER, REMINDER, SilenceJobs
from app.limits import RecentCalls
from app.outbox.dispatch import Dispatcher
from app.outbox.recheck import Rechecks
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
    rechecks: Rechecks
    reconciler: Reconciler
    scanner: Scanner
    hints: Hints
    pincodes: Pincodes
    classifier: Classifier | None
    jobs: JobRunner
    agent: Orchestrator
    desk: Desk
    access: Access | None  # None without DEMO_SESSION_SECRET
    demo: DemoCases
    syncs: Syncs
    staff_attempts: RecentCalls  # wrong codes only
    desk_calls: RecentCalls  # changes, per session
    write_checks: RecentCalls  # "Verify now", per write
    started_at: datetime
    pilot: TenantContext | None = None
    ai_use_known: bool = False

    @classmethod
    def build(
        cls,
        settings: Settings,
        engine: AsyncEngine,
        clock: Clock,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        classifier: Classifier | None = None,
    ) -> Self | None:
        """`transport` and `classifier` are replaced in tests, so no test calls the outside."""
        keyring = Keyring.from_settings(settings)
        if keyring is None:
            return None
        origin = resolve_tms_origin(
            settings.tms_base_url, allow_loopback=not settings.is_production
        )
        http = build_http(origin, transport=transport)
        client = TmsClient(http, TmsLimiter(engine, clock), clock)
        house = [key for key in (settings.tms_api_key, settings.demo_tms_api_key) if key]
        tenants = Tenants(engine, keyring, clock, house_keys=house)
        pincodes = Pincodes(engine, client, keyring, clock)
        dispatcher = Dispatcher(
            engine, client, keyring, clock, text=outcome_text, pincodes=pincodes
        )
        rechecks = Rechecks(engine, client, keyring, clock, text=outcome_text)
        hints = Hints(engine, client, tenants, keyring, clock)
        quiet = QuietHours.parse(settings.quiet_hours)
        silence = SilenceJobs(
            engine,
            keyring,
            clock,
            handover_after=timedelta(minutes=settings.handover_after_minutes),
            text=reminder_text,
            quiet=quiet,
        )
        openings = Openings(
            engine,
            client,
            keyring,
            clock,
            remind_after=timedelta(minutes=settings.reminder_after_minutes),
            quiet=quiet,
        )
        model = (classifier or build_classifier(settings, clock)) if settings.ai_enabled else None
        store = ChatStore(
            engine,
            keyring,
            clock,
            ops_contact=settings.ops_contact,
            ai_enabled=model is not None,
        )
        evidence = EvidenceCheck(engine, client, tenants, keyring, clock)
        scanner = Scanner(
            engine,
            client,
            keyring,
            clock,
            full_sweep_every=timedelta(minutes=settings.tms_full_sweep_minutes),
        )
        demo = DemoCases(engine, client, tenants, keyring, clock)
        syncs = Syncs(engine, scanner, hints, clock)
        return cls(
            settings=settings,
            engine=engine,
            keyring=keyring,
            clock=clock,
            started_at=clock.now(),
            http=http,
            client=client,
            tenants=tenants,
            dispatcher=dispatcher,
            rechecks=rechecks,
            reconciler=Reconciler(engine, client, tenants, keyring, clock, dispatcher),
            scanner=scanner,
            hints=hints,
            pincodes=pincodes,
            classifier=model,
            jobs=JobRunner(
                engine,
                clock,
                {
                    OPENER: openings.send,
                    REREAD: hints.reread,
                    "verify_failure": evidence.verify,
                    REMINDER: silence.remind,
                    HANDOVER: silence.hand_over,
                    DEMO_CASE: demo.create,
                    DEMO_SYNC: syncs.refresh_demo,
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
                openings,
                rechecks,
                pincodes,
                model,
                budget_seconds=settings.write_budget_seconds,
            ),
            desk=Desk(
                engine,
                keyring,
                clock,
                tenants,
                dispatcher,
                pincodes,
                budget_seconds=settings.write_budget_seconds,
            ),
            access=Access(
                engine,
                clock,
                tenants,
                SessionKeys(settings.demo_session_secret),
                demo_key=settings.demo_tms_api_key,
                staff=settings.staff_codes,
            )
            if settings.demo_session_secret is not None
            else None,
            demo=demo,
            syncs=syncs,
            staff_attempts=RecentCalls(clock, limit=5, seconds=60),
            desk_calls=RecentCalls(clock, limit=60, seconds=60),
            write_checks=RecentCalls(clock, limit=1, seconds=10),
        )

    async def pilot_tenant(self) -> TenantContext | None:
        """Our own tenant, or None when TMS_API_KEY is not set."""
        if self.pilot is None and self.settings.tms_api_key is not None:
            self.pilot = await self.tenants.register(
                self.settings.tms_api_key,
                Source.PILOT,
                openers_enabled=self.settings.openers_enabled,
            )
        return self.pilot

    def duties(self) -> list[Duty]:
        return [
            Duty("writes", self._writes),
            Duty("jobs", self._jobs),
            Duty("scan", self._scan),
        ]

    async def close(self) -> None:
        await self.http.aclose()
        if isinstance(self.classifier, FreeClassifier):
            await self.classifier.aclose()

    async def _writes(self, leader: LeaseToken) -> float:
        busy = await self.reconciler.run_due(leader)
        busy += await self.agent.deliver_news()
        if busy:
            return 5
        await self.reconciler.sample_drift(leader)
        return 60

    async def _recall_ai_use(self) -> None:
        """The daily caps of the free providers hold across restarts.

        This runs while messages already come in. Our own calls are counted as they happen, so
        only those from before our start are missing.
        """
        if isinstance(self.classifier, FreeClassifier):
            since = self.clock.now() - timedelta(days=1)
            async with short_transaction(self.engine) as connection:
                rows = await connection.execute(
                    select(TurnUsage.provider, func.count())
                    .where(
                        TurnUsage.provider.is_not(None),
                        TurnUsage.at > since,
                        TurnUsage.at < self.started_at,
                    )
                    .group_by(TurnUsage.provider)
                )
                for provider, used in rows:
                    self.classifier.seed(str(provider), used)
        self.ai_use_known = True

    async def _jobs(self, leader: LeaseToken) -> float:
        if not self.ai_use_known:
            await self._recall_ai_use()
        return 0 if await self.jobs.run_due(leader) else 15

    async def _scan(self, leader: LeaseToken) -> float:
        tenant = await self.pilot_tenant()
        if tenant is None:
            return 3600
        await self.scanner.ensure(tenant)
        return min(60.0, await self.scanner.step(tenant, leader))
