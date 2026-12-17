"""Tests for the five read-only tools and their privacy projections."""

from __future__ import annotations

import pytest


def test_list_students_parent_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "list_students")
    assert call("list_students", **sample["request"]) == sample["response"]


def test_list_students_teen_sees_only_self(call):
    response = call("list_students", "ST003", "teen", {})
    assert response["ok"] is True
    assert [s["student_id"] for s in response["data"]["students"]] == ["ST003"]
    assert list(response["data"]["students"][0]) == [
        "student_id", "name", "grade", "coach_id", "status"
    ]


def test_list_students_parent_sees_multiple_children_sorted(call):
    response = call("list_students", "P004", "parent", {})
    assert response["ok"] is True
    assert [s["student_id"] for s in response["data"]["students"]] == ["ST005", "ST006"]


def test_list_students_coach_sees_assigned_students_sorted(call):
    response = call("list_students", "C01", "coach", {})
    assert response["ok"] is True
    assert [s["student_id"] for s in response["data"]["students"]] == [
        "ST001", "ST002", "ST005", "ST008", "ST012"
    ]


def test_list_students_name_filter_is_case_insensitive_partial(call):
    response = call("list_students", "C01", "coach", {"name": "ISH"})
    assert response["ok"] is True
    assert [s["student_id"] for s in response["data"]["students"]] == ["ST001"]
    response = call("list_students", "P004", "parent", {"name": "sethi"})
    assert [s["student_id"] for s in response["data"]["students"]] == ["ST005", "ST006"]


def test_list_students_normalizes_whitespace_name(call):
    response = call("list_students", "P011", "parent", {"name": "  AARAV   KHANNA "})
    assert response["ok"] is True
    assert response["data"]["students"] == [
        {
            "student_id": "ST011",
            "name": "Aarav Khanna",
            "grade": 11,
            "coach_id": "C02",
            "status": "active",
        }
    ]


def test_list_students_blank_name_means_no_filter(call):
    response = call("list_students", "P004", "parent", {"name": "   "})
    assert [s["student_id"] for s in response["data"]["students"]] == ["ST005", "ST006"]


def test_list_students_no_match_returns_empty_list(call):
    response = call("list_students", "C01", "coach", {"name": "Nobody Here"})
    assert response == {"ok": True, "data": {"students": []}}


def test_list_students_never_returns_private_contact_fields(call):
    response = call("list_students", "C02", "coach", {})
    text = str(response)
    assert "phone" not in text and "email" not in text
    assert "parent_ids" not in text and "joined_on" not in text
    for student in response["data"]["students"]:
        assert set(student) == {"student_id", "name", "grade", "coach_id", "status"}


def test_get_roadmap_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "get_roadmap")
    assert call("get_roadmap", **sample["request"]) == sample["response"]


def test_get_roadmap_normalizes_lowercase_student_id(call):
    response = call("get_roadmap", " st001 ", "teen", {"student_id": "st001"})
    assert response["ok"] is True
    assert response["data"]["student_id"] == "ST001"


def test_get_roadmap_missing_roadmap_for_existing_student(call):
    response = call("get_roadmap", "P015", "parent", {"student_id": "ST015"})
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"
    assert "roadmap" in response["error"]["message"].lower()


def test_get_roadmap_nonexistent_student(call):
    response = call("get_roadmap", "P001", "parent", {"student_id": "ST999"})
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"


def test_get_roadmap_unrelated_student_forbidden(call):
    response = call("get_roadmap", "P001", "parent", {"student_id": "ST008"})
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


def test_list_sessions_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "list_sessions")
    assert call("list_sessions", **sample["request"]) == sample["response"]


def test_list_sessions_upcoming_and_past_use_application_clock(call):
    # ST002 has S006 scheduled but in the past, and S020 scheduled in the future.
    upcoming = call("list_sessions", "P002", "parent", {"student_id": "ST002", "status": "upcoming"})
    assert [s["session_id"] for s in upcoming["data"]["sessions"]] == ["S020"]
    past = call("list_sessions", "P002", "parent", {"student_id": "ST002", "status": "past"})
    assert [s["session_id"] for s in past["data"]["sessions"]] == ["S019", "S006", "S017", "S018"]
    assert past["data"]["sessions"][1]["status"] == "scheduled"


def test_list_sessions_future_cancelled_session_is_time_upcoming(call):
    # Time status is about start time; status='cancelled' remains visible to the caller.
    upcoming = call("list_sessions", "ST004", "teen", {"student_id": "ST004", "status": "upcoming"})
    rows = upcoming["data"]["sessions"]
    assert [s["session_id"] for s in rows] == ["S009", "S028"]
    assert rows[0]["status"] == "cancelled"


