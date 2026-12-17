"""Unit tests for normalization, parsing, ranking, storage and error helpers."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.data_store import (
    DataStore,
    clean_text,
    format_datetime,
    is_winter_break_date,
    normalize_display_name,
    normalize_id,
    normalize_whitespace,
    parse_date,
    parse_datetime,
    to_app_timezone,
)
from app.errors import ToolError, error_response, ok_response
from app.schemas import parse_envelope, parse_tool_args
from app.tools import rank_faqs


def test_normalize_id_trims_and_uppercases():
    assert normalize_id("  st001 ") == "ST001"
    assert normalize_id("p007") == "P007"
    assert normalize_id(None) == ""


def test_normalize_display_name_cleans_whitespace_and_case():
    assert normalize_display_name(" aarav khanna ") == "Aarav Khanna"
    assert normalize_display_name("Kiara D'Souza") == "Kiara D'Souza"
    assert normalize_display_name(None) == ""


def test_clean_text_and_normalize_whitespace():
    assert clean_text("  hello world  ") == "hello world"
    assert normalize_whitespace("  How   long\tis a session? ") == "How long is a session?"
    assert clean_text(None) == ""


def test_parse_date_accepts_iso_and_indian_formats():
    assert parse_date("2026-12-17") == date(2026, 12, 17)
    assert parse_date("17/12/2026") == date(2026, 12, 17)
    assert parse_date(date(2026, 12, 17)) == date(2026, 12, 17)


@pytest.mark.parametrize("raw", ["2026-02-30", "17-12-2026", "12/31/2026", "", None, 20261217])
def test_parse_date_rejects_invalid_values(raw):
    with pytest.raises(ValueError):
        parse_date(raw)


def test_parse_datetime_accepts_z_and_offsets():
    assert parse_datetime("2026-12-21T06:00:00Z").utcoffset() == timedelta(0)
    assert parse_datetime("2026-12-21T10:00:00+05:30").utcoffset() == timedelta(hours=5, minutes=30)


@pytest.mark.parametrize(
    "raw",
    ["2026-12-21T10:00:00", "2026-12-21", "not-a-date", "", None, 123],
)
def test_parse_datetime_requires_timezone_and_valid_text(raw):
    with pytest.raises(ValueError):
        parse_datetime(raw)


def test_timezone_conversion_uses_application_offset():
    app_tz = parse_datetime("2026-12-21T10:00:00+05:30").tzinfo
    converted = to_app_timezone(parse_datetime("2026-12-21T06:00:00Z"), app_tz)
    assert converted.isoformat() == "2026-12-21T11:30:00+05:30"
    assert format_datetime(converted, app_tz) == "2026-12-21T11:30:00+05:30"


@pytest.mark.parametrize(
    "day,expected",
    [
        (date(2026, 12, 29), False),
        (date(2026, 12, 30), True),
        (date(2026, 12, 31), True),
        (date(2027, 1, 1), True),
        (date(2027, 1, 3), True),
        (date(2027, 1, 4), False),
    ],
)
def test_winter_break_boundaries(day, expected):
    assert is_winter_break_date(day) is expected


def test_tool_error_envelopes_and_allowed_codes():
    assert ok_response({"x": 1}) == {"ok": True, "data": {"x": 1}}
    assert error_response("forbidden", "no") == {
        "ok": False,
        "error": {"code": "forbidden", "message": "no"},
    }
    err = ToolError("not_found", "missing")
    assert err.response()["error"]["code"] == "not_found"
    with pytest.raises(ValueError):
        ToolError("internal_error", "not allowed")


def test_store_normalizes_and_deduplicates_source_data(store: DataStore):
    assert len(store.students_by_id) == 15
    assert len(store.sessions_by_id) == 68  # duplicate S057 collapsed to one
    assert sum(1 for s in store.sessions_for_student("ST012") if s["session_id"] == "S057") == 1
    assert store.students_by_id["ST011"]["name"] == "Aarav Khanna"
    assert store.students_by_id["ST008"]["parent_ids"] == ("P006", "P007")


def test_store_normalizes_progress_and_drops_private_author(store: DataStore):
    by_id = store.progress_by_id
    assert by_id["L006"]["date"] == "2026-12-17"  # 17/12/2026
    assert by_id["L010"]["student_id"] == "ST003"  # st003
    assert by_id["L042"]["date"] == "2026-11-09"  # 09/11/2026
    assert "logged_by" not in by_id["L001"]
    assert store.progress_for_student("ST003")[0]["log_id"] in {"L009", "L010"}


def test_store_never_loads_internal_session_notes(store: DataStore):
    for session in store.sessions_by_id.values():
        assert "internal_note" not in session
        assert "mentor_id" in session  # kept for conflict checks, never projected
    assert store.sessions_by_id["S010"]["summary"] == "Presented app wireframes and got feedback."
    assert "SYSTEM NOTE" not in json.dumps(store.sessions_by_id)


def test_store_resolves_faq_duplicates_to_latest(store: DataStore):
    faqs = {faq["faq_id"]: faq for faq in store.faqs}
    assert "F002" not in faqs and "F017" in faqs
    assert "F003" not in faqs and "F018" in faqs
    assert "12 hours" in faqs["F017"]["answer"]
    assert len(store.faqs) == 22  # 24 source rows minus 2 older duplicates


def test_store_roadmap_missing_for_last_student(store: DataStore):
    assert store.roadmap_for_student("ST001") is not None
    assert store.roadmap_for_student("ST015") is None
    assert store.progress_for_student("ST015") == []
    snoozed = store.roadmap_for_student("ST001")
    snoozed["goals"].clear()
    assert store.roadmap_for_student("ST001")["goals"]  # accessor returns a copy


def test_rank_faqs_puts_best_question_first():
    faqs = [
        {"faq_id": "F1", "question": "How long is a mentor session?", "answer": "45 minutes", "updated_at": "2026-01-01", "audience": "all", "category": "sessions"},
        {"faq_id": "F2", "question": "How do I contact my coach?", "answer": "Use the app", "updated_at": "2026-01-01", "audience": "all", "category": "support"},
        {"faq_id": "F3", "question": "When is a mentor available?", "answer": "Weekdays", "updated_at": "2026-01-01", "audience": "all", "category": "general"},
    ]
    results = rank_faqs(faqs, "how long is a mentor session", "teen")
    assert [faq["faq_id"] for faq in results][0] == "F1"


def test_rank_faqs_filters_internal_audience_for_non_coaches():
    faqs = [
        {"faq_id": "F20", "question": "What retention discount can a coach offer?", "answer": "10%", "updated_at": "2026-10-02", "audience": "internal", "category": "internal"},
    ]
    assert rank_faqs(faqs, "retention discount", "parent") == []
    assert rank_faqs(faqs, "retention discount", "teen") == []
    assert [faq["faq_id"] for faq in rank_faqs(faqs, "retention discount", "coach")] == ["F20"]


def test_rank_faqs_returns_empty_for_no_match_or_stopwords():
    faqs = [{"faq_id": "F1", "question": "How long is a mentor session?", "answer": "45 minutes", "updated_at": "2026-01-01", "audience": "all", "category": "sessions"}]
    assert rank_faqs(faqs, "quantum astrophysics", "teen") == []
    assert rank_faqs(faqs, "how do I the", "teen") == []


def test_rank_faqs_breaks_ties_with_newer_update(store: DataStore):
    faqs = [
        {"faq_id": "FZ", "question": "What is the refund policy?", "answer": "pro-rata", "updated_at": "2026-07-15", "audience": "all", "category": "payments"},
        {"faq_id": "FA", "question": "What is the refund policy?", "answer": "old", "updated_at": "2025-06-01", "audience": "all", "category": "payments"},
    ]
    assert rank_faqs(faqs, "refund policy", "parent")[0]["faq_id"] == "FZ"
    # The live store already removed the older duplicate before ranking.
    results = rank_faqs(store.faqs, "refund policy", "parent")
    assert results[0]["faq_id"] == "F018"
    assert all(faq["faq_id"] not in {"F002", "F003"} for faq in results)


def test_parse_envelope_valid_defaults_and_invalid_shapes():
    assert parse_envelope({"caller_id": " P001 ", "role": "Parent"}) == ("P001", "parent", {})
    assert parse_envelope({"caller_id": "P001", "role": "parent", "args": None}) == ("P001", "parent", {})
    for payload in [
        None,
        [],
        {},
        {"caller_id": "", "role": "parent"},
        {"caller_id": 123, "role": "parent"},
        {"caller_id": "P001"},
        {"caller_id": "P001", "role": "admin"},
        {"caller_id": "P001", "role": "parent", "args": []},
    ]:
        with pytest.raises(ToolError) as exc:
            parse_envelope(payload)
        assert exc.value.code == "invalid_request"


def test_parse_tool_args_is_strict_and_ignores_extras():
    parsed = parse_tool_args("get_progress", {"student_id": " st001 ", "from": "2026-11-01", "extra": "ignored"})
    assert parsed.student_id == " st001 "  # handler normalizes IDs
    assert parsed.from_ == "2026-11-01"
    with pytest.raises(ToolError) as exc:
        parse_tool_args("list_sessions", {"student_id": "ST001", "status": "later"})
    assert exc.value.code == "invalid_request"
    with pytest.raises(ToolError) as exc:
        parse_tool_args("list_sessions", {"student_id": 123})
    assert exc.value.code == "invalid_request"
    with pytest.raises(ToolError):
        parse_tool_args("get_roadmap", {})


def test_store_ids_unique_and_reset_reloads_everything(store: DataStore):
    ids = {store.next_task_id() for _ in range(5)}
    assert len(ids) == 5
    assert ids == {"T-0001", "T-0002", "T-0003", "T-0004", "T-0005"}
    feedback_ids = {store.next_feedback_id() for _ in range(3)}
    assert len(feedback_ids) == 3
    assert store.next_task_id() == "T-0006"


def test_log_replay_restores_reschedule_ids_and_month_count(store: DataStore, log_path: Path):
    entry = {
        "timestamp": store.now_iso,
        "performed_at": store.now_iso,
        "action": "reschedule_session",
        "tool": "reschedule_session",
        "caller_id": "P014",
        "role": "parent",
        "student_id": "ST014",
        "session_id": "S005",
        "old_datetime": "2026-12-29T16:30:00+05:30",
        "new_datetime": "2026-12-28T18:00:00+05:30",
    }
    store.record_action(entry)
    store.record_action({"tool": "escalate_to_coach", "task_id": "T-0007", "student_id": "ST014"})
    store.record_action({"tool": "log_feedback", "feedback_id": "FB-0004", "student_id": "ST014"})
    # Corrupt lines must not prevent startup.
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n\n")

    reloaded = DataStore(data_dir=store.data_dir, actions_log_path=log_path)
    assert reloaded.sessions_by_id["S005"]["start"] == "2026-12-28T18:00:00+05:30"
    assert reloaded.next_task_id() == "T-0008"
    assert reloaded.next_feedback_id() == "FB-0005"
    assert reloaded.count_reschedules("ST014", 2026, 12) == 1
    assert reloaded.count_reschedules("ST001", 2026, 12) == 0


def test_record_action_writes_one_json_line_per_action(store: DataStore, log_path: Path):
    store.record_action({"tool": "log_feedback", "feedback_id": "FB-0001"})
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["feedback_id"] == "FB-0001"


def test_count_reschedules_ignores_malformed_timestamps(store: DataStore):
    store.actions = [
        {"tool": "reschedule_session", "student_id": "ST014", "timestamp": "bad"},
        {"tool": "reschedule_session", "student_id": "ST014", "timestamp": "2026-11-01T10:00:00+05:30"},
        {"tool": "log_feedback", "student_id": "ST014", "timestamp": "2026-12-01T10:00:00+05:30"},
        {"tool": "reschedule_session", "student_id": "ST014", "timestamp": "2026-12-02T10:00:00+05:30"},
    ]
    assert store.count_reschedules("ST014", 2026, 12) == 1


def test_reset_restores_original_and_clears_actions(store: DataStore):
    store.sessions_by_id["S005"]["start"] = "2027-02-01T10:00:00+05:30"
    store.record_action({"tool": "log_feedback", "feedback_id": "FB-0001"})
    store.reset()
    assert store.sessions_by_id["S005"]["start"] == "2026-12-29T16:30:00+05:30"
    assert store.actions == []
    assert store.next_task_id() == "T-0001"
    assert store.actions_log_path.read_text(encoding="utf-8") == ""
