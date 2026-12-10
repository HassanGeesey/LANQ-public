import sqlite3

from lanq.clock import utcnow
from lanq.sessions import active_session, fetch_session, snapshot_of
from lanq.students import finalize_in_progress


def stop_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    active = active_session(conn)
    if active is None:
        return None
    session_id = int(active["id"])
    conn.execute(
        "UPDATE activity_runs SET status = 'ended', ended_at = ? WHERE id = ?",
        (utcnow(), session_id),
    )
    run_type = str(active["type"]) if "type" in active.keys() else "quiz"
    if run_type == "quiz":
        finalize_in_progress(conn, session_id, snapshot_of(active))
    return fetch_session(conn, session_id)
