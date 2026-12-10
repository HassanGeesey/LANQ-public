import json
import sqlite3

from pydantic import BaseModel

from lanq.clock import utcnow
from lanq.sessions import active_session, session_payload, snapshot_of

NO_ACTIVE_POLL = "There is no active poll"
ALREADY_VOTED = "You have already voted"
POLL_VOTE_VALIDATION_FAILED = "Poll vote validation failed"


class VoteIn(BaseModel):
    question_id: int
    position: int


class PollVoteIn(BaseModel):
    answers: list[VoteIn]


class PollResultsIn(BaseModel):
    visible: bool


def poll_questions(snapshot: dict) -> list[dict]:
    return [
        {
            "id": int(question["id"]),
            "text": str(question["text"]),
            "options": [str(option) for option in question["options"]],
        }
        for question in snapshot["questions"]
    ]


def results_visible(run: sqlite3.Row) -> bool:
    if str(run["status"]) == "ended":
        return True
    return bool(snapshot_of(run).get("show_results", True))


def has_voted(conn: sqlite3.Connection, run_id: int, token: str | None) -> bool:
    if not token:
        return False
    row = conn.execute(
        "SELECT 1 FROM poll_votes WHERE run_id = ? AND token = ? LIMIT 1",
        (run_id, token),
    ).fetchone()
    return row is not None


def latest_activity_run(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM activity_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()


def ended_poll_for_token(
    conn: sqlite3.Connection, token: str | None
) -> sqlite3.Row | None:
    latest = latest_activity_run(conn)
    if (
        latest is not None
        and str(latest["type"]) == "poll"
        and str(latest["status"]) == "ended"
        and has_voted(conn, int(latest["id"]), token)
    ):
        return latest
    return None


def poll_run_for_student(
    conn: sqlite3.Connection, token: str | None
) -> sqlite3.Row | None:
    active = active_session(conn)
    if active is not None:
        return active if str(active["type"]) == "poll" else None
    return ended_poll_for_token(conn, token)


def vote_errors(snapshot: dict, answers: list[VoteIn]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    if not answers:
        return [{"field": "answers", "message": "Choose at least one answer"}]
    questions = {
        int(question["id"]): question for question in snapshot["questions"]
    }
    seen: set[int] = set()
    for index, answer in enumerate(answers):
        prefix = f"answers[{index}]"
        question = questions.get(answer.question_id)
        if question is None:
            errors.append(
                {"field": f"{prefix}.question_id", "message": "Unknown question"}
            )
            continue
        if not 0 <= answer.position < len(question["options"]):
            errors.append(
                {"field": f"{prefix}.position", "message": "Invalid option position"}
            )
        if answer.question_id in seen:
            errors.append(
                {"field": f"{prefix}.question_id", "message": "Question is repeated"}
            )
        seen.add(answer.question_id)
    if seen != set(questions):
        errors.append(
            {"field": "answers", "message": "Answer every question before voting"}
        )
    return errors


def tally_for_run(conn: sqlite3.Connection, run: sqlite3.Row) -> list[dict]:
    snapshot = snapshot_of(run)
    counts: dict[tuple[int, int], int] = {}
    for row in conn.execute(
        "SELECT question_id, option_index FROM poll_votes WHERE run_id = ?",
        (int(run["id"]),),
    ):
        key = (int(row["question_id"]), int(row["option_index"]))
        counts[key] = counts.get(key, 0) + 1
    tally: list[dict] = []
    for question in snapshot["questions"]:
        question_id = int(question["id"])
        options = [str(option) for option in question["options"]]
        option_counts = {
            index: counts.get((question_id, index), 0)
            for index in range(len(options))
        }
        tally.append(
            {
                "question_id": question_id,
                "text": str(question["text"]),
                "options": [
                    {"text": option, "count": option_counts[index]}
                    for index, option in enumerate(options)
                ],
                "total": sum(option_counts.values()),
            }
        )
    return tally


def vote_count(conn: sqlite3.Connection, run_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(DISTINCT token) AS count FROM poll_votes WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    return int(row["count"]) if row is not None else 0


def poll_payload(
    conn: sqlite3.Connection, run: sqlite3.Row, token: str | None
) -> dict:
    snapshot = snapshot_of(run)
    voted = has_voted(conn, int(run["id"]), token)
    visible = results_visible(run)
    return {
        "id": int(run["id"]),
        "title": str(snapshot["title"]),
        "status": str(run["status"]),
        "voted": voted,
        "results_visible": visible,
        "server_time": utcnow(),
        "questions": poll_questions(snapshot),
        "tally": tally_for_run(conn, run) if voted and visible else None,
    }


def poll_dashboard_payload(conn: sqlite3.Connection, run: sqlite3.Row) -> dict:
    return {
        "session": session_payload(run),
        "type": "poll",
        "tally": tally_for_run(conn, run),
        "results_visible": results_visible(run),
        "vote_count": vote_count(conn, int(run["id"])),
    }


def cast_vote(
    conn: sqlite3.Connection,
    run: sqlite3.Row,
    token: str,
    answers: list[VoteIn],
) -> None:
    now = utcnow()
    for answer in answers:
        conn.execute(
            "INSERT INTO poll_votes"
            " (run_id, question_id, option_index, token, voted_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (int(run["id"]), answer.question_id, answer.position, token, now),
        )


def set_results_visible(
    conn: sqlite3.Connection, run: sqlite3.Row, visible: bool
) -> None:
    snapshot = snapshot_of(run)
    snapshot["show_results"] = visible
    conn.execute(
        "UPDATE activity_runs SET config_json = ? WHERE id = ?",
        (json.dumps(snapshot), int(run["id"])),
    )