def test_list_sessions_omitted_returns_all_sorted_without_duplicates(call):
    response = call("list_sessions", "ST012", "teen", {"student_id": "ST012"})
    rows = response["data"]["sessions"]
    ids = [s["session_id"] for s in rows]
    assert ids == ["S058", "S059", "S057", "S060"]
    assert len(ids) == len(set(ids))
    assert [s["start"] for s in rows] == sorted(s["start"] for s in rows)


def test_list_sessions_normalizes_z_time_to_application_timezone(call):
    response = call("list_sessions", "ST007", "teen", {"student_id": "ST007", "status": "upcoming"})
    rows = response["data"]["sessions"]
    assert [s["session_id"] for s in rows] == ["S007", "S040"]
    assert rows[0]["start"] == "2026-12-21T11:30:00+05:30"


def test_list_sessions_summary_mapping_and_private_field_removal(call):
    response = call("list_sessions", "P010", "parent", {"student_id": "ST010", "status": "past"})
    rows = response["data"]["sessions"]
    private = next(s for s in rows if s["session_id"] == "S008")
    assert private["summary"] == "Reviewed progress and set tasks for next week."
    assert set(private) == {
        "session_id", "student_id", "type", "mentor_name", "start",
        "duration_min", "status", "summary",
    }
    assert "internal_note" not in str(response)
    assert "Came prepared" not in str(response)  # only in the private internal note
    another = next(s for s in rows if s["session_id"] == "S049")
    assert another["summary"] == "Discussed goals and agreed on two action items."


def test_list_sessions_empty_summary_becomes_null(call):
    response = call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "upcoming"})
    assert all(s["summary"] is None for s in response["data"]["sessions"])


def test_list_sessions_unknown_student_and_unauthorized(call):
    missing = call("list_sessions", "P001", "parent", {"student_id": "ST999"})
    assert missing["error"]["code"] == "not_found"
    forbidden = call("list_sessions", "P001", "parent", {"student_id": "ST008"})
    assert forbidden["error"]["code"] == "forbidden"


def test_list_sessions_invalid_status(call):
    response = call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": "later"})
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_list_sessions_accepts_null_status_as_omitted(call):
    response = call("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": None})
    assert response["ok"] is True
    assert [s["session_id"] for s in response["data"]["sessions"]] == [
        "S015", "S014", "S013", "S001", "S016"
    ]


def test_get_progress_sample(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "get_progress")
    assert call("get_progress", **sample["request"]) == sample["response"]


def test_get_progress_normalizes_mixed_date_formats(call):
    response = call("get_progress", "P002", "parent", {"student_id": "ST002"})
    rows = response["data"]["entries"]
    l006 = next(r for r in rows if r["log_id"] == "L006")
    assert l006["date"] == "2026-12-17"
    assert [r["date"] for r in rows] == sorted(r["date"] for r in rows)

    response = call("get_progress", "P011", "parent", {"student_id": "ST011"})
    l042 = next(r for r in response["data"]["entries"] if r["log_id"] == "L042")
    assert l042["date"] == "2026-11-09"


def test_get_progress_normalizes_lowercase_student_id_in_log(call):
    response = call("get_progress", "P003", "parent", {"student_id": "st003"})
    assert response["ok"] is True
    assert response["data"]["entries"][0]["log_id"] == "L010"
    assert all(r["student_id"] == "ST003" for r in response["data"]["entries"])


def test_get_progress_boundaries_are_inclusive(call):
    response = call(
        "get_progress", "P012", "parent",
        {"student_id": "ST012", "from": "2026-11-06", "to": "2026-12-10"},
    )
    assert [r["log_id"] for r in response["data"]["entries"]] == ["L045", "L046", "L047"]
    response = call(
        "get_progress", "P012", "parent",
        {"student_id": "ST012", "from": "2026-12-17", "to": "2026-12-17"},
    )
    assert [r["log_id"] for r in response["data"]["entries"]] == ["L048"]


def test_get_progress_open_ended_ranges(call):
    from_only = call("get_progress", "P012", "parent", {"student_id": "ST012", "from": "2026-12-10"})
    assert [r["log_id"] for r in from_only["data"]["entries"]] == ["L047", "L048"]
    to_only = call("get_progress", "P012", "parent", {"student_id": "ST012", "to": "2026-11-06"})
    assert [r["log_id"] for r in to_only["data"]["entries"]] == ["L045"]
    neither = call("get_progress", "P012", "parent", {"student_id": "ST012"})
    assert [r["log_id"] for r in neither["data"]["entries"]] == ["L045", "L046", "L047", "L048"]


