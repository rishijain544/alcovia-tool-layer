"""Tests for state-changing tools, policy rules and failure atomicity."""

from __future__ import annotations

import json

import pytest


def test_reschedule_session_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "reschedule_session")
    assert call("reschedule_session", **sample["request"]) == sample["response"]


def test_reschedule_is_visible_in_later_list_sessions(call, store):
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert response["ok"] is True
    listed = call("list_sessions", "P014", "parent", {"student_id": "ST014", "status": "upcoming"})
    by_id = {row["session_id"]: row for row in listed["data"]["sessions"]}
    assert by_id["S005"]["start"] == "2026-12-28T17:30:00+05:30"
    assert store.sessions_by_id["S005"]["start"] == "2026-12-28T17:30:00+05:30"


def test_reschedule_lowercase_session_id_and_caller_id(call):
    response = call(
        "reschedule_session", " p014 ", " PARENT ",
        {"session_id": " s005 ", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert response["ok"] is True
    assert response["data"]["session"]["session_id"] == "S005"


def test_reschedule_logs_success(call, store, log_path):
    call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["tool"] == entry["action"] == "reschedule_session"
    assert entry["student_id"] == "ST014"
    assert entry["session_id"] == "S005"
    assert entry["old_datetime"] == "2026-12-29T16:30:00+05:30"
    assert entry["new_datetime"] == "2026-12-28T17:30:00+05:30"
    assert entry["performed_at"] == store.now_iso
    assert store.actions[0]["session_id"] == "S005"


@pytest.mark.parametrize(
    "caller_id,role,session_id",
    [
        ("P010", "parent", "S008"),  # completed
        ("P005", "parent", "S009"),  # cancelled
        ("P002", "parent", "S006"),  # scheduled but already in the past
        ("P008", "parent", "S007"),  # starts in 1.5 hours: insufficient notice
    ],
)
def test_reschedule_rejects_non_reschedulable_sessions(call, store, caller_id, role, session_id):
    response = call(
        "reschedule_session", caller_id, role,
        {"session_id": session_id, "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert store.actions == []
    assert store.actions_log_path.read_text(encoding="utf-8") == ""


def test_reschedule_rejects_new_datetime_in_past(call, store):
    before = store.get_session("S005")
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-20T17:30:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert store.get_session("S005") == before


@pytest.mark.parametrize(
    "raw",
    [
        "2026-12-28T17:30:00",
        "not-a-date",
        "2026-12-28T17:30:00+99:99",
        "2026-12-28",
        "",
    ],
)
def test_reschedule_rejects_invalid_datetime_or_timezone(call, store, raw):
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": raw},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert store.actions == []


def test_reschedule_normalizes_utc_input_to_application_timezone(call):
    # 12:00Z is 17:30 IST on 28 December.
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T12:00:00Z"},
    )
    assert response["ok"] is True
    assert response["data"]["session"]["start"] == "2026-12-28T17:30:00+05:30"


@pytest.mark.parametrize(
    "raw",
    [
        "2026-12-30T10:00:00+05:30",
        "2026-12-31T10:00:00+05:30",
        "2027-01-01T10:00:00+05:30",
        "2027-01-03T18:30:00+05:30",
    ],
)
def test_reschedule_rejects_winter_break(call, store, raw):
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": raw},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert "winter break" in response["error"]["message"].lower()
    assert store.get_session("S005")["start"] == "2026-12-29T16:30:00+05:30"
    assert store.actions == []


def test_reschedule_allows_day_after_winter_break(call):
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2027-01-04T17:30:00+05:30"},
    )
    assert response["ok"] is True
    assert response["data"]["session"]["start"] == "2027-01-04T17:30:00+05:30"


def test_reschedule_rejects_same_student_conflict(call, store):
    # S067 is ST014's session on 26 December 18:00-18:45.
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-26T18:15:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert "conflict" in response["error"]["message"].lower()
    assert store.actions == []


def test_reschedule_rejects_same_mentor_conflict(call, store):
    # S020 (mentor M04) is 28 December 17:00-17:45; S068 also has mentor M04.
    response = call(
        "reschedule_session", "P015", "parent",
        {"session_id": "S068", "new_datetime": "2026-12-28T17:15:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert "conflict" in response["error"]["message"].lower()
    assert store.actions == []


def test_reschedule_allows_adjacent_non_overlapping_session(call):
    # S067 ends at 18:45 on 26 December, so starting S005 at 18:45 is allowed.
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-26T18:45:00+05:30"},
    )
    assert response["ok"] is True
    assert response["data"]["session"]["start"] == "2026-12-26T18:45:00+05:30"


def test_reschedule_monthly_limit_is_three_successful_actions(call, store):
    for new_time in (
        "2026-12-28T17:30:00+05:30",
        "2026-12-28T18:00:00+05:30",
        "2026-12-28T18:30:00+05:30",
    ):
        response = call(
            "reschedule_session", "P014", "parent",
            {"session_id": "S005", "new_datetime": new_time},
        )
        assert response["ok"] is True
    assert store.count_reschedules("ST014", 2026, 12) == 3
    assert len(store.actions) == 3

    blocked = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T19:00:00+05:30"},
    )
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "invalid_request"
    assert len(store.actions) == 3
    assert store.get_session("S005")["start"] == "2026-12-28T18:30:00+05:30"


@pytest.mark.parametrize(
    "caller_id,role",
    [
        ("P001", "parent"),
        ("ST001", "teen"),
        ("C01", "coach"),  # S005 belongs to ST014, assigned to C02
    ],
)
def test_reschedule_unauthorized_caller_forbidden(call, store, caller_id, role):
    response = call(
        "reschedule_session", caller_id, role,
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"
    assert store.get_session("S005")["start"] == "2026-12-29T16:30:00+05:30"
    assert store.actions == []


def test_reschedule_nonexistent_session_not_found(call):
    response = call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S999", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"


def test_escalate_to_coach_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "escalate_to_coach")
    assert call("escalate_to_coach", **sample["request"]) == sample["response"]


def test_escalate_derives_coach_and_ignores_supplied_coach_id(call, store):
    response = call(
        "escalate_to_coach", "P012", "parent",
        {
            "student_id": "ST012",
            "reason": "mentor_change",
            "summary": "Please change the mentor.",
            "coach_id": "C03",  # injected and must be ignored
        },
    )
    assert response["ok"] is True
    assert response["data"]["task"]["coach_id"] == "C01"
    assert store.actions[-1]["coach_id"] == "C01"


def test_escalate_generates_unique_task_ids_and_logs(call, store, log_path):
    first = call(
        "escalate_to_coach", "P012", "parent",
        {"student_id": "ST012", "reason": "mentor_change", "summary": "First issue."},
    )
    second = call(
        "escalate_to_coach", "P001", "parent",
        {"student_id": "ST001", "reason": "academic_support", "summary": "Second issue."},
    )
    assert first["data"]["task"]["task_id"] == "T-0001"
    assert second["data"]["task"]["task_id"] == "T-0002"
    assert first["data"]["task"]["task_id"] != second["data"]["task"]["task_id"]
    assert len(store.actions) == 2
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["task_id"] for line in lines] == ["T-0001", "T-0002"]


def test_escalate_coach_can_open_task_for_assigned_student(call):
    response = call(
        "escalate_to_coach", "C02", "coach",
        {"student_id": "st011", "reason": "attendance", "summary": "Check attendance."},
    )
    assert response["ok"] is True
    assert response["data"]["task"] == {
        "task_id": "T-0001",
        "student_id": "ST011",
        "coach_id": "C02",
        "reason": "attendance",
    }


def test_escalate_missing_assigned_coach_is_not_found(call, store):
    store.students_by_id["ST009"]["coach_id"] = "C99"
    response = call(
        "escalate_to_coach", "P009", "parent",
        {"student_id": "ST009", "reason": "mentor_change", "summary": "Need help."},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"
    assert store.actions == []


@pytest.mark.parametrize(
    "caller_id,role,student_id,expected",
    [
        ("P001", "parent", "ST009", "forbidden"),
        ("ST001", "teen", "ST009", "forbidden"),
        ("C01", "coach", "ST009", "forbidden"),
        ("P009", "parent", "ST999", "not_found"),
    ],
)
def test_escalate_checks_access(call, store, caller_id, role, student_id, expected):
    response = call(
        "escalate_to_coach", caller_id, role,
        {"student_id": student_id, "reason": "mentor_change", "summary": "Please help."},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == expected
    assert store.actions == []


@pytest.mark.parametrize(
    "args",
    [
        {"student_id": "ST009", "reason": "  ", "summary": "Valid summary."},
        {"student_id": "ST009", "reason": "mentor_change", "summary": "   "},
    ],
)
def test_escalate_rejects_blank_reason_or_summary(call, store, args):
    response = call("escalate_to_coach", "P009", "parent", args)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert store.actions == []


def test_log_feedback_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "log_feedback")
    assert call("log_feedback", **sample["request"]) == sample["response"]


def test_log_feedback_unique_ids_and_log(call, store, log_path):
    first = call(
        "log_feedback", "ST010", "teen",
        {"student_id": "ST010", "text": "First piece of feedback."},
    )
    second = call(
        "log_feedback", "P010", "parent",
        {"student_id": "ST010", "text": "Second piece of feedback."},
    )
    assert first["data"]["feedback"] == {"feedback_id": "FB-0001", "student_id": "ST010"}
    assert second["data"]["feedback"] == {"feedback_id": "FB-0002", "student_id": "ST010"}
    assert len(store.actions) == 2
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["feedback_id"] for line in lines] == ["FB-0001", "FB-0002"]


@pytest.mark.parametrize("text", ["", "   ", "\n\t "])
def test_log_feedback_rejects_empty_text_without_logging(call, store, log_path, text):
    response = call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": text})
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"
    assert store.actions == []
    assert log_path.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    "caller_id,role,student_id,expected",
    [
        ("P001", "parent", "ST010", "forbidden"),
        ("ST001", "teen", "ST010", "forbidden"),
        ("C01", "coach", "ST010", "forbidden"),
        ("P010", "parent", "ST999", "not_found"),
    ],
)
def test_log_feedback_checks_access(call, store, caller_id, role, student_id, expected):
    response = call(
        "log_feedback", caller_id, role,
        {"student_id": student_id, "text": "Some feedback."},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == expected
    assert store.actions == []


def test_coach_can_log_feedback_for_assigned_student(call):
    response = call(
        "log_feedback", "C01", "coach",
        {"student_id": "ST008", "text": "Good progress this week."},
    )
    assert response["ok"] is True
    assert response["data"]["feedback"]["student_id"] == "ST008"


def test_failed_action_does_not_change_state_or_write_log(call, store, log_path):
    before_sessions = {
        sid: session["start"] for sid, session in store.sessions_by_id.items()
    }
    call(
        "reschedule_session", "P001", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-31T17:30:00+05:30"},
    )
    call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "  "})
    call(
        "escalate_to_coach", "P009", "parent",
        {"student_id": "ST009", "reason": "x", "summary": " "},
    )
    assert {sid: s["start"] for sid, s in store.sessions_by_id.items()} == before_sessions
    assert store.actions == []
    assert log_path.read_text(encoding="utf-8") == ""
