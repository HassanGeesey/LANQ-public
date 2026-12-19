import json
import sqlite3

from pydantic import BaseModel

from lanq.clock import utcnow
from lanq.roster import (
    RosterError,
    RosterStudent,
    parse_roster_students,
    validate_roster_name,
)
from lanq.roster_storage import create_roster, fetch_roster

SESSION_ALREADY_ACTIVE = "A session is already active"
NO_ACTIVE_SESSION = "No session is active"
QUIZ_LOCKED = "Quiz is locked while a session is running"
SESSION_NOT_FOUND = "Session not found"
ACTIVE_RUN_CONFLICT = "An activity is already active. Stop it first."


class StartSessionIn(BaseModel):
    quiz_id: int
    csv_text: str | None = None
    roster_id: int | None = None
    save_roster_name: str | None = None


def _row_config(row: sqlite3.Row) -> dict:
    raw = row["config_json"] if "config_json" in row.keys() else row["snapshot_json"]
    return json.loads(str(raw))


def active_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM activity_runs WHERE status = 'active' ORDER BY id DESC LIMIT 1"
    ).fetchone()


def fetch_session(conn: sqlite3.Connection, session_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM activity_runs WHERE id = ?", (session_id,)
    ).fetchone()


def build_snapshot(
    conn: sqlite3.Connection,
    quiz_id: int,
    students: list[RosterStudent],
) -> dict | None:
    quiz = conn.execute(
        "SELECT title, time_limit_seconds, type FROM quizzes WHERE id = ?", (quiz_id,)
    ).fetchone()
    if quiz is None:
        return None
    rows = conn.execute(
        "SELECT id, text, options_json, correct_index FROM questions"
        " WHERE quiz_id = ? ORDER BY position",
        (quiz_id,),
    ).fetchall()
    return {
        "title": str(quiz["title"]),
        "time_limit_seconds": quiz["time_limit_seconds"],
        "allowed_student_ids": [student["student_id"] for student in students],
        "allowed_students": students,
        "questions": [
            {
                "id": int(row["id"]),
                "text": str(row["text"]),
                "options": json.loads(str(row["options_json"])),
                "correct_index": int(row["correct_index"]),
            }
            for row in rows
        ],
    }


def snapshot_of(row: sqlite3.Row) -> dict:
    return _row_config(row)


def session_payload(
    row: sqlite3.Row, conn: sqlite3.Connection | None = None
) -> dict:
    snapshot = snapshot_of(row)
    # Keep existing quiz-run payload shape for backward compatibility.
    template_id = row["template_id"] if "template_id" in row.keys() else row["quiz_id"]
    roster_id = row["roster_id"] if "roster_id" in row.keys() else None
    roster_count = len(snapshot.get("allowed_student_ids", []))
    if (
        conn is not None
        and roster_id is not None
        and str(row["status"]) == "active"
    ):
        roster_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM roster_students WHERE roster_id = ?",
                (int(roster_id),),
            ).fetchone()[0]
        )
    return {
        "id": int(row["id"]),
        "quiz_id": int(template_id) if template_id is not None else None,
        "template_id": int(template_id) if template_id is not None else None,
        "roster_id": int(roster_id) if roster_id is not None else None,
        "type": str(row["type"]) if "type" in row.keys() else "quiz",
        "status": str(row["status"]),
        "title": str(row["title"]) if "title" in row.keys() else str(snapshot["title"]),
        "time_limit_seconds": snapshot.get("time_limit_seconds"),
        "question_count": len(snapshot.get("questions", [])),
        "roster_count": roster_count,
        "started_at": str(row["started_at"]),
        "ended_at": row["ended_at"],
    }


def create_session(
    conn: sqlite3.Connection,
    quiz_id: int,
    csv_text: str | None,
    roster_id: int | None = None,
    save_roster_name: str | None = None,
) -> int | None:
    if roster_id is not None and csv_text is not None:
        raise RosterError(
            [
                {
                    "field": "roster_id",
                    "message": "Choose a saved roster or upload a CSV, not both",
                }
            ]
        )
    if roster_id is not None and save_roster_name is not None:
        raise RosterError(
            [
                {
                    "field": "save_roster_name",
                    "message": "A saved roster cannot be saved again",
                }
            ]
        )
    if roster_id is not None:
        roster = fetch_roster(conn, roster_id)
        if roster is None:
            return None
        students = roster["students"]
    else:
        if csv_text is None:
            raise RosterError(
                [
                    {
                        "field": "csv_text",
                        "message": "Choose a saved roster or upload a CSV",
                    }
                ]
            )
        students = parse_roster_students(csv_text)
    if save_roster_name is not None:
        try:
            name = validate_roster_name(save_roster_name)
        except RosterError as exc:
            raise RosterError(
                [
                    {
                        **error,
                        "field": "save_roster_name",
                    }
                    for error in exc.errors
                ]
            ) from None
    snapshot = build_snapshot(conn, quiz_id, students)
    if snapshot is None:
        return None
    if save_roster_name is not None:
        roster_id = create_roster(conn, name, students)
    cursor = conn.execute(
        "INSERT INTO activity_runs "
        "(type, template_id, roster_id, title, config_json, status, started_at)"
        " VALUES ('quiz', ?, ?, ?, ?, 'active', ?)",
        (
            quiz_id,
            roster_id,
            str(snapshot["title"]),
            json.dumps(snapshot),
            utcnow(),
        ),
    )
    session_id = cursor.lastrowid
    assert session_id is not None
    return int(session_id)


def start_poll_run(
    conn: sqlite3.Connection,
    *,
    title: str,
    questions: list[dict],
    template_id: int | None = None,
) -> int:
    config = {
        "title": title,
        "time_limit_seconds": None,
        "show_results": True,
        "questions": questions,
    }
    cursor = conn.execute(
        "INSERT INTO activity_runs (type, template_id, title, config_json, status, started_at)"
        " VALUES ('poll', ?, ?, ?, 'active', ?)",
        (template_id, title, json.dumps(config), utcnow()),
    )
    run_id = cursor.lastrowid
    assert run_id is not None
    return int(run_id)


def quiz_is_locked(conn: sqlite3.Connection, quiz_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM activity_runs WHERE type = 'quiz' AND template_id = ? AND status = 'active'"
        " LIMIT 1",
        (quiz_id,),
    ).fetchone()
    return row is not None


def history_entries(
    conn: sqlite3.Connection, activity_type: str | None = None
) -> list[dict]:
    conditions = ["ar.status = 'ended'"]
    params: tuple[str, ...] = ()
    if activity_type is not None:
        conditions.append("ar.type = ?")
        params = (activity_type,)
    where = " WHERE " + " AND ".join(conditions)
    rows = conn.execute(
        "SELECT ar.*, COUNT(p.id) AS participant_count"
        " FROM activity_runs ar"
        " LEFT JOIN participants p ON p.session_id = ar.id"
        + where
        + " GROUP BY ar.id"
        " ORDER BY ar.id DESC",
        params,
    ).fetchall()
    entries: list[dict] = []
    for row in rows:
        entry = session_payload(row)
        entry["participant_count"] = int(row["participant_count"])
        entries.append(entry)
    return entries


def delete_session(conn: sqlite3.Connection, session_id: int) -> bool:
    cursor = conn.execute("DELETE FROM activity_runs WHERE id = ?", (session_id,))
    return cursor.rowcount == 1
