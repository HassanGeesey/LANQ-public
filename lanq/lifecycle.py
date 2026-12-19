import json
import sqlite3

from lanq.clock import utcnow
from lanq.roster_storage import roster_students
from lanq.sessions import active_session, fetch_session, snapshot_of
from lanq.students import finalize_in_progress


def stop_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    active = active_session(conn)
    if active is None:
        return None
    session_id = int(active["id"])
    roster_id = active["roster_id"] if "roster_id" in active.keys() else None
    if str(active["type"]) == "quiz" and roster_id is not None:
        snapshot = snapshot_of(active)
        students = roster_students(conn, int(roster_id))
        snapshot["allowed_students"] = students
        snapshot["allowed_student_ids"] = [
            student["student_id"] for student in students
        ]
        conn.execute(
            "UPDATE activity_runs SET config_json = ? WHERE id = ?",
            (json.dumps(snapshot), session_id),
        )
    conn.execute(
        "UPDATE activity_runs SET status = 'ended', ended_at = ? WHERE id = ?",
        (utcnow(), session_id),
    )
    run_type = str(active["type"]) if "type" in active.keys() else "quiz"
    if run_type == "quiz":
        finalize_in_progress(conn, session_id, snapshot_of(active))
    return fetch_session(conn, session_id)
