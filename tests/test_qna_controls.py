from collections.abc import Callable

from fastapi.testclient import TestClient

from tests.helpers import create_quiz, start_qna, start_session, submit_qna


def live_payload(admin_client: TestClient) -> dict:
    response = admin_client.get("/api/admin/sessions/live")
    assert response.status_code == 200, response.text
    return response.json()


def test_teacher_can_mark_a_submission_answered_and_unmark(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    client = student()
    assert submit_qna(client, "Why is the sky blue?").status_code == 201
    submission_id = live_payload(admin_client)["submissions"][0]["id"]

    marked = admin_client.post(
        f"/api/admin/qna/submissions/{submission_id}/answered",
        json={"answered": True},
    )
    assert marked.status_code == 200, marked.text
    board = marked.json()
    assert board["submissions"][0]["answered"] is True
    assert board["submissions"][0]["text"] == "Why is the sky blue?"

    unmarked = admin_client.post(
        f"/api/admin/qna/submissions/{submission_id}/answered",
        json={"answered": False},
    )
    assert unmarked.status_code == 200
    assert unmarked.json()["submissions"][0]["answered"] is False

    missing = admin_client.post(
        "/api/admin/qna/submissions/999999/answered", json={"answered": True}
    )
    assert missing.status_code == 404


def test_teacher_can_delete_a_submission(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    first = student()
    second = student()
    assert submit_qna(first, "Duplicate question").status_code == 201
    assert submit_qna(second, "Keep this one").status_code == 201
    submissions = live_payload(admin_client)["submissions"]

    deleted = admin_client.delete(
        f"/api/admin/qna/submissions/{submissions[0]['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    board = deleted.json()
    assert [entry["text"] for entry in board["submissions"]] == ["Keep this one"]
    assert board["submission_count"] == 1

    again = admin_client.delete(
        f"/api/admin/qna/submissions/{submissions[0]['id']}"
    )
    assert again.status_code == 404


def test_teacher_can_block_a_device_for_the_current_run(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    disruptive = student()
    classmate = student()
    assert submit_qna(disruptive, "Spam").status_code == 201
    submission_id = live_payload(admin_client)["submissions"][0]["id"]

    blocked = admin_client.post(
        f"/api/admin/qna/submissions/{submission_id}/block"
    )
    assert blocked.status_code == 200, blocked.text
    board = blocked.json()
    assert board["submissions"][0]["blocked"] is True

    # The blocked device is refused straight away, ahead of any cooldown.
    refused = submit_qna(disruptive, "More spam")
    assert refused.status_code == 403

    # Other devices keep submitting normally.
    assert submit_qna(classmate, "A real question").status_code == 201

    # The block dies with the run: a fresh Q&A accepts the same device again.
    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    start_qna(admin_client, title="Next round")
    assert submit_qna(disruptive, "Question in the new run").status_code == 201
    fresh = live_payload(admin_client)["submissions"]
    assert [entry["text"] for entry in fresh] == ["Question in the new run"]
    assert fresh[0]["blocked"] is False


def test_blocking_a_missing_submission_is_refused(
    admin_client: TestClient,
) -> None:
    start_qna(admin_client)
    missing = admin_client.post("/api/admin/qna/submissions/999999/block")
    assert missing.status_code == 404


def test_teacher_can_close_submissions_without_ending_the_run(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    early = student()
    late = student()
    assert submit_qna(early, "Early question").status_code == 201

    closed = admin_client.post(
        "/api/admin/qna/submissions", json={"open": False}
    )
    assert closed.status_code == 200, closed.text
    board = closed.json()
    assert board["submissions_open"] is False
    # The teacher keeps the full list while submissions are closed.
    assert [entry["text"] for entry in board["submissions"]] == [
        "Early question"
    ]
    assert board["session"]["status"] == "active"
    assert live_payload(admin_client)["submissions_open"] is False

    # Students see the closed state and cannot submit.
    assert late.get("/api/student/state").json() == {"state": "qna_closed"}
    form = late.get("/api/student/qna").json()
    assert form["submissions_open"] is False
    refused = submit_qna(late, "Too late")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Q&A closed"

    # The run is still live: starting another activity is still refused.
    second = admin_client.post("/api/admin/qna/start", json={"title": "Other"})
    assert second.status_code == 409

    # Reopening accepts questions again.
    reopened = admin_client.post(
        "/api/admin/qna/submissions", json={"open": True}
    )
    assert reopened.status_code == 200
    assert reopened.json()["submissions_open"] is True
    assert late.get("/api/student/state").json() == {"state": "qna"}
    assert submit_qna(late, "Just in time").status_code == 201


def test_transcript_keeps_answered_and_blocked_marks_after_the_run_ends(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_qna(admin_client)
    asker = student()
    noisy = student()
    assert submit_qna(asker, "Will this be on the test?").status_code == 201
    assert submit_qna(noisy, "Spam").status_code == 201
    submissions = live_payload(admin_client)["submissions"]
    assert (
        admin_client.post(
            f"/api/admin/qna/submissions/{submissions[0]['id']}/answered",
            json={"answered": True},
        ).status_code
        == 200
    )
    assert (
        admin_client.post(
            f"/api/admin/qna/submissions/{submissions[1]['id']}/block"
        ).status_code
        == 200
    )
    assert admin_client.post("/api/admin/sessions/stop").status_code == 200

    transcript = admin_client.get(
        f"/api/admin/sessions/{run['id']}/dashboard"
    ).json()
    assert transcript["type"] == "qna"
    assert transcript["session"]["status"] == "ended"
    by_text = {entry["text"]: entry for entry in transcript["submissions"]}
    assert by_text["Will this be on the test?"]["answered"] is True
    assert by_text["Spam"]["blocked"] is True
    assert transcript["submissions_open"] is True


def test_qna_controls_refuse_when_no_qna_is_live(
    admin_client: TestClient,
) -> None:
    controls = [
        admin_client.post("/api/admin/qna/submissions", json={"open": False}),
        admin_client.post(
            "/api/admin/qna/submissions/1/answered", json={"answered": True}
        ),
        admin_client.delete("/api/admin/qna/submissions/1"),
        admin_client.post("/api/admin/qna/submissions/1/block"),
    ]
    assert [response.status_code for response in controls] == [409] * 4

    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])
    during_quiz = admin_client.post(
        "/api/admin/qna/submissions", json={"open": False}
    )
    assert during_quiz.status_code == 409


def test_qna_control_pages_expose_the_new_ui_hooks(
    client: TestClient,
) -> None:
    admin_page = client.get("/admin").text
    assert 'id="toggle-qna-submissions"' in admin_page

    student_page = client.get("/").text
    assert 'id="qna-closed"' in student_page
    assert "Q&amp;A closed" in student_page or "Q&A closed" in student_page

def test_teacher_dashboard_and_history_show_like_counts_in_submission_order(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_qna(admin_client)
    a = student()
    b = student()
    c = student()
    s1 = submit_qna(a, "First").json()["id"]
    s2 = submit_qna(b, "Second").json()["id"]
    assert c.post(f"/api/student/qna/submissions/{s2}/like").status_code == 200
    assert a.post(f"/api/student/qna/submissions/{s2}/like").status_code == 200
    assert b.post(f"/api/student/qna/submissions/{s1}/like").status_code == 200

    live = live_payload(admin_client)
    assert [s["id"] for s in live["submissions"]] == [s1, s2]
    assert [s["like_count"] for s in live["submissions"]] == [1, 2]
    assert "liker" not in str(live["submissions"]).lower()
    assert "device_token_hash" not in str(live["submissions"]).lower()

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    history = admin_client.get(f"/api/admin/sessions/{run['id']}/dashboard").json()
    assert [s["id"] for s in history["submissions"]] == [s1, s2]
    assert [s["like_count"] for s in history["submissions"]] == [1, 2]
    assert "liker" not in str(history["submissions"]).lower()


def test_blocking_device_removes_its_prior_likes(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    asker = student()
    liker = student()
    target = submit_qna(asker, "Need answer").json()["id"]
    liker_submission = submit_qna(liker, "I will be blocked").json()["id"]
    assert liker.post(f"/api/student/qna/submissions/{target}/like").status_code == 200
    assert live_payload(admin_client)["submissions"][0]["like_count"] == 1

    blocked = admin_client.post(f"/api/admin/qna/submissions/{liker_submission}/block")
    assert blocked.status_code == 200
    submissions = {s["id"]: s for s in blocked.json()["submissions"]}
    assert submissions[target]["like_count"] == 0
    assert submissions[liker_submission]["blocked"] is True

    # still cannot ask or like after block
    assert liker.post(f"/api/student/qna/submissions/{target}/like").status_code == 403
    refused = submit_qna(liker, "after block")
    assert refused.status_code == 403
