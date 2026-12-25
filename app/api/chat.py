"""The customer's chat page. The random token in the path is the only key to it.

There is no session here, so the token must never reach a log, an error or our database. The
request log writes the pattern of a route and not its path.

Messages carry a number. A page keeps them by number and asks for everything after the
`last_seq` that it got last. It may then get a message twice, but it never misses one.
"""

import math
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.agent.buttons import BOUND
from app.agent.orchestrator import NotSettled, TmsUnavailable
from app.agent.store import MessageIdReused, UnknownConversation
from app.api.deps import (
    database_trouble,
    demo_used_up,
    same_origin,
    services_of,
    too_many,
    unavailable,
)
from app.api.errors import ApiError
from app.console.chat import ChatExpired, ChatView, CustomerChat, CustomerChats, Sender, Status
from app.console.proof import Choice, Proof
from app.console.quick_replies import PRESSABLE, Kind, day_button, pressed_day
from app.crypto import SessionKeys
from app.language.types import Language
from app.language.understand import understand
from app.limits import RecentCalls

router = APIRouter(prefix="/api/chat")
MAX_TEXT = 1000
MESSAGES_PER_MINUTE = 20
_LAST_NUMBER = 2**31 - 1

After = Annotated[int, Field(ge=0, le=_LAST_NUMBER)]


class ChatMessage(BaseModel):
    seq: int
    sender: Sender
    text: str
    at: datetime
    client_id: str | None  # only on the customer's own messages
    proven: Choice | None  # only on the message that tells a verified result
    shown: list[str]  # the exact day and time in that message, as they stand there


class OfferOut(BaseModel):
    id: UUID
    value: Choice
    seq: int  # the message that shows it
    shown: list[str]  # the exact day and time as they stand in that message


class QuickReplyOut(BaseModel):
    button: str
    label: str
    kind: Kind
    value: str | None


class Chat(BaseModel):
    brand: str
    language: Language
    messages: list[ChatMessage]
    last_seq: int  # send it back as `after`
    status: Status
    closed: bool  # nothing is open any more. A new message is still read
    opted_out: bool  # nothing will ever be sent again
    answered_by: Literal["assistant", "person"]
    handed_over: bool  # a person has to answer next, whether or not somebody does already
    offer_id: UUID | None  # set while an offer waits for a yes. Send it with that yes or no
    offer: OfferOut | None  # the same offer with its content
    proof: Proof  # the customer's choice, our booking and the courier's record
    quick_replies: list[QuickReplyOut]
    more_label: str  # for the replies that are not needed first


class Answer(Chat):
    repeated: list[str]
    """An earlier result that we told again. It is no new message, so it has no number."""


class Say(BaseModel):
    client_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_\-]{8,64}$")]
    text: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TEXT)]
        | None
    ) = None
    button: Annotated[str, StringConstraints(max_length=40)] | None = None
    offer_id: UUID | None = None
    # The `last_seq` that the page has. It proves what they saw, so without it a typed yes
    # agrees to nothing. The offer is shown again instead.
    after: After | None = None

    @field_validator("button")
    @classmethod
    def _known_button(cls, value: str | None) -> str | None:
        if value is not None and value not in PRESSABLE and pressed_day(value) is None:
            raise ValueError("unknown button")
        return value

    @model_validator(mode="after")
    def _one_meaning(self) -> Self:
        if (self.text is None) == (self.button is None):
            raise ValueError("either a text or a button")
        if self.button in BOUND and self.offer_id is None:
            raise ValueError("a yes or no button belongs to an offer")
        return self


@router.get("/{token}")
async def read_chat(token: str, request: Request, after: Annotated[After, Query()] = 0) -> Chat:
    chats = chats_of(request)
    with database_trouble():
        chat = await _open(chats, token)
        view = await chats.view(chat.id, after=after)
    return Chat(**_shown(view))


@router.post("/{token}/messages", dependencies=[Depends(same_origin)])
async def send(token: str, body: Say, request: Request) -> Answer:
    """The same client_id again is the same message, so a page repeats it after a 503.

    Without `after` the answer starts at the message itself.
    """
    chats = chats_of(request)
    with database_trouble():
        chat = await _open(chats, token)
        _limit(request, chat, body)
        if not _may_still_stop(chat, body) and await chats.is_full(chat.id):
            raise demo_used_up()
    with database_trouble(), _not_known_yet():
        texts = await _tell(request, chat, body)
        start = body.after
        if start is None:
            stored = await chats.seq_of(chat.id, body.client_id)
            start = 0 if stored is None else stored - 1
        view = await chats.view(chat.id, after=start)
    shown = {message.text for message in view.messages}
    return Answer(**_shown(view), repeated=[text for text in texts if text not in shown])