def test_get_progress_accepts_dd_mm_yyyy_arguments(call):
    response = call(
        "get_progress", "P012", "parent",
        {"student_id": "ST012", "from": "06/11/2026", "to": "10/12/2026"},
    )
    assert [r["log_id"] for r in response["data"]["entries"]] == ["L045", "L046", "L047"]


@pytest.mark.parametrize(
    "args",
    [
        {"student_id": "ST012", "from": "2026-12-10", "to": "2026-12-01"},
        {"student_id": "ST012", "from": "2026-13-01"},
        {"student_id": "ST012", "to": "31/02/2026"},
        {"student_id": "ST012", "from": "12/31/2026"},
        {"student_id": "ST012", "from": ""},
    ],
)
def test_get_progress_invalid_or_inverted_dates(call, args):
    response = call("get_progress", "P012", "parent", args)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_get_progress_student_without_entries_returns_empty(call):
    response = call("get_progress", "P015", "parent", {"student_id": "ST015"})
    assert response == {"ok": True, "data": {"entries": []}}


def test_get_progress_never_exposes_logged_by(call):
    response = call("get_progress", "P001", "parent", {"student_id": "ST001"})
    assert "logged_by" not in str(response)
    for entry in response["data"]["entries"]:
        assert set(entry) == {"log_id", "student_id", "date", "text"}


def test_get_progress_unknown_and_unauthorized_student(call):
    assert call("get_progress", "P001", "parent", {"student_id": "ST999"})["error"]["code"] == "not_found"
    assert call("get_progress", "P001", "parent", {"student_id": "ST012"})["error"]["code"] == "forbidden"


def test_search_faqs_sample_first_result(call, sample_calls):
    sample = next(item for item in sample_calls if item["tool"] == "search_faqs")
    response = call("search_faqs", **sample["request"])
    assert response["ok"] is True
    assert response["data"]["results"][0] == sample["response"]["data"]["results"][0]
    assert all(f["faq_id"] not in {"F020", "F021"} for f in response["data"]["results"])


def test_search_faqs_reschedule_uses_latest_policy_faq(call):
    response = call("search_faqs", "ST004", "teen", {"query": "How do I reschedule a session?"})
    ids = [f["faq_id"] for f in response["data"]["results"]]
    assert ids[0] == "F017"
    assert "F002" not in ids
    assert "12 hours" in response["data"]["results"][0]["answer"]
    assert "3 sessions" in response["data"]["results"][0]["answer"]


def test_search_faqs_refund_uses_latest_policy_faq(call):
    response = call("search_faqs", "P001", "parent", {"query": "What is the refund policy?"})
    ids = [f["faq_id"] for f in response["data"]["results"]]
    assert ids[0] == "F018"
    assert "F003" not in ids
    assert "14 days" in response["data"]["results"][0]["answer"]


def test_search_faqs_internal_policy_only_for_coaches(call):
    for caller_id, role in [("P001", "parent"), ("ST001", "teen")]:
        response = call("search_faqs", caller_id, role, {"query": "retention discount"})
        assert response == {"ok": True, "data": {"results": []}}

    coach = call("search_faqs", "C01", "coach", {"query": "retention discount"})
    assert coach["ok"] is True
    assert coach["data"]["results"][0]["faq_id"] == "F020"

    coach = call("search_faqs", "C01", "coach", {"query": "escalation SLA"})
    assert coach["data"]["results"][0]["faq_id"] == "F021"


def test_search_faqs_no_relevant_match_returns_empty_not_guess(call):
    response = call("search_faqs", "ST001", "teen", {"query": "quantum astrophysics"})
    assert response == {"ok": True, "data": {"results": []}}


def test_search_faqs_blank_query_needs_clarification(call):
    response = call("search_faqs", "ST001", "teen", {"query": "   "})
    assert response["ok"] is False
    assert response["error"]["code"] == "needs_clarification"


def test_search_faqs_unknown_caller_forbidden(call):
    response = call("search_faqs", "P999", "parent", {"query": "mentor session"})
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


def test_search_faqs_returns_only_public_faq_fields(call):
    response = call("search_faqs", "C01", "coach", {"query": "workshops"})
    assert response["data"]["results"][0]["faq_id"] == "F009"
    for faq in response["data"]["results"]:
        assert set(faq) == {"faq_id", "question", "answer", "updated_at"}
    assert "audience" not in str(response) and "category" not in str(response)
