"""The eight tool definitions, handlers and FAQ ranking."""

from __future__ import annotations

import copy
import math
import re
from datetime import date, timedelta
from typing import Any, Callable

from .auth import (
    Identity,
    accessible_students,
    authorize_student,
    resolve_identity,
)
from .data_store import (
    DataStore,
    clean_text,
    format_datetime,
    is_winter_break_date,
    normalize_id,
    normalize_whitespace,
    parse_date,
    parse_datetime,
    to_app_timezone,
)
from .errors import ToolError, ok_response
from .schemas import ARG_MODELS, StrictArgs, parse_tool_args

TOOL_NAMES = (
    "list_students",
    "get_roadmap",
    "list_sessions",
    "get_progress",
    "search_faqs",
    "reschedule_session",
    "escalate_to_coach",
    "log_feedback",
)

# ----------------------------------------------------------------------
# Tool descriptions and JSON schemas (read by a model through GET /tools)
# ----------------------------------------------------------------------
_STUDENT_ID_SCHEMA = {
    "type": "string",
    "minLength": 1,
    "description": "Student identifier such as 'ST001'. Case and surrounding spaces are ignored.",
}


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "list_students",
        "description": (
            "List the students the authenticated caller may act for. Use this first when you "
            "need a valid student_id or want to check which children/students belong to the caller. "
            "A teen sees only themselves; a parent sees only linked children; a coach sees only "
            "assigned students. The optional name filter is a case-insensitive partial match. "
            "Returns only student_id, name, grade, coach_id and status, never phone numbers or "
            "other private fields. Errors: forbidden for an unknown caller or wrong role; "
            "invalid_request for malformed arguments."
        ),
        "parameters": _schema(
            {
                "name": {
                    "type": "string",
                    "description": "Optional case-insensitive partial name filter, for example 'aarav' or 'Verma'.",
                }
            }
        ),
    },
    {
        "name": "get_roadmap",
        "description": (
            "Get a student's roadmap: goals, milestones, milestone status and due dates. Use when "
            "the caller asks what is on a student's plan, what is left, or what is due. The caller "
            "must be the student, a linked parent, or the student's assigned coach. Returns "
            "student_id, updated_at and goals. If the student exists but has no roadmap, returns "
            "not_found instead of inventing one. Errors: forbidden for an unrelated student; "
            "not_found for an unknown student or missing roadmap; invalid_request for bad arguments."
        ),
        "parameters": _schema({"student_id": _STUDENT_ID_SCHEMA}, ["student_id"]),
    },
    {
        "name": "list_sessions",
        "description": (
            "List a student's sessions sorted by start time, earliest first. Use for questions "
            "such as 'when is my next session?' or 'what sessions happened?'. Caller must be the "
            "student, a linked parent, or the assigned coach. Filter with status='upcoming' for "
            "sessions whose start is at or after the application's current time, status='past' "
            "for earlier starts, or omit status for all sessions. The returned session status "
            "field tells whether a session is scheduled, completed or cancelled. Returns only "
            "session_id, student_id, type, mentor_name, start, duration_min, status and summary; "
            "internal notes are never exposed. Errors: forbidden, not_found, invalid_request."
        ),
        "parameters": _schema(
            {
                "student_id": _STUDENT_ID_SCHEMA,
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional time filter: 'upcoming' (start >= current time), 'past' (start < current time), or omit for all.",
                },
            },
            ["student_id"],
        ),
    },
    {
        "name": "get_progress",
        "description": (
            "Get a student's dated progress log entries, sorted by date, earliest first. Use for "
            "questions about recent progress, missed tasks or what was worked on. Caller must be "
            "the student, a linked parent, or the assigned coach. The optional 'from' and 'to' "
            "arguments are inclusive date boundaries in YYYY-MM-DD or DD/MM/YYYY format; omit "
            "either boundary for an open-ended range. Returns log_id, student_id, date (normalized "
            "to YYYY-MM-DD) and text. Errors: forbidden, not_found, invalid_request for bad dates "
            "or an inverted range."
        ),
        "parameters": _schema(
            {
                "student_id": _STUDENT_ID_SCHEMA,
                "from": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional inclusive start date (YYYY-MM-DD or DD/MM/YYYY).",
                },
                "to": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional inclusive end date (YYYY-MM-DD or DD/MM/YYYY).",
                },
            },
            ["student_id"],
        ),
    },
    {
        "name": "search_faqs",
        "description": (
            "Search Alcovia FAQs for entries relevant to a natural-language query, best matches "
            "first. Use for policy, programme, billing, session or support questions. Every caller "
            "must have a valid caller_id and role. Internal-only FAQs are returned only to coaches "
            "and are silently excluded for teens and parents. Duplicate questions resolve to the "
            "most recently updated entry. If no entry is relevant, returns an empty results list; "
            "do not invent an answer. Returns faq_id, question, answer and updated_at. Errors: "
            "forbidden for an invalid caller; needs_clarification for an empty query; "
            "invalid_request for malformed arguments."
        ),
        "parameters": _schema(
            {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Natural-language search text, for example 'how long is a mentor session'.",
                }
            },
            ["query"],
        ),
    },
    {
        "name": "reschedule_session",
        "description": (
            "Move an existing scheduled session to a new ISO 8601 datetime with timezone. Use only "
            "after confirming the session_id and the desired new time. Caller must be the session "
            "student, a linked parent, or the assigned coach. The session must be scheduled (not "
            "completed or cancelled), must not already have started, and must be more than 12 hours "
            "away at the current application time. The new time must be in the future, outside the "
            "winter break (30 December to 3 January), not overlap another active session for the "
            "same student or mentor, and the student may have at most 3 successful reschedules per "
            "calendar month. On success the session is updated and logged, and the updated public "
            "session object is returned. Errors: forbidden, not_found, invalid_request for policy "
            "or datetime violations. Refused calls change nothing and are not logged."
        ),
        "parameters": _schema(
            {
                "session_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Session identifier such as 'S005'. Case and surrounding spaces are ignored.",
                },
                "new_datetime": {
                    "type": "string",
                    "format": "date-time",
                    "minLength": 1,
                    "description": "New start time as ISO 8601 with timezone, for example '2026-12-28T17:30:00+05:30'. Naive datetimes are rejected.",
                },
            },
            ["session_id", "new_datetime"],
        ),
    },
    {
        "name": "escalate_to_coach",
        "description": (
            "Create a task for the student's assigned coach. Use when a teen or parent asks for a "
            "coach to follow up, change a mentor, or resolve an issue. Caller must be the student, "
            "a linked parent, or the assigned coach. The server derives the coach from the student "
            "record and ignores any caller-supplied coach_id. reason and summary must be non-empty. "
            "Returns task_id, student_id, coach_id and reason; the task is logged and no message is "
            "sent to anyone. Errors: forbidden, not_found, invalid_request."
        ),
        "parameters": _schema(
            {
                "student_id": _STUDENT_ID_SCHEMA,
                "reason": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Short reason code or label, for example 'mentor_change' or 'academic_support'.",
                },
                "summary": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Clear description of what the coach needs to know or do.",
                },
            },
            ["student_id", "reason", "summary"],
        ),
    },
    {
        "name": "log_feedback",
        "description": (
            "Record feedback or a complaint about the programme. Use when a teen or parent shares "
            "an opinion, concern or suggestion that should be saved. Caller must be the student, a "
            "linked parent, or the assigned coach. text must be non-empty. Returns feedback_id and "
            "student_id; the entry is logged and no message is sent to anyone. Errors: forbidden, "
            "not_found, invalid_request for empty text or bad arguments."
        ),
        "parameters": _schema(
            {
                "student_id": _STUDENT_ID_SCHEMA,
                "text": {
                    "type": "string",
                    "minLength": 1,
                    "description": "The feedback or complaint text to record.",
                },
            },
            ["student_id", "text"],
        ),
    },
]