async def _tell(request: Request, chat: CustomerChat, body: Say) -> list[str]:
    agent, source = services_of(request).agent, chat.source
    if body.button in PRESSABLE:
        return await agent.press(
            chat.id,
            body.button,
            source=source,
            offer_id=body.offer_id,
            client_event_id=body.client_id,
            seen=body.after,
        )
    return await agent.receive(
        chat.id,
        _words(chat, body),
        source=source,
        button=body.button,
        client_event_id=body.client_id,
        seen=body.after or 0,
    )


def _words(chat: CustomerChat, body: Say) -> str:
    """A day has no fixed button. Its label goes the way of a typed message."""
    day = pressed_day(body.button) if body.button is not None else None
    return body.text or "" if day is None else day_button(day, chat.language).label


def _limit(request: Request, chat: CustomerChat, body: Say) -> None:
    wait = _recent(request).wait_for(str(chat.id))
    if wait is not None and not _may_still_stop(chat, body):
        raise too_many(wait)


def _may_still_stop(chat: CustomerChat, body: Say) -> bool:
    """No limit holds back a STOP. After it there is nothing left to stop."""
    if chat.opted_out:
        return False
    return body.button == "stop" or (body.text is not None and understand(body.text).stop)


def _recent(request: Request) -> RecentCalls:
    """Made at the first message, and kept as long as the app runs."""
    state = request.app.state
    if getattr(state, "chat_calls", None) is None:
        state.chat_calls = RecentCalls(
            services_of(request).clock, limit=MESSAGES_PER_MINUTE, seconds=60
        )
    return cast("RecentCalls", state.chat_calls)


def chats_of(request: Request) -> CustomerChats:
    services = services_of(request)
    secret = services.settings.demo_session_secret
    if secret is None:
        raise unavailable()
    return CustomerChats(services.engine, services.keyring, services.clock, SessionKeys(secret))


async def _open(chats: CustomerChats, token: str) -> CustomerChat:
    try:
        chat = await chats.find(token)
    except ChatExpired:
        raise ApiError(410, "chat_expired", "This chat has ended.") from None
    if chat is None:
        raise ApiError(404, "unknown_chat", "This link does not work any more.")
    return chat


@contextmanager
def _not_known_yet() -> Iterator[None]:
    """Like the judges' hook: it never says that a change failed, because it may still happen."""
    try:
        yield
    except UnknownConversation:  # the demo ended while this message was on its way
        raise ApiError(410, "chat_expired", "This chat has ended.") from None
    except MessageIdReused:
        raise ApiError(
            409,
            "message_id_reused",
            "This client_id already belongs to another message. Use a new one.",
        ) from None
    except (NotSettled, TmsUnavailable) as wait:
        raise ApiError(
            503,
            "try_again",
            "No verified answer yet. Please send the same message again.",
            headers={"Retry-After": str(max(1, math.ceil(wait.retry_after)))},
        ) from None


def _shown(view: ChatView) -> dict[str, object]:
    offer = view.offer
    return {
        "brand": view.brand,
        "language": view.language,
        "messages": [
            ChatMessage(
                seq=message.seq,
                sender=message.sender,
                text=message.text,
                at=message.at,
                client_id=message.client_id,
                proven=message.proven,
                shown=message.shown,
            )
            for message in view.messages
        ],
        "last_seq": view.last_seq,
        "status": view.status,
        "closed": view.status in ("done", "ended", "opted_out"),
        "opted_out": view.status == "opted_out",
        "answered_by": view.answered_by,
        "handed_over": view.handed_over,
        "offer_id": None if offer is None else offer.id,
        "offer": None
        if offer is None
        else OfferOut(id=offer.id, value=offer.value, seq=offer.seq, shown=offer.shown),
        "proof": view.proof,
        "quick_replies": [
            QuickReplyOut(
                button=reply.button, label=reply.label, kind=reply.kind, value=reply.value
            )
            for reply in view.quick_replies
        ],
        "more_label": view.more_label,
    }
