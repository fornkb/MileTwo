"""A TCP proxy in front of Postgres that can be cut, and that counts what passes through."""

import asyncio
import contextlib
from types import TracebackType
from typing import Self

from sqlalchemy.engine import URL


class FlakyProxy:
    def __init__(self, target: URL) -> None:
        self._target = target
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._down = False
        self.connections = 0
        self.bytes_to_database = 0

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        return self

    async def __aexit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.cut()
        if self._server is not None:
            self._server.close()

    @property
    def url(self) -> URL:
        assert self._server is not None
        return self._target.set(port=self._server.sockets[0].getsockname()[1])

    def cut(self) -> None:
        self._down = True
        for writer in list(self._writers):
            writer.transport.abort()

    def restore(self) -> None:
        self._down = False

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        if self._down:
            writer.transport.abort()
            return
        upstream_reader, upstream = await asyncio.open_connection(
            self._target.host, self._target.port
        )
        self._writers |= {writer, upstream}
        try:
            await asyncio.gather(
                self._copy(reader, upstream, to_database=True),
                self._copy(upstream_reader, writer, to_database=False),
            )
        finally:
            self._writers -= {writer, upstream}

    async def _copy(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, to_database: bool
    ) -> None:
        with contextlib.suppress(OSError):
            while chunk := await reader.read(65536):
                if to_database:
                    self.bytes_to_database += len(chunk)
                writer.write(chunk)
                await writer.drain()
        with contextlib.suppress(OSError):
            writer.close()