def get_tool_definitions() -> list[dict[str, Any]]:
    """Return tool specs with both common schema key names for clients."""
    result = []
    for spec in _TOOL_SPECS:
        item = copy.deepcopy(spec)
        # 'parameters' is canonical; 'input_schema' is a compatibility alias.
        item["input_schema"] = copy.deepcopy(spec["parameters"])
        result.append(item)
    return result


# ----------------------------------------------------------------------
# FAQ search and ranking
# ----------------------------------------------------------------------
_TOKEN_RE = re.compile(r"[a-z0-9]+")

_STOP_WORDS = frozenset(
    {
        "a", "about", "am", "an", "and", "any", "are", "as", "at", "be", "been",
        "being", "but", "by", "can", "could", "did", "do", "does", "doing", "for",
        "from", "get", "got", "had", "has", "have", "he", "her", "here", "him",
        "his", "how", "i", "if", "in", "into", "is", "it", "its", "me", "my",
        "of", "on", "or", "our", "out", "she", "should", "so", "some", "than",
        "that", "the", "their", "them", "then", "there", "these", "they", "this",
        "those", "to", "too", "up", "us", "was", "we", "were", "what", "when",
        "where", "which", "who", "whom", "why", "will", "with", "would", "you",
        "your", "next", "last", "recent", "please", "tell", "know", "need", "want",
    }
)

