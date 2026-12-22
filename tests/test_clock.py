from datetime import UTC, date, datetime

import pytest

from app.clock import SystemClock, ist_date, to_ist


def test_ist_date_changes_at_ist_midnight() -> None:
    assert ist_date(datetime(2026, 12, 22, 18, 29, 59, tzinfo=UTC)) == date(2026, 12, 22)
    assert ist_date(datetime(2026, 12, 22, 18, 30, tzinfo=UTC)) == date(2026, 12, 23)


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        to_ist(datetime(2026, 12, 22))


def test_system_clock_is_aware() -> None:
    assert SystemClock().now().utcoffset() is not None
