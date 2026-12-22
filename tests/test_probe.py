"""The probe CLI against the fake TMS. The fake reproduces what the sandbox was seen doing."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from app.clock import ist_date
from app.tms.budget import RollingBudget
from fake_tms.app import create_fake_tms
from tests.conftest import FakeClock
from tools import probe
from tools.probe import EXPERIMENTS, Json, Probe, ProbeClient, ProbeStopped, State


async def skip_sleep(_seconds: float) -> None:
    return None


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tools.probe.asyncio.sleep", skip_sleep)


@pytest.fixture
async def http(fake_clock: FakeClock) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(create_fake_tms(fake_clock, calls_per_minute=None))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:1") as client:
        yield client


def client_for(
    http: httpx.AsyncClient, clock: FakeClock, path: Path, *, writes: bool = True
) -> ProbeClient:
    async def sleep(seconds: float) -> None:
        clock.advance(seconds)

    budget = RollingBudget(now=clock.monotonic, sleep=sleep)
    return ProbeClient(http, State(path), budget, allow_writes=writes)


@pytest.fixture
async def running(http: httpx.AsyncClient, fake_clock: FakeClock, tmp_path: Path) -> Probe:
    client = client_for(http, fake_clock, tmp_path / "state.json")
    await client.create_tenant()
    return Probe(client, ist_date(fake_clock.now()))


async def observe(running: Probe, name: str) -> Json:
    return await EXPERIMENTS[name](running)


async def test_every_experiment_runs_and_masks_its_output(running: Probe, tmp_path: Path) -> None:
    report = {name: await observe(running, name) for name in EXPERIMENTS}
    text = json.dumps(report)
    key = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))["key"]
    for private in (key, "0000000000", "Synthetic Road", "Probe Person", "Seed 1", "999001"):
        assert private not in text


async def test_fake_matches_the_sandbox_findings(running: Probe) -> None:
    same_key = await observe(running, "E2")
    assert same_key["bodies_equal"]
    assert same_key["after"]["timeline"] == ["DELIVERY_FAILED", "REATTEMPT_SCHEDULED"]

    changed_body = await observe(running, "E3")
    assert changed_body["changed_body_same_key"]["status"] == 200
    assert changed_body["after"]["next_attempt"]["slot"] == "morning"

    second_key = await observe(running, "E4")
    assert second_key["after_second"]["timeline"].count("REATTEMPT_SCHEDULED") == 2
    assert second_key["after_second"]["next_attempt"]["slot"] == "evening"

    address = await observe(running, "E6")
    assert address["after"]["ndr_status"] == ["open"]
    returned = await observe(running, "E8")
    assert returned["reattempt_after_rto"]["status"] == 200
    opted_out = await observe(running, "E9")
    assert {reply["status"] for reply in opted_out["other_writes_after_opt_out"].values()} == {409}
    notes = await observe(running, "E14")
    assert notes["300_characters"]["characters_kept"] == 200
    phones = await observe(running, "E16")
    assert (phones["with_phone"], phones["distinct_phone_digests"]) == (4, 1)


async def test_writes_need_the_explicit_flag(
    http: httpx.AsyncClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    client = client_for(http, fake_clock, tmp_path / "state.json", writes=False)
    with pytest.raises(ProbeStopped):
        await client.create_tenant()
    with pytest.raises(ProbeStopped):
        await client.post("/v1/sandbox/ndr", {})
    assert client.samples == []


async def test_probe_stays_inside_the_budget_including_retries(
    running: Probe, fake_clock: FakeClock
) -> None:
    started = fake_clock.monotonic()
    for _ in range(80):
        await running.client.get("/v1/pincodes/999001")
    assert fake_clock.monotonic() - started >= 2 * 60


async def test_429_retry_after_is_honoured(fake_clock: FakeClock, tmp_path: Path) -> None:
    """E11, simulated locally. The fake allows 5 calls a minute, so the sixth is rejected."""
    transport = httpx.ASGITransport(create_fake_tms(fake_clock, calls_per_minute=5))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:1") as http:
        client = client_for(http, fake_clock, tmp_path / "state.json")
        await client.create_tenant()
        replies = [await client.get("/v1/pincodes/999001") for _ in range(6)]
    assert [reply.status for reply in replies] == [200] * 6
    assert [reply.attempts for reply in replies] == [1, 1, 1, 1, 1, 2]
    assert [sample[1] for sample in client.samples].count("429") == 1


async def test_retries_reuse_the_same_idempotency_key(
    fake_clock: FakeClock, tmp_path: Path
) -> None:
    keys: list[str] = []

    def flaky(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["Idempotency-Key"])
        if len(keys) == 1:
            raise httpx.ReadTimeout("lost response")
        return httpx.Response(500 if len(keys) == 2 else 200, json={})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(flaky), base_url="http://127.0.0.1:1"
    ) as http:
        reply = await client_for(http, fake_clock, tmp_path / "s.json").post("/v1/x", {})
    assert (reply.status, reply.attempts) == (200, 3)
    assert len(set(keys)) == 1


def test_command_line_refuses_other_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMS_BASE_URL", "https://example.com")
    with pytest.raises(ValueError, match="permitted origin"):
        probe.main(["E1"])
