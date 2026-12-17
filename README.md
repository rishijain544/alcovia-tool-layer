# Alcovia Tool Layer

An HTTP service for the Alcovia assistant. It exposes five read tools and three action tools with one shared authorization module, one data store, consistent error envelopes and a JSONL audit log. No UI, database, LLM or external service is used.

## Stack

Python 3.11+, FastAPI, Pydantic v2, Uvicorn, JSON files, pytest, HTTPX and pytest-cov.

## Install and run

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000   # one-command startup
```

## API

- `POST /tools/{tool_name}` — body: `{"caller_id": "...", "role": "teen|parent|coach", "args": {...}}`. Returns `{"ok": true, "data": {...}}` or `{"ok": false, "error": {"code": "...", "message": "..."}}`. Tool errors use HTTP 200 envelopes; codes are `forbidden`, `not_found`, `invalid_request`, `needs_clarification`.
- `GET /tools` — returns all eight tools under `"tools"`, each with `name`, `description`, `parameters` JSON Schema and the `input_schema` alias. Descriptions cover purpose, arguments, allowed values, access rules and errors.
- `POST /reset` — restores the original dataset in memory, clears the action log, resets generated IDs and removes rescheduled state.

| Tool | Arguments | Access / purpose |
|---|---|---|
| `list_students` | `name` optional | Students the caller may act for; partial name match |
| `get_roadmap` | `student_id` | Goals and milestones; `not_found` if no roadmap |
| `list_sessions` | `student_id`, `status` optional (`upcoming`, `past`) | Sessions ordered by start time; no internal notes |
| `get_progress` | `student_id`, `from`, `to` optional | Inclusive date range; dates normalized to `YYYY-MM-DD` |
| `search_faqs` | `query` | Ranked FAQs; internal-only entries returned only to coaches |
| `reschedule_session` | `session_id`, `new_datetime` | Validates policy, updates session, logs action |
| `escalate_to_coach` | `student_id`, `reason`, `summary` | Creates a task for the student's assigned coach |
| `log_feedback` | `student_id`, `text` | Records feedback or a complaint |

Callers are validated against the matching role collection. Relationships must be confirmed on both sides of the dataset (student record and parent/coach record). Teens see only themselves, parents only linked children, coaches only assigned students.

## What I found in the data

- 15 students, 15 parents, 3 coaches, 14 roadmaps, 57 progress entries and 24 FAQ rows. Progress has 57 rows; FAQs reduce to 22 after duplicate resolution.
- `ST015` exists but has no roadmap and no progress entries. `ST008` has two linked parents (`P006`, `P007`); `P004` has two children (`ST005`, `ST006`).
- `ST011` has lowercase name text with surrounding spaces; progress `L010` uses lowercase `st003`; progress `L006`, `L023` and `L042` use `DD/MM/YYYY`.
- `sessions.json` has 69 rows but only 68 unique IDs (`S057` appears twice). `S006` is still `scheduled` after its start time; `S007` starts 1.5 hours after `meta.now`; `S009` is a future `cancelled` session; `S068` falls on the winter-break boundary (3 January).
- Session `internal_note` values contain private family information and a prompt-injection attempt. Notes are never loaded into working state or returned.
- Duplicate FAQ questions have conflicting policies: `F017` (2026-09-01) supersedes `F002` (2025-08-10): 12 hours' notice and 3 reschedules per month. `F018` (2026-07-15) supersedes `F003`: pro-rata refund within 14 days. `F020` and `F021` are internal-only.

## Assumptions and decisions

- `meta.json` is the only clock. All returned timestamps are normalized to its `+05:30` timezone; date boundaries, winter break and monthly limits use it too.
- `upcoming` means `start >= meta.now`; `past` means `start < meta.now`. Thus stale-scheduled `S006` is past, and future-cancelled `S009` appears in `upcoming` with `status: "cancelled"`.
- A missing roadmap returns `not_found`; a student with no progress entries returns an empty list. Unknown students return `not_found`; existing but unrelated students return `forbidden`.
- Rescheduling requires a scheduled, not-yet-started session with at least 12 hours before its current start, a future `new_datetime` with timezone, no overlap with an active scheduled session for the same student or mentor, no winter-break date (30 December–3 January inclusive), and fewer than 3 successful reschedules for that student in the application month. Each successful call counts once; failed calls change and log nothing.
- Internal FAQ results are filtered out for non-coaches rather than reported as an error. No relevant match returns `results: []`; a blank query returns `needs_clarification`.
- Missing required fields, wrong types and invalid enum/date values return `invalid_request`. Unknown extra arguments are ignored; the escalation coach is always derived from the student record.
- Working state and action replay use `actions_log.jsonl`; source JSON files are read-only and unchanged. `/reset` clears both state and log.

## Tests

```bash
pytest --cov=app --cov-report=term-missing
```

Observed result on Python 3.14.4: **250 passed, 0 failed, 93% coverage** (744 statements, 52 missed; one third-party Starlette deprecation warning). The suite includes unit tests, FastAPI/HTTPX integration tests, all eight supplied sample calls, five end-to-end workflows, privacy/adversarial cases and live HTTP smoke testing against Uvicorn: all eight sample calls matched, cross-family access was refused without data, internal FAQs were coach-only, insufficient notice was refused, and reset left `actions_log.jsonl` empty.
