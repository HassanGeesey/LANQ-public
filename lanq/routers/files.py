from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from lanq.clock import utcnow
from lanq.deps import get_db, require_admin
from lanq.storage.files import (
    ensure_files_dir,
    file_path,
    max_upload_bytes,
    max_upload_mb,
    sanitize_filename,
    sanitize_title,
    stored_name_for,
)

admin_router = APIRouter(prefix="/api/admin/files", dependencies=[Depends(require_admin)])
student_router = APIRouter(prefix="/api/student/files")

FILE_COLUMNS = (
    "id, title, description, original_name, stored_name, content_type,"
    " size_bytes, uploaded_at"
)


def _files_dir(request: Request) -> Path:
    return Path(request.app.state.files_dir)


def _row_to_file(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": str(row["title"]),
        "description": str(row["description"]),
        "original_name": str(row["original_name"]),
        "size_bytes": int(row["size_bytes"]),
        "uploaded_at": str(row["uploaded_at"]),
        "download_url": f"/api/student/files/{int(row['id'])}/download",
    }


def _get_file(conn: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {FILE_COLUMNS} FROM files WHERE id = ?",
        (file_id,),
    ).fetchone()


def _list_files(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {FILE_COLUMNS} FROM files ORDER BY uploaded_at DESC, id DESC"
    ).fetchall()
    return [_row_to_file(row) for row in rows]


@admin_router.get("/limit")
def get_upload_limit() -> dict[str, int]:
    return {"max_mb": max_upload_mb()}


@admin_router.get("")
def list_files(conn: sqlite3.Connection = Depends(get_db)) -> list[dict[str, Any]]:
    return _list_files(conn)


@admin_router.post("", status_code=201)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(None),
    description: str | None = Form(None),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    original_name = file.filename or "upload"
    safe_original = sanitize_filename(original_name)
    display_title = sanitize_title(title, safe_original)
    desc = " ".join((description or "").split()).strip()[:1000]

    limit = max_upload_bytes()
    store_dir = ensure_files_dir(_files_dir(request))
    stored = stored_name_for(safe_original)
    target = file_path(store_dir, stored)

    size = 0
    try:
        with target.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 256)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File is too large. Maximum size is {max_upload_mb()} MB.",
                    )
                out.write(chunk)
    except Exception:
        # clean up partial file
        try:
            if target.exists():
                target.unlink()
        except OSError:
            pass
        raise
    finally:
        await file.close()

    if size == 0:
        # allow empty? better reject as not useful, but be clear
        try:
            if target.exists():
                target.unlink()
        except OSError:
            pass
        raise HTTPException(status_code=422, detail="File is empty.")

    content_type = (file.content_type or "application/octet-stream").split(";")[0].strip() or "application/octet-stream"
    row = conn.execute(
        "INSERT INTO files (title, description, original_name, stored_name, content_type, size_bytes, uploaded_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (display_title, desc, safe_original, stored, content_type, size, utcnow()),
    )
    conn.commit()
    assert row.lastrowid is not None
    file_id = int(row.lastrowid)
    created = _get_file(conn, file_id)
    assert created is not None
    return _row_to_file(created)


@admin_router.delete("/{file_id}")
def delete_file(
    file_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, bool]:
    row = _get_file(conn, file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    stored = str(row["stored_name"])
    conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
    conn.commit()
    # remove from disk best-effort
    try:
        target = file_path(_files_dir(request), stored)
        if target.exists():
            target.unlink()
    except Exception:
        # DB record is gone; orphan file is harmless
        pass
    return {"ok": True}


@student_router.get("")
def list_files_public(
    conn: sqlite3.Connection = Depends(get_db),
) -> list[dict[str, Any]]:
    return _list_files(conn)


@student_router.get("/{file_id}/download")
def download_file(
    file_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
) -> FileResponse:
    row = _get_file(conn, file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    stored = str(row["stored_name"])
    original = sanitize_filename(str(row["original_name"])) or "download"
    store_dir = _files_dir(request)
    try:
        target = file_path(store_dir, stored)
    except ValueError:
        raise HTTPException(status_code=404, detail="File not found")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    # RFC 5987 filename* for unicode safety; also plain filename fallback
    fallback = original.encode("ascii", "ignore").decode("ascii") or "download"
    fallback = fallback.replace('"', "").strip() or "download"
    quoted = quote(original, safe="")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quoted}",
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(
        path=str(target),
        media_type="application/octet-stream",
        headers=headers,
    )