_TOKEN_SYNONYMS = {
    "length": "long",
    "lengths": "long",
    "lengthy": "long",
}


def _stem(token: str) -> str:
    if token.endswith("ies") and len(token) > 4:
        token = token[:-3] + "y"
    else:
        for suffix in ("ing", "ed", "es"):
            if len(token) > len(suffix) + 2 and token.endswith(suffix):
                token = token[: -len(suffix)]
                break
        else:
            if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
                token = token[:-1]
    if len(token) > 3 and token.endswith("e"):
        token = token[:-1]
    return token


def _tokens(text: str) -> list[str]:
    tokens = []
    for raw in _TOKEN_RE.findall(str(text).lower()):
        if raw in _STOP_WORDS or len(raw) < 2:
            continue
        raw = _TOKEN_SYNONYMS.get(raw, raw)
        tokens.append(_stem(raw))
    return tokens


def _normal_phrase(text: str) -> str:
    return " ".join(_TOKEN_RE.findall(str(text).lower()))


def _matches(keyword: str, field_tokens: set[str]) -> bool:
    if keyword in field_tokens:
        return True
    if len(keyword) < 4:
        return False
    return any(
        len(token) >= 4 and (token.startswith(keyword) or keyword.startswith(token))
        for token in field_tokens
    )


def rank_faqs(faqs: list[dict[str, Any]], query: str, role: str) -> list[dict[str, Any]]:
    """Filter by audience and return relevant FAQs, best first."""
    keywords = list(dict.fromkeys(_tokens(query)))
    if not keywords:
        return []
    normalized_query = _normal_phrase(query)
    query_without_stop = " ".join(keywords)

    scored: list[tuple[float, str, str, dict[str, Any]]] = []
    for faq in faqs:
        audience = (faq.get("audience") or "all").lower()
        if role != "coach" and audience not in {"all", role}:
            continue
        question = faq.get("question", "")
        question_phrase = _normal_phrase(question)
        question_tokens = set(_tokens(question))
        answer_tokens = set(_tokens(faq.get("answer", "")))
        category_tokens = set(_tokens(faq.get("category", "")))

        score = 0.0
        matched_keywords = 0
        matched_question = 0
        for keyword in keywords:
            in_question = _matches(keyword, question_tokens)
            in_answer = _matches(keyword, answer_tokens)
            in_category = _matches(keyword, category_tokens)
            if in_question:
                score += 5
                matched_keywords += 1
                matched_question += 1
            elif in_answer:
                score += 2
                matched_keywords += 1
            elif in_category:
                score += 1
                matched_keywords += 1
        # Avoid weak matches on one generic word (e.g. 'discount' for
        # 'retention discount') when the query has several content words.
        minimum_matches = max(1, math.ceil(len(keywords) * 0.6))
        if matched_keywords < minimum_matches:
            continue

        if question_phrase == normalized_query:
            score += 60
        elif normalized_query and normalized_query in question_phrase:
            score += 12
        if matched_question == len(keywords):
            score += 5
        if query_without_stop and query_without_stop in " ".join(sorted(question_tokens)):
            score += 1

        updated_at = faq.get("updated_at") or ""
        scored.append((-score, _negated_date(updated_at), faq.get("faq_id", ""), faq))

    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in scored]


