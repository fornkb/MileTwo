"""Tables. They live in a private schema, not public.

Supabase publishes the public schema through its data API. A separate schema keeps our
tables off that API without depending on row-level security being set on each one.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, MetaData, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "recovery"

_NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=_NAMING)


class WorkerLease(Base):
    """One row per singleton job. The fence grows by one each time a new holder takes over."""

    __tablename__ = "worker_leases"
    __table_args__ = (CheckConstraint("fence > 0", name="fence_positive"),)

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    holder: Mapped[UUID | None]
    fence: Mapped[int] = mapped_column(BigInteger)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
