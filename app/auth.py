"""Central identity resolution and student authorization.

All tools and actions use this module. Caller IDs are checked against the
matching role collection first, then every student relationship is checked
against both sides of the supplied dataset.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .data_store import DataStore, normalize_id
from .errors import ToolError

VALID_ROLES = ("teen", "parent", "coach")


@dataclass(frozen=True)
class Identity:
    caller_id: str
    role: str


def resolve_identity(store: DataStore, caller_id: str, role: str) -> Identity:
    """Validate that caller_id exists in the collection for the given role."""
    normalized_id = normalize_id(caller_id)
    normalized_role = (role or "").strip().lower()
    if not normalized_id or not normalized_role:
        raise ToolError("invalid_request", "caller_id and role are required.")

    if normalized_role == "teen":
        exists = normalized_id in store.students_by_id
    elif normalized_role == "parent":
        exists = normalized_id in store.parents_by_id
    elif normalized_role == "coach":
        exists = normalized_id in store.coaches_by_id
    else:
        raise ToolError(
            "invalid_request", "role must be one of: teen, parent, coach."
        )

    if not exists:
        raise ToolError(
            "forbidden",
            "The caller identity is not valid for the supplied role.",
        )
    return Identity(caller_id=normalized_id, role=normalized_role)


def can_access_student(store: DataStore, identity: Identity, student_id: str) -> bool:
    """Return True only when both dataset sides confirm the relationship."""
    sid = normalize_id(student_id)
    student = store.students_by_id.get(sid)
    if student is None:
        return False
    if identity.role == "teen":
        return identity.caller_id == sid
    if identity.role == "parent":
        parent = store.parents_by_id.get(identity.caller_id)
        if parent is None:
            return False
        return identity.caller_id in student["parent_ids"] and sid in parent["student_ids"]
    if identity.role == "coach":
        coach = store.coaches_by_id.get(identity.caller_id)
        if coach is None:
            return False
        return student["coach_id"] == identity.caller_id and sid in coach["student_ids"]
    return False


def accessible_students(store: DataStore, identity: Identity) -> list[dict[str, Any]]:
    """Return public student records the caller is allowed to act for."""
    result = []
    for sid in sorted(store.students_by_id):
        if can_access_student(store, identity, sid):
            result.append(store.students_by_id[sid])
    return result


def authorize_student(
    store: DataStore, identity: Identity, student_id: Any
) -> dict[str, Any]:
    """Return the student record, or raise not_found / forbidden.

    Existence is checked before relationship access. Unknown IDs return
    not_found; existing but unrelated IDs return forbidden without data.
    """
    sid = normalize_id(student_id)
    student = store.students_by_id.get(sid)
    if student is None:
        raise ToolError("not_found", f"Student {sid or '(missing)'} was not found.")
    if not can_access_student(store, identity, sid):
        raise ToolError(
            "forbidden", "You are not allowed to access this student's data."
        )
    return student
