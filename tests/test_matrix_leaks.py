"""T12 with made-up people, so that it can run anywhere and leave numbers behind.

`python -m tools.tasks leak-test` does the same in more processes, and with the private files
when they are on this machine. Here the search is also shown a planted secret first.
"""

import io
from collections.abc import Callable

import pytest
from sqlalchemy.engine import URL

import fake_tms.app
from tests.eval_world import captured_logs
from tools import leak_test


@pytest.mark.parametrize("person", range(4), ids=["en", "hi-Latn", "hi", "ta"])
async def test_t12_nothing_personal_leaves(
    database: URL,
    person: int,
    monkeypatch: pytest.MonkeyPatch,
    record_property: Callable[[str, object], None],
) -> None:
    leak_test.check_the_search()
    monkeypatch.setattr(fake_tms.app, "SERVICEABLE", fake_tms.app.SERVICEABLE)  # put back later
    people = list(enumerate(leak_test.made_up_people()))
    secrets = leak_test._all_secrets(private=False)
    logs: io.StringIO
    with captured_logs() as logs:
        result = await leak_test._part(database, [people[person]], secrets)
    written = logs.getvalue()
    in_logs = secrets.found_in(written)
    keys = sum(key in written for key in leak_test.AI_KEYS.values())
    leaks = sum(result["hits"].values()) + in_logs.total() + keys
    record_property("leaks", leaks)
    record_property("model_requests", sum(result["requests"].values()))
    record_property("searched_columns", result["columns"])
    record_property("searched_log_lines", written.count("\n"))
    assert result["hits"] == {}
    assert in_logs.total() == keys == 0
    assert len(result["requests"]) == 2, "both providers were asked, or this proves nothing"
    assert result["columns"] > 50
    assert written.count("\n") > 50
