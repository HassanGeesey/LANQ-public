from collections.abc import Callable
import time

from fastapi.testclient import TestClient

from tests.helpers import create_quiz, start_qna, start_session, submit_qna


def test_qna_start_is_refused_while_another_activity_is_live(
    admin_client: TestClient,
) -> None:
    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])

    refused = admin_client.post("/api/admin/qna/start", json={"title": "Blocked"})
    assert refused.status_code == 409
    assert "stop it first" in refused.json()["detail"].lower()

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    run = start_qna(admin_client)
    assert run["type"] == "qna"
    assert run["status"] == "active"
    assert run["title"] == "Ask the class"
    assert run["question_count"] == 0

    again = admin_client.post("/api/admin/qna/start", json={"title": "Second"})
    assert again.status_code == 409


def test_starting_qna_without_a_title_gets_a_default(
    admin_client: TestClient,
) -> None:
    run = start_qna(admin_client, title="   ")
    assert run["title"] == "Q&A"


def test_student_can_submit_anonymously_or_with_a_volunteered_name(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    anonymous = student()
    named = student()

    assert anonymous.get("/api/student/state").json() == {"state": "qna"}
    form = anonymous.get("/api/student/qna").json()
    assert form["title"] == "Ask the class"
    assert form["question_max_length"] == 500
    assert form["submissions"] == []

    first = submit_qna(anonymous, "Why is the sky blue?")
    assert first.status_code == 201, first.text
    assert first.json()["submitted"] is True
    assert first.json()["submitted_at"]

    second = submit_qna(named, "What is the next chapter?", name="Ada")
    assert second.status_code == 201, second.text

    board = anonymous.get("/api/student/qna").json()["submissions"]
    assert [entry["text"] for entry in board] == [
        "What is the next chapter?",
        "Why is the sky blue?",
    ]
    assert board[0]["name"] == "Ada"
    assert board[0]["answered"] is False
    assert board[0]["like_count"] == 0
    assert board[0]["liked"] is False
    assert board[0]["mine"] is False
    assert board[1]["name"] is None
    assert board[1]["mine"] is True
    assert "device_reference" not in board[0]
    assert "device_token_hash" not in board[0]

    named_board = named.get("/api/student/qna").json()["submissions"]
    mine_flags = {entry["text"]: entry["mine"] for entry in named_board}
    assert mine_flags["What is the next chapter?"] is True
    assert mine_flags["Why is the sky blue?"] is False

    data = admin_client.get("/api/admin/sessions/live").json()
    assert data["type"] == "qna"
    assert data["session"]["title"] == "Ask the class"
    assert data["submission_count"] == 2
    submissions = data["submissions"]
    assert submissions[0]["text"] == "Why is the sky blue?"
    assert submissions[0]["name"] is None
    assert submissions[0]["device_reference"]
    assert submissions[0]["submitted_at"]
    assert submissions[0]["like_count"] == 0
    assert submissions[1]["text"] == "What is the next chapter?"
    assert submissions[1]["name"] == "Ada"
    assert submissions[0]["device_reference"] != submissions[1]["device_reference"]


def test_question_length_is_capped_at_500_characters(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    client = student()

    too_long = submit_qna(client, "x" * 501)
    assert too_long.status_code == 422
    assert any(
        error["field"] == "text" for error in too_long.json()["detail"]["errors"]
    )

    empty = submit_qna(client, "   ")
    assert empty.status_code == 422

    allowed = submit_qna(client, "x" * 500)
    assert allowed.status_code == 201, allowed.text


def test_one_device_is_throttled_and_keeps_a_stable_reference(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    client = student()
    other = student()

    assert submit_qna(client, "First question").status_code == 201
    throttled = submit_qna(client, "Too soon")
    assert throttled.status_code == 429
    assert "wait" in throttled.json()["detail"].lower()
    assert int(throttled.headers["Retry-After"]) >= 1

    time.sleep(15.5)
    assert submit_qna(client, "After the pause").status_code == 201

    # Another browser has its own device token and is not throttled.
    assert submit_qna(other, "Different device").status_code == 201

    submissions = admin_client.get("/api/admin/sessions/live").json()["submissions"]
    assert [entry["text"] for entry in submissions] == [
        "First question",
        "After the pause",
        "Different device",
    ]
    assert submissions[0]["device_reference"] == submissions[1]["device_reference"]
    assert submissions[0]["device_reference"] != submissions[2]["device_reference"]


def test_qna_submissions_are_retained_with_the_ended_run(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_qna(admin_client)
    client = student()
    assert submit_qna(client, "Will this be on the test?").status_code == 201
    assert admin_client.post("/api/admin/sessions/stop").status_code == 200

    history = admin_client.get("/api/admin/sessions/history").json()
    entry = next(item for item in history if item["id"] == run["id"])
    assert entry["type"] == "qna"
    assert entry["status"] == "ended"

    transcript = admin_client.get(
        f"/api/admin/sessions/{run['id']}/dashboard"
    ).json()
    assert transcript["type"] == "qna"
    assert [item["text"] for item in transcript["submissions"]] == [
        "Will this be on the test?"
    ]

    exported = admin_client.get(f"/api/admin/sessions/{run['id']}/export.csv")
    assert exported.status_code == 200
    assert exported.text.splitlines()[0] == "Device,Name,Question,Submitted"
    assert "Will this be on the test?" in exported.text

    deleted = admin_client.delete(f"/api/admin/sessions/{run['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert admin_client.get(f"/api/admin/sessions/{run['id']}/dashboard").status_code == 404
    assert admin_client.get(f"/api/admin/sessions/{run['id']}/export.csv").status_code == 404


def test_qna_endpoints_refuse_when_no_qna_is_live(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    client = student()
    assert client.get("/api/student/qna").status_code == 409
    assert submit_qna(client, "Anyone there?").status_code == 409

    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])
    assert client.get("/api/student/qna").status_code == 409
    assert submit_qna(client, "Anyone there?").status_code == 409


def test_qna_pages_expose_the_form_counter_and_teacher_board(
    client: TestClient,
) -> None:
    student_page = client.get("/").text
    assert 'id="qna-view"' in student_page
    assert 'id="qna-counter"' in student_page
    assert 'maxlength="500"' in student_page

    admin_page = client.get("/admin").text
    assert 'id="start-qna-button"' in admin_page
    assert 'id="qna-results"' in admin_page
    assert 'id="qna-submission-list"' in admin_page
 

def test_student_board_ranks_by_likes_then_newest_and_allows_toggle(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    a = student()
    b = student()
    c = student()
    d = student()
    s1 = submit_qna(a, "First question").json()["id"]
    s2 = submit_qna(b, "Second question").json()["id"]
    s3 = submit_qna(c, "Third question").json()["id"]

    # c and d like second; c likes first. a owns first so cannot like it.
    assert c.post(f"/api/student/qna/submissions/{s1}/like").status_code == 200
    assert c.post(f"/api/student/qna/submissions/{s2}/like").status_code == 200
    liked = d.post(f"/api/student/qna/submissions/{s2}/like")
    assert liked.status_code == 200
    board = liked.json()["submissions"]
    assert [entry["text"] for entry in board] == [
        "Second question",
        "First question",
        "Third question",
    ]
    by_text = {entry["text"]: entry for entry in board}
    assert by_text["Second question"]["like_count"] == 2
    assert by_text["Second question"]["liked"] is True
    assert by_text["First question"]["like_count"] == 1
    assert by_text["First question"]["liked"] is False
    assert by_text["Third question"]["liked"] is False
    assert by_text["Third question"]["mine"] is False

    # unlike toggles and moves ranking
    unliked = d.post(f"/api/student/qna/submissions/{s2}/unlike")
    assert unliked.status_code == 200
    board = unliked.json()["submissions"]
    by_text = {entry["text"]: entry for entry in board}
    assert by_text["Second question"]["like_count"] == 1
    assert by_text["Second question"]["liked"] is False


def test_student_cannot_like_own_question_and_blocked_device_cannot_like(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    start_qna(admin_client)
    owner = student()
    other = student()
    own_id = submit_qna(owner, "My question").json()["id"]
    other_id = submit_qna(other, "Other question").json()["id"]

    self_like = owner.post(f"/api/student/qna/submissions/{own_id}/like")
    assert self_like.status_code == 409
    assert "own question" in self_like.json()["detail"].lower()

    # block other device; existing likes removed, new likes refused
    assert other.post(f"/api/student/qna/submissions/{own_id}/like").status_code == 200
    before = live_payload_like_counts(admin_client)
    assert before[own_id] == 1

    block = admin_client.post(
        f"/api/admin/qna/submissions/{other_id}/block"
    )
    assert block.status_code == 200
    after = live_payload_like_counts(admin_client)
    assert after[own_id] == 0

    refused = other.post(f"/api/student/qna/submissions/{own_id}/like")
    assert refused.status_code == 403
    assert "blocked" in refused.json()["detail"].lower()


def test_likes_allowed_when_closed_but_refused_after_run_ends(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_qna(admin_client)
    a = student()
    b = student()
    submission_id = submit_qna(a, "Can I still like this?").json()["id"]

    closed = admin_client.post("/api/admin/qna/submissions", json={"open": False})
    assert closed.status_code == 200
    liked = b.post(f"/api/student/qna/submissions/{submission_id}/like")
    assert liked.status_code == 200
    assert liked.json()["submissions"][0]["like_count"] == 1

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    ended = b.post(f"/api/student/qna/submissions/{submission_id}/like")
    assert ended.status_code == 409

    history = admin_client.get(f"/api/admin/sessions/{run['id']}/dashboard").json()
    assert history["submissions"][0]["like_count"] == 1


def test_deleting_submission_or_run_removes_likes(
    admin_client: TestClient, student: Callable[[], TestClient]
) -> None:
    run = start_qna(admin_client)
    a = student()
    b = student()
    c = student()
    s1 = submit_qna(a, "Delete me").json()["id"]
    s2 = submit_qna(c, "Keep run cleanup").json()["id"]
    assert b.post(f"/api/student/qna/submissions/{s1}/like").status_code == 200
    assert b.post(f"/api/student/qna/submissions/{s2}/like").status_code == 200

    deleted = admin_client.delete(f"/api/admin/qna/submissions/{s1}")
    assert deleted.status_code == 200
    assert [s["id"] for s in deleted.json()["submissions"]] == [s2]

    # confirm deleted id cannot be liked (404)
    missing = b.post(f"/api/student/qna/submissions/{s1}/like")
    assert missing.status_code == 404

    assert admin_client.post("/api/admin/sessions/stop").status_code == 200
    assert admin_client.delete(f"/api/admin/sessions/{run['id']}").status_code == 200
    # no crash / cascade worked; recreate DB state by starting new run
    start_qna(admin_client, title="fresh")
    fresh = b.get("/api/student/qna").json()
    assert fresh["submissions"] == []


def live_payload_like_counts(admin_client: TestClient) -> dict[int, int]:
    data = admin_client.get("/api/admin/sessions/live").json()
    return {entry["id"]: entry["like_count"] for entry in data["submissions"]}
 

def test_qna_student_page_exposes_board_and_privacy_copy(client: TestClient) -> None:
    page = client.get("/").text
    for marker in (
        'id="qna-board-list"',
        'id="qna-ask-button"',
        'Ask question',
        'id="qna-compose"',
        'id="qna-cancel-button"',
        'Questions are visible to the class while this Q&amp;A is live.',
        'Your name, if you add one, is shown to the class. Likes are anonymous.',
    ):
        assert marker in page, marker

    js = client.get("/static/js/student.js").text
    for marker in ("Like", "Unlike", "Your question", "qna-like-button"):
        assert marker in js, marker

    admin_js = client.get("/static/js/admin.js").text
    assert "like_count" in admin_js
    assert "likes" in admin_js
