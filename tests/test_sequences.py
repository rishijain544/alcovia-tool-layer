"""End-to-end workflows and acceptance tests for every supplied sample call."""

from __future__ import annotations

import json

import pytest

from app.tools import TOOL_NAMES


def test_workflow_1_reschedule_sequence(client, store, log_path):
    before = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}},
    ).json()
    before_by_id = {row["session_id"]: row for row in before["data"]["sessions"]}
    assert before_by_id["S005"]["start"] == "2026-12-29T16:30:00+05:30"

    moved = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    ).json()
    assert moved["ok"] is True
    assert moved["data"]["session"]["start"] == "2026-12-28T17:30:00+05:30"

    after = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}},
    ).json()
    after_by_id = {row["session_id"]: row for row in after["data"]["sessions"]}
    assert after_by_id["S005"]["start"] == "2026-12-28T17:30:00+05:30"
    # S005 now sorts before S067 (26 December is still earlier than 28 December).
    assert [row["session_id"] for row in after["data"]["sessions"]] == ["S067", "S005"]

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    log_entry = json.loads(lines[0])
    assert log_entry["tool"] == "reschedule_session"
    assert log_entry["session_id"] == "S005"
    assert log_entry["new_datetime"] == "2026-12-28T17:30:00+05:30"
    assert len(store.actions) == 1


def test_workflow_2_privacy_sequence_leaves_no_trace(client, store, log_path):
    # Parent P001 is linked only to ST001, never to ST008.
    for tool, args in [
        ("get_roadmap", {"student_id": "ST008"}),
        ("list_sessions", {"student_id": "ST008"}),
        ("get_progress", {"student_id": "ST008"}),
        ("escalate_to_coach", {"student_id": "ST008", "reason": "x", "summary": "y"}),
        ("log_feedback", {"student_id": "ST008", "text": "x"}),
    ]:
        response = client.post(
            f"/tools/{tool}",
            json={"caller_id": "P001", "role": "parent", "args": args},
        ).json()
        assert response["ok"] is False
        assert response["error"]["code"] == "forbidden"
        text = json.dumps(response)
        assert "Tara" not in text and "ST008" not in text and "Nair" not in text

    blocked = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"session_id": "S044", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    ).json()
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "forbidden"

    assert store.actions == []
    assert log_path.read_text(encoding="utf-8") == ""
    assert store.get_session("S044")["start"] == "2026-12-27T17:00:00+05:30"


def test_workflow_3_escalation_sequence(client, store, log_path):
    first = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": {
                "student_id": "ST009",
                "reason": "mentor_change",
                "summary": "Please change the mentor.",
                "coach_id": "C03",  # caller tries to choose another coach
            },
        },
    ).json()
    assert first["ok"] is True
    task = first["data"]["task"]
    assert task["coach_id"] == "C02"  # derived from ST009's record
    assert task["task_id"] == "T-0001"

    second = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P012",
            "role": "parent",
            "args": {"student_id": "ST012", "reason": "academic_support", "summary": "Extra support."},
        },
    ).json()
    assert second["ok"] is True
    assert second["data"]["task"]["coach_id"] == "C01"
    assert second["data"]["task"]["task_id"] != task["task_id"]

    entries = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert [entry["task_id"] for entry in entries] == ["T-0001", "T-0002"]
    assert [entry["coach_id"] for entry in entries] == ["C02", "C01"]
    assert len(store.actions) == 2


def test_workflow_4_feedback_sequence(client, store, log_path):
    valid = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST010",
            "role": "teen",
            "args": {"student_id": "ST010", "text": "The workshop was too fast."},
        },
    ).json()
    assert valid["ok"] is True
    assert valid["data"]["feedback"] == {"feedback_id": "FB-0001", "student_id": "ST010"}

    invalid = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "   "}},
    ).json()
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "invalid_request"
    assert len(store.actions) == 1

    second = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "P010",
            "role": "parent",
            "args": {"student_id": "ST010", "text": "Thanks for the update."},
        },
    ).json()
    assert second["ok"] is True
    assert second["data"]["feedback"]["feedback_id"] == "FB-0002"

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["feedback_id"] for line in lines] == ["FB-0001", "FB-0002"]


def test_workflow_5_reset_sequence(client, store, log_path):
    moved = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    ).json()
    assert moved["ok"] is True
    feedback = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Feedback."}},
    ).json()
    assert feedback["ok"] is True
    task = client.post(
        "/tools/escalate_to_coach",
        json={"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "x", "summary": "y"}},
    ).json()
    assert task["ok"] is True
    assert len(store.actions) == 3

    reset = client.post("/reset")
    assert reset.status_code == 200
    assert reset.json()["ok"] is True

    listed = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014"}},
    ).json()
    by_id = {row["session_id"]: row for row in listed["data"]["sessions"]}
    assert by_id["S005"]["start"] == "2026-12-29T16:30:00+05:30"
    assert store.actions == []
    assert log_path.read_text(encoding="utf-8") == ""

    # Generated IDs restart cleanly after reset.
    new_task = client.post(
        "/tools/escalate_to_coach",
        json={"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "x", "summary": "y"}},
    ).json()
    new_feedback = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Fresh start."}},
    ).json()
    assert new_task["data"]["task"]["task_id"] == "T-0001"
    assert new_feedback["data"]["feedback"]["feedback_id"] == "FB-0001"


def test_sample_calls_file_covers_every_tool(sample_calls):
    assert [item["tool"] for item in sample_calls] == list(TOOL_NAMES)


@pytest.mark.parametrize("sample_index", range(8))
def test_supplied_sample_call_is_accepted(client, store, sample_calls, sample_index):
    sample = sample_calls[sample_index]
    tool = sample["tool"]
    expected = sample["response"]

    # Action tools use reset before each call so sample IDs and state match.
    assert client.post("/reset").status_code == 200
    response = client.post(f"/tools/{tool}", json=sample["request"])
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True

    if tool == "search_faqs":
        results = body["data"]["results"]
        assert results, "the sample query must return relevant FAQs"
        assert results[0] == expected["data"]["results"][0]
        assert all(faq["faq_id"] not in {"F020", "F021"} for faq in results)
    else:
        assert body == expected

    if tool in {"reschedule_session", "escalate_to_coach", "log_feedback"}:
        assert len(store.actions) == 1
        assert store.actions_log_path.read_text(encoding="utf-8").count("\n") == 1
    else:
        assert store.actions == []


def test_all_sample_calls_in_sequence_with_resets(client, sample_calls):
    for sample in sample_calls:
        client.post("/reset")
        body = client.post(f"/tools/{sample['tool']}", json=sample["request"]).json()
        assert body["ok"] is True
        if sample["tool"] == "search_faqs":
            assert body["data"]["results"][0]["faq_id"] == "F004"
        else:
            assert body == sample["response"]
