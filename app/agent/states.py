"""Where a chat can stand, and which moves a reply may make.

A reply never moves a chat into or out of WRITING. Only storing a confirmed write enters it,
and only the end of that write leaves it (app/outbox/settle.py). RESOLVED therefore always
means that the TMS showed us the booking.
"""

from enum import StrEnum


class State(StrEnum):
    OPENED = "OPENED"  # opener sent, no reply yet
    COLLECTING = "COLLECTING"  # the customer replied, something is missing
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"  # an offer has been shown
    WRITING = "WRITING"  # a write is running or uncertain
    RESOLVED = "RESOLVED"  # the TMS accepted the outcome
    NEEDS_HUMAN = "NEEDS_HUMAN"  # waiting for the desk
    CLOSED = "CLOSED"  # ended politely, no write
    OPTED_OUT = "OPTED_OUT"  # final, nothing is ever sent again


_TALKING = frozenset(
    {State.COLLECTING, State.AWAITING_CONFIRMATION, State.NEEDS_HUMAN, State.CLOSED}
)
MOVES: dict[State, frozenset[State]] = {
    State.OPENED: _TALKING,
    State.COLLECTING: _TALKING,
    State.AWAITING_CONFIRMATION: _TALKING,
    State.WRITING: frozenset(),
    State.RESOLVED: frozenset({State.NEEDS_HUMAN}),
    State.NEEDS_HUMAN: _TALKING,
    State.CLOSED: _TALKING,  # a polite end is not final: a real request opens the chat again
    State.OPTED_OUT: frozenset(),
}


class IllegalMove(Exception):
    """A bug in our own rules. The transaction rolls back and nothing is sent."""


def check_move(before: State, after: State) -> None:
    stays = before == after and before not in (State.WRITING, State.OPTED_OUT)
    if not stays and after not in MOVES[before]:
        raise IllegalMove(f"{before} to {after}")
