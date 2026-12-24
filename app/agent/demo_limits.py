"""What one visitor of the public demo may use up, and all of them together.

Everybody can open a demo, and the free quotas behind it are shared with everybody else.
"""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.tenants import Source, TenantContext
from app.db.models import Conversation, Message, Tenant, TurnUsage

MODEL_CALLS = 20  # for one demo
ALL_MODEL_CALLS = 100  # for all demos within a day
MESSAGES = 300  # in all chats of one demo, ours included
_DAY = timedelta(hours=24)


async def no_model_calls_left(
    connection: AsyncConnection, tenant: TenantContext, now: datetime
) -> bool:
    if tenant.source is not Source.DEMO:
        return False
    own, recent = (
        await connection.execute(
            select(
                func.count().filter(TurnUsage.tenant_id == tenant.id),
                func.count().filter(TurnUsage.at > now - _DAY),
            )
            .join(Tenant, Tenant.id == TurnUsage.tenant_id)
            .where(Tenant.source == Source.DEMO, TurnUsage.provider.is_not(None))
        )
    ).one()
    return bool(own >= MODEL_CALLS or recent >= ALL_MODEL_CALLS)


async def no_messages_left(connection: AsyncConnection, tenant_id: UUID) -> bool:
    """Always False for real traffic. A STOP is stored even when this is True."""
    chats = select(Conversation.id).where(
        Conversation.tenant_id == tenant_id, Conversation.source == Source.DEMO
    )
    stored = await connection.scalar(select(func.count()).where(Message.conversation_id.in_(chats)))
    return int(stored or 0) >= MESSAGES
