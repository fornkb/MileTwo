"""The only door to a model. It builds a masked copy of a message, or refuses to."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Known:
    """What we know about this customer. Used only to find it in the message and hide it."""

    name: str | None = field(default=None, repr=False)
    phone: str | None = field(default=None, repr=False)
    awb: str | None = field(default=None, repr=False)
    brand: str | None = field(default=None, repr=False)
    # line1, landmark, city, pincode: from the courier and from earlier messages.
    places: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class Projection:
    """`text` is None when the message must stay here. `reason` is then a short code."""

    text: str | None
    reason: str = "ok"


def project(text: str, known: Known) -> Projection:
    raise NotImplementedError
