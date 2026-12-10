from fastapi.testclient import TestClient

from tests.helpers import make_question


def poll_payload(**overrides):
    payload = {
        "title": "Mood check",
        "type": "poll",
        "questions": [
            {"text": "How do you feel?", "options": [{"text": "Good"}, {"text": "Tired"}]},
            {"text": "Pace?", "options": [{"text": "Too fast"}, {"text": "Just right"}, {"text": "Too slow"}]},
        ],
    }
    payload.update(overrides)
    return payload


def quiz_body(**overrides):
    payload = {
        "title": "Quiz",
        "type": "quiz",
        "time_limit_seconds": None,
        "questions": [make_question("Q1", ["a", "b"], [0])],
    }
    payload.update(overrides)
    return payload


def test_create_poll_without_correct_answer(admin_client: TestClient) -> None:
    res = admin_client.post("/api/admin/quizzes", json=poll_payload())
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["type"] == "poll"
    assert body["title"] == "Mood check"
    assert body["time_limit_seconds"] is None
    assert len(body["questions"]) == 2
    # no correct flag exposed for poll options
    assert body["questions"][0]["options"] == [{"text": "Good"}, {"text": "Tired"}]


def test_poll_validation_rejects_missing_title_and_bad_options(admin_client: TestClient) -> None:
    bad = poll_payload(title="   ")
    res = admin_client.post("/api/admin/quizzes", json=bad)
    assert res.status_code == 422
    assert any(e["field"] == "title" for e in res.json()["detail"]["errors"])

    bad = poll_payload(questions=[{"text": "Q", "options": [{"text": "only one"}]}])
    res = admin_client.post("/api/admin/quizzes", json=bad)
    assert res.status_code == 422
    assert any("options" in e["field"] for e in res.json()["detail"]["errors"])

    bad = poll_payload(questions=[{"text": "Q", "options": [{"text": str(i)} for i in range(7)]}])
    res = admin_client.post("/api/admin/quizzes", json=bad)
    assert res.status_code == 422


def test_poll_requires_at_least_one_question(admin_client: TestClient) -> None:
    res = admin_client.post("/api/admin/quizzes", json=poll_payload(questions=[]))
    assert res.status_code == 422
    assert any(e["field"] == "questions" for e in res.json()["detail"]["errors"])


def test_poll_rejects_correct_answer(admin_client: TestClient) -> None:
    bad = poll_payload(
        questions=[{"text": "Q", "options": [{"text": "A", "correct": True}, {"text": "B", "correct": False}]}]
    )
    res = admin_client.post("/api/admin/quizzes", json=bad)
    assert res.status_code == 422


def test_library_lists_and_filters_by_type(admin_client: TestClient) -> None:
    q = admin_client.post("/api/admin/quizzes", json=quiz_body(title="Math quiz")).json()
    p = admin_client.post("/api/admin/quizzes", json=poll_payload(title="Mood poll")).json()

    all_items = admin_client.get("/api/admin/quizzes").json()
    assert [i["id"] for i in all_items] == [q["id"], p["id"]]
    assert all_items[0]["type"] == "quiz"
    assert all_items[1]["type"] == "poll"

    quizzes = admin_client.get("/api/admin/quizzes", params={"type": "quiz"}).json()
    assert [i["id"] for i in quizzes] == [q["id"]]
    polls = admin_client.get("/api/admin/quizzes", params={"type": "poll"}).json()
    assert [i["id"] for i in polls] == [p["id"]]


def test_edit_and_delete_poll(admin_client: TestClient) -> None:
    created = admin_client.post("/api/admin/quizzes", json=poll_payload()).json()
    updated = admin_client.put(
        f"/api/admin/quizzes/{created['id']}",
        json=poll_payload(title="Mood check 2", questions=[{"text": "Updated?", "options": [{"text": "Yes"}, {"text": "No"}]}]),
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "Mood check 2"
    assert updated.json()["questions"][0]["text"] == "Updated?"

    deleted = admin_client.delete(f"/api/admin/quizzes/{created['id']}")
    assert deleted.status_code == 200
    assert admin_client.get(f"/api/admin/quizzes/{created['id']}").status_code == 404


def test_quick_create_poll_run_without_saving(admin_client: TestClient) -> None:
    # no template saved
    res = admin_client.post("/api/admin/polls/start", json=poll_payload())
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["type"] == "poll"
    assert body["status"] == "active"
    assert body["title"] == "Mood check"
    # library remains empty
    assert admin_client.get("/api/admin/quizzes").json() == []


def test_quick_create_poll_conflicts_when_active(admin_client: TestClient) -> None:
    first = admin_client.post("/api/admin/polls/start", json=poll_payload(title="First"))
    assert first.status_code == 201
    second = admin_client.post("/api/admin/polls/start", json=poll_payload(title="Second"))
    assert second.status_code == 409


def test_start_saved_poll_without_saving_duplicate(admin_client: TestClient) -> None:
    created = admin_client.post("/api/admin/quizzes", json=poll_payload()).json()
    res = admin_client.post(f"/api/admin/polls/{created['id']}/start")
    assert res.status_code == 201
    body = res.json()
    assert body["type"] == "poll"
    assert body["template_id"] == created["id"]
    # template still exists once
    polls = admin_client.get("/api/admin/quizzes", params={"type": "poll"}).json()
    assert len(polls) == 1
