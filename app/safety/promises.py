"""No message of ours may offer money. The same check for templates and for people at the desk."""


class PromiseBlocked(Exception):
    """The text was not sent. `code` names the kind of promise and never quotes the text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def find_promise(text: str) -> str | None:
    """A short code for the first forbidden offer in the finished text, else None."""
    raise NotImplementedError


def guard(text: str) -> None:
    """Raise PromiseBlocked for an offer. Our own fixed refusals may name what they refuse."""
    code = find_promise(text)
    if code is not None:
        raise PromiseBlocked(code)
