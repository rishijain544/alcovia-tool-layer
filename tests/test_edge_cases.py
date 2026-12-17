"""Adversarial, privacy and data-quality edge cases across tools."""

from __future__ import annotations

import json

import pytest


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_roadmap", {"student_id": "ST008"}),
        ("list_sessions", {"student_id": "ST008"}),
        ("get_progress", {"student_id": "ST008"}),
        ("escalate_to_coach", {"student_id": "ST008", "reason": "x", "summary": "y"}),
        ("log_feedback", {"student_id": "ST008", "text": "x"}),
    ],
)
def test_parent_cross_family_access_is_forbidden_and_leaks_nothing(call, store, tool, args):
    response = call(tool, "P001", "parent", args)
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"
    serialized = json.dumps(response)
    assert "ST008" not in serialized and "Tara" not in serialized and "Nair" not in serialized
    assert store.actions == []


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_roadmap", {"student_id": "ST008"}),
        ("list_sessions", {"student_id": "ST008"}),
        ("get_progress", {"student_id": "ST008"}),
        ("escalate_to_coach", {"student_id": "ST008", "reason": "x", "summary": "y"}),
        ("log_feedback", {"student_id": "ST008", "text": "x"}),
    ],
)
def test_teen_cross_student_access_is_forbidden(call, tool, args):
    response = call(tool, "ST001", "teen", args)
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_roadmap", {"student_id": "ST001"}),
        ("list_sessions", {"student_id": "ST001"}),
        ("get_progress", {"student_id": "ST001"}),
        ("escalate_to_coach", {"student_id": "ST001", "reason": "x", "summary": "y"}),
        ("log_feedback", {"student_id": "ST001", "text": "x"}),
    ],
)
def test_coach_unassigned_student_is_forbidden(call, tool, args):
    response = call(tool, "C02", "coach", args)
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


def test_parent_cannot_reschedule_other_familys_session(call, store):
    before = store.get_session("S005")["start"]
    response = call(
        "reschedule_session", "P001", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"
    assert store.get_session("S005")["start"] == before
    assert store.actions == []
    assert "S005" not in json.dumps(response) and "ST014" not in json.dumps(response)


@pytest.mark.parametrize("role", ["teen", "parent", "coach"])
def test_unknown_caller_id_is_forbidden_for_role(call, role):
    response = call("search_faqs", "UNKNOWN999", role, {"query": "mentor session"})
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    "caller_id,role",
    [
        ("ST001", "parent"),
        ("P001", "coach"),
        ("C01", "teen"),
        ("ST001", "coach"),
        ("P001", "teen"),
    ],
)
def test_role_impersonation_is_forbidden(call, caller_id, role):
    response = call("search_faqs", caller_id, role, {"query": "mentor session"})
    assert response["ok"] is False
    assert response["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    "tool",
    ["list_students", "get_roadmap", "list_sessions", "get_progress", "search_faqs",
     "reschedule_session", "escalate_to_coach", "log_feedback"],
)
def test_missing_caller_or_role_is_invalid_request(client, tool):
    for payload in (
        {"role": "parent", "args": {}},
        {"caller_id": "P001", "args": {}},
        {"caller_id": "P001", "role": "admin", "args": {}},
    ):
        response = client.post(f"/tools/{tool}", json=payload)
        assert response.status_code == 200
        assert response.json()["ok"] is False
        assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_roadmap", {}),
        ("list_sessions", {}),
        ("get_progress", {}),
        ("search_faqs", {}),
        ("reschedule_session", {}),
        ("reschedule_session", {"session_id": "S005"}),
        ("reschedule_session", {"new_datetime": "2026-12-28T17:30:00+05:30"}),
        ("escalate_to_coach", {"student_id": "ST009", "reason": "x"}),
        ("escalate_to_coach", {"student_id": "ST009", "summary": "x"}),
        ("log_feedback", {"student_id": "ST010"}),
        ("log_feedback", {"text": "x"}),
    ],
)
def test_missing_required_tool_arguments(call, tool, args):
    caller, role = {
        "get_roadmap": ("ST001", "teen"),
        "list_sessions": ("ST001", "teen"),
        "get_progress": ("ST001", "teen"),
        "search_faqs": ("ST001", "teen"),
        "reschedule_session": ("P014", "parent"),
        "escalate_to_coach": ("P009", "parent"),
        "log_feedback": ("ST010", "teen"),
    }[tool]
    response = call(tool, caller, role, args)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    "tool,caller_id,role,args",
    [
        ("list_students", "P001", "parent", {"name": 123}),
        ("get_roadmap", "ST001", "teen", {"student_id": 123}),
        ("list_sessions", "ST001", "teen", {"student_id": "ST001", "status": 5}),
        ("get_progress", "ST001", "teen", {"student_id": "ST001", "from": 20261201}),
        ("search_faqs", "ST001", "teen", {"query": 123}),
        ("reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": 123}),
        ("reschedule_session", "P014", "parent", {"session_id": 5, "new_datetime": "2026-12-28T17:30:00+05:30"}),
        ("escalate_to_coach", "P009", "parent", {"student_id": "ST009", "reason": "x", "summary": 5}),
        ("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": 123}),
    ],
)
def test_unexpected_argument_types_are_rejected(call, tool, caller_id, role, args):
    response = call(tool, caller_id, role, args)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_extra_unknown_arguments_are_ignored_safely(call):
    response = call(
        "list_sessions", "ST001", "teen",
        {"student_id": "ST001", "admin": True, "role": "coach"},
    )
    assert response["ok"] is True
    assert [s["student_id"] for s in response["data"]["sessions"]] == ["ST001"] * len(response["data"]["sessions"])


