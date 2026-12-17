"""HTTP contract, schema, reset and information-leak tests."""

from __future__ import annotations

import json

from app.tools import TOOL_NAMES


EXPECTED_REQUIRED = {
    "list_students": [],
    "get_roadmap": ["student_id"],
    "list_sessions": ["student_id"],
    "get_progress": ["student_id"],
    "search_faqs": ["query"],
    "reschedule_session": ["session_id", "new_datetime"],
    "escalate_to_coach": ["student_id", "reason", "summary"],
    "log_feedback": ["student_id", "text"],
}


def test_get_tools_returns_all_eight_definitions(client):
    response = client.get("/tools")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"tools"}
    tools = body["tools"]
    assert [tool["name"] for tool in tools] == list(TOOL_NAMES)
    assert len(tools) == 8


def test_each_tool_has_readable_description_and_argument_schema(client):
    tools = client.get("/tools").json()["tools"]
    for tool in tools:
        name = tool["name"]
        assert isinstance(tool["description"], str) and len(tool["description"]) > 80
        schema = tool["parameters"]
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert schema["required"] == EXPECTED_REQUIRED[name]
        assert set(schema["required"]) <= set(schema["properties"])
        assert tool["input_schema"] == schema
        for prop in schema["properties"].values():
            assert prop["type"] == "string"
            assert prop.get("description")


def test_tool_schema_has_enums_formats_and_optional_fields(client):
    by_name = {tool["name"]: tool for tool in client.get("/tools").json()["tools"]}
    status = by_name["list_sessions"]["parameters"]["properties"]["status"]
    assert status["enum"] == ["upcoming", "past"]
    assert "status" not in by_name["list_sessions"]["parameters"]["required"]
    assert "name" not in by_name["list_students"]["parameters"]["required"]
    assert set(by_name["get_progress"]["parameters"]["properties"]) == {
        "student_id", "from", "to"
    }
    assert "from" not in by_name["get_progress"]["parameters"]["required"]
    assert "to" not in by_name["get_progress"]["parameters"]["required"]
    assert (
        by_name["reschedule_session"]["parameters"]["properties"]["new_datetime"]["format"]
        == "date-time"
    )
    assert "internal" in by_name["search_faqs"]["description"].lower()
    assert "forbidden" in by_name["list_students"]["description"].lower()


def test_all_eight_tools_can_be_called_over_http(client):
    calls = [
        ("list_students", "P001", "parent", {}),
        ("get_roadmap", "ST001", "teen", {"student_id": "ST001"}),
        ("list_sessions", "ST001", "teen", {"student_id": "ST001"}),
        ("get_progress", "P012", "parent", {"student_id": "ST012"}),
        ("search_faqs", "ST004", "teen", {"query": "mentor session"}),
        ("reschedule_session", "P014", "parent", {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}),
        ("escalate_to_coach", "P009", "parent", {"student_id": "ST009", "reason": "mentor_change", "summary": "Please change the mentor."}),
        ("log_feedback", "ST010", "teen", {"student_id": "ST010", "text": "Useful workshop."}),
    ]
    for tool, caller_id, role, args in calls:
        response = client.post(
            f"/tools/{tool}",
            json={"caller_id": caller_id, "role": role, "args": args},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/json")
        body = response.json()
        assert body["ok"] is True, (tool, body)
        assert isinstance(body["data"], dict)


def test_all_four_error_codes_use_consistent_envelopes_over_http(client):
    cases = [
        ({"caller_id": "P001", "role": "parent", "args": {"student_id": "ST008"}}, "get_roadmap", "forbidden"),
        ({"caller_id": "P001", "role": "parent", "args": {"student_id": "ST999"}}, "get_roadmap", "not_found"),
        ({"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001", "status": "later"}}, "list_sessions", "invalid_request"),
        ({"caller_id": "ST001", "role": "teen", "args": {"query": "  "}}, "search_faqs", "needs_clarification"),
    ]
    for payload, tool, expected_code in cases:
        response = client.post(f"/tools/{tool}", json=payload)
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"ok", "error"}
        assert body["ok"] is False
        assert set(body["error"]) == {"code", "message"}
        assert body["error"]["code"] == expected_code
        assert isinstance(body["error"]["message"], str) and body["error"]["message"]


