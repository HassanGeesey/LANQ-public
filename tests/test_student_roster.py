from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient

from tests.helpers import COOKIE, join


def start_with_csv(
    admin_client: TestClient, quiz_id: int, csv_text: str
) -> httpx.Response:
    return admin_client.post(
        "/api/admin/sessions",
        json={"quiz_id": quiz_id, "csv_text": csv_text},
    )


def test_roster_template_is_available_from_the_admin_page(
    client: TestClient,
) -> None:
    page = client.get("/admin")
    template = client.get("/static/student-ids-template.csv")

    assert 'id="roster-template-button"' in page.text
    assert template.status_code == 200
    assert template.text == "student_id\n"


def test_session_start_requires_a_csv(
    admin_client: TestClient, capitals_quiz: dict
) -> None:
    response = admin_client.post(
        "/api/admin/sessions", json={"quiz_id": capitals_quiz["id"]}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["message"] == "Validation failed"
    current = admin_client.get("/api/admin/sessions/current").json()
    assert current["session"] is None


def test_invalid_csv_is_refused(
    admin_client: TestClient, capitals_quiz: dict
) -> None:
    for csv_text in ("", "   ", ",,,\n", '"unclosed\n'):
        response = start_with_csv(admin_client, capitals_quiz["id"], csv_text)

        assert response.status_code == 422, csv_text
        detail = response.json()["detail"]
        assert detail["message"] == "Roster validation failed"
        assert detail["errors"][0]["field"] == "csv_text", detail

    current = admin_client.get("/api/admin/sessions/current").json()
    assert current["session"] is None


def test_roster_match_ignores_case_and_deduplicates_ids(
    admin_client: TestClient,
    capitals_quiz: dict,
    student: Callable[[], TestClient],
) -> None:
    started = start_with_csv(
        admin_client,
        capitals_quiz["id"],
        "Student_ID,Name\nS-001,Ada\ns-001,Ada Again\n S-002 ,Bob\n\n",
    )
    assert started.status_code == 201, started.text
    assert started.json()["roster_count"] == 2
    first = student()
    second = student()
    duplicate = student()

    assert join(first, student_id="S-001", name="Ada").status_code == 201
    assert join(second, student_id=" s-002 ", name="Bob").status_code == 201
    denied = join(duplicate, student_id="S-001", name="Eve")
    assert denied.status_code == 409
    assert "already joined" in denied.json()["detail"].lower()
    assert duplicate.cookies.get(COOKIE) is None
    assert second.get("/api/student/quiz").status_code == 200


def test_id_not_on_roster_cannot_join(
    running_session: dict, student: Callable[[], TestClient]
) -> None:
    client = student()

    response = join(client, student_id="not-listed", name="Nobody")

    assert response.status_code == 403
    assert "not on the roster" in response.json()["detail"].lower()
    assert client.cookies.get(COOKIE) is None
    assert client.get("/api/student/state").json() == {"state": "join"}
    assert client.get("/api/student/quiz").status_code == 401


def test_rejoin_with_different_case_keeps_attempt(
    running_session: dict, student: Callable[[], TestClient]
) -> None:
    client = student()
    assert join(client, student_id="S-001", name="Ada").status_code == 201
    token = client.cookies.get(COOKIE)

    again = join(client, student_id="s-001", name="Ada")

    assert again.status_code == 200
    assert client.cookies.get(COOKIE) == token
