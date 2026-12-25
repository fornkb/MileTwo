"""One JSON error shape. Responses never repeat what the caller sent."""

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

_MESSAGES = {
    400: ("bad_request", "The request could not be read."),
    404: ("not_found", "Not found."),
    405: ("method_not_allowed", "Method not allowed."),
    422: ("validation_error", "Some fields are missing or invalid."),
    500: ("internal_error", "Something went wrong."),
    503: ("unavailable", "This is not available right now."),
}


class ApiError(HTTPException):
    """An expected failure with a stable code and a message we wrote ourselves."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(status_code, headers=headers)
        self.code = code
        self.message = message


def error_response(
    status: int,
    code: str | None = None,
    message: str | None = None,
    *,
    headers: Mapping[str, str] | None = None,
    fields: Sequence[Mapping[str, str]] | None = None,
) -> JSONResponse:
    default_code, default_message = _MESSAGES.get(status, ("error", "The request failed."))
    error: dict[str, Any] = {"code": code or default_code, "message": message or default_message}
    if fields:
        error["fields"] = list(fields)
    return JSONResponse({"error": error}, status_code=status, headers=headers)


async def handle_http_error(_request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, ApiError):
        return error_response(exc.status_code, exc.code, exc.message, headers=exc.headers)
    if isinstance(exc, HTTPException):
        return error_response(exc.status_code, headers=exc.headers)
    raise exc


async def handle_validation_error(_request: Request, exc: Exception) -> JSONResponse:
    """FastAPI's default body echoes the input, which could contain a key or an address."""
    if not isinstance(exc, RequestValidationError):
        raise exc
    fields = [
        {"field": ".".join(str(part) for part in error["loc"]), "problem": str(error["type"])}
        for error in exc.errors()
    ]
    return error_response(422, fields=fields)