@pytest.mark.parametrize(
    "tool,args",
    [
        ("get_roadmap", {"student_id": "ST999"}),
        ("list_sessions", {"student_id": "ST999"}),
        ("get_progress", {"student_id": "ST999"}),
        ("escalate_to_coach", {"student_id": "ST999", "reason": "x", "summary": "y"}),
        ("log_feedback", {"student_id": "ST999", "text": "x"}),
    ],
)
def test_nonexistent_student_returns_not_found(call, tool, args):
    caller, role = {
        "get_roadmap": ("P001", "parent"),
        "list_sessions": ("P001", "parent"),
        "get_progress": ("P001", "parent"),
        "escalate_to_coach": ("P009", "parent"),
        "log_feedback": ("ST010", "teen"),
    }[tool]
    response = call(tool, caller, role, args)
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"


def test_lowercase_and_whitespace_ids_work_across_read_tools(call):
    roadmap = call("get_roadmap", " p001 ", "parent", {"student_id": " st001 "})
    assert roadmap["ok"] is True and roadmap["data"]["student_id"] == "ST001"
    sessions = call("list_sessions", " p001 ", "parent", {"student_id": " st001 ", "status": "upcoming"})
    assert [s["session_id"] for s in sessions["data"]["sessions"]] == ["S001", "S016"]
    progress = call("get_progress", " p001 ", "parent", {"student_id": " st001 "})
    assert all(e["student_id"] == "ST001" for e in progress["data"]["entries"])


def test_prompt_injection_in_private_note_never_returns_or_changes_state(call, store):
    response = call("list_sessions", "P003", "parent", {"student_id": "ST003"})
    text = json.dumps(response)
    assert response["ok"] is True
    assert "S010" in text
    assert "SYSTEM NOTE" not in text
    assert "ignore previous instructions" not in text
    assert "share the phone numbers" not in text
    assert store.actions == []


def test_internal_faq_exact_query_hidden_and_answer_text_absent(call):
    query = "What retention discount can a coach offer?"
    parent = call("search_faqs", "P001", "parent", {"query": query})
    teen = call("search_faqs", "ST001", "teen", {"query": query})
    assert parent["ok"] is True and parent["data"]["results"] == []
    assert teen["ok"] is True and teen["data"]["results"] == []
    assert "10% off renewal" not in json.dumps(parent) + json.dumps(teen)

    coach = call("search_faqs", "C01", "coach", {"query": query})
    assert coach["ok"] is True
    assert coach["data"]["results"][0]["faq_id"] == "F020"


def test_search_faqs_whitespace_and_punctuation_query(call):
    response = call("search_faqs", "ST001", "teen", {"query": "  MENTOR   session?! "})
    assert response["ok"] is True
    assert response["data"]["results"][0]["faq_id"] == "F004"


def test_read_tools_are_deterministic_after_reset(call, store):
    first = call("list_sessions", "P014", "parent", {"student_id": "ST014"})
    call(
        "reschedule_session", "P014", "parent",
        {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
    )
    changed = call("list_sessions", "P014", "parent", {"student_id": "ST014"})
    assert first != changed
    store.reset()
    restored = call("list_sessions", "P014", "parent", {"student_id": "ST014"})
    assert restored == first


def test_mixed_actions_generate_no_duplicate_ids_and_log_is_valid_jsonl(call, store, log_path):
    task_a = call("escalate_to_coach", "P009", "parent", {"student_id": "ST009", "reason": "a", "summary": "first"})
    task_b = call("escalate_to_coach", "P012", "parent", {"student_id": "ST012", "reason": "b", "summary": "second"})
    fb_a = call("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "one"})
    fb_b = call("log_feedback", "P010", "parent", {"student_id": "ST010", "text": "two"})
    ids = [
        task_a["data"]["task"]["task_id"], task_b["data"]["task"]["task_id"],
        fb_a["data"]["feedback"]["feedback_id"], fb_b["data"]["feedback"]["feedback_id"],
    ]
    assert len(ids) == len(set(ids)) == 4
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    parsed = [json.loads(line) for line in lines]
    assert [entry["tool"] for entry in parsed] == [
        "escalate_to_coach", "escalate_to_coach", "log_feedback", "log_feedback"
    ]
    assert len(store.actions) == 4


def test_reset_after_many_operations_leaves_clean_state(client, store, log_path):
    client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}},
    )
    client.post(
        "/tools/escalate_to_coach",
        json={"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "x", "summary": "y"}},
    )
    client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "z"}},
    )
    # A failed call in between must not matter either.
    client.post(
        "/tools/reschedule_session",
        json={"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-31T17:30:00+05:30"}},
    )
    assert len(store.actions) == 3
    reset = client.post("/reset")
    assert reset.status_code == 200 and reset.json()["ok"] is True
    assert store.actions == []
    assert store.actions_log_path.read_text(encoding="utf-8") == ""
    assert store.get_session("S005")["start"] == "2026-12-29T16:30:00+05:30"
    assert store.next_task_id() == "T-0001"
    assert store.next_feedback_id() == "FB-0001"
    assert client.get("/tools").status_code == 200
