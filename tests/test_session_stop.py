from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from lanq.db import connect
from lanq.lifecycle import stop_session
from tests.helpers import create_quiz, joined_student, start_session


def test_stop_session_returns_none_when_nothing_is_running(
    admin_client: TestClient, db_path: Path
) -> None:
    assert admin_client.get("/api/admin/sessions/current").json()["session"] is None

    with connect(db_path) as conn:
        assert stop_session(conn) is None


def test_stop_session_ends_the_session_and_finalizes_participants(
    admin_client: TestClient,
    db_path: Path,
    student: Callable[[], TestClient],
) -> None:
    quiz = create_quiz(admin_client, "Capitals")
    started = start_session(admin_client, quiz["id"])
    joined_student(student, "s-001", "Ada")

    with connect(db_path) as conn:
        stopped = stop_session(conn)
        assert stopped is not None
        assert int(stopped["id"]) == started["id"]
        assert stopped["status"] == "ended"
        assert stopped["ended_at"] is not None

        participant = conn.execute(
            "SELECT score, submitted_at, finalized_by FROM participants"
        ).fetchone()
        assert participant["score"] == 0
        assert participant["submitted_at"] is not None
        assert participant["finalized_by"] == "stop"

        assert stop_session(conn) is None