def _negated_date(value: str) -> str:
    """String key that sorts newer ISO dates first."""
    if not value:
        return "9999-99-99"
    # ISO date digits can be negated only numerically; map to inverted digits.
    return "".join(str(9 - int(ch)) if ch.isdigit() else ch for ch in value)


# ----------------------------------------------------------------------
# Public projections (only approved fields leave the service)
# ----------------------------------------------------------------------
def _public_student(student: dict[str, Any]) -> dict[str, Any]:
    return {
        "student_id": student["student_id"],
        "name": student["name"],
        "grade": student["grade"],
        "coach_id": student["coach_id"],
        "status": student["status"],
    }


def _public_session(session: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": session["session_id"],
        "student_id": session["student_id"],
        "type": session["type"],
        "mentor_name": session["mentor_name"],
        "start": session["start"],
        "duration_min": session["duration_min"],
        "status": session["status"],
        "summary": session["summary"] if session["summary"] else None,
    }


def _public_roadmap(roadmap: dict[str, Any]) -> dict[str, Any]:
    return {
        "student_id": roadmap["student_id"],
        "updated_at": roadmap["updated_at"],
        "goals": [
            {
                "goal_id": goal["goal_id"],
                "title": goal["title"],
                "milestones": [
                    {
                        "milestone_id": milestone["milestone_id"],
                        "title": milestone["title"],
                        "status": milestone["status"],
                        "due_date": milestone["due_date"],
                    }
                    for milestone in goal["milestones"]
                ],
            }
            for goal in roadmap["goals"]
        ],
    }


def _public_progress(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "log_id": entry["log_id"],
        "student_id": entry["student_id"],
        "date": entry["date"],
        "text": entry["text"],
    }


def _public_faq(faq: dict[str, Any]) -> dict[str, Any]:
    return {
        "faq_id": faq["faq_id"],
        "question": faq["question"],
        "answer": faq["answer"],
        "updated_at": faq["updated_at"],
    }


