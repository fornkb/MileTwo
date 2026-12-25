"""Answers that a customer can tap instead of type. The same facts go to the same rules."""

from dataclasses import dataclass

from app.core.rules import Slot
from app.language.types import DayWords, Understood, Want


@dataclass(frozen=True, slots=True)
class Button:
    label: str  # stored as the customer's message
    means: Understood


BOUND = frozenset({"yes", "no"})
"""These answer the one offer they stood beside. Beside any other offer they mean nothing."""

BUTTONS: dict[str, Button] = {
    "yes": Button("Yes", Understood(yes=True)),
    "no": Button("No", Understood(no=True)),
    "today": Button("Today", Understood(day=DayWords(offset=0))),
    "tomorrow": Button("Tomorrow", Understood(day=DayWords(offset=1))),
    "morning": Button("Morning", Understood(slot=Slot.MORNING)),
    "afternoon": Button("Afternoon", Understood(slot=Slot.AFTERNOON)),
    "evening": Button("Evening", Understood(slot=Slot.EVENING)),
    "call_before": Button("Call before coming", Understood(note="CALL BEFORE ARRIVAL")),
    "hand_to_family": Button("Hand to family", Understood(note="HAND TO FAMILY AT HOME")),
    "fix_address": Button("Change address", Understood(want=Want.ADDRESS)),
    "pay_online": Button("Pay online", Understood(want=Want.PAY_ONLINE)),
    "return_order": Button("Return the order", Understood(want=Want.RETURN)),
    "human": Button("Talk to a person", Understood(want=Want.HUMAN)),
    "stop": Button("STOP", Understood(stop=True)),
}
