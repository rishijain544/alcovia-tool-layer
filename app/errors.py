"""Consistent tool-layer errors and response envelopes."""

from __future__ import annotations

from typing import Any

ALLOWED_ERROR_CODES = frozenset(
    {"forbidden", "not_found", "invalid_request", "needs_clarification"}
)


class ToolError(Exception):
    """A safe, expected error that can be returned to the caller."""

    def __init__(self, code: str, message: str) -> None:
        if code not in ALLOWED_ERROR_CODES:
            raise ValueError(f"Unsupported error code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message

    def response(self) -> dict[str, Any]:
        return error_response(self.code, self.message)


def ok_response(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


def error_response(code: str, message: str) -> dict[str, Any]:
    if code not in ALLOWED_ERROR_CODES:
        raise ValueError(f"Unsupported error code: {code}")
    return {"ok": False, "error": {"code": code, "message": message}}
