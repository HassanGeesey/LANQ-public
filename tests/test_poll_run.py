from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient

from tests.helpers import create_quiz, start_session


def poll_payload(title: str = "Mood check") -> dict:
    return {
        "title": title,
        "type": "poll",
        "questions": [
            {
                "text": "How do you feel?",
                "options": [{"text": "Good"}, {"text": "Tired"}],
            },
            {
                "text": "Pace?",
                "options": [
                    {"text": "Too fast"},
                    {"text": "Just right"},
                    {"text": "Too slow"},
                ],
            },
        ],
    }


def start_poll(admin_client: TestClient, title: str = "Mood check") -> dict:
    response = admin_client.post(
        "/api/admin/polls/start", json=poll_payload(title)
    )
    assert response.status_code == 201, response.text
    return response.json()


def poll_questions(client: TestClient) -> tuple[dict, list[dict]]:
    response = client.get("/api/student/poll")
    assert response.status_code == 200, response.text
    payload = response.json()
    return payload, payload["questions"]


def all_answers(
    questions: list[dict], positions: list[int] | None = None
) -> list[tuple[int, int]]:
    chosen = positions or [0 for _ in questions]
    return [
        (question["id"], position)
        for question, position in zip(questions, chosen)
    ]


def vote(
    client: TestClient,
    answers: list[tuple[int, int]],
) -> httpx.Response:
    return client.post(
        "/api/student/poll/vote",
        json={
            "answers": [
                {"question_id": question_id, "position": position}
                for question_id, position in answers
            ]
        },
    )


def test_poll_cannot_start_while_a_quiz_is_live(
    admin_client: TestClient,
) -> None:
    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])

    response = admin_client.post("/api/admin/polls/start", json=poll_payload())
    assert response.status_code == 409
    assert "already active" in response.json()["detail"].lower()

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    assert admin_client.post(
        "/api/admin/polls/start", json=poll_payload()
    ).status_code == 201


