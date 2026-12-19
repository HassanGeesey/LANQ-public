import sqlite3
from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient

from lanq.main import create_app
from tests.helpers import join


def create_saved_roster(
    admin_client: TestClient, csv_text: str = "student_id,name\nS-001,Ada\n"
) -> dict:
    response = admin_client.post(
        "/api/admin/rosters",
        json={"name": "Room 1", "csv_text": csv_text},
    )
    assert response.status_code == 201, response.text
    return response.json()


def start_with_roster(
    admin_client: TestClient, quiz_id: int, roster_id: int
) -> dict:
    response = admin_client.post(
        "/api/admin/sessions",
        json={"quiz_id": quiz_id, "roster_id": roster_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_saved_roster_can_start_quiz_and_blocks_unlisted_ids(
    admin_client: TestClient,
    capitals_quiz: dict,
    student: Callable[[], TestClient],
) -> None:
    roster = create_saved_roster(
        admin_client, "student_id,name\nS-001,Ada\nS-002,Bob\n"
    )

    session = start_with_roster(
        admin_client, capitals_quiz["id"], roster["id"]
    )
    assert session["roster_id"] == roster["id"]
    assert session["roster_count"] == 2
    assert join(student(), student_id="S-001", name="Ada").status_code == 201

    denied = join(student(), student_id="S-003", name="Nobody")
    assert denied.status_code == 403
    assert "not on the roster" in denied.json()["detail"].lower()


def test_live_saved_roster_changes_membership_and_dashboard_immediately(
    admin_client: TestClient,
    capitals_quiz: dict,
    student: Callable[[], TestClient],
) -> None:
    roster = create_saved_roster(admin_client)
    start_with_roster(admin_client, capitals_quiz["id"], roster["id"])
    ada = student()
    assert join(ada, student_id="S-001", name="Ada").status_code == 201

    renamed = admin_client.patch(
        f"/api/admin/rosters/{roster['id']}",
        json={"csv_text": "student_id,name\nS-001,Ada Updated\nS-002,Bob\n"},
    )
    assert renamed.status_code == 200
    dashboard = admin_client.get("/api/admin/sessions/live").json()
    assert dashboard["session"]["roster_count"] == 2
    assert dashboard["allowed_students"] == [
        {"student_id": "S-001", "name": "Ada Updated"},
        {"student_id": "S-002", "name": "Bob"},
    ]

    updated = admin_client.patch(
        f"/api/admin/rosters/{roster['id']}",
        json={"csv_text": "student_id,name\nS-002,Bob Updated\n"},
    )
    assert updated.status_code == 200

    assert ada.get("/api/student/quiz").status_code == 200
    assert join(ada, student_id="S-001", name="Ada").status_code == 200
    assert join(student(), student_id="S-001", name="Another Ada").status_code == 403
    assert join(student(), student_id="S-002", name="Bob").status_code == 201

    dashboard = admin_client.get("/api/admin/sessions/live").json()
    assert dashboard["session"]["roster_count"] == 1
    assert dashboard["allowed_students"] == [
        {"student_id": "S-002", "name": "Bob Updated"}
    ]


def test_uploaded_roster_can_be_saved_when_starting_quiz(
    admin_client: TestClient,
    capitals_quiz: dict,
) -> None:
    response = admin_client.post(
        "/api/admin/sessions",
        json={
            "quiz_id": capitals_quiz["id"],
            "csv_text": "student_id,name\nS-001,Ada\n",
            "save_roster_name": "Saved during start",
        },
    )

    assert response.status_code == 201, response.text
    session = response.json()
    assert session["roster_id"] is not None
    saved = admin_client.get(
        f"/api/admin/rosters/{session['roster_id']}"
    ).json()
    assert saved["name"] == "Saved during start"
    assert saved["students"] == [{"student_id": "S-001", "name": "Ada"}]


def test_roster_preview_returns_deduplicated_ids_and_names(
    admin_client: TestClient,
) -> None:
    response = admin_client.post(
        "/api/admin/rosters/preview",
        json={
            "csv_text": "Student ID,Name\nS-001,Ada\ns-001,Ignored\nS-002,Bob\n"
        },
    )

    assert response.status_code == 200
    assert response.json()["students"] == [
        {"student_id": "S-001", "name": "Ada"},
        {"student_id": "S-002", "name": "Bob"},
    ]


def test_uploaded_run_keeps_its_roster_when_a_saved_roster_changes(
    admin_client: TestClient,
    capitals_quiz: dict,
    student: Callable[[], TestClient],
) -> None:
    saved = create_saved_roster(admin_client)
    started = admin_client.post(
        "/api/admin/sessions",
        json={
            "quiz_id": capitals_quiz["id"],
            "csv_text": "student_id,name\nS-UPLOAD,Student\n",
        },
    )
    assert started.status_code == 201
    assert started.json()["roster_id"] is None

    updated = admin_client.patch(
        f"/api/admin/rosters/{saved['id']}",
        json={"csv_text": "student_id,name\nS-NEW,New Student\n"},
    )
    assert updated.status_code == 200

    assert join(student(), student_id="S-UPLOAD", name="Student").status_code == 201
    assert join(student(), student_id="S-NEW", name="New Student").status_code == 403


def test_active_roster_cannot_be_deleted(
    admin_client: TestClient,
    capitals_quiz: dict,
) -> None:
    roster = create_saved_roster(admin_client)
    start_with_roster(admin_client, capitals_quiz["id"], roster["id"])

    response = admin_client.delete(f"/api/admin/rosters/{roster['id']}")

    assert response.status_code == 409
    assert admin_client.get(f"/api/admin/rosters/{roster['id']}").status_code == 200


def test_existing_activity_runs_gain_optional_roster_link(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "existing.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE activity_runs (
                id INTEGER PRIMARY KEY,
                type TEXT NOT NULL,
                template_id INTEGER,
                title TEXT NOT NULL,
                config_json TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT
            );
            INSERT INTO activity_runs (
                id, type, template_id, title, config_json, status, started_at
            ) VALUES (1, 'quiz', 7, 'Existing', '{}', 'ended', '2026-01-01');
            """
        )

    with TestClient(create_app(db_path=db_path)):
        pass

    with sqlite3.connect(db_path) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(activity_runs)")
        }
        run = conn.execute(
            "SELECT title, roster_id FROM activity_runs WHERE id = 1"
        ).fetchone()
    assert "roster_id" in columns
    assert run == ("Existing", None)


def test_roster_management_and_saved_roster_start_controls_are_rendered(
    client: TestClient,
) -> None:
    response = client.get("/admin")

    assert response.status_code == 200
    assert 'data-tab="rosters"' in response.text
    assert 'id="rosters-tab"' in response.text
    for element_id in (
        "roster-library",
        "roster-create-button",
        "roster-editor",
        "roster-csv-preview",
        "session-roster-source",
        "save-uploaded-roster",
        "live-roster-membership",
    ):
        assert f'id="{element_id}"' in response.text
