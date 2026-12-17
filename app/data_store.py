"""Loading, normalization, working state and audit logging.

The supplied JSON files are read-only source data. Working state (rescheduled
sessions, generated IDs and action history) lives in this object and in the
JSONL audit log. Reset reloads the source files and truncates the log.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .errors import ToolError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_ACTIONS_LOG = PROJECT_ROOT / "actions_log.jsonl"


def normalize_id(value: Any) -> str:
    """Canonical form for student, parent, coach, session and entity IDs."""
    if value is None:
        return ""
    return str(value).strip().upper()


def normalize_display_name(value: Any) -> str:
    """Trim, collapse whitespace and title-case a person's name."""
    if value is None:
        return ""
    collapsed = " ".join(str(value).split())
    return collapsed.title()


def clean_text(value: Any) -> str:
    """Trim text while preserving useful internal whitespace."""
    if value is None:
        return ""
    return str(value).strip()


def normalize_whitespace(value: Any) -> str:
    """Collapse all whitespace for matching and deduplication."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def parse_date(value: Any) -> date:
    """Parse an ISO date or an Indian DD/MM/YYYY date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError("Date must be a string")
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError("Date must use YYYY-MM-DD or DD/MM/YYYY")


def parse_datetime(value: Any) -> datetime:
    """Parse an ISO 8601 datetime that includes an explicit timezone."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Datetime must be a non-empty string")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError("Datetime must be valid ISO 8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Datetime must include a timezone")
    return parsed


def to_app_timezone(value: datetime, app_tz: Any) -> datetime:
    """Convert an aware datetime to the fixed application timezone."""
    return value.astimezone(app_tz)


def format_datetime(value: datetime, app_tz: Any) -> str:
    """Return a canonical ISO timestamp in the application timezone."""
    return to_app_timezone(value, app_tz).isoformat()


def is_winter_break_date(value: date) -> bool:
    """The FAQ policy closes sessions from 30 December to 3 January."""
    return (value.month == 12 and value.day >= 30) or (
        value.month == 1 and value.day <= 3
    )


def _read_json(path: Path, expected_type: type) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, expected_type):
        raise ValueError(f"{path.name} must contain a JSON {expected_type.__name__}")
    return data


class DataStore:
    """Normalized, thread-safe working copy of the Alcovia dataset."""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        actions_log_path: str | Path | None = None,
    ) -> None:
        env_data = os.environ.get("ALCOVIA_DATA_DIR")
        env_log = os.environ.get("ALCOVIA_ACTIONS_LOG")
        self.data_dir = Path(data_dir or env_data or DEFAULT_DATA_DIR)
        self.actions_log_path = Path(
            actions_log_path or env_log or DEFAULT_ACTIONS_LOG
        )
        self.lock = threading.RLock()
        self.actions_log_path.parent.mkdir(parents=True, exist_ok=True)
        self.actions_log_path.touch(exist_ok=True)
        self.actions: list[dict[str, Any]] = []
        self._next_task_num = 0
        self._next_feedback_num = 0
        self._load_initial_data()
        self._load_and_replay_log()

    # ------------------------------------------------------------------
    # Loading and normalization
    # ------------------------------------------------------------------
    def _load_initial_data(self) -> None:
        with self.lock:
            meta_raw = _read_json(self.data_dir / "meta.json", dict)
            now = parse_datetime(meta_raw.get("now"))
            app_tz = now.tzinfo
            self.now = now
            self.now_local = to_app_timezone(now, app_tz)
            self.tz = app_tz
            self.timezone_name = clean_text(meta_raw.get("timezone", ""))
            self.now_iso = format_datetime(now, self.tz)

            students_raw = _read_json(self.data_dir / "students.json", list)
            parents_raw = _read_json(self.data_dir / "parents.json", list)
            coaches_raw = _read_json(self.data_dir / "coaches.json", list)
            roadmaps_raw = _read_json(self.data_dir / "roadmaps.json", list)
            sessions_raw = _read_json(self.data_dir / "sessions.json", list)
            progress_raw = _read_json(self.data_dir / "progress_logs.json", list)
            faqs_raw = _read_json(self.data_dir / "faqs.json", list)

            self.students_by_id: dict[str, dict[str, Any]] = {}
            for row in students_raw:
                if not isinstance(row, dict):
                    continue
                sid = normalize_id(row.get("student_id"))
                if not sid or sid in self.students_by_id:
                    continue
                parent_ids = tuple(
                    sorted(
                        {
                            normalize_id(pid)
                            for pid in (row.get("parent_ids") or [])
                            if normalize_id(pid)
                        }
                    )
                )
                self.students_by_id[sid] = {
                    "student_id": sid,
                    "name": normalize_display_name(row.get("name")),
                    "grade": row.get("grade"),
                    "coach_id": normalize_id(row.get("coach_id")),
                    "parent_ids": parent_ids,
                    "status": clean_text(row.get("status")).lower(),
                }
            self.students = [
                copy.deepcopy(self.students_by_id[sid])
                for sid in sorted(self.students_by_id)
            ]

            self.parents_by_id: dict[str, dict[str, Any]] = {}
            for row in parents_raw:
                if not isinstance(row, dict):
                    continue
                pid = normalize_id(row.get("parent_id"))
                if not pid or pid in self.parents_by_id:
                    continue
                self.parents_by_id[pid] = {
                    "parent_id": pid,
                    "name": normalize_display_name(row.get("name")),
                    "student_ids": tuple(
                        sorted(
                            {
                                normalize_id(sid)
                                for sid in (row.get("student_ids") or [])
                                if normalize_id(sid)
                            }
                        )
                    ),
                }

            self.coaches_by_id: dict[str, dict[str, Any]] = {}
            for row in coaches_raw:
                if not isinstance(row, dict):
                    continue
                cid = normalize_id(row.get("coach_id"))
                if not cid or cid in self.coaches_by_id:
                    continue
                self.coaches_by_id[cid] = {
                    "coach_id": cid,
                    "name": normalize_display_name(row.get("name")),
                    "student_ids": tuple(
                        sorted(
                            {
                                normalize_id(sid)
                                for sid in (row.get("student_ids") or [])
                                if normalize_id(sid)
                            }
                        )
                    ),
                }

            self.roadmaps_by_student: dict[str, dict[str, Any]] = {}
            roadmap_sort_keys: dict[str, date] = {}
            for row in roadmaps_raw:
                if not isinstance(row, dict):
                    continue
                sid = normalize_id(row.get("student_id"))
                if not sid:
                    continue
                try:
                    updated_date = parse_date(row.get("updated_at"))
                except ValueError:
                    updated_date = date.min
                if sid in self.roadmaps_by_student and updated_date < roadmap_sort_keys[sid]:
                    continue
                # Equal update dates keep the later record in the file.
                self.roadmaps_by_student[sid] = self._normalize_roadmap(
                    row, sid, updated_date
                )
                roadmap_sort_keys[sid] = updated_date

            self.sessions_by_id: dict[str, dict[str, Any]] = {}
            for row in sessions_raw:
                if not isinstance(row, dict):
                    continue
                sid = normalize_id(row.get("session_id"))
                student_id = normalize_id(row.get("student_id"))
                if not sid or not student_id or sid in self.sessions_by_id:
                    continue
                try:
                    start_dt = parse_datetime(row.get("start"))
                except ValueError:
                    continue
                summary_raw = row.get("summary_for_family")
                summary = clean_text(summary_raw) if isinstance(summary_raw, str) else None
                if not summary:
                    summary = None
                self.sessions_by_id[sid] = {
                    "session_id": sid,
                    "student_id": student_id,
                    "mentor_id": normalize_id(row.get("mentor_id")),
                    "mentor_name": normalize_display_name(row.get("mentor_name")),
                    "type": clean_text(row.get("type")),
                    "start": format_datetime(start_dt, self.tz),
                    "duration_min": row.get("duration_min"),
                    "status": clean_text(row.get("status")).lower(),
                    "summary": summary,
                }
            # internal_note is intentionally never loaded into working state.

            self.progress_by_id: dict[str, dict[str, Any]] = {}
            for row in progress_raw:
                if not isinstance(row, dict):
                    continue
                log_id = normalize_id(row.get("log_id"))
                student_id = normalize_id(row.get("student_id"))
                if not log_id or not student_id or log_id in self.progress_by_id:
                    continue
                try:
                    entry_date = parse_date(row.get("date"))
                except ValueError:
                    continue
                self.progress_by_id[log_id] = {
                    "log_id": log_id,
                    "student_id": student_id,
                    "date": entry_date.isoformat(),
                    "text": clean_text(row.get("text")),
                }
            self.progress_entries = sorted(
                self.progress_by_id.values(),
                key=lambda entry: (entry["date"], entry["log_id"]),
            )

            self.faqs: list[dict[str, Any]] = []
            faq_by_question: dict[str, tuple[date, int, dict[str, Any]]] = {}
            for index, row in enumerate(faqs_raw):
                if not isinstance(row, dict):
                    continue
                faq_id = normalize_id(row.get("faq_id"))
                question = normalize_whitespace(row.get("question"))
                if not faq_id or not question:
                    continue
                try:
                    updated = parse_date(row.get("updated_at"))
                except ValueError:
                    updated = date.min
                key = question.casefold()
                candidate = {
                    "faq_id": faq_id,
                    "question": clean_text(row.get("question")),
                    "answer": clean_text(row.get("answer")),
                    "category": clean_text(row.get("category")).lower(),
                    "updated_at": updated.isoformat() if updated != date.min else None,
                    "audience": clean_text(row.get("audience")).lower() or "all",
                }
                existing = faq_by_question.get(key)
                if existing is None or (updated, index) >= (existing[0], existing[1]):
                    faq_by_question[key] = (updated, index, candidate)
            self.faqs = sorted(
                (item[2] for item in faq_by_question.values()),
                key=lambda faq: faq["faq_id"],
            )

    def _normalize_roadmap(
        self, row: dict[str, Any], student_id: str, updated_date: date
    ) -> dict[str, Any]:
        goals = []
        for goal in row.get("goals") or []:
            if not isinstance(goal, dict):
                continue
            milestones = []
            for milestone in goal.get("milestones") or []:
                if not isinstance(milestone, dict):
                    continue
                try:
                    due_date = parse_date(milestone.get("due_date")).isoformat()
                except ValueError:
                    due_date = None
                milestones.append(
                    {
                        "milestone_id": normalize_id(milestone.get("milestone_id")),
                        "title": clean_text(milestone.get("title")),
                        "status": clean_text(milestone.get("status")).lower(),
                        "due_date": due_date,
                    }
                )
            goals.append(
                {
                    "goal_id": normalize_id(goal.get("goal_id")),
                    "title": clean_text(goal.get("title")),
                    "milestones": milestones,
                }
            )
        return {
            "student_id": student_id,
            "updated_at": updated_date.isoformat() if updated_date != date.min else None,
            "goals": goals,
        }

    # ------------------------------------------------------------------
    # Audit-log initialization, replay and reset
    # ------------------------------------------------------------------
    def _load_and_replay_log(self) -> None:
        if not self.actions_log_path.exists():
            return
        try:
            lines = self.actions_log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for line in lines:
            text = line.strip()
            if not text:
                continue
            try:
                entry = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            self.actions.append(entry)
            self._observe_generated_ids(entry)
            self._replay_entry(entry)

    def _observe_generated_ids(self, entry: dict[str, Any]) -> None:
        task_id = entry.get("task_id")
        if isinstance(task_id, str) and task_id.upper().startswith("T-"):
            suffix = task_id[2:]
            if suffix.isdigit():
                self._next_task_num = max(self._next_task_num, int(suffix))
        feedback_id = entry.get("feedback_id")
        if isinstance(feedback_id, str) and feedback_id.upper().startswith("FB-"):
            suffix = feedback_id[3:]
            if suffix.isdigit():
                self._next_feedback_num = max(self._next_feedback_num, int(suffix))

    def _replay_entry(self, entry: dict[str, Any]) -> None:
        action = entry.get("tool") or entry.get("action")
        if action != "reschedule_session":
            return
        session_id = normalize_id(entry.get("session_id"))
        session = self.sessions_by_id.get(session_id)
        if session is None:
            return
        try:
            new_dt = parse_datetime(entry.get("new_datetime"))
        except ValueError:
            return
        session["start"] = format_datetime(new_dt, self.tz)

    def record_action(self, entry: dict[str, Any]) -> None:
        """Append a successful action to the JSONL audit log, then memory."""
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        try:
            self.actions_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.actions_log_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line + "\n")
                handle.flush()
        except OSError as exc:
            raise ToolError(
                "invalid_request", "The action could not be recorded."
            ) from exc
        self.actions.append(entry)

    def reset(self) -> None:
        """Restore the original dataset and clear all generated state."""
        with self.lock:
            self._load_initial_data()
            self.actions = []
            self._next_task_num = 0
            self._next_feedback_num = 0
            self.actions_log_path.parent.mkdir(parents=True, exist_ok=True)
            self.actions_log_path.write_text("", encoding="utf-8")

    # ------------------------------------------------------------------
    # Generated IDs, limits and working-state accessors
    # ------------------------------------------------------------------
    def next_task_id(self) -> str:
        self._next_task_num += 1
        return f"T-{self._next_task_num:04d}"

    def next_feedback_id(self) -> str:
        self._next_feedback_num += 1
        return f"FB-{self._next_feedback_num:04d}"

    def count_reschedules(self, student_id: str, year: int, month: int) -> int:
        """Count successful reschedules for a student in a calendar month.

        The month is taken from the action timestamp in the application
        timezone. Each successful reschedule call counts as one, even when the
        same session is moved more than once.
        """
        student_id = normalize_id(student_id)
        count = 0
        for entry in self.actions:
            action = entry.get("tool") or entry.get("action")
            if action != "reschedule_session":
                continue
            if normalize_id(entry.get("student_id")) != student_id:
                continue
            stamp = entry.get("performed_at") or entry.get("timestamp")
            try:
                performed = parse_datetime(stamp).astimezone(self.tz)
            except ValueError:
                continue
            if performed.year == year and performed.month == month:
                count += 1
        return count

    def get_session(self, session_id: Any) -> dict[str, Any] | None:
        session = self.sessions_by_id.get(normalize_id(session_id))
        return copy.deepcopy(session) if session is not None else None

    def sessions_for_student(self, student_id: Any) -> list[dict[str, Any]]:
        sid = normalize_id(student_id)
        rows = [
            copy.deepcopy(session)
            for session in self.sessions_by_id.values()
            if session["student_id"] == sid
        ]
        rows.sort(key=lambda session: (parse_datetime(session["start"]), session["session_id"]))
        return rows

    def roadmap_for_student(self, student_id: Any) -> dict[str, Any] | None:
        roadmap = self.roadmaps_by_student.get(normalize_id(student_id))
        return copy.deepcopy(roadmap) if roadmap is not None else None

    def progress_for_student(self, student_id: Any) -> list[dict[str, Any]]:
        sid = normalize_id(student_id)
        return [
            copy.deepcopy(entry)
            for entry in self.progress_entries
            if entry["student_id"] == sid
        ]