def test_student_votes_on_all_questions_without_joining(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_poll(admin_client)
    client = student()

    state = client.get("/api/student/state")
    assert state.status_code == 200
    assert state.json() == {"state": "poll"}

    payload, questions = poll_questions(client)
    assert payload["id"] == run["id"]
    assert payload["title"] == "Mood check"
    assert payload["status"] == "active"
    assert payload["voted"] is False
    assert payload["tally"] is None
    assert [question["text"] for question in questions] == [
        "How do you feel?",
        "Pace?",
    ]
    assert questions[0]["options"] == ["Good", "Tired"]

    response = vote(
        client,
        [
            (questions[0]["id"], 0),
            (questions[1]["id"], 1),
        ],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["voted"] is True
    assert body["tally"][0]["options"][0] == {"text": "Good", "count": 1}
    assert body["tally"][0]["options"][1] == {"text": "Tired", "count": 0}
    assert body["tally"][1]["options"][1] == {"text": "Just right", "count": 1}

    assert client.get("/api/student/state").json() == {"state": "voted"}


def test_one_vote_per_question_and_no_vote_changes(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_poll(admin_client)
    client = student()
    _, questions = poll_questions(client)

    assert vote(client, all_answers(questions)).status_code == 201
    duplicate = vote(client, all_answers(questions, [1, 1]))
    assert duplicate.status_code == 409

    payload, _ = poll_questions(client)
    assert payload["tally"][0]["options"][0]["count"] == 1
    assert payload["tally"][0]["options"][1]["count"] == 0


def test_a_vote_must_answer_every_question(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_poll(admin_client)
    client = student()
    _, questions = poll_questions(client)

    partial = vote(client, [(questions[0]["id"], 0)])
    assert partial.status_code == 422
    assert client.get("/api/student/state").json() == {"state": "poll"}


def test_vote_validation_rejects_unknown_questions_and_bad_positions(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_poll(admin_client)
    client = student()
    _, questions = poll_questions(client)

    assert vote(client, []).status_code == 422
    assert vote(client, [(9999, 0)]).status_code == 422
    assert vote(client, [(questions[0]["id"], 99)]).status_code == 422
    repeated = client.post(
        "/api/student/poll/vote",
        json={
            "answers": [
                {"question_id": questions[0]["id"], "position": 0},
                {"question_id": questions[0]["id"], "position": 1},
            ]
        },
    )
    assert repeated.status_code == 422
    assert client.get("/api/student/state").json() == {"state": "poll"}


def test_teacher_can_hide_reveal_and_hide_again(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_poll(admin_client)
    client = student()
    _, questions = poll_questions(client)
    assert vote(client, all_answers(questions)).status_code == 201
    assert poll_questions(client)[0]["tally"] is not None

    hidden = admin_client.post(
        "/api/admin/polls/results", json={"visible": False}
    )
    assert hidden.status_code == 200
    assert hidden.json()["results_visible"] is False
    assert hidden.json()["tally"][0]["options"][0]["count"] == 1

    payload, _ = poll_questions(client)
    assert payload["voted"] is True
    assert payload["results_visible"] is False
    assert payload["tally"] is None

    revealed = admin_client.post(
        "/api/admin/polls/results", json={"visible": True}
    )
    assert revealed.status_code == 200
    assert revealed.json()["results_visible"] is True
    assert poll_questions(client)[0]["tally"] is not None

    assert admin_client.post(
        "/api/admin/polls/results", json={"visible": False}
    ).status_code == 200
    assert poll_questions(client)[0]["tally"] is None


def test_live_dashboard_shows_the_tally_and_vote_count(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_poll(admin_client)
    client = student()
    _, questions = poll_questions(client)
    assert vote(client, all_answers(questions)).status_code == 201

    data = admin_client.get("/api/admin/sessions/live").json()
    assert data["type"] == "poll"
    assert data["session"]["type"] == "poll"
    assert data["vote_count"] == 1
    assert data["results_visible"] is True
    assert data["tally"][0]["options"][0] == {"text": "Good", "count": 1}
    assert data["tally"][0]["total"] == 1


def test_stopping_a_poll_keeps_the_final_tally_for_voters(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_poll(admin_client)
    voter = student()
    _, questions = poll_questions(voter)
    assert vote(voter, all_answers(questions, [1, 1])).status_code == 201

    assert admin_client.post(
        "/api/admin/polls/results", json={"visible": False}
    ).status_code == 200

    stopped = admin_client.post("/api/admin/sessions/stop")
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "ended"

    assert voter.get("/api/student/state").json() == {"state": "poll_ended"}
    final = voter.get("/api/student/poll").json()
    assert final["status"] == "ended"
    assert final["results_visible"] is True
    assert final["tally"][0]["options"][1] == {"text": "Tired", "count": 1}

    outsider = student()
    assert outsider.get("/api/student/state").json() == {"state": "no_quiz"}
    assert outsider.get("/api/student/poll").status_code == 409


def test_poll_history_and_export_keep_the_tally(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_poll(admin_client)
    client = student()
    _, questions = poll_questions(client)
    assert vote(
        client,
        [(questions[0]["id"], 0), (questions[1]["id"], 2)],
    ).status_code == 201
    assert admin_client.post("/api/admin/sessions/stop").status_code == 200

    history = admin_client.get("/api/admin/sessions/history").json()
    entry = next(item for item in history if item["id"] == run["id"])
    assert entry["type"] == "poll"
    assert entry["status"] == "ended"

    exported = admin_client.get(f"/api/admin/sessions/{run['id']}/export.csv")
    assert exported.status_code == 200
    assert exported.text.splitlines()[0] == "Question,Option,Votes"
    assert "How do you feel?,Good,1" in exported.text
    assert "How do you feel?,Tired,0" in exported.text
    assert "Pace?,Too slow,1" in exported.text

    drilldown = admin_client.get(f"/api/admin/sessions/{run['id']}/dashboard")
    assert drilldown.status_code == 200
    assert drilldown.json()["type"] == "poll"
    assert drilldown.json()["tally"][0]["options"][0] == {"text": "Good", "count": 1}

    deleted = admin_client.delete(f"/api/admin/sessions/{run['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert admin_client.get(f"/api/admin/sessions/{run['id']}/dashboard").status_code == 404
    assert admin_client.get(f"/api/admin/sessions/{run['id']}/export.csv").status_code == 404


def test_poll_endpoints_refuse_when_no_poll_is_live(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    client = student()
    assert client.get("/api/student/poll").status_code == 409
    assert vote(client, [(1, 0)]).status_code == 409
    assert admin_client.post(
        "/api/admin/polls/results", json={"visible": False}
    ).status_code == 409

    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])
    assert client.get("/api/student/poll").status_code == 409
    assert vote(client, [(1, 0)]).status_code == 409
    assert admin_client.post(
        "/api/admin/polls/results", json={"visible": False}
    ).status_code == 409


def test_poll_run_snapshot_has_no_timer(
    admin_client: TestClient,
) -> None:
    run = start_poll(admin_client)
    assert run["type"] == "poll"
    assert run["time_limit_seconds"] is None
    assert run["question_count"] == 2
    assert run["roster_count"] == 0
