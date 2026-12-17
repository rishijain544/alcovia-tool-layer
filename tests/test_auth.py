"""Unit tests for centralized identity validation and authorization."""

from __future__ import annotations

import pytest

from app.auth import (
    Identity,
    accessible_students,
    authorize_student,
    can_access_student,
    resolve_identity,
)
from app.data_store import DataStore
from app.errors import ToolError


def test_resolve_identity_accepts_valid_role_ids(store: DataStore):
    assert resolve_identity(store, "ST001", "teen") == Identity("ST001", "teen")
    assert resolve_identity(store, "P001", "parent") == Identity("P001", "parent")
    assert resolve_identity(store, "C01", "coach") == Identity("C01", "coach")


def test_resolve_identity_normalizes_case_and_whitespace(store: DataStore):
    assert resolve_identity(store, "  p007 ", " Parent ") == Identity("P007", "parent")


@pytest.mark.parametrize(
    "caller_id,role",
    [
        ("ST999", "teen"),
        ("P999", "parent"),
        ("C99", "coach"),
        ("P001", "teen"),
        ("ST001", "parent"),
        ("ST001", "coach"),
        ("P001", "coach"),
        ("C01", "parent"),
        ("", "parent"),
    ],
)
def test_unknown_or_mismatched_identity_is_forbidden(store: DataStore, caller_id, role):
    with pytest.raises(ToolError) as exc:
        resolve_identity(store, caller_id, role)
    assert exc.value.code == "forbidden" or exc.value.code == "invalid_request"


def test_invalid_role_is_invalid_request(store: DataStore):
    with pytest.raises(ToolError) as exc:
        resolve_identity(store, "P001", "admin")
    assert exc.value.code == "invalid_request"


def test_teen_accesses_only_self(store: DataStore):
    teen = Identity("ST001", "teen")
    assert [s["student_id"] for s in accessible_students(store, teen)] == ["ST001"]
    assert can_access_student(store, teen, "ST001")
    assert not can_access_student(store, teen, "ST002")


def test_parent_accesses_only_linked_children(store: DataStore):
    parent = Identity("P004", "parent")
    assert [s["student_id"] for s in accessible_students(store, parent)] == ["ST005", "ST006"]
    assert can_access_student(store, parent, "ST005")
    assert can_access_student(store, parent, "ST006")
    assert not can_access_student(store, parent, "ST001")


def test_both_parents_of_st008_can_access_st008(store: DataStore):
    for parent_id in ("P006", "P007"):
        identity = Identity(parent_id, "parent")
        assert [s["student_id"] for s in accessible_students(store, identity)] == ["ST008"]


def test_coach_accesses_only_assigned_students(store: DataStore):
    coach = Identity("C01", "coach")
    expected = ["ST001", "ST002", "ST005", "ST008", "ST012"]
    assert [s["student_id"] for s in accessible_students(store, coach)] == expected
    assert can_access_student(store, coach, "ST008")
    assert not can_access_student(store, coach, "ST003")


def test_cross_family_and_unassigned_access_denied(store: DataStore):
    assert not can_access_student(store, Identity("P001", "parent"), "ST008")
    assert not can_access_student(store, Identity("ST001", "teen"), "ST008")
    assert not can_access_student(store, Identity("C02", "coach"), "ST001")
    assert not can_access_student(store, Identity("C01", "coach"), "ST999")
    assert not can_access_student(store, Identity("P001", "parent"), "ST999")


def test_authorize_student_distinguishes_missing_from_forbidden(store: DataStore):
    with pytest.raises(ToolError) as exc:
        authorize_student(store, Identity("P001", "parent"), "ST999")
    assert exc.value.code == "not_found"

    with pytest.raises(ToolError) as exc:
        authorize_student(store, Identity("P001", "parent"), "ST008")
    assert exc.value.code == "forbidden"


def test_authorize_student_normalizes_lowercase_id(store: DataStore):
    student = authorize_student(store, Identity("P001", "parent"), " st001 ")
    assert student["student_id"] == "ST001"


def test_incomplete_relationship_on_either_side_is_not_enough(store: DataStore):
    store.parents_by_id["P001"]["student_ids"] = ()
    assert not can_access_student(store, Identity("P001", "parent"), "ST001")
    store.coaches_by_id["C01"]["student_ids"] = ()
    assert not can_access_student(store, Identity("C01", "coach"), "ST001")