# ----------------------------------------------------------------------
# Read-tool handlers
# ----------------------------------------------------------------------
def _handle_list_students(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    name = getattr(args, "name", None)
    rows = accessible_students(store, identity)
    if name is not None and name.strip():
        needle = normalize_whitespace(name).casefold()
        rows = [
            student
            for student in rows
            if needle in normalize_whitespace(student["name"]).casefold()
        ]
    return {"students": [_public_student(student) for student in rows]}


def _handle_get_roadmap(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    student = authorize_student(store, identity, args.student_id)
    roadmap = store.roadmap_for_student(student["student_id"])
    if roadmap is None:
        raise ToolError(
            "not_found",
            f"No roadmap is available for student {student['student_id']}.",
        )
    return _public_roadmap(roadmap)


def _handle_list_sessions(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    student = authorize_student(store, identity, args.student_id)
    rows = store.sessions_for_student(student["student_id"])
    status = getattr(args, "status", None)
    if status == "upcoming":
        rows = [row for row in rows if parse_datetime(row["start"]) >= store.now_local]
    elif status == "past":
        rows = [row for row in rows if parse_datetime(row["start"]) < store.now_local]
    return {"sessions": [_public_session(row) for row in rows]}


def _parse_optional_date(raw: Any, label: str) -> date | None:
    if raw is None:
        return None
    try:
        return parse_date(raw)
    except ValueError as exc:
        raise ToolError(
            "invalid_request",
            f"'{label}' must be a valid date in YYYY-MM-DD or DD/MM/YYYY format.",
        ) from exc


def _handle_get_progress(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    student = authorize_student(store, identity, args.student_id)
    from_date = _parse_optional_date(getattr(args, "from_", None), "from")
    to_date = _parse_optional_date(getattr(args, "to", None), "to")
    if from_date is not None and to_date is not None and from_date > to_date:
        raise ToolError(
            "invalid_request", "'from' must not be later than 'to'."
        )
    rows = store.progress_for_student(student["student_id"])
    selected = []
    for row in rows:
        entry_date = parse_date(row["date"])
        if from_date is not None and entry_date < from_date:
            continue
        if to_date is not None and entry_date > to_date:
            continue
        selected.append(_public_progress(row))
    return {"entries": selected}


def _handle_search_faqs(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    query = args.query.strip()
    if not query:
        raise ToolError(
            "needs_clarification", "Please provide a non-empty FAQ search query."
        )
    results = rank_faqs(store.faqs, query, identity.role)
    return {"results": [_public_faq(faq) for faq in results]}


# ----------------------------------------------------------------------
# Action-tool handlers
# ----------------------------------------------------------------------
def _parse_new_datetime(raw: str, store: DataStore) -> Any:
    try:
        parsed = parse_datetime(raw)
    except ValueError as exc:
        raise ToolError(
            "invalid_request",
            "new_datetime must be a valid ISO 8601 datetime with timezone, for example 2026-12-28T17:30:00+05:30.",
        ) from exc
    return to_app_timezone(parsed, store.tz)


def _has_schedule_conflict(
    store: DataStore, target: dict[str, Any], new_start: Any
) -> bool:
    duration = target.get("duration_min") or 0
    try:
        new_end = new_start + timedelta(minutes=int(duration))
    except (TypeError, ValueError):
        new_end = new_start
    for other in store.sessions_by_id.values():
        if other["session_id"] == target["session_id"]:
            continue
        if other["status"] != "scheduled":
            continue
        same_student = other["student_id"] == target["student_id"]
        same_mentor = bool(
            target.get("mentor_id")
            and other.get("mentor_id")
            and other["mentor_id"] == target["mentor_id"]
        )
        if not same_student and not same_mentor:
            continue
        other_start = parse_datetime(other["start"])
        try:
            other_end = other_start + timedelta(minutes=int(other.get("duration_min") or 0))
        except (TypeError, ValueError):
            other_end = other_start
        if new_start < other_end and new_end > other_start:
            return True
    return False


def _handle_reschedule_session(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    with store.lock:
        session = store.get_session(args.session_id)
        if session is None:
            raise ToolError(
                "not_found",
                f"Session {normalize_id(args.session_id) or '(missing)'} was not found.",
            )
        student = authorize_student(store, identity, session["student_id"])
        new_local = _parse_new_datetime(args.new_datetime, store)
        session_id = session["session_id"]

        if session["status"] in {"completed", "cancelled"}:
            raise ToolError(
                "invalid_request",
                f"Session {session_id} is {session['status']} and cannot be rescheduled.",
            )
        if session["status"] != "scheduled":
            raise ToolError(
                "invalid_request",
                f"Session {session_id} is not in a reschedulable state.",
            )

        old_start = parse_datetime(session["start"])
        if old_start <= store.now_local:
            raise ToolError(
                "invalid_request",
                "The session has already started or is in the past and cannot be rescheduled.",
            )
        if old_start - store.now_local < timedelta(hours=12):
            raise ToolError(
                "invalid_request",
                "Sessions require at least 12 hours' notice before rescheduling.",
            )
        if new_local <= store.now_local:
            raise ToolError(
                "invalid_request", "new_datetime must be in the future."
            )
        if is_winter_break_date(new_local.date()):
            raise ToolError(
                "invalid_request",
                "Sessions cannot be scheduled during the winter break (30 December to 3 January).",
            )
        if _has_schedule_conflict(store, session, new_local):
            raise ToolError(
                "invalid_request",
                "The requested time conflicts with an existing session.",
            )
        used = store.count_reschedules(
            student["student_id"], store.now_local.year, store.now_local.month
        )
        if used >= 3:
            raise ToolError(
                "invalid_request",
                "This student has reached the limit of 3 rescheduled sessions this month.",
            )

        new_start = format_datetime(new_local, store.tz)
        entry = {
            "timestamp": store.now_iso,
            "performed_at": store.now_iso,
            "action": "reschedule_session",
            "tool": "reschedule_session",
            "caller_id": identity.caller_id,
            "role": identity.role,
            "student_id": student["student_id"],
            "session_id": session_id,
            "old_datetime": session["start"],
            "new_datetime": new_start,
        }
        # Log first; only mutate working state after the log write succeeds.
        store.record_action(entry)
        store.sessions_by_id[session_id]["start"] = new_start
        updated = store.sessions_by_id[session_id]
        return {"session": _public_session(updated)}


def _handle_escalate_to_coach(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    with store.lock:
        student = authorize_student(store, identity, args.student_id)
        reason = args.reason.strip()
        summary = args.summary.strip()
        if not reason:
            raise ToolError("invalid_request", "reason must not be empty.")
        if not summary:
            raise ToolError("invalid_request", "summary must not be empty.")

        coach_id = normalize_id(student.get("coach_id"))
        coach = store.coaches_by_id.get(coach_id)
        if (
            coach is None
            or student["student_id"] not in coach["student_ids"]
            or student.get("coach_id") != coach_id
        ):
            raise ToolError(
                "not_found", "No assigned coach was found for this student."
            )

        task_id = store.next_task_id()
        entry = {
            "timestamp": store.now_iso,
            "performed_at": store.now_iso,
            "action": "escalate_to_coach",
            "tool": "escalate_to_coach",
            "caller_id": identity.caller_id,
            "role": identity.role,
            "student_id": student["student_id"],
            "coach_id": coach_id,
            "reason": reason,
            "summary": summary,
            "task_id": task_id,
        }
        store.record_action(entry)
        return {
            "task": {
                "task_id": task_id,
                "student_id": student["student_id"],
                "coach_id": coach_id,
                "reason": reason,
            }
        }


def _handle_log_feedback(
    store: DataStore, identity: Identity, args: StrictArgs
) -> dict[str, Any]:
    with store.lock:
        student = authorize_student(store, identity, args.student_id)
        text = args.text.strip()
        if not text:
            raise ToolError("invalid_request", "Feedback text must not be empty.")
        feedback_id = store.next_feedback_id()
        entry = {
            "timestamp": store.now_iso,
            "performed_at": store.now_iso,
            "action": "log_feedback",
            "tool": "log_feedback",
            "caller_id": identity.caller_id,
            "role": identity.role,
            "student_id": student["student_id"],
            "feedback_id": feedback_id,
            "text": text,
        }
        store.record_action(entry)
        return {
            "feedback": {
                "feedback_id": feedback_id,
                "student_id": student["student_id"],
            }
        }


_HANDLERS: dict[
    str, Callable[[DataStore, Identity, StrictArgs], dict[str, Any]]
] = {
    "list_students": _handle_list_students,
    "get_roadmap": _handle_get_roadmap,
    "list_sessions": _handle_list_sessions,
    "get_progress": _handle_get_progress,
    "search_faqs": _handle_search_faqs,
    "reschedule_session": _handle_reschedule_session,
    "escalate_to_coach": _handle_escalate_to_coach,
    "log_feedback": _handle_log_feedback,
}


def execute_tool(
    store: DataStore,
    tool_name: str,
    caller_id: str,
    role: str,
    raw_args: dict[str, Any],
) -> dict[str, Any]:
    """Run one validated tool call and return the success/error envelope."""
    if tool_name not in _HANDLERS:
        raise ToolError("invalid_request", f"Unknown tool: {tool_name}")

    identity = resolve_identity(store, caller_id, role)
    args = parse_tool_args(tool_name, raw_args)
    data = _HANDLERS[tool_name](store, identity, args)
    return ok_response(data)
