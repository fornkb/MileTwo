"""An ordered feed of what happened, for any way of updating a screen.

Every visible change stores an event in its own transaction. A reader keeps a cursor and asks
what came after it. Event ids alone are not safe for that: they are given out before the
commit, so id 8 can appear after a reader already saw id 9. We therefore order by transaction
number and hold back everything that is not older than all running transactions. Nothing is
skipped, and the same cursor always gives the same next rows.

Take the cursor first and read the screen's data afterwards. A change in between is then
delivered once more, which is harmless, instead of being lost.
"""

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import ColumnElement, Row, literal_column, select, tuple_
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.models import Event

MAX_CHANGES = 200
_HORIZON = "(pg_snapshot_xmin(pg_current_snapshot())::text)::bigint"
_CURSOR = re.compile(r"(\d{1,18})\.(\d{1,18})", re.ASCII)


class BadCursor(ValueError):
    pass


@dataclass(frozen=True, slots=True, order=True)
class Cursor:
    tx: int
    id: int

    def __str__(self) -> str:
        return f"{self.tx}.{self.id}"

    @classmethod
    def parse(cls, raw: str) -> "Cursor":
        found = _CURSOR.fullmatch(raw)
        if found is None:
            raise BadCursor
        return cls(int(found[1]), int(found[2]))


@dataclass(frozen=True, slots=True)
class Changes:
    events: list[Row[Any]]
    cursor: Cursor  # ask again with this one
    more: bool


async def current_cursor(connection: AsyncConnection) -> Cursor:
    horizon = await connection.scalar(select(literal_column(_HORIZON)))
    return Cursor(int(horizon or 0), 0)


async def changes_after(
    connection: AsyncConnection,
    cursor: Cursor,
    where: ColumnElement[bool],
    *,
    limit: int = MAX_CHANGES,
) -> Changes:
    """`where` holds the scope, for example visible(scope, Event.tenant_id).

    Raises BadCursor for one that lies ahead of this database, for example after it was restored
    from a copy. Nothing would ever come after it, and the reader would wait for ever.
    """
    if cursor.tx > (await current_cursor(connection)).tx:
        raise BadCursor
    rows = list(
        await connection.execute(
            select(Event)
            .where(
                where,
                Event.tx < literal_column(_HORIZON),
                tuple_(Event.tx, Event.id) > (cursor.tx, cursor.id),
            )
            .order_by(Event.tx, Event.id)
            .limit(limit + 1)
        )
    )
    more, rows = len(rows) > limit, rows[:limit]
    return Changes(rows, Cursor(rows[-1].tx, rows[-1].id) if rows else cursor, more)
