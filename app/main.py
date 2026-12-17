"""FastAPI entry point for the Alcovia tool layer."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .data_store import DataStore
from .errors import ToolError, error_response
from .schemas import parse_envelope
from .tools import execute_tool, get_tool_definitions

logger = logging.getLogger("alcovia")


def create_app(store: DataStore | None = None) -> FastAPI:
    data_store = store or DataStore()
    app = FastAPI(
        title="Alcovia Tool Layer",
        version="1.0.0",
        description=(
            "Read and action tools for the Alcovia assistant. "
            "All requests use the caller identity supplied by the logged-in app."
        ),
    )
    app.state.store = data_store

    @app.exception_handler(ToolError)
    async def handle_tool_error(_: Request, exc: ToolError) -> JSONResponse:
        return JSONResponse(status_code=200, content=exc.response())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content=error_response(
                "invalid_request", "The request format or arguments are invalid."
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "invalid_request"
        return JSONResponse(
            status_code=exc.status_code,
            content=error_response(code, str(exc.detail)),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error while serving a tool request")
        return JSONResponse(
            status_code=500,
            content=error_response(
                "invalid_request", "The request could not be completed."
            ),
        )

    @app.get("/tools")
    def list_tools() -> dict[str, Any]:
        return {"tools": get_tool_definitions()}

    @app.post("/tools/{tool_name}")
    async def call_tool(tool_name: str, request: Request) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception as exc:  # malformed JSON / empty body
            raise ToolError(
                "invalid_request", "Request body must be valid JSON."
            ) from exc
        caller_id, role, raw_args = parse_envelope(payload)
        return execute_tool(data_store, tool_name, caller_id, role, raw_args)

    @app.post("/reset")
    def reset() -> dict[str, Any]:
        data_store.reset()
        return {"ok": True, "data": {"reset": True}}

    return app


app = create_app()
