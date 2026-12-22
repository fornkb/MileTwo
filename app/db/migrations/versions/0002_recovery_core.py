"""Tenants, cases, conversations, guarded writes, opt-outs, jobs and call budget

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SCHEMA = "recovery"

# Columns that must never change after insert. Naming one in an UPDATE raises.
FIXED_COLUMNS = {
    "messages": "tenant_id, conversation_id, seq, turn, sender, kind, template, body,"
    " display_text, classifier_input, classifier_skip_reason, client_event_id, outbox_id,"
    " created_at",
    "proposals": "tenant_id, shipment_id, case_id, conversation_id, action, revision, payload,"
    " digest, shown_turn, shown_message_id, created_at",
    "outbox": "tenant_id, shipment_id, case_id, conversation_id, proposal_id, actor, action,"
    " revision, payload, digest, idempotency_key, created_at",
    "opt_outs": "tenant_id, scope, subject, shipment_id, origin, recorded_at",
}
TABLES = (
    "tms_credentials",
    "tenants",
    "tms_call_counts",
    "tms_calls",
    "brand_settings",
    "contacts",
    "pincode_checks",
    "shipments",
    "tms_scans",
    "cases",
    "opt_outs",
    "conversations",
    "events",
    "jobs",
    "messages",
    "turn_usage",
    "proposals",
    "outbox",
)


def upgrade() -> None:
    op.create_table(
        "tms_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("partition", sa.String(length=8), nullable=False),
        sa.Column("api_key", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.SmallInteger(), nullable=False),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "partition IN ('house', 'eval')", name=op.f("ck_tms_credentials_partition_known")
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tms_credentials"),
        sa.UniqueConstraint("id", "partition", name="uq_tms_credentials_id_partition"),
        schema=SCHEMA,
    )
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("credential_id", sa.Uuid(), nullable=False),
        sa.Column("partition", sa.String(length=8), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("identity_policy", sa.String(length=16), nullable=False),
        sa.Column("openers_enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(partition = 'eval') = (source = 'eval')",
            name=op.f("ck_tenants_partition_follows_source"),
        ),
        sa.CheckConstraint(
            "identity_policy = CASE WHEN source = 'pilot' THEN 'customer' ELSE 'shipment' END",
            name=op.f("ck_tenants_identity_policy_follows_source"),
        ),
        sa.CheckConstraint("mode IN ('autonomous', 'paused')", name=op.f("ck_tenants_mode_known")),
        sa.CheckConstraint(
            "source <> 'eval' OR (mode = 'autonomous' AND NOT openers_enabled)",
            name=op.f("ck_tenants_eval_is_autonomous"),
        ),
        sa.CheckConstraint(
            "source IN ('pilot', 'demo', 'eval')", name=op.f("ck_tenants_source_known")
        ),
        sa.ForeignKeyConstraint(
            ["credential_id", "partition"],
            [f"{SCHEMA}.tms_credentials.id", f"{SCHEMA}.tms_credentials.partition"],
            name="fk_tenants_credential_id_partition_tms_credentials",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
        sa.UniqueConstraint("credential_id", "source", name="uq_tenants_credential_id_source"),
        sa.UniqueConstraint("id", "source", name="uq_tenants_id_source"),
        schema=SCHEMA,
    )
    op.create_table(
        "tms_call_counts",
        sa.Column("credential_id", sa.Uuid(), nullable=False),
        sa.Column("hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lane", sa.SmallInteger(), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False),
        sa.Column("longest_wait_ms", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            [f"{SCHEMA}.tms_credentials.id"],
            name="fk_tms_call_counts_credential_id_tms_credentials",
        ),
        sa.PrimaryKeyConstraint("credential_id", "hour", "lane", name="pk_tms_call_counts"),
        schema=SCHEMA,
    )
    op.create_table(
        "tms_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("credential_id", sa.Uuid(), nullable=False),
        sa.Column("lane", sa.SmallInteger(), nullable=False),
        sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            [f"{SCHEMA}.tms_credentials.id"],
            name="fk_tms_calls_credential_id_tms_credentials",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tms_calls"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_tms_calls_credential_id_reserved_at",
        "tms_calls",
        ["credential_id", "reserved_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "brand_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("brand", sa.String(length=120), nullable=False),
        sa.Column("languages", postgresql.ARRAY(sa.String(length=16)), nullable=False),
        sa.Column("actions", postgresql.ARRAY(sa.String(length=16)), nullable=False),
        sa.Column("tone", sa.String(length=16), nullable=False),
        sa.Column("operator_contact", sa.String(length=200), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_brand_settings_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("tenant_id", "brand", name="pk_brand_settings"),
        schema=SCHEMA,
    )
    op.create_table(
        "contacts",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("subject", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope IN ('customer', 'phone')", name=op.f("ck_contacts_scope_known")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_contacts_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("tenant_id", "scope", "subject", name="pk_contacts"),
        schema=SCHEMA,
    )
    op.create_table(
        "pincode_checks",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("pin_digest", sa.String(length=64), nullable=False),
        sa.Column("serviceable", sa.Boolean(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_pincode_checks_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("tenant_id", "pin_digest", name="pk_pincode_checks"),
        schema=SCHEMA,
    )
    op.create_table(
        "shipments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("awb", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("active_case_id", sa.Uuid(), nullable=True),
        sa.Column("customer_subject", sa.String(length=64), nullable=True),
        sa.Column("phone_subject", sa.String(length=64), nullable=True),
        sa.Column("demo_session_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_shipments_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_shipments"),
        sa.UniqueConstraint("tenant_id", "awb", name="uq_shipments_tenant_id_awb"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_shipments_tenant_id_id"),
        schema=SCHEMA,
    )
    op.create_table(
        "tms_scans",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("next_page", sa.Integer(), nullable=False),
        sa.Column("last_total", sa.Integer(), nullable=True),
        sa.Column("pages_read", sa.Integer(), nullable=False),
        sa.Column("tail_page", sa.Integer(), nullable=True),
        sa.Column("urgent", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("page_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tail_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_passes", sa.Integer(), nullable=False),
        sa.Column("manual_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("new_cases", sa.Integer(), nullable=False),
        sa.Column("worst_lag_seconds", sa.Integer(), nullable=False),
        sa.Column("missed_targets", sa.Integer(), nullable=False),
        sa.Column("worst_pass_seconds", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("source = 'pilot'", name=op.f("ck_tms_scans_pilot_only")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source"],
            [f"{SCHEMA}.tenants.id", f"{SCHEMA}.tenants.source"],
            name="fk_tms_scans_tenant_id_source_tenants",
        ),
        sa.PrimaryKeyConstraint("tenant_id", name="pk_tms_scans"),
        schema=SCHEMA,
    )
    op.create_table(
        "cases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("ndr_id", sa.String(length=64), nullable=False),
        sa.Column("brand", sa.String(length=120), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("remark_masked", sa.String(length=300), nullable=True),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("cod_amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("payment_mode", sa.String(length=32), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("pii", sa.LargeBinary(), nullable=False),
        sa.Column("phone_subject", sa.String(length=64), nullable=True),
        sa.Column("source_digest", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("discovered_by", sa.String(length=16), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('open', 'awaiting_evidence', 'superseded', 'resolved', 'closed', 'review')",
            name=op.f("ck_cases_status_known"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
            name="fk_cases_tenant_id_shipment_id_shipments",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_cases"),
        sa.UniqueConstraint("tenant_id", "ndr_id", name="uq_cases_tenant_id_ndr_id"),
        sa.UniqueConstraint(
            "tenant_id", "shipment_id", "id", name="uq_cases_tenant_id_shipment_id_id"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_cases_tenant_id_status_attempted_at",
        "cases",
        ["tenant_id", "status", "attempted_at"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "opt_outs",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("subject", sa.String(length=64), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ack_reserved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tms_sync", sa.String(length=8), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "origin IN ('customer', 'operator', 'tms')", name=op.f("ck_opt_outs_origin_known")
        ),
        sa.CheckConstraint(
            "scope IN ('shipment', 'customer', 'phone')", name=op.f("ck_opt_outs_scope_known")
        ),
        sa.CheckConstraint(
            "tms_sync IN ('queued', 'synced', 'alert', 'none')",
            name=op.f("ck_opt_outs_tms_sync_known"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
            name="fk_opt_outs_tenant_id_shipment_id_shipments",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "scope", "subject", name="pk_opt_outs"),
        schema=SCHEMA,
    )
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column("demo_session_id", sa.Uuid(), nullable=True),
        sa.Column("chat_token_hash", sa.String(length=64), nullable=True),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("owner", sa.String(length=8), nullable=False),
        sa.Column("operator_id", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("turns", sa.Integer(), nullable=False),
        sa.Column("unclear_turns", sa.Integer(), nullable=False),
        sa.Column("redirects", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("draft", sa.LargeBinary(), nullable=True),
        sa.Column("last_question", sa.String(length=64), nullable=True),
        sa.Column("unresolved_reason", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("owner IN ('AI', 'HUMAN')", name=op.f("ck_conversations_owner_known")),
        sa.CheckConstraint(
            "state IN ('OPENED', 'COLLECTING', 'AWAITING_CONFIRMATION', 'WRITING',"
            " 'RESOLVED', 'NEEDS_HUMAN', 'CLOSED', 'OPTED_OUT')",
            name=op.f("ck_conversations_state_known"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id", "case_id"],
            [f"{SCHEMA}.cases.tenant_id", f"{SCHEMA}.cases.shipment_id", f"{SCHEMA}.cases.id"],
            name="fk_conversations_tenant_id_shipment_id_case_id_cases",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
        sa.UniqueConstraint("chat_token_hash", name="uq_conversations_chat_token_hash"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "shipment_id",
            "case_id",
            "id",
            name="uq_conversations_tenant_id_shipment_id_case_id_id",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_conversations_one_active",
        "conversations",
        ["shipment_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("state NOT IN ('RESOLVED', 'CLOSED', 'OPTED_OUT')"),
    )
    op.create_table(
        "events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("case_id", sa.Uuid(), nullable=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("outbox_id", sa.Uuid(), nullable=True),
        sa.Column("correlation_id", sa.Uuid(), nullable=True),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("type", sa.String(length=48), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_events_tenant_id_conversation_id_conversations",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
            name="fk_events_tenant_id_shipment_id_shipments",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_events_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_events"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_conversation_id_id",
        "events",
        ["conversation_id", "id"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_index(
        "ix_events_tenant_id_shipment_id_id",
        "events",
        ["tenant_id", "shipment_id", "id"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("dedupe_key", sa.String(length=160), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.Uuid(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_jobs_tenant_id_conversation_id_conversations",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id"],
            [f"{SCHEMA}.shipments.tenant_id", f"{SCHEMA}.shipments.id"],
            name="fk_jobs_tenant_id_shipment_id_shipments",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_jobs_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.UniqueConstraint("kind", "dedupe_key", name="uq_jobs_kind_dedupe_key"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_jobs_due",
        "jobs",
        ["due_at"],
        unique=False,
        schema=SCHEMA,
        postgresql_where=sa.text("done_at IS NULL"),
    )
    op.create_index("ix_jobs_shipment_id", "jobs", ["shipment_id"], unique=False, schema=SCHEMA)
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("sender", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("template", sa.String(length=32), nullable=True),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("display_text", sa.Text(), nullable=False),
        sa.Column("classifier_input", sa.Text(), nullable=True),
        sa.Column("classifier_skip_reason", sa.String(length=64), nullable=True),
        sa.Column("client_event_id", sa.String(length=64), nullable=True),
        sa.Column("outbox_id", sa.Uuid(), nullable=True),
        sa.Column("delivery_state", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "delivery_state IN ('received', 'queued', 'delivered', 'cancelled')",
            name=op.f("ck_messages_delivery_state_known"),
        ),
        sa.CheckConstraint(
            "kind <> 'outcome' OR outbox_id IS NOT NULL", name=op.f("ck_messages_outcome_has_write")
        ),
        sa.CheckConstraint(
            "kind IN ('inbound', 'opener', 'reminder', 'reply', 'stop_ack', 'outcome', 'handover')",
            name=op.f("ck_messages_kind_known"),
        ),
        sa.CheckConstraint(
            "sender IN ('customer', 'ai', 'operator', 'system')",
            name=op.f("ck_messages_sender_known"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_messages_tenant_id_conversation_id_conversations",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
        sa.UniqueConstraint(
            "conversation_id", "client_event_id", name="uq_messages_conversation_id_client_event_id"
        ),
        sa.UniqueConstraint("conversation_id", "id", name="uq_messages_conversation_id_id"),
        sa.UniqueConstraint("conversation_id", "seq", name="uq_messages_conversation_id_seq"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_messages_once_per_conversation",
        "messages",
        ["conversation_id", "kind"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("kind IN ('opener', 'reminder', 'stop_ack')"),
    )
    op.create_index(
        "uq_messages_one_outcome_per_write",
        "messages",
        ["outbox_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("kind = 'outcome'"),
    )
    op.create_table(
        "turn_usage",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("understood_by", sa.String(length=8), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("error_category", sa.String(length=32), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "understood_by IN ('rules', 'ai', 'buttons')",
            name=op.f("ck_turn_usage_understood_by_known"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_turn_usage_tenant_id_conversation_id_conversations",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_turn_usage"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_turn_usage_conversation_id_turn",
        "turn_usage",
        ["conversation_id", "turn"],
        unique=False,
        schema=SCHEMA,
    )
    op.create_table(
        "proposals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("shown_turn", sa.Integer(), nullable=False),
        sa.Column("shown_message_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("confirmed_turn", sa.Integer(), nullable=True),
        sa.Column("confirmed_by", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "action IN ('reattempt', 'address', 'payment_mode', 'rto')",
            name=op.f("ck_proposals_action_known"),
        ),
        sa.CheckConstraint(
            "status <> 'CONFIRMED' OR confirmed_turn > shown_turn",
            name=op.f("ck_proposals_confirmed_after_shown"),
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'CONFIRMED', 'SUPERSEDED', 'REVOKED')",
            name=op.f("ck_proposals_status_known"),
        ),
        sa.CheckConstraint("revision > 0", name=op.f("ck_proposals_revision_positive")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "shown_message_id"],
            [f"{SCHEMA}.messages.conversation_id", f"{SCHEMA}.messages.id"],
            name="fk_proposals_conversation_id_shown_message_id_messages",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id", "case_id", "conversation_id"],
            [
                f"{SCHEMA}.conversations.tenant_id",
                f"{SCHEMA}.conversations.shipment_id",
                f"{SCHEMA}.conversations.case_id",
                f"{SCHEMA}.conversations.id",
            ],
            name="fk_proposals_conversation",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_proposals"),
        sa.UniqueConstraint(
            "case_id", "action", "revision", name="uq_proposals_case_id_action_revision"
        ),
        sa.UniqueConstraint(
            "id",
            "tenant_id",
            "shipment_id",
            "case_id",
            "action",
            "revision",
            "digest",
            name="uq_proposals_exact_content",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_proposals_one_pending",
        "proposals",
        ["conversation_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_table(
        "outbox",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("proposal_id", sa.Uuid(), nullable=True),
        sa.Column("actor", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("payload", sa.LargeBinary(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=80), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("passes", sa.Integer(), nullable=False),
        sa.Column("dispatches", sa.Integer(), nullable=False),
        sa.Column("ever_uncertain", sa.Boolean(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("failure", sa.String(length=32), nullable=True),
        sa.Column("rejected_code", sa.String(length=64), nullable=True),
        sa.Column("baseline", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("receipt", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.Uuid(), nullable=True),
        sa.Column("lease_fence", sa.BigInteger(), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("guard_released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("drift_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(action = 'opt_out') = (proposal_id IS NULL)",
            name=op.f("ck_outbox_only_opt_out_skips_proposal"),
        ),
        sa.CheckConstraint(
            "action = 'opt_out' OR conversation_id IS NOT NULL",
            name=op.f("ck_outbox_writes_have_conversation"),
        ),
        sa.CheckConstraint(
            "action IN ('reattempt', 'address', 'payment_mode', 'rto', 'opt_out')",
            name=op.f("ck_outbox_action_known"),
        ),
        sa.CheckConstraint(
            "state <> 'SUCCEEDED' OR verified_at IS NOT NULL",
            name=op.f("ck_outbox_success_has_evidence"),
        ),
        sa.CheckConstraint(
            "state <> 'UNCERTAIN' OR ever_uncertain", name=op.f("ck_outbox_uncertainty_is_sticky")
        ),
        sa.CheckConstraint(
            "state IN ('PENDING', 'IN_FLIGHT', 'UNCERTAIN', 'SUCCEEDED',"
            " 'FAILED', 'CANCELLED', 'REVIEW')",
            name=op.f("ck_outbox_state_known"),
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id", "tenant_id", "shipment_id", "case_id", "action", "revision", "digest"],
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            [f"{SCHEMA}.conversations.tenant_id", f"{SCHEMA}.conversations.id"],
            name="fk_outbox_tenant_id_conversation_id_conversations",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "shipment_id", "case_id"],
            [f"{SCHEMA}.cases.tenant_id", f"{SCHEMA}.cases.shipment_id", f"{SCHEMA}.cases.id"],
            name="fk_outbox_tenant_id_shipment_id_case_id_cases",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_outbox"),
        sa.UniqueConstraint(
            "case_id", "action", "revision", name="uq_outbox_case_id_action_revision"
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_outbox_idempotency_key"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_outbox_tenant_id_id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_outbox_due",
        "outbox",
        ["next_attempt_at"],
        unique=False,
        schema=SCHEMA,
        postgresql_where=sa.text("state IN ('PENDING', 'IN_FLIGHT', 'UNCERTAIN')"),
    )
    op.create_index(
        "uq_outbox_one_final_outcome",
        "outbox",
        ["shipment_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text(
            "action IN ('reattempt', 'rto') AND guard_released_at IS NULL"
            " AND state IN ('PENDING', 'IN_FLIGHT', 'UNCERTAIN', 'REVIEW', 'SUCCEEDED')"
        ),
    )
    op.create_index(
        "uq_outbox_one_opt_out",
        "outbox",
        ["shipment_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("action = 'opt_out'"),
    )
    op.create_index(
        "uq_outbox_one_unsettled",
        "outbox",
        ["shipment_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text(
            "action <> 'opt_out' AND state IN ('PENDING', 'IN_FLIGHT', 'UNCERTAIN')"
        ),
    )
    op.create_index(
        "uq_outbox_same_action",
        "outbox",
        ["case_id", "action"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text(
            "state IN ('PENDING', 'IN_FLIGHT', 'UNCERTAIN', 'REVIEW', 'SUCCEEDED')"
        ),
    )

    # These two close reference cycles, so they come after both tables exist.
    op.create_foreign_key(
        "fk_shipments_active_case",
        "shipments",
        "cases",
        ["tenant_id", "id", "active_case_id"],
        ["tenant_id", "shipment_id", "id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
    )
    op.create_foreign_key(
        "fk_messages_outbox",
        "messages",
        "outbox",
        ["tenant_id", "outbox_id"],
        ["tenant_id", "id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
    )
    _refuse_changes_to_history()


def _refuse_changes_to_history() -> None:
    op.execute(
        f"CREATE FUNCTION {SCHEMA}.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$"
        " BEGIN RAISE EXCEPTION '% rows are fixed', TG_TABLE_NAME"
        " USING ERRCODE = 'integrity_constraint_violation'; END $$"
    )
    refuse = f"FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.refuse_change()"
    for table, columns in FIXED_COLUMNS.items():
        op.execute(
            f"CREATE TRIGGER {table}_content_fixed BEFORE UPDATE OF {columns}"
            f" ON {SCHEMA}.{table} {refuse}"
        )
    op.execute(
        f"CREATE TRIGGER events_append_only BEFORE UPDATE OR DELETE ON {SCHEMA}.events {refuse}"
    )
    op.execute(f"CREATE TRIGGER opt_outs_are_final BEFORE DELETE ON {SCHEMA}.opt_outs {refuse}")


def downgrade() -> None:
    names = ", ".join(f"{SCHEMA}.{table}" for table in TABLES)
    op.execute(f"DROP TABLE {names}")
    op.execute(f"DROP FUNCTION {SCHEMA}.refuse_change()")
