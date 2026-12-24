"""Desk sessions, one demo tenant per visitor, sync runs and an ordered change feed

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SCHEMA = "recovery"
_EVAL_BEFORE = "source <> 'eval' OR (mode = 'autonomous' AND NOT openers_enabled)"
_EVAL_NOW = "source <> 'eval' OR (mode = 'autonomous' AND NOT openers_enabled AND ai_enabled)"


def upgrade() -> None:
    _tenants()
    _sessions()
    _sync_runs()
    for table in ("shipments", "conversations"):  # a demo session has its own tenant instead
        op.drop_column(table, "demo_session_id", schema=SCHEMA)
    op.add_column("proposals", sa.Column("agreed_turn", sa.Integer()), schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_proposals_agreed_after_shown"),
        "proposals",
        "agreed_turn IS NULL OR agreed_turn > shown_turn",
        schema=SCHEMA,
    )
    op.add_column(
        "events",
        sa.Column(
            "tx",
            sa.BigInteger(),
            server_default=sa.text("(pg_current_xact_id()::text)::bigint"),
            nullable=False,
        ),
        schema=SCHEMA,
    )
    op.create_index("ix_events_tenant_id_tx_id", "events", ["tenant_id", "tx", "id"], schema=SCHEMA)


def _tenants() -> None:
    op.drop_constraint("uq_tenants_credential_id_source", "tenants", schema=SCHEMA)
    op.create_index(
        "uq_tenants_one_per_source",
        "tenants",
        ["credential_id", "source"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("source <> 'demo'"),
    )
    op.add_column(
        "tenants",
        sa.Column("ai_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        schema=SCHEMA,
    )
    for column in ("remind_after_minutes", "hand_over_after_minutes"):
        op.add_column("tenants", sa.Column(column, sa.Integer()), schema=SCHEMA)
        op.create_check_constraint(
            op.f(f"ck_tenants_{column}_positive"), "tenants", f"{column} > 0", schema=SCHEMA
        )
    op.drop_constraint("ck_tenants_eval_is_autonomous", "tenants", schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_tenants_eval_is_autonomous"), "tenants", _EVAL_NOW, schema=SCHEMA
    )


def _sessions() -> None:
    op.create_table(
        "desk_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("operator", sa.String(length=40), nullable=False),
        sa.Column("token_digest", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('demo', 'staff')", name=op.f("ck_desk_sessions_kind_known")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_desk_sessions_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_desk_sessions"),
        sa.UniqueConstraint("token_digest", name="uq_desk_sessions_token_digest"),
        schema=SCHEMA,
    )


def _sync_runs() -> None:
    op.create_table(
        "sync_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.String(length=80), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("done", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"], [f"{SCHEMA}.tenants.id"], name="fk_sync_runs_tenant_id_tenants"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sync_runs"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sync_runs_tenant_id_requested_at",
        "sync_runs",
        ["tenant_id", "requested_at"],
        schema=SCHEMA,
    )
    op.create_index(
        "uq_sync_runs_one_open",
        "sync_runs",
        ["tenant_id"],
        unique=True,
        schema=SCHEMA,
        postgresql_where=sa.text("finished_at IS NULL"),
    )


def downgrade() -> None:
    """Refused by the database when several demo tenants share a key: they cannot be merged."""
    op.drop_index("ix_events_tenant_id_tx_id", "events", schema=SCHEMA)
    op.drop_column("events", "tx", schema=SCHEMA)
    op.drop_constraint("ck_proposals_agreed_after_shown", "proposals", schema=SCHEMA)
    op.drop_column("proposals", "agreed_turn", schema=SCHEMA)
    for table in ("shipments", "conversations"):
        op.add_column(table, sa.Column("demo_session_id", sa.Uuid()), schema=SCHEMA)
    op.drop_table("sync_runs", schema=SCHEMA)
    op.drop_table("desk_sessions", schema=SCHEMA)
    op.drop_constraint("ck_tenants_eval_is_autonomous", "tenants", schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_tenants_eval_is_autonomous"), "tenants", _EVAL_BEFORE, schema=SCHEMA
    )
    for column in ("ai_enabled", "remind_after_minutes", "hand_over_after_minutes"):
        op.drop_column("tenants", column, schema=SCHEMA)
    op.drop_index("uq_tenants_one_per_source", "tenants", schema=SCHEMA)
    op.create_unique_constraint(
        "uq_tenants_credential_id_source", "tenants", ["credential_id", "source"], schema=SCHEMA
    )
