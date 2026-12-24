"""Read a chat as the decision rules see it. The caller holds the shipment and chat locks."""

from typing import Any
from uuid import UUID

from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.records import final_write, open_draft, payload_of
from app.agent.states import State
from app.agent.steps import PendingOffer, Situation
from app.core.rules import parse_payload
from app.core.tenants import load_brand_policy
from app.crypto import Keyring
from app.db.models import Case, Proposal
from app.language.types import Language
from app.tms.types import Action


async def read_situation(
    connection: AsyncConnection,
    keyring: Keyring,
    shipment: Row[Any],
    chat: Row[Any],
    proven: list[Row[Any]],
) -> Situation:
    case = (await connection.execute(select(Case).where(Case.id == chat.case_id))).one()
    policy = await load_brand_policy(connection, chat.tenant_id, case.brand)
    finished = final_write(proven)
    return Situation(
        version=chat.version,
        state=State(chat.state),
        language=Language(chat.language or Language.ENGLISH),
        brand=case.brand,
        city=case.city,
        payment_mode=case.payment_mode,
        actions=frozenset(Action(each) for each in policy.actions),
        languages=frozenset(Language(each) for each in policy.languages),
        tone=policy.tone,
        offer=await pending_offer(connection, keyring, chat.id),
        draft=open_draft(keyring, chat),
        done=frozenset(Action(write.action) for write in proven),
        finished=finished is not None,
        booked=payload_of(keyring, finished),
        case_open=case.status == "open",
        superseded=shipment.active_case_id != chat.case_id,
        unclear_turns=chat.unclear_turns,
        redirects=chat.redirects,
        last_question=chat.last_question,
        reason=chat.unresolved_reason,
    )


async def pending_offer(
    connection: AsyncConnection, keyring: Keyring, conversation_id: UUID
) -> PendingOffer | None:
    row = (
        await connection.execute(
            select(Proposal).where(
                Proposal.conversation_id == conversation_id, Proposal.status == "PENDING"
            )
        )
    ).one_or_none()
    if row is None:
        return None
    raw = keyring.open(row.payload, f"proposals.payload:{row.id}")
    payload = parse_payload(Action(row.action), raw)
    return PendingOffer(row.id, row.digest, row.shown_turn, payload, row.agreed_turn)
