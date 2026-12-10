from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import HTTPException

VALIDATION_FAILED = "Validation failed"


def validation_detail(
    message: str, errors: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    return {"message": message, "errors": list(errors)}


def raise_validation(
    message: str, errors: Sequence[Mapping[str, Any]]
) -> None:
    if errors:
        raise HTTPException(
            status_code=422, detail=validation_detail(message, errors)
        )


def field_path(loc: Sequence[Any]) -> str:
    path = ""
    for part in loc:
        if part in ("body", "path", "query", "header", "cookie"):
            continue
        if isinstance(part, int):
            path += f"[{part}]"
        elif path:
            path += f".{part}"
        else:
            path = str(part)
    return path
