"""Our own messages also in English, for people at the desk who do not read the language

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

SCHEMA = "recovery"


def upgrade() -> None:
    op.add_column("messages", sa.Column("english", sa.Text()), schema=SCHEMA)
    op.execute(
        f"CREATE TRIGGER messages_english_fixed BEFORE UPDATE OF english ON {SCHEMA}.messages"
        f" FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.refuse_change()"
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER messages_english_fixed ON {SCHEMA}.messages")
    op.drop_column("messages", "english", schema=SCHEMA)
