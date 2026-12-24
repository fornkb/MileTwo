"""Find the parts of an address in one message, by local rules. Nothing here leaves the app."""

from dataclasses import dataclass, field
from typing import Literal

from app.language.types import AddressParts

type Asked = Literal["house", "landmark", "pincode", "all"]
"""What our last question asked for. "SBI Bank" is a landmark only after we asked for one."""


@dataclass(frozen=True, slots=True)
class Found:
    """`rest` is the message without the address, so that "Sunday Market" is no day."""

    parts: AddressParts | None
    rest: str = field(repr=False)


def find_address(text: str, *, asked: Asked | None = None) -> Found:
    raise NotImplementedError
