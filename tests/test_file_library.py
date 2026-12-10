from pathlib import Path

from fastapi.testclient import TestClient

from tests.helpers import create_quiz, start_session


def _upload(
    admin_client: TestClient,
    *,
    name: str = "notes.txt",
    content: bytes = b"hello",
    title: str | None = "My Notes",
    description: str | None = "A file",
    content_type: str = "text/plain",
):
    data = {}
    if title is not None:
        data["title"] = title
    if description is not None:
        data["description"] = description
    return admin_client.post(
        "/api/admin/files",
        data=data,
        files={"file": (name, content, content_type)},
    )


def test_file_endpoints_require_authentication(client: TestClient) -> None:
    requests = [
        ("GET", "/api/admin/files", None, None),
        ("DELETE", "/api/admin/files/1", None, None),
    ]
    for method, path, json_body, files in requests:
        response = client.request(method, path, json=json_body)
        assert response.status_code == 401, (method, path)

    upload = client.post("/api/admin/files", files={"file": ("x.txt", b"x", "text/plain")})
    assert upload.status_code == 401

    # public list/download are student-facing (no admin auth)
    public = client.get("/api/student/files")
    assert public.status_code == 200


def test_upload_list_download_and_delete_file(admin_client: TestClient) -> None:
    uploaded = _upload(admin_client, name="hello.txt", content=b"hello world", title="Hello", description="Desc")
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    assert body["title"] == "Hello"
    assert body["description"] == "Desc"
    assert body["original_name"] == "hello.txt"
    assert body["size_bytes"] == 11
    assert isinstance(body["id"], int)
    assert "uploaded_at" in body
    assert body["download_url"] == f"/api/student/files/{body['id']}/download"

    listing = admin_client.get("/api/admin/files")
    assert listing.status_code == 200
    items = listing.json()
    assert len(items) == 1
    assert items[0]["id"] == body["id"]
    assert items[0]["title"] == "Hello"
    assert items[0]["description"] == "Desc"
    assert items[0]["size_bytes"] == 11

    download = admin_client.get(body["download_url"])
    assert download.status_code == 200
    assert download.content == b"hello world"
    assert download.headers["content-type"].startswith("application/octet-stream")
    assert "attachment" in download.headers["content-disposition"].lower()
    assert "filename=" in download.headers["content-disposition"].lower()
    assert download.headers["x-content-type-options"] == "nosniff"

    deleted = admin_client.delete(f"/api/admin/files/{body['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}

    assert admin_client.get("/api/admin/files").json() == []
    missing = admin_client.get(body["download_url"])
    assert missing.status_code == 404


def test_files_list_is_newest_first(admin_client: TestClient) -> None:
    first = _upload(admin_client, name="a.txt", content=b"a", title="First")
    assert first.status_code == 201
    second = _upload(admin_client, name="b.txt", content=b"b", title="Second")
    assert second.status_code == 201

    items = admin_client.get("/api/admin/files").json()
    assert [item["title"] for item in items] == ["Second", "First"]


def test_upload_rejects_file_over_configured_cap(admin_client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("LANQ_FILE_MAX_MB", "1")
    ok = _upload(admin_client, name="small.bin", content=b"x" * 1024, title="Small")
    assert ok.status_code == 201, ok.text

    too_big = _upload(admin_client, name="big.bin", content=b"x" * (1024 * 1024 + 1), title="Big")
    assert too_big.status_code == 413
    detail = too_big.json()["detail"]
    assert "1 MB" in detail
    assert "too large" in detail.lower()

    # big file was not stored/listed
    items = admin_client.get("/api/admin/files").json()
    assert [item["title"] for item in items] == ["Small"]


def test_download_filename_is_sanitised_and_paths_cannot_escape(
    admin_client: TestClient, tmp_path: Path
) -> None:
    nasty = _upload(
        admin_client,
        name='../../evil\r\n".txt',
        content=b"payload",
        title="Nasty",
    )
    assert nasty.status_code == 201, nasty.text
    body = nasty.json()
    # original_name stored as sanitized basename (no path segments)
    assert "/" not in body["original_name"]
    assert "\\" not in body["original_name"]
    assert ".." not in body["original_name"]

    download = admin_client.get(body["download_url"])
    assert download.status_code == 200
    disp = download.headers["content-disposition"]
    assert "attachment" in disp.lower()
    assert ".." not in disp
    assert "/" not in disp.split("filename=")[-1]
    assert "\\" not in disp

    # direct traversal attempt via stored-name route shape is not possible (id-based),
    # but ensure a bogus id doesn't leak anything.
    assert admin_client.get("/api/student/files/999999/download").status_code == 404


def test_files_are_stored_under_app_data_and_survive_restart(tmp_path: Path, monkeypatch) -> None:
    # simulate frozen/app-data style layout by giving explicit paths
    from lanq.main import create_app

    db_path = tmp_path / "data" / "lanq.db"
    files_dir = tmp_path / "data" / "files"
    app = create_app(db_path=db_path, files_dir_path=files_dir)

    with TestClient(app) as client:
        setup = client.post("/api/admin/setup", json={"username": "t", "password": "pw"})
        assert setup.status_code == 201
        login = client.post("/api/admin/login", json={"username": "t", "password": "pw"})
        assert login.status_code == 200
        uploaded = _upload(client, name="persist.txt", content=b"persisted", title="Persisted")
        assert uploaded.status_code == 201
        file_id = uploaded.json()["id"]

    # "restart" with same paths
    app2 = create_app(db_path=db_path, files_dir_path=files_dir)
    with TestClient(app2) as client2:
        items = client2.get("/api/student/files").json()
        assert len(items) == 1
        assert items[0]["id"] == file_id
        assert items[0]["title"] == "Persisted"
        dl = client2.get(f"/api/student/files/{file_id}/download")
        assert dl.status_code == 200
        assert dl.content == b"persisted"
        # file actually lives under the provided files dir
        assert files_dir.exists()
        assert any(p.is_file() for p in files_dir.iterdir())


def test_student_idle_root_and_files_page_show_file_library(admin_client: TestClient) -> None:
    _upload(admin_client, name="handout.pdf", content=b"%PDF-1.4", title="Handout", description="Read this")

    root = admin_client.get("/")
    assert root.status_code == 200
    # idle root should expose file library UI (not just "no activity running")
    assert '<section id="file-library"' in root.text
    assert 'id="file-library-list"' in root.text
    assert 'src="/static/js/files.js"' in root.text

    files_page = admin_client.get("/files")
    assert files_page.status_code == 200
    assert 'id="file-library"' in files_page.text

    # student-visible list endpoint
    data = admin_client.get("/api/student/files")
    assert data.status_code == 200
    assert data.json()[0]["title"] == "Handout"


def test_files_remain_downloadable_while_activity_is_live(admin_client: TestClient) -> None:
    uploaded = _upload(admin_client, name="live.txt", content=b"during live", title="Live File")
    assert uploaded.status_code == 201
    file_id = uploaded.json()["id"]

    quiz = create_quiz(admin_client)
    start_session(admin_client, quiz["id"])

    # student state is join (quiz live), not no_quiz
    state = admin_client.get("/api/student/state")
    assert state.status_code == 200
    assert state.json()["state"] == "join"

    # file download still works during live activity
    dl = admin_client.get(f"/api/student/files/{file_id}/download")
    assert dl.status_code == 200
    assert dl.content == b"during live"
    assert "attachment" in dl.headers["content-disposition"].lower()
    assert dl.headers["x-content-type-options"] == "nosniff"

    # permanent file address still serves library page during live activity
    files_page = admin_client.get("/files")
    assert files_page.status_code == 200
    assert 'id="file-library"' in files_page.text

    # the live student page links to the permanent files page
    root = admin_client.get("/")
    assert 'href="/files"' in root.text


def test_upload_limit_endpoint_reports_the_configured_cap(
    admin_client: TestClient, monkeypatch
) -> None:
    default = admin_client.get("/api/admin/files/limit")
    assert default.status_code == 200
    assert default.json() == {"max_mb": 200}

    monkeypatch.setenv("LANQ_FILE_MAX_MB", "500")
    raised = admin_client.get("/api/admin/files/limit")
    assert raised.status_code == 200
    assert raised.json() == {"max_mb": 500}


def test_unicode_filename_is_preserved_in_download_header(
    admin_client: TestClient,
) -> None:
    uploaded = _upload(admin_client, name="Réseau.pdf", content=b"unicode")
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    assert body["original_name"] == "Réseau.pdf"

    download = admin_client.get(body["download_url"])
    assert download.status_code == 200
    disposition = download.headers["content-disposition"]
    assert "attachment" in disposition.lower()
    assert "R%C3%A9seau.pdf" in disposition


def test_file_path_guard_rejects_traversal(tmp_path: Path) -> None:
    from lanq.storage.files import file_path

    store = tmp_path / "files"
    store.mkdir()
    for name in ("../escape.txt", "..\\escape.txt", "sub/escape.txt"):
        try:
            file_path(store, name)
        except ValueError:
            continue
        raise AssertionError(f"{name!r} was not rejected")
