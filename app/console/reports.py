"""The latest test report, if somebody ran the harness and kept its result.

Nothing is made up here. Without a file, or with one we cannot read, the desk says so.
"""

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.logs import log_event

logger = logging.getLogger(__name__)

LATEST_REPORT = Path(__file__).resolve().parents[2] / "results" / "latest.json"
_MAX_BYTES = 1_000_000

Code = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.\-]{1,64}$")]
Count = Annotated[int, Field(ge=0)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Tally(_Strict):
    total: Count
    passed: Count

    @model_validator(mode="after")
    def _not_more_than_all(self) -> Self:
        if self.passed > self.total:
            raise ValueError("more passed than ran")
        return self


class Group(Tally):
    name: Code


class Run(Tally):
    by_language: list[Group]
    by_outcome: list[Group]


class Report(_Strict):
    generated_at: AwareDatetime
    revision: Code
    source: Literal["synthetic", "eval"]
    rules: Run | None  # AI off
    ai: Run | None  # rules first, AI for what they leave open


class TestReport(BaseModel):
    __test__ = False  # the name is not a pytest class

    available: bool
    reason: str | None = None
    report: Report | None = None


async def latest_report(path: Path = LATEST_REPORT) -> TestReport:
    raw = await asyncio.to_thread(_read, path)
    if raw is None:
        return TestReport(available=False, reason="No test report yet.")
    try:
        if len(raw) > _MAX_BYTES:
            raise ValueError("too large")
        return TestReport(available=True, report=Report.model_validate_json(raw))
    except ValueError as error:  # pydantic's ValidationError is one
        log_event(logger, logging.WARNING, "test_report_bad", error_type=type(error).__name__)
        return TestReport(available=False, reason="The test report could not be read.")


def _read(path: Path) -> bytes | None:
    try:
        with path.open("rb") as file:
            return file.read(_MAX_BYTES + 1)
    except OSError:
        return None
