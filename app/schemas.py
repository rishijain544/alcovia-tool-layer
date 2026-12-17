"""Request parsing and strict per-tool argument schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .errors import ToolError


class StrictArgs(BaseModel):
    """Base model: reject wrong types and ignore unknown extra arguments."""

    model_config = ConfigDict(strict=True, extra="ignore", populate_by_name=True)


class ListStudentsArgs(StrictArgs):
    name: str | None = None


class GetRoadmapArgs(StrictArgs):
    student_id: str


class ListSessionsArgs(StrictArgs):
    student_id: str
    status: Literal["upcoming", "past"] | None = None


class GetProgressArgs(StrictArgs):
    student_id: str
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None


class SearchFaqsArgs(StrictArgs):
    query: str


class RescheduleSessionArgs(StrictArgs):
    session_id: str
    new_datetime: str


class EscalateToCoachArgs(StrictArgs):
    student_id: str
    reason: str
    summary: str


class LogFeedbackArgs(StrictArgs):
    student_id: str
    text: str


ARG_MODELS: dict[str, type[StrictArgs]] = {
    "list_students": ListStudentsArgs,
    "get_roadmap": GetRoadmapArgs,
    "list_sessions": ListSessionsArgs,
    "get_progress": GetProgressArgs,
    "search_faqs": SearchFaqsArgs,
    "reschedule_session": RescheduleSessionArgs,
    "escalate_to_coach": EscalateToCoachArgs,
    "log_feedback": LogFeedbackArgs,
}


def parse_envelope(payload: Any) -> tuple[str, str, dict[str, Any]]:
    """Validate the top-level request body without leaking raw errors."""
    if not isinstance(payload, dict):
        raise ToolError("invalid_request", "Request body must be a JSON object.")

    caller_id = payload.get("caller_id")
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id must be a non-empty string.")

    role = payload.get("role")
    if not isinstance(role, str) or not role.strip():
        raise ToolError("invalid_request", "role must be one of: teen, parent, coach.")
    normalized_role = role.strip().lower()
    if normalized_role not in {"teen", "parent", "coach"}:
        raise ToolError("invalid_request", "role must be one of: teen, parent, coach.")

    raw_args = payload.get("args", {})
    if raw_args is None:
        raw_args = {}
    if not isinstance(raw_args, dict):
        raise ToolError("invalid_request", "args must be a JSON object.")

    return caller_id.strip(), normalized_role, raw_args


def parse_tool_args(tool_name: str, raw_args: dict[str, Any]) -> StrictArgs:
    """Validate tool arguments and convert Pydantic failures to ToolError."""
    model = ARG_MODELS[tool_name]
    try:
        return model.model_validate(raw_args)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ())) or "args"
        message = first.get("msg", "Invalid value.")
        raise ToolError(
            "invalid_request",
            f"Invalid arguments for {tool_name}: {location}: {message}",
        ) from exc
