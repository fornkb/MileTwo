"""Tables. They live in a private schema, not public.

Supabase publishes the public schema through its data API. A separate schema keeps our
tables off that API without depending on row-level security being set on each one.

Rules the database enforces by itself, whatever the code does:
- Every foreign key between customer records carries tenant_id or an id that does, so a row
  cannot point into another tenant.
- An outbox row can only carry the exact payload digest of its proposal.
- One booking or return at a time per shipment, and one open business write.
- The judge's key and our own key can never share a partition.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "recovery"

_NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# While a write is in one of these states, a second one like it is refused.
BLOCKING_STATES = ("PENDING", "IN_FLIGHT", "UNCERTAIN", "REVIEW", "SUCCEEDED")
UNSETTLED_STATES = ("PENDING", "IN_FLIGHT", "UNCERTAIN")
CLOSED_CONVERSATION_STATES = ("RESOLVED", "CLOSED", "OPTED_OUT")
ALL_LANGUAGES = ("en", "hi", "hi-Latn", "ta")
ALL_ACTIONS = ("reattempt", "address", "payment_mode", "rto")

Digest = String(64)
Moment = DateTime(timezone=True)


def _sql_list(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _one_of(column: str, *values: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IN ({_sql_list(values)})", name=f"{column}_known")


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=_NAMING)
    type_annotation_map: ClassVar = {datetime: Moment, dict[str, Any]: JSONB}


class WorkerLease(Base):
    """One row per singleton job. The fence grows by one each time a new holder takes over."""

    __tablename__ = "worker_leases"
    __table_args__ = (CheckConstraint("fence > 0", name="fence_positive"),)

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    holder: Mapped[UUID | None]
    fence: Mapped[int] = mapped_column(BigInteger)
    acquired_at: Mapped[datetime]
    heartbeat_at: Mapped[datetime]
    expires_at: Mapped[datetime]


# --- Tenants


class TmsCredential(Base):
    """A TMS key. `house` holds our own keys, `eval` holds keys a judge sent."""

    __tablename__ = "tms_credentials"
    __table_args__ = (_one_of("partition", "house", "eval"), UniqueConstraint("id", "partition"))

    id: Mapped[UUID] = mapped_column(primary_key=True)
    partition: Mapped[str] = mapped_column(String(8))
    api_key: Mapped[bytes] = mapped_column(LargeBinary)
    key_version: Mapped[int] = mapped_column(SmallInteger)
    cooldown_until: Mapped[datetime | None]
    created_at: Mapped[datetime]


class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["credential_id", "partition"],
            [f"{SCHEMA}.tms_credentials.id", f"{SCHEMA}.tms_credentials.partition"],
        ),
        # Every demo visitor has an own tenant, so nothing of another visitor can be reached.
        Index(
            "uq_tenants_one_per_source",
            "credential_id",
            "source",
            unique=True,
            postgresql_where=text("source <> 'demo'"),
        ),
        UniqueConstraint("id", "source"),
        UniqueConstraint("id", "credential_id"),
        _one_of("source", "pilot", "demo", "eval"),
        _one_of("mode", "autonomous", "paused"),
        CheckConstraint(
            "(partition = 'eval') = (source = 'eval')", name="partition_follows_source"
        ),
        # Real traffic can never be given the narrower STOP scope.
        CheckConstraint(
            "identity_policy = CASE WHEN source = 'pilot' THEN 'customer' ELSE 'shipment' END",
            name="identity_policy_follows_source",
        ),
        CheckConstraint(
            "source <> 'eval' OR (mode = 'autonomous' AND NOT openers_enabled AND ai_enabled)",
            name="eval_is_autonomous",
        ),
        CheckConstraint("remind_after_minutes > 0", name="remind_after_minutes_positive"),
        CheckConstraint("hand_over_after_minutes > 0", name="hand_over_after_minutes_positive"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    credential_id: Mapped[UUID]
    partition: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(8))
    mode: Mapped[str] = mapped_column(String(16))
    identity_policy: Mapped[str] = mapped_column(String(16))
    openers_enabled: Mapped[bool] = mapped_column(Boolean)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, server_default=true())
    # None means the value from the environment.
    remind_after_minutes: Mapped[int | None] = mapped_column(Integer)
    hand_over_after_minutes: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime | None]


class BrandSettings(Base):
    """A row exists only where a brand differs from the defaults."""

    __tablename__ = "brand_settings"
    __table_args__ = (PrimaryKeyConstraint("tenant_id", "brand"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    brand: Mapped[str] = mapped_column(String(120))
    languages: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    actions: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    tone: Mapped[str] = mapped_column(String(16))
    operator_contact: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime]


# --- Shipments and cases


class Contact(Base):
    """A person, known only by a keyed digest. The row exists so that it can be locked."""

    __tablename__ = "contacts"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "scope", "subject"),
        _one_of("scope", "customer", "phone"),
    )

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    scope: Mapped[str] = mapped_column(String(8))
    subject: Mapped[str] = mapped_column(Digest)
    created_at: Mapped[datetime]


class Shipment(Base):
    """The lock that every decision about one parcel takes first."""

    __tablename__ = "shipments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "credential_id"],
            [f"{SCHEMA}.tenants.id", f"{SCHEMA}.tenants.credential_id"],
        ),
        # Pilot and demo can share one TMS key. A parcel still has one owner, because the
        # duplicate guards below work per shipment row.
        UniqueConstraint("credential_id", "awb"),
        UniqueConstraint("tenant_id", "awb"),
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "id", "active_case_id"],
            [f"{SCHEMA}.cases.tenant_id", f"{SCHEMA}.cases.shipment_id", f"{SCHEMA}.cases.id"],
            use_alter=True,
            name="fk_shipments_active_case",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    credential_id: Mapped[UUID]
    awb: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    active_case_id: Mapped[UUID | None]
    # Set only when they prove who the customer is. See app/safety/suppression.py.
    customer_subject: Mapped[str | None] = mapped_column(Digest)
    phone_subject: Mapped[str | None] = mapped_column(Digest)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]


class Case(Base):
    """One failed delivery (NDR). Earlier ones stay as history."""

    __tablename__ = "cases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
        ),
        UniqueConstraint("tenant_id", "ndr_id"),
        UniqueConstraint("tenant_id", "shipment_id", "id"),
        _one_of(
            "status", "open", "awaiting_evidence", "superseded", "resolved", "closed", "review"
        ),
        Index(None, "tenant_id", "status", "attempted_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    shipment_id: Mapped[UUID]
    ndr_id: Mapped[str] = mapped_column(String(64))
    brand: Mapped[str] = mapped_column(String(120))
    reason_code: Mapped[str] = mapped_column(String(64))
    remark_masked: Mapped[str | None] = mapped_column(String(300))
    attempt_no: Mapped[int] = mapped_column(Integer)
    attempted_at: Mapped[datetime]
    city: Mapped[str | None] = mapped_column(String(120))
    cod_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    payment_mode: Mapped[str] = mapped_column(String(32))
    language: Mapped[str | None] = mapped_column(String(16))
    pii: Mapped[bytes] = mapped_column(LargeBinary)
    phone_subject: Mapped[str | None] = mapped_column(Digest)
    source_digest: Mapped[str] = mapped_column(Digest)
    status: Mapped[str] = mapped_column(String(20))
    discovered_by: Mapped[str] = mapped_column(String(16))
    first_seen_at: Mapped[datetime]
    updated_at: Mapped[datetime]


# --- Conversations


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id", "case_id"],
            [f"{SCHEMA}.cases.tenant_id", f"{SCHEMA}.cases.shipment_id", f"{SCHEMA}.cases.id"],
        ),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "shipment_id", "case_id", "id"),
        UniqueConstraint("chat_token_hash"),
        _one_of(
            "state",
            "OPENED",
            "COLLECTING",
            "AWAITING_CONFIRMATION",
            "WRITING",
            "RESOLVED",
            "NEEDS_HUMAN",
            "CLOSED",
            "OPTED_OUT",
        ),
        _one_of("owner", "AI", "HUMAN"),
        Index(
            "uq_conversations_one_active",
            "shipment_id",
            unique=True,
            postgresql_where=text(f"state NOT IN ({_sql_list(CLOSED_CONVERSATION_STATES)})"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    shipment_id: Mapped[UUID]
    case_id: Mapped[UUID]
    source: Mapped[str] = mapped_column(String(8))
    chat_token_hash: Mapped[str | None] = mapped_column(Digest)
    state: Mapped[str] = mapped_column(String(24))
    owner: Mapped[str] = mapped_column(String(8))
    operator_id: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    turns: Mapped[int] = mapped_column(Integer)
    unclear_turns: Mapped[int] = mapped_column(Integer)
    redirects: Mapped[int] = mapped_column(Integer)
    language: Mapped[str | None] = mapped_column(String(16))
    draft: Mapped[bytes | None] = mapped_column(LargeBinary)
    last_question: Mapped[str | None] = mapped_column(String(64))
    unresolved_reason: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    opened_at: Mapped[datetime | None]
    replied_at: Mapped[datetime | None]
    last_inbound_at: Mapped[datetime | None]
    resolved_at: Mapped[datetime | None]
    # Judge chats only, counted from their last start. The tenant lives on with each new chat.
    expires_at: Mapped[datetime | None]
    # The TMS names another recipient since. Nobody writes here until a person has checked it.
    recipient_changed_at: Mapped[datetime | None]
    # The customer says that nobody came. We only show it, because we cannot prove it.
    attempt_disputed_at: Mapped[datetime | None]


class Message(Base):
    """Content never changes after insert. A trigger refuses it. Only delivery moves on."""

    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "outbox_id"],
            [f"{SCHEMA}.outbox.tenant_id", f"{SCHEMA}.outbox.id"],
            use_alter=True,
            name="fk_messages_outbox",
        ),
        UniqueConstraint("conversation_id", "seq"),
        UniqueConstraint("conversation_id", "client_event_id"),
        UniqueConstraint("conversation_id", "id"),
        _one_of("sender", "customer", "ai", "operator", "system"),
        _one_of(
            "kind",
            "inbound",
            "opener",
            "reminder",
            "reply",
            "stop_ack",
            "outcome",
            "handover",
        ),
        _one_of("delivery_state", "received", "queued", "delivered", "cancelled"),
        CheckConstraint("kind <> 'outcome' OR outbox_id IS NOT NULL", name="outcome_has_write"),
        Index(
            "uq_messages_once_per_conversation",
            "conversation_id",
            "kind",
            unique=True,
            postgresql_where=text("kind IN ('opener', 'reminder', 'stop_ack')"),
        ),
        Index(
            "uq_messages_one_outcome_per_write",
            "outbox_id",
            unique=True,
            postgresql_where=text("kind = 'outcome'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    seq: Mapped[int] = mapped_column(Integer)
    turn: Mapped[int] = mapped_column(Integer)
    sender: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    template: Mapped[str | None] = mapped_column(String(32))
    body: Mapped[bytes] = mapped_column(LargeBinary)
    display_text: Mapped[str] = mapped_column(Text)
    english: Mapped[str | None] = mapped_column(Text)  # of our own texts, masked too
    classifier_input: Mapped[str | None] = mapped_column(Text)
    classifier_skip_reason: Mapped[str | None] = mapped_column(String(64))
    client_event_id: Mapped[str | None] = mapped_column(String(64))
    # Together with client_event_id: what this message was, and when and beside what it was sent.
    request_digest: Mapped[str | None] = mapped_column(Digest)
    saw: Mapped[int | None] = mapped_column(Integer)
    received_at: Mapped[datetime | None]
    outbox_id: Mapped[UUID | None]
    delivery_state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime]
    delivered_at: Mapped[datetime | None]


class Proposal(Base):
    """An exact offer the customer can confirm. A trigger refuses any change to its content."""

    __tablename__ = "proposals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id", "case_id", "conversation_id"],
            [
                f"{SCHEMA}.conversations.tenant_id",
                f"{SCHEMA}.conversations.shipment_id",
                f"{SCHEMA}.conversations.case_id",
                f"{SCHEMA}.conversations.id",
            ],
            name="fk_proposals_conversation",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "shown_message_id"],
            [f"{SCHEMA}.messages.conversation_id", f"{SCHEMA}.messages.id"],
        ),
        UniqueConstraint("case_id", "action", "revision"),
        UniqueConstraint(
            "id",
            "tenant_id",
            "shipment_id",
            "case_id",
            "action",
            "revision",
            "digest",
            name="uq_proposals_exact_content",
        ),
        _one_of("action", *ALL_ACTIONS),
        _one_of("status", "PENDING", "CONFIRMED", "SUPERSEDED", "REVOKED"),
        CheckConstraint("revision > 0", name="revision_positive"),
        CheckConstraint(
            "status <> 'CONFIRMED' OR confirmed_turn > shown_turn", name="confirmed_after_shown"
        ),
        CheckConstraint(
            "agreed_turn IS NULL OR agreed_turn > shown_turn", name="agreed_after_shown"
        ),
        Index(
            "uq_proposals_one_pending",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    shipment_id: Mapped[UUID]
    case_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    action: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    digest: Mapped[str] = mapped_column(Digest)
    shown_turn: Mapped[int] = mapped_column(Integer)
    shown_message_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(16))
    # The customer's yes to an offer that a person made. Only then may that person execute it.
    agreed_turn: Mapped[int | None] = mapped_column(Integer)
    confirmed_turn: Mapped[int | None] = mapped_column(Integer)
    confirmed_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    ended_by: Mapped[str | None] = mapped_column(String(32))  # see app/core/proposals.py


# --- Writes to the TMS


class Outbox(Base):
    """One confirmed write. Its key and payload are fixed before the first network call."""

    __tablename__ = "outbox"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id", "case_id"],
            [f"{SCHEMA}.cases.tenant_id", f"{SCHEMA}.cases.shipment_id", f"{SCHEMA}.cases.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
        ),
        ForeignKeyConstraint(
            [
                "proposal_id",
                "tenant_id",
                "shipment_id",
                "case_id",
                "action",
                "revision",
                "digest",
            ],
            [
                f"{SCHEMA}.proposals.id",
                f"{SCHEMA}.proposals.tenant_id",
                f"{SCHEMA}.proposals.shipment_id",
                f"{SCHEMA}.proposals.case_id",
                f"{SCHEMA}.proposals.action",
                f"{SCHEMA}.proposals.revision",
                f"{SCHEMA}.proposals.digest",
            ],
            name="fk_outbox_exact_proposal",
        ),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("case_id", "action", "revision"),
        UniqueConstraint("idempotency_key"),
        _one_of("action", *ALL_ACTIONS, "opt_out"),
        _one_of(
            "state",
            "PENDING",
            "IN_FLIGHT",
            "UNCERTAIN",
            "SUCCEEDED",
            "FAILED",
            "CANCELLED",
            "REVIEW",
        ),
        CheckConstraint(
            "(action = 'opt_out') = (proposal_id IS NULL)", name="only_opt_out_skips_proposal"
        ),
        CheckConstraint(
            "action = 'opt_out' OR conversation_id IS NOT NULL", name="writes_have_conversation"
        ),
        CheckConstraint("state <> 'UNCERTAIN' OR ever_uncertain", name="uncertainty_is_sticky"),
        CheckConstraint(
            "state <> 'SUCCEEDED' OR verified_at IS NOT NULL", name="success_has_evidence"
        ),
        Index(
            "uq_outbox_same_action",
            "case_id",
            "action",
            unique=True,
            postgresql_where=text(f"state IN ({_sql_list(BLOCKING_STATES)})"),
        ),
        # Shared by re-attempt and return, and it holds across the NDRs of one shipment.
        Index(
            "uq_outbox_one_final_outcome",
            "shipment_id",
            unique=True,
            postgresql_where=text(
                "action IN ('reattempt', 'rto') AND guard_released_at IS NULL"
                f" AND state IN ({_sql_list(BLOCKING_STATES)})"
            ),
        ),
        Index(
            "uq_outbox_one_unsettled",
            "shipment_id",
            unique=True,
            postgresql_where=text(
                f"action <> 'opt_out' AND state IN ({_sql_list(UNSETTLED_STATES)})"
            ),
        ),
        Index(
            "uq_outbox_one_opt_out",
            "shipment_id",
            unique=True,
            postgresql_where=text("action = 'opt_out'"),
        ),
        Index(
            "ix_outbox_due",
            "next_attempt_at",
            postgresql_where=text(f"state IN ({_sql_list(UNSETTLED_STATES)})"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    shipment_id: Mapped[UUID]
    case_id: Mapped[UUID]
    conversation_id: Mapped[UUID | None]
    proposal_id: Mapped[UUID | None]
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer)
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    digest: Mapped[str] = mapped_column(Digest)
    idempotency_key: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(16))
    passes: Mapped[int] = mapped_column(Integer)
    dispatches: Mapped[int] = mapped_column(Integer)
    ever_uncertain: Mapped[bool] = mapped_column(Boolean)
    http_status: Mapped[int | None] = mapped_column(Integer)
    failure: Mapped[str | None] = mapped_column(String(64))
    rejected_code: Mapped[str | None] = mapped_column(String(64))
    baseline: Mapped[dict[str, Any] | None]
    receipt: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    next_attempt_at: Mapped[datetime]
    last_dispatched_at: Mapped[datetime | None]
    lease_owner: Mapped[UUID | None]
    lease_fence: Mapped[int] = mapped_column(BigInteger)
    lease_expires_at: Mapped[datetime | None]
    verified_at: Mapped[datetime | None]
    guard_released_at: Mapped[datetime | None]
    drift_checked_at: Mapped[datetime | None]


class OptOut(Base):
    """STOP. The shipment row is the incident: it reserves the one acknowledgement.

    Its subject is the shipment id. Contact subjects are the keyed digests on the shipment.
    """

    __tablename__ = "opt_outs"
    __table_args__ = (
        PrimaryKeyConstraint("tenant_id", "scope", "subject"),
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
        ),
        _one_of("scope", "shipment", "customer", "phone"),
        _one_of("origin", "customer", "operator", "tms"),
        _one_of("tms_sync", "queued", "synced", "alert", "none"),
    )

    tenant_id: Mapped[UUID]
    scope: Mapped[str] = mapped_column(String(8))
    subject: Mapped[str] = mapped_column(Digest)
    shipment_id: Mapped[UUID]
    origin: Mapped[str] = mapped_column(String(16))
    recorded_at: Mapped[datetime]
    ack_reserved_at: Mapped[datetime | None]
    tms_sync: Mapped[str] = mapped_column(String(8))
    synced_at: Mapped[datetime | None]


# --- Durable work and history


class Job(Base):
    """Work that is due later. `dedupe_key` is cleared only for work that may be queued again."""

    __tablename__ = "jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
        ),
        UniqueConstraint("kind", "dedupe_key"),
        Index("ix_jobs_due", "due_at", postgresql_where=text("done_at IS NULL")),
        Index(None, "shipment_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    shipment_id: Mapped[UUID | None]
    conversation_id: Mapped[UUID | None]
    kind: Mapped[str] = mapped_column(String(24))
    dedupe_key: Mapped[str | None] = mapped_column(String(160))
    payload: Mapped[dict[str, Any]]
    created_at: Mapped[datetime]
    due_at: Mapped[datetime]
    attempts: Mapped[int] = mapped_column(Integer)
    lease_owner: Mapped[UUID | None]
    lease_expires_at: Mapped[datetime | None]
    done_at: Mapped[datetime | None]
    result: Mapped[str | None] = mapped_column(String(32))


class Event(Base):
    """Append-only history. A trigger refuses updates. Metadata keys are allowlisted in code."""

    __tablename__ = "events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
        ),
        Index(None, "tenant_id", "shipment_id", "id"),
        Index(None, "conversation_id", "id"),
        Index("ix_events_tenant_id_tx_id", "tenant_id", "tx", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # Ids are given out before the commit, so a reader could miss a lower one that commits
    # later. With the transaction number app/console/changes.py reads in a safe order.
    tx: Mapped[int] = mapped_column(
        BigInteger, server_default=text("(pg_current_xact_id()::text)::bigint")
    )
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    shipment_id: Mapped[UUID | None]
    case_id: Mapped[UUID | None]
    conversation_id: Mapped[UUID | None]
    outbox_id: Mapped[UUID | None]
    correlation_id: Mapped[UUID | None]
    actor: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(48))
    data: Mapped[dict[str, Any]]
    at: Mapped[datetime]


class TurnUsage(Base):
    """Cost and speed per turn. Never prompts, message text or key values."""

    __tablename__ = "turn_usage"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
        ),
        Index(None, "conversation_id", "turn"),
        _one_of("understood_by", "rules", "ai", "buttons"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    turn: Mapped[int] = mapped_column(Integer)
    understood_by: Mapped[str] = mapped_column(String(8))
    provider: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer)
    error_category: Mapped[str | None] = mapped_column(String(32))
    at: Mapped[datetime]


# --- The desk


class DeskSession(Base):
    """A signed-in browser. The cookie holds a random token, we keep its digest."""

    __tablename__ = "desk_sessions"
    __table_args__ = (_one_of("kind", "demo", "staff"), UniqueConstraint("token_digest"))

    id: Mapped[UUID] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    # The only tenant that this session may change.
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    operator: Mapped[str] = mapped_column(String(40))
    token_digest: Mapped[str] = mapped_column(Digest)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]


class SyncRun(Base):
    """One press on Sync now. Others join it while it runs."""

    __tablename__ = "sync_runs"
    __table_args__ = (
        Index(None, "tenant_id", "requested_at"),
        Index(
            "uq_sync_runs_one_open",
            "tenant_id",
            unique=True,
            postgresql_where=text("finished_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    requested_by: Mapped[str] = mapped_column(String(80))
    requested_at: Mapped[datetime]
    total: Mapped[int | None] = mapped_column(Integer)
    done: Mapped[int] = mapped_column(Integer)
    failed: Mapped[int] = mapped_column(Integer)
    finished_at: Mapped[datetime | None]


# --- TMS call budget and reading


class TmsCall(Base):
    """One reserved call. Rows older than the rolling window are deleted."""

    __tablename__ = "tms_calls"
    __table_args__ = (Index(None, "credential_id", "reserved_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    credential_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tms_credentials.id"))
    lane: Mapped[int] = mapped_column(SmallInteger)
    reserved_at: Mapped[datetime]


class TmsCallCount(Base):
    """Calls per hour and lane, kept as evidence of who used the budget."""

    __tablename__ = "tms_call_counts"
    __table_args__ = (PrimaryKeyConstraint("credential_id", "hour", "lane"),)

    credential_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tms_credentials.id"))
    hour: Mapped[datetime]
    lane: Mapped[int] = mapped_column(SmallInteger)
    calls: Mapped[int] = mapped_column(Integer)
    longest_wait_ms: Mapped[int] = mapped_column(Integer)


class TmsScan(Base):
    """Progress of the open-NDR sweep. The database allows it for pilot tenants only."""

    __tablename__ = "tms_scans"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source"], [f"{SCHEMA}.tenants.id", f"{SCHEMA}.tenants.source"]
        ),
        CheckConstraint("source = 'pilot'", name="pilot_only"),
    )

    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(8))
    next_page: Mapped[int] = mapped_column(Integer)
    last_total: Mapped[int | None] = mapped_column(Integer)
    pages_read: Mapped[int] = mapped_column(Integer)
    tail_page: Mapped[int | None] = mapped_column(Integer)
    urgent: Mapped[bool] = mapped_column(Boolean)
    started_at: Mapped[datetime | None]
    page_due_at: Mapped[datetime]
    tail_due_at: Mapped[datetime]
    completed_at: Mapped[datetime | None]
    completed_passes: Mapped[int] = mapped_column(Integer)
    manual_requested_at: Mapped[datetime | None]
    new_cases: Mapped[int] = mapped_column(Integer)
    worst_lag_seconds: Mapped[int] = mapped_column(Integer)
    missed_targets: Mapped[int] = mapped_column(Integer)
    worst_pass_seconds: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime]


class PincodeCheck(Base):
    """A served or unserved answer, reused for 24 hours. The pincode is a keyed digest."""

    __tablename__ = "pincode_checks"
    __table_args__ = (PrimaryKeyConstraint("tenant_id", "pin_digest"),)

    tenant_id: Mapped[UUID] = mapped_column(ForeignKey(f"{SCHEMA}.tenants.id"))
    pin_digest: Mapped[str] = mapped_column(Digest)
    serviceable: Mapped[bool] = mapped_column(Boolean)
    checked_at: Mapped[datetime]
