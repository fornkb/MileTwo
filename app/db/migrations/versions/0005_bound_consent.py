"""What a message was sent with, why an offer ended, and when a chat must not be used

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-25
"""

from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SCHEMA = "recovery"
_MOMENT = sa.DateTime(timezone=True)
_COLUMNS: dict[str, dict[str, sa.types.TypeEngine[Any]]] = {
    "messages": {
        "request_digest": sa.String(length=64),
        "saw": sa.Integer(),
        "received_at": _MOMENT,
    },
    "proposals": {"ended_by": sa.String(length=32)},
    "conversations": {
        "expires_at": _MOMENT,
        "recipient_changed_at": _MOMENT,
        "attempt_disputed_at": _MOMENT,
    },
}


def upgrade() -> None:
    for table, columns in _COLUMNS.items():
        for name, kind in columns.items():
            op.add_column(table, sa.Column(name, kind), schema=SCHEMA)
    op.execute(
        "UPDATE recovery.conversations SET expires_at = created_at + interval '14 days'"
        " WHERE source = 'eval'"
    )
    op.execute(
        f"CREATE TRIGGER messages_request_fixed"
        f" BEFORE UPDATE OF request_digest, saw, received_at ON {SCHEMA}.messages"
        f" FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.refuse_change()"
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER messages_request_fixed ON {SCHEMA}.messages")
    for table, columns in _COLUMNS.items():
        for name in columns:
            op.drop_column(table, name, schema=SCHEMA)