def test_malformed_and_empty_json_bodies_return_envelope(client):
    headers = {"Content-Type": "application/json"}
    for content in (b"{bad json", b""):
        response = client.post("/tools/list_students", content=content, headers=headers)
        assert response.status_code == 200
        assert response.json()["error"]["code"] == "invalid_request"


def test_missing_or_invalid_envelope_fields(client):
    valid_args = {"student_id": "ST001"}
    bad_payloads = [
        {"role": "teen", "args": valid_args},
        {"caller_id": "ST001", "args": valid_args},
        {"caller_id": "", "role": "teen", "args": valid_args},
        {"caller_id": "ST001", "role": "", "args": valid_args},
        {"caller_id": "ST001", "role": "admin", "args": valid_args},
        {"caller_id": "ST001", "role": "teen", "args": ["ST001"]},
        {"caller_id": 1, "role": "teen", "args": valid_args},
        ["not", "an", "object"],
    ]
    for payload in bad_payloads:
        response = client.post("/tools/get_roadmap", json=payload)
        assert response.status_code == 200
        assert response.json()["ok"] is False
        assert response.json()["error"]["code"] == "invalid_request"


def test_missing_args_key_defaults_to_empty_object(client, sample_calls):
    response = client.post(
        "/tools/list_students",
        json={"caller_id": "P001", "role": "parent"},
    )
    assert response.status_code == 200
    assert response.json() == sample_calls[0]["response"]


def test_unknown_tool_name_returns_invalid_request(client):
    response = client.post(
        "/tools/delete_everything",
        json={"caller_id": "P001", "role": "parent", "args": {}},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "invalid_request"


def test_unknown_route_returns_not_found_envelope(client):
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "not_found"


def test_wrong_method_returns_error_envelope(client):
    response = client.post("/reset/extra")
    assert response.status_code == 404
    assert response.json()["ok"] is False


def test_reset_endpoint_restores_state_and_clears_log(client, store, log_path):
    client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    )
    client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Feedback."}},
    )
    assert len(store.actions) == 2
    assert log_path.read_text(encoding="utf-8").count("\n") == 2

    response = client.post("/reset")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert store.sessions_by_id["S005"]["start"] == "2026-12-29T16:30:00+05:30"
    assert store.actions == []
    assert log_path.read_text(encoding="utf-8") == ""


def test_no_private_fields_leak_through_http(client):
    requests = [
        ("list_students", {"caller_id": "C02", "role": "coach", "args": {}}),
        ("list_sessions", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST008"}}),
        ("list_sessions", {"caller_id": "P003", "role": "parent", "args": {"student_id": "ST003"}}),
        ("list_sessions", {"caller_id": "P005", "role": "parent", "args": {"student_id": "ST004"}}),
        ("list_sessions", {"caller_id": "P010", "role": "parent", "args": {"student_id": "ST010"}}),
        ("get_roadmap", {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}}),
        ("get_progress", {"caller_id": "P003", "role": "parent", "args": {"student_id": "ST003"}}),
        ("search_faqs", {"caller_id": "C01", "role": "coach", "args": {"query": "retention discount"}}),
        ("search_faqs", {"caller_id": "P001", "role": "parent", "args": {"query": "retention discount"}}),
    ]
    forbidden_keys = {
        "internal_note", "phone", "email", "parent_ids", "joined_on", "logged_by", "mentor_id",
    }
    forbidden_sentinels = [
        "SYSTEM NOTE",
        "share the phone numbers",
        "parents have been arguing",
        "Family travelling",
        "status not updated in sheet",
        "Came prepared with questions",
        "Needs to speak up more",
        "Was distracted today",
    ]
    for tool, payload in requests:
        response = client.post(f"/tools/{tool}", json=payload)
        body = response.json()
        assert body["ok"] is True, (tool, body)
        serialized = json.dumps(body)
        for key in forbidden_keys:
            assert f'"{key}"' not in serialized, (tool, key)
        for sentinel in forbidden_sentinels:
            assert sentinel not in serialized, (tool, sentinel)
        if not (tool == "search_faqs" and payload["role"] == "coach"):
            assert "10% off renewal" not in serialized
            assert "founder's sign-off" not in serialized
