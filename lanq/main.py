from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from lanq.db import init_db
from lanq.paths import DEFAULT_DB_PATH, STATIC_DIR, files_dir
from lanq.routers import admin, files, polls, qna, quizzes, rosters, sessions, students
from lanq.validation import VALIDATION_FAILED, field_path, validation_detail


def create_app(
    db_path: Path | None = None, files_dir_path: Path | None = None
) -> FastAPI:
    resolved_db_path = db_path if db_path is not None else DEFAULT_DB_PATH
    init_db(resolved_db_path)

    app = FastAPI(title="LAN-CLASS")
    app.state.db_path = resolved_db_path
    app.state.files_dir = files_dir_path if files_dir_path is not None else files_dir()
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(admin.router)
    app.include_router(rosters.router)
    app.include_router(quizzes.router)
    app.include_router(polls.router)
    app.include_router(qna.router)
    app.include_router(sessions.router)
    app.include_router(students.router)
    app.include_router(files.admin_router)
    app.include_router(files.student_router)

    @app.get("/", include_in_schema=False)
    def student_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "student" / "index.html")

    @app.get("/files", include_in_schema=False)
    def student_files_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "student" / "files.html")

    @app.get("/admin", include_in_schema=False)
    def admin_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "admin" / "index.html")

    def prototype_page(slot: str) -> FileResponse:
        return FileResponse(STATIC_DIR / "prototypes" / f"{slot}.html")

    for slot in ("1", "2", "3"):
        app.add_api_route(
            f"/{slot}", lambda slot=slot: prototype_page(slot), include_in_schema=False
        )

    @app.get("/1", include_in_schema=False)
    def prototype_one() -> FileResponse:
        return FileResponse(STATIC_DIR / "prototypes" / "1.html")

    @app.get("/2", include_in_schema=False)
    def prototype_two() -> FileResponse:
        return FileResponse(STATIC_DIR / "prototypes" / "2.html")

    @app.get("/3", include_in_schema=False)
    def prototype_three() -> FileResponse:
        return FileResponse(STATIC_DIR / "prototypes" / "3.html")

    @app.exception_handler(RequestValidationError)
    async def malformed_payload(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {"field": field_path(error["loc"]), "message": error["msg"]}
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={"detail": validation_detail(VALIDATION_FAILED, errors)},
        )

    return app


_default_app: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
