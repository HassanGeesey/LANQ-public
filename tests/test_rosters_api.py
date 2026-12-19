import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from lanq.main import create_app


def create_roster(client: TestClient, csv_text: str = "student_id\nA-1\n") -> dict:
    response = client.post(
        "/api/admin/rosters",
        json={"name": "  Group A  ", "csv_text": csv_text},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_roster_endpoints_require_teacher_authentication(client: TestClient) -> None:
    responses = [
        client.get("/api/admin/rosters"),
        client.post("/api/admin/rosters", json={"name": "A", "csv_text": "A"}),
        client.get("/api/admin/rosters/1"),
        client.put("/api/admin/rosters/1", json={"name": "A", "csv_text": "A"}),
        client.patch("/api/admin/rosters/1", json={"name": "B"}),
        client.delete("/api/admin/rosters/1"),
    ]

    assert [response.status_code for response in responses] == [401] * len(responses)


def test_create_list_and_read_roster_with_flexible_headers(
    admin_client: TestClient,
) -> None:
    roster = create_roster(
        admin_client,
        "\ufeffName,Student ID\nAda Lovelace,A-1\nIgnored duplicate,a-1\nBob,B-2\n",
    )

    assert roster["name"] == "Group A"
    assert roster["students"] == [
        {"student_id": "A-1", "name": "Ada Lovelace"},
        {"student_id": "B-2", "name": "Bob"},
    ]
    assert admin_client.get(f"/api/admin/rosters/{roster['id']}").json() == roster
    assert admin_client.get("/api/admin/rosters").json() == [roster]


def test_roster_csv_accepts_id_only_and_unheaded_id_name_rows(
    admin_client: TestClient,
) -> None:
    id_only = create_roster(admin_client, "student_id\nA-1\nB-2\n")
    unheaded = admin_client.post(
        "/api/admin/rosters",
        json={"name": "Unheaded", "csv_text": '"C,1",Cara\nD-2\n'},
    )

    assert [student["name"] for student in id_only["students"]] == ["", ""]
    assert unheaded.status_code == 201
    assert unheaded.json()["students"] == [
        {"student_id": "C,1", "name": "Cara"},
        {"student_id": "D-2", "name": ""},
    ]


def test_roster_csv_reports_each_invalid_row_and_does_not_save(
    admin_client: TestClient,
) -> None:
    response = admin_client.post(
        "/api/admin/rosters",
        json={
            "name": "Broken",
            "csv_text": "student_id,name\nA-1,Ada\n,Missing ID\nB-2,Bob,Extra\n",
        },
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["message"] == "Roster validation failed"
    assert any("Row 3" in error["message"] for error in detail["errors"])
    assert any("Row 4" in error["message"] for error in detail["errors"])
    assert admin_client.get("/api/admin/rosters").json() == []


def test_roster_csv_rejects_empty_oversized_malformed_and_ambiguous_inputs(
    admin_client: TestClient,
) -> None:
    for csv_text in (
        "",
        " \n",
        "a" * 1_000_001,
        '"unclosed\n',
        "name,section\nAda,1\n",
        "student_id,student_id\nA-1,A-2\n",
        "A-1,Ada,extra\n",
    ):
        response = admin_client.post(
            "/api/admin/rosters",
            json={"name": "Invalid", "csv_text": csv_text},
        )
        assert response.status_code == 422, csv_text[:30]
        assert response.json()["detail"]["message"] == "Roster validation failed"
    assert admin_client.get("/api/admin/rosters").json() == []


def test_roster_can_be_renamed_edited_and_deleted(
    admin_client: TestClient,
) -> None:
    roster = create_roster(admin_client)
    roster_id = roster["id"]

    renamed = admin_client.patch(
        f"/api/admin/rosters/{roster_id}", json={"name": "Renamed"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Renamed"
    assert renamed.json()["students"] == roster["students"]

    edited = admin_client.patch(
        f"/api/admin/rosters/{roster_id}",
        json={"csv_text": "id,name\nB-2,Bob\n"},
    )
    assert edited.status_code == 200
    assert edited.json()["name"] == "Renamed"
    assert edited.json()["students"] == [{"student_id": "B-2", "name": "Bob"}]

    replaced = admin_client.put(
        f"/api/admin/rosters/{roster_id}",
        json={"name": "Final", "csv_text": "C-3,Casey\n"},
    )
    assert replaced.status_code == 200
    assert replaced.json()["name"] == "Final"
    assert replaced.json()["students"] == [{"student_id": "C-3", "name": "Casey"}]
    assert admin_client.delete(f"/api/admin/rosters/{roster_id}").json() == {
        "ok": True
    }
    assert admin_client.get("/api/admin/rosters").json() == []
    assert admin_client.get(f"/api/admin/rosters/{roster_id}").status_code == 404


def test_roster_storage_survives_restart_and_does_not_alter_quiz_data(
    admin_client: TestClient, db_path: Path
) -> None:
    roster = create_roster(admin_client, "student_id,name\nA-1,Ada\n")
    quiz_response = admin_client.post(
        "/api/admin/quizzes",
        json={
            "title": "Keep me",
            "questions": [
                {
                    "text": "Question",
                    "options": [
                        {"text": "Yes", "correct": True},
                        {"text": "No", "correct": False},
                    ],
                }
            ],
        },
    )
    assert quiz_response.status_code == 201

    with TestClient(create_app(db_path=db_path)) as restarted:
        login = restarted.post(
            "/api/admin/login",
            json={"username": "ms.Rivera", "password": "correct horse"},
        )
        assert login.status_code == 200
        assert restarted.get("/api/admin/rosters").json() == [roster]
        assert restarted.get("/api/admin/quizzes").json()[0]["title"] == "Keep me"


def test_existing_database_gains_roster_tables_without_losing_quiz_data(
    admin_client: TestClient, db_path: Path
) -> None:
    quiz_response = admin_client.post(
        "/api/admin/quizzes",
        json={
            "title": "Legacy quiz",
            "questions": [
                {
                    "text": "Question",
                    "options": [
                        {"text": "Yes", "correct": True},
                        {"text": "No", "correct": False},
                    ],
                }
            ],
        },
    )
    assert quiz_response.status_code == 201
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE roster_students")
        conn.execute("DROP TABLE rosters")
        conn.commit()

    with TestClient(create_app(db_path=db_path)) as migrated:
        assert migrated.post(
            "/api/admin/login",
            json={"username": "ms.Rivera", "password": "correct horse"},
        ).status_code == 200
        assert migrated.get("/api/admin/quizzes").json()[0]["title"] == "Legacy quiz"
        assert migrated.get("/api/admin/rosters").json() == []
        assert create_roster(migrated)["students"] == [
            {"student_id": "A-1", "name": ""}
        ]
