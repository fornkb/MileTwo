"""Our own caps, the cooldown after a quota reply, and the circuit breaker."""

import pytest

from app.ai.limits import DAY, FAILURES_TO_OPEN, OPEN_SECONDS, Caps, Gate, Limits, Ticket
from app.ai.provider import Outcome
from tests.conftest import FakeClock


@pytest.fixture
def gate(fake_clock: FakeClock) -> Gate:
    return Gate(fake_clock, Caps(per_minute=50, per_day=100))


def enter(gate: Gate) -> Ticket:
    ticket = gate.enter()
    assert isinstance(ticket, Ticket)
    return ticket


def call(gate: Gate, outcome: Outcome) -> None:
    gate.leave(enter(gate), outcome)


def open_circuit(gate: Gate) -> None:
    for _ in range(FAILURES_TO_OPEN):
        call(gate, Outcome.UNAVAILABLE)
    assert gate.blocked() is Outcome.CIRCUIT_OPEN


def test_the_minute_rolls(fake_clock: FakeClock) -> None:
    gate = Gate(fake_clock, Caps(per_minute=2, per_day=100))
    call(gate, Outcome.OK)
    fake_clock.advance(30)
    call(gate, Outcome.OK)
    assert gate.enter() is Outcome.OWN_CAP
    fake_clock.advance(30)  # the first call is a minute old, the second is not
    call(gate, Outcome.OK)
    assert gate.enter() is Outcome.OWN_CAP


def test_the_day_rolls_and_failed_calls_count(fake_clock: FakeClock) -> None:
    gate = Gate(fake_clock, Caps(per_minute=10, per_day=2))
    call(gate, Outcome.BAD_REPLY)
    fake_clock.advance(DAY / 2)
    call(gate, Outcome.OK)
    assert gate.enter() is Outcome.OWN_CAP
    fake_clock.advance(DAY / 2)
    call(gate, Outcome.OK)
    assert gate.enter() is Outcome.OWN_CAP


def test_a_restart_restores_the_day_but_not_the_minute(fake_clock: FakeClock) -> None:
    limits = Limits(fake_clock, {"groq": Caps(per_minute=2, per_day=5)}, max_concurrent=1)
    limits.seed("groq", 4)
    call(limits.gate("groq"), Outcome.OK)
    assert limits.gate("groq").enter() is Outcome.OWN_CAP


def test_a_quota_reply_cools_down_for_as_long_as_it_says(gate: Gate, fake_clock: FakeClock) -> None:
    gate.leave(enter(gate), Outcome.QUOTA, 17)
    fake_clock.advance(16.9)
    assert gate.enter() is Outcome.COOLING_DOWN
    fake_clock.advance(0.2)
    enter(gate)


def test_a_shorter_cooldown_never_replaces_a_longer_one(gate: Gate, fake_clock: FakeClock) -> None:
    first, second = enter(gate), enter(gate)
    gate.leave(first, Outcome.QUOTA, 100)
    gate.leave(second, Outcome.QUOTA, 1)
    fake_clock.advance(50)
    assert gate.enter() is Outcome.COOLING_DOWN


def test_five_failures_in_a_minute_open_the_circuit(gate: Gate, fake_clock: FakeClock) -> None:
    for _ in range(FAILURES_TO_OPEN - 1):
        call(gate, Outcome.TIMEOUT)
    call(gate, Outcome.OK)  # a success in between proves little
    call(gate, Outcome.BAD_REPLY)
    assert gate.enter() is Outcome.CIRCUIT_OPEN
    fake_clock.advance(OPEN_SECONDS - 0.1)
    assert gate.enter() is Outcome.CIRCUIT_OPEN


def test_slow_failures_do_not_open_it(gate: Gate, fake_clock: FakeClock) -> None:
    for _ in range(3 * FAILURES_TO_OPEN):
        call(gate, Outcome.UNAVAILABLE)
        fake_clock.advance(20)
    enter(gate)


def test_quota_and_refusals_are_no_failures(gate: Gate, fake_clock: FakeClock) -> None:
    for _ in range(FAILURES_TO_OPEN):
        gate.leave(enter(gate), Outcome.QUOTA, 1)
        fake_clock.advance(1)
        call(gate, Outcome.REFUSED)
    enter(gate)


def test_one_probe_closes_the_circuit(gate: Gate, fake_clock: FakeClock) -> None:
    open_circuit(gate)
    fake_clock.advance(OPEN_SECONDS)
    probe = enter(gate)
    assert probe.probe
    assert gate.enter() is Outcome.CIRCUIT_OPEN  # nobody else while it is out
    gate.leave(probe, Outcome.OK)
    assert not enter(gate).probe


def test_a_failed_probe_opens_it_again(gate: Gate, fake_clock: FakeClock) -> None:
    open_circuit(gate)
    fake_clock.advance(OPEN_SECONDS)
    call(gate, Outcome.TIMEOUT)
    fake_clock.advance(OPEN_SECONDS - 0.1)
    assert gate.enter() is Outcome.CIRCUIT_OPEN
    fake_clock.advance(0.1)
    assert enter(gate).probe


def test_an_abandoned_probe_lets_the_next_one_try(gate: Gate, fake_clock: FakeClock) -> None:
    open_circuit(gate)
    fake_clock.advance(OPEN_SECONDS)
    gate.leave(enter(gate), None)
    assert enter(gate).probe


def test_an_older_call_cannot_close_the_circuit(gate: Gate) -> None:
    older = enter(gate)
    open_circuit(gate)
    gate.leave(older, Outcome.OK)
    assert gate.enter() is Outcome.CIRCUIT_OPEN
