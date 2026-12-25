"""One owner per parcel and TMS key, and room for long TMS error codes

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SCHEMA = "recovery"


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_tenants_id_credential_id", "tenants", ["id", "credential_id"], schema=SCHEMA
    )
    op.add_column("shipments", sa.Column("credential_id", sa.Uuid(), nullable=True), schema=SCHEMA)
    op.execute(
        f"UPDATE {SCHEMA}.shipments AS parcel SET credential_id = owner.credential_id"  # noqa: S608
        f" FROM {SCHEMA}.tenants AS owner WHERE owner.id = parcel.tenant_id"
    )
    op.alter_column("shipments", "credential_id", nullable=False, schema=SCHEMA)
    op.create_unique_constraint(
        "uq_shipments_credential_id_awb", "shipments", ["credential_id", "awb"], schema=SCHEMA
    )
    op.drop_constraint("fk_shipments_tenant_id_tenants", "shipments", schema=SCHEMA)
    op.create_foreign_key(
        "fk_shipments_tenant_id_credential_id_tenants",
        "shipments",
        "tenants",
        ["tenant_id", "credential_id"],
        ["id", "credential_id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
    )
    op.alter_column("outbox", "failure", type_=sa.String(64), schema=SCHEMA)


def downgrade() -> None:
    op.alter_column(
        "outbox",
        "failure",
        type_=sa.String(32),
        schema=SCHEMA,
        postgresql_using="left(failure, 32)",
    )
    op.drop_constraint("fk_shipments_tenant_id_credential_id_tenants", "shipments", schema=SCHEMA)
    op.create_foreign_key(
        "fk_shipments_tenant_id_tenants",
        "shipments",
        "tenants",
        ["tenant_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
    )
    op.drop_constraint("uq_shipments_credential_id_awb", "shipments", schema=SCHEMA)
    op.drop_column("shipments", "credential_id", schema=SCHEMA)
    op.drop_constraint("uq_tenants_id_credential_id", "tenants", schema=SCHEMA)
