from fastapi.testclient import TestClient

from tests.helpers import create_quiz, start_session


def test_admin_shell_has_dashboard_library_files_history_account_only(client: TestClient) -> None:
    response = client.get("/admin")
    assert response.status_code == 200
    for tab in ("dashboard", "library", "files", "history", "account"):
        assert f'data-tab="{tab}"' in response.text
    assert 'data-tab="session"' not in response.text
    assert "Live session" not in response.text


def test_idle_dashboard_shows_quiz_quick_start(client: TestClient) -> None:
    response = client.get("/admin")
    assert response.status_code == 200
    # Quick-start controls live on the dashboard (idle state).
    assert 'id="session-quiz-select"' in response.text
    assert 'id="start-session-button"' in response.text
    assert 'id="session-roster-file"' in response.text
    assert "Start a new session" in response.text or "Quick start" in response.text


def test_dashboard_contains_live_join_and_results_when_active(admin_client: TestClient) -> None:
    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])
    page = admin_client.get("/admin")
    assert page.status_code == 200
    # Live controls and results are both on the dashboard.
    assert 'id="session-qr"' in page.text
    assert 'id="session-join-url"' in page.text
    assert 'id="live-results"' in page.text
    assert 'id="stop-session-button"' in page.text


def test_student_root_shows_no_activity_when_idle(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "no activity running" in response.text.lower()


def test_student_root_state_is_join_when_quiz_active(admin_client: TestClient) -> None:
    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])
    state = admin_client.get("/api/student/state")
    assert state.status_code == 200
    assert state.json()["state"] == "join"
