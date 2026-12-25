"""Two ways to reach the fake with its faults: in simulated time, or over a real socket.

Faults live here and not in the app, so a call can never be hit twice.
"""

import asyncio
import contextlib
import socket
from collections.abc import AsyncIterator, Generator

import httpx
import uvicorn
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fake_tms.app import FakeTms
from fake_tms.faults import NOT_HANDLED, Fault


class FakeTransport(httpx.AsyncBaseTransport):
    """For an httpx client in tests. Waiting happens on the fake's clock."""

    def __init__(self, app: FastAPI, *, latency: float = 0.0) -> None:
        self._tms: FakeTms = app.state.tms
        self._inner = httpx.ASGITransport(app)
        self._latency = latency

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        plan, clock = self._tms.faults, self._tms.clock
        call = self._tms.receive(
            request.method,
            request.url.path,
            request.url.params.get("awb"),
            request.headers.get("Idempotency-Key"),
        )
        fault = call.fault
        if fault is Fault.UNREACHABLE:
            raise httpx.ConnectError("simulated outage", request=request)
        if fault not in NOT_HANDLED:
            response = await self._inner.handle_async_request(request)
        if fault is Fault.DROP_AFTER:
            raise httpx.RemoteProtocolError("simulated drop", request=request)
        if fault is not None and (injected := plan.reply(fault)) is not None:
            status, body, headers = injected
            response = httpx.Response(status, json=body, headers=headers)

        delay = self._latency + (plan.slow_seconds if fault is Fault.SLOW else 0)
        limit = request.extensions.get("timeout", {}).get("read")
        if limit is not None and delay > limit:
            await clock.sleep(limit)
            raise httpx.ReadTimeout("simulated slow reply", request=request)
        if delay:
            await clock.sleep(delay)
        call.status = response.status_code
        return response


def _with_faults(app: FastAPI) -> ASGIApp:
    tms: FakeTms = app.state.tms

    async def faulty(scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope)
        call = tms.receive(
            request.method,
            request.url.path,
            request.query_params.get("awb"),
            request.headers.get("Idempotency-Key"),
        )
        fault = call.fault
        answer: list[Message] = []

        async def hold(message: Message) -> None:
            answer.append(message)

        if fault not in NOT_HANDLED:
            await app(scope, receive, hold)
        if fault in (Fault.DROP_AFTER, Fault.UNREACHABLE):
            # A promised body that never comes makes uvicorn close the connection.
            headers = [(b"content-length", b"1")]
            await send({"type": "http.response.start", "status": 200, "headers": headers})
            return
        if fault is not None and (injected := tms.faults.reply(fault)) is not None:
            status, body, extra = injected
            answer.clear()
            await JSONResponse(body, status, extra)(scope, receive, hold)
        if fault is Fault.SLOW:
            await asyncio.sleep(tms.faults.slow_seconds)
        call.status = answer[0]["status"]
        for message in answer:
            await send(message)

    return faulty


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None, None, None]:
        """Leave Ctrl+C to the program that hosts the fake."""
        yield


@contextlib.asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[str]:
    """Run the fake on a free local port in this event loop. Yields the base URL.

    A server cannot refuse a connection it already accepted, so here UNREACHABLE looks like
    a dropped connection.
    """
    config = uvicorn.Config(
        _with_faults(app),
        lifespan="off",
        ws="none",
        log_config=None,
        timeout_graceful_shutdown=1,  # do not wait for a slow reply nobody wants any more
    )
    server = _Server(config)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started and not task.done():  # noqa: ASYNC110 - no event to await
                await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task
