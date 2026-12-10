from datetime import datetime, timedelta
from typing import Callable

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from lanq.clock import utcnow
from tests.helpers import ROSTER_CSV, answer, joined_student, live, submit


class ShiftedClock:
    def __init__(self) -> None:
        self.now = utcnow()

    def __call__(self) -> str:
        return self.now

    def advance(self, seconds: int) -> None:
        current = datetime.fromisoformat(self.now)
        self.now = (current + timedelta(seconds=seconds)).isoformat()


def csv_export(client: TestClient, session_id: int) -> Response:
    return client.get(f"/api/admin/sessions/{session_id}/export.csv")


def test_heartbeat_keeps_quiz_alive_and_a_30_second_gap_locks_it(
    monkeypatch: pytest.MonkeyPatch,
    running_session: dict,
    student: Callable[[], TestClient],
) -> None:
    clock = ShiftedClock()
    monkeypatch.setattr("lanq.students.utcnow", clock)

    client = joined_student(student)
    question_id = client.get("/api/student/quiz").json()["questions"][0]["id"]

    clock.advance(20)
    assert client.get("/api/student/state").json() == {"state": "quiz"}

    clock.advance(31)
    assert client.get("/api/student/state").json() == {"state": "left"}

    quiz_response = client.get("/api/student/quiz")
    assert quiz_response.status_code == 409
    assert "left the LAN" in quiz_response.json()["detail"]
    assert answer(client, question_id, 0).status_code == 409
    assert submit(client).status_code == 409
    assert client.post(
        "/api/student/join", json={"student_id": "s-001", "name": "Ada"}
    ).status_code == 409

    newcomer = student()
    assert newcomer.post(
        "/api/student/join", json={"student_id": "s-001", "name": "Ada"}
    ).status_code == 409


def test_left_attempt_is_visible_but_excluded_from_results_and_survives_stop(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    running_session: dict,
    student: Callable[[], TestClient],
) -> None:
    clock = ShiftedClock()
    monkeypatch.setattr("lanq.students.utcnow", clock)

    left = joined_student(student, student_id="s-001", name="Ada")
    clock.advance(31)
    assert left.get("/api/student/state").json() == {"state": "left"}

    done = joined_student(student, student_id="s-done", name="Done")
    assert submit(done).status_code == 200

    data = live(admin_client).json()
    roster = {entry["student_id"]: entry for entry in data["roster"]}
    assert roster["s-001"]["status"] == "left"
    assert roster["s-001"]["score"] is None
    assert [entry["student_id"] for entry in data["leaderboard"]] == ["s-done"]
    assert data["accuracy"][0]["participant_count"] == 1

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    assert left.get("/api/student/state").json() == {"state": "left"}

    rows = csv_export(admin_client, running_session["id"]).text.splitlines()
    assert len(rows) == 2
    assert rows[1].startswith("s-done,")


def test_left_student_can_join_again_when_the_teacher_restarts(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    capitals_quiz: dict,
    running_session: dict,
    student: Callable[[], TestClient],
) -> None:
    clock = ShiftedClock()
    monkeypatch.setattr("lanq.students.utcnow", clock)

    client = joined_student(student)
    clock.advance(31)
    assert client.get("/api/student/state").json() == {"state": "left"}

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    restarted = admin_client.post(
        "/api/admin/sessions",
        json={"quiz_id": capitals_quiz["id"], "csv_text": ROSTER_CSV},
    )
    assert restarted.status_code == 201

    assert client.get("/api/student/state").json() == {"state": "join"}
    assert client.post(
        "/api/student/join", json={"student_id": "s-001", "name": "Ada"}
    ).status_code == 201
    assert client.get("/api/student/state").json() == {"state": "quiz"}
