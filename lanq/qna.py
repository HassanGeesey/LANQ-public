import hashlib
import json
import math
import sqlite3
from datetime import datetime

from pydantic import BaseModel

from lanq.clock import utcnow
from lanq.sessions import session_payload, snapshot_of

QNA_DEVICE_COOKIE = "lanq_device"
NO_ACTIVE_QNA = "There is no active Q&A"
QNA_QUESTION_VALIDATION_FAILED = "Question validation failed"
QNA_CLOSED = "Q&A closed"
QNA_DEVICE_BLOCKED = "This device has been blocked for this Q&A."
QNA_SUBMISSION_NOT_FOUND = "Submission not found"
QNA_RUN_ENDED = "This Q&A has ended"
QNA_SELF_LIKE = "You cannot like your own question"
QUESTION_MAX_LENGTH = 500
NAME_MAX_LENGTH = 80
COOLDOWN_SECONDS = 15
DEFAULT_TITLE = "Q&A"


class QuestionIn(BaseModel):
    text: str = ""
    name: str = ""


class AnsweredIn(BaseModel):
    answered: bool


class SubmissionsOpenIn(BaseModel):
    open: bool


def normalize_title(title: str) -> str:
    return " ".join(title.split()).strip() or DEFAULT_TITLE


def normalize_name(name: str) -> str:
    return " ".join(name.split()).strip()


def question_errors(body: QuestionIn) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    text = body.text.strip()
    if not text:
        errors.append({"field": "text", "message": "Question must not be empty"})
    elif len(text) > QUESTION_MAX_LENGTH:
        errors.append(
            {
                "field": "text",
                "message": (
                    f"Question must be {QUESTION_MAX_LENGTH} characters or fewer"
                ),
            }
        )
    if len(normalize_name(body.name)) > NAME_MAX_LENGTH:
        errors.append(
            {
                "field": "name",
                "message": f"Name must be {NAME_MAX_LENGTH} characters or fewer",
            }
        )
    return errors


def start_qna_run(conn: sqlite3.Connection, title: str) -> int:
    clean_title = normalize_title(title)
    cursor = conn.execute(
        "INSERT INTO activity_runs (type, template_id, title, config_json, status, started_at)"
        " VALUES ('qna', NULL, ?, ?, 'active', ?)",
        (clean_title, json.dumps({"title": clean_title}), utcnow()),
    )
    run_id = cursor.lastrowid
    assert run_id is not None
    return int(run_id)


def hash_device_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def device_reference(token_hash: str) -> str:
    return token_hash[:6].upper()


def submissions_open(run: sqlite3.Row) -> bool:
    return bool(snapshot_of(run).get("submissions_open", True))


def set_submissions_open(
    conn: sqlite3.Connection, run: sqlite3.Row, open_: bool
) -> None:
    snapshot = snapshot_of(run)
    snapshot["submissions_open"] = open_
    conn.execute(
        "UPDATE activity_runs SET config_json = ? WHERE id = ?",
        (json.dumps(snapshot), int(run["id"])),
    )


def blocked_device_hashes(conn: sqlite3.Connection, run_id: int) -> set[str]:
    rows = conn.execute(
        "SELECT device_token_hash FROM qna_blocks WHERE run_id = ?", (run_id,)
    ).fetchall()
    return {str(row["device_token_hash"]) for row in rows}


def is_device_blocked(
    conn: sqlite3.Connection, run_id: int, token_hash: str
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM qna_blocks WHERE run_id = ? AND device_token_hash = ?"
        " LIMIT 1",
        (run_id, token_hash),
    ).fetchone()
    return row is not None


def block_device(
    conn: sqlite3.Connection, run_id: int, token_hash: str
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO qna_blocks (run_id, device_token_hash, blocked_at)"
        " VALUES (?, ?, ?)",
        (run_id, token_hash, utcnow()),
    )
    conn.execute(
        "DELETE FROM qna_likes WHERE run_id = ? AND device_token_hash = ?",
        (run_id, token_hash),
    )


def fetch_submission(
    conn: sqlite3.Connection, run_id: int, submission_id: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM qna_submissions WHERE id = ? AND run_id = ?",
        (submission_id, run_id),
    ).fetchone()


def set_submission_answered(
    conn: sqlite3.Connection, run_id: int, submission_id: int, answered: bool
) -> bool:
    cursor = conn.execute(
        "UPDATE qna_submissions SET answered_at = ? WHERE id = ? AND run_id = ?",
        (utcnow() if answered else None, submission_id, run_id),
    )
    return cursor.rowcount == 1


def delete_submission(
    conn: sqlite3.Connection, run_id: int, submission_id: int
) -> bool:
    cursor = conn.execute(
        "DELETE FROM qna_submissions WHERE id = ? AND run_id = ?",
        (submission_id, run_id),
    )
    return cursor.rowcount == 1


def _submitted_at(row: sqlite3.Row) -> datetime:
    return datetime.fromisoformat(str(row["submitted_at"]).replace("Z", "+00:00"))


def cooldown_remaining(
    conn: sqlite3.Connection, run_id: int, token_hash: str
) -> int:
    row = conn.execute(
        "SELECT submitted_at FROM qna_submissions"
        " WHERE run_id = ? AND device_token_hash = ?"
        " ORDER BY id DESC LIMIT 1",
        (run_id, token_hash),
    ).fetchone()
    if row is None:
        return 0
    elapsed = (datetime.fromisoformat(utcnow()) - _submitted_at(row)).total_seconds()
    remaining = COOLDOWN_SECONDS - elapsed
    return max(0, math.ceil(remaining))


def create_submission(
    conn: sqlite3.Connection,
    run_id: int,
    token_hash: str,
    text: str,
    name: str,
) -> dict:
    submitted_at = utcnow()
    cursor = conn.execute(
        "INSERT INTO qna_submissions"
        " (run_id, device_token_hash, name, text, submitted_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (run_id, token_hash, normalize_name(name), text.strip(), submitted_at),
    )
    return {
        "id": int(cursor.lastrowid or 0),
        "submitted_at": submitted_at,
    }


def like_submission(
    conn: sqlite3.Connection, run: sqlite3.Row, submission_id: int, token_hash: str
) -> dict:
    run_id = int(run["id"])
    if str(run["status"]) != "active":
        raise ValueError(QNA_RUN_ENDED)
    submission = fetch_submission(conn, run_id, submission_id)
    if submission is None:
        raise LookupError(QNA_SUBMISSION_NOT_FOUND)
    if is_device_blocked(conn, run_id, token_hash):
        raise RuntimeError(QNA_DEVICE_BLOCKED)
    if str(submission["device_token_hash"]) == token_hash:
        raise PermissionError(QNA_SELF_LIKE)
    conn.execute(
        "INSERT OR IGNORE INTO qna_likes"
        " (run_id, submission_id, device_token_hash, liked_at)"
        " VALUES (?, ?, ?, ?)",
        (run_id, submission_id, token_hash, utcnow()),
    )
    return student_board_payload(conn, run, token_hash)


def unlike_submission(
    conn: sqlite3.Connection, run: sqlite3.Row, submission_id: int, token_hash: str
) -> dict:
    run_id = int(run["id"])
    if str(run["status"]) != "active":
        raise ValueError(QNA_RUN_ENDED)
    submission = fetch_submission(conn, run_id, submission_id)
    if submission is None:
        raise LookupError(QNA_SUBMISSION_NOT_FOUND)
    if is_device_blocked(conn, run_id, token_hash):
        raise RuntimeError(QNA_DEVICE_BLOCKED)
    conn.execute(
        "DELETE FROM qna_likes WHERE submission_id = ? AND device_token_hash = ?",
        (submission_id, token_hash),
    )
    return student_board_payload(conn, run, token_hash)


def _board_rows(
    conn: sqlite3.Connection, run_id: int, token_hash: str | None
) -> list[dict]:
    counts = like_counts(conn, run_id)
    liked = liked_submission_ids(conn, run_id, token_hash) if token_hash else set()
    rows = conn.execute(
        "SELECT id, device_token_hash, name, text, submitted_at, answered_at"
        " FROM qna_submissions WHERE run_id = ?",
        (run_id,),
    ).fetchall()
    # Rank by like count desc, then newest submission first on ties.
    rows.sort(
        key=lambda row: (
            counts.get(int(row["id"]), 0),
            str(row["submitted_at"]),
            int(row["id"]),
        ),
        reverse=True,
    )
    board = [
        {
            "id": int(row["id"]),
            "name": str(row["name"]) or None,
            "text": str(row["text"]),
            "submitted_at": str(row["submitted_at"]),
            "answered": row["answered_at"] is not None,
            "like_count": counts.get(int(row["id"]), 0),
            "liked": int(row["id"]) in liked,
            "mine": token_hash is not None
            and str(row["device_token_hash"]) == token_hash,
        }
        for row in rows
    ]
    return board


def student_board_payload(
    conn: sqlite3.Connection, run: sqlite3.Row, token_hash: str | None
) -> dict:
    return {
        "id": int(run["id"]),
        "title": str(run["title"]),
        "status": str(run["status"]),
        "submissions_open": submissions_open(run),
        "question_max_length": QUESTION_MAX_LENGTH,
        "name_max_length": NAME_MAX_LENGTH,
        "cooldown_seconds": COOLDOWN_SECONDS,
        "submissions": _board_rows(conn, int(run["id"]), token_hash),
    }


def like_counts(conn: sqlite3.Connection, run_id: int) -> dict[int, int]:
    rows = conn.execute(
        "SELECT submission_id, COUNT(*) AS count FROM qna_likes"
        " WHERE run_id = ? GROUP BY submission_id",
        (run_id,),
    ).fetchall()
    return {int(row["submission_id"]): int(row["count"]) for row in rows}


def liked_submission_ids(
    conn: sqlite3.Connection, run_id: int, token_hash: str
) -> set[int]:
    rows = conn.execute(
        "SELECT submission_id FROM qna_likes"
        " WHERE run_id = ? AND device_token_hash = ?",
        (run_id, token_hash),
    ).fetchall()
    return {int(row["submission_id"]) for row in rows}


def submissions_for_run(
    conn: sqlite3.Connection, run_id: int
) -> list[dict]:
    blocked = blocked_device_hashes(conn, run_id)
    counts = like_counts(conn, run_id)
    rows = conn.execute(
        "SELECT id, device_token_hash, name, text, submitted_at, answered_at"
        " FROM qna_submissions WHERE run_id = ? ORDER BY id",
        (run_id,),
    ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "name": str(row["name"]) or None,
            "text": str(row["text"]),
            "device_reference": device_reference(str(row["device_token_hash"])),
            "submitted_at": str(row["submitted_at"]),
            "answered": row["answered_at"] is not None,
            "blocked": str(row["device_token_hash"]) in blocked,
            "like_count": counts.get(int(row["id"]), 0),
        }
        for row in rows
    ]


def qna_dashboard_payload(conn: sqlite3.Connection, run: sqlite3.Row) -> dict:
    submissions = submissions_for_run(conn, int(run["id"]))
    return {
        "session": session_payload(run),
        "type": "qna",
        "submissions_open": submissions_open(run),
        "submissions": submissions,
        "submission_count": len(submissions),
    }
