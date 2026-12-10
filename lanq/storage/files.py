from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

DEFAULT_MAX_MB = 200
MIN_MAX_MB = 1
MAX_MAX_MB = 2048
ENV_MAX_MB = "LANQ_FILE_MAX_MB"

_SAFE_CHARS = re.compile(r"[^\w.\- ]+", re.UNICODE)
_MULTI_SPACE = re.compile(r"\s+")


def max_upload_bytes() -> int:
    raw = os.environ.get(ENV_MAX_MB, "").strip()
    if raw:
        try:
            mb = int(raw)
        except ValueError:
            mb = DEFAULT_MAX_MB
        if mb < MIN_MAX_MB or mb > MAX_MAX_MB:
            mb = DEFAULT_MAX_MB
    else:
        mb = DEFAULT_MAX_MB
    return mb * 1024 * 1024


def max_upload_mb() -> int:
    return max_upload_bytes() // (1024 * 1024)


def sanitize_filename(name: str) -> str:
    """Return a safe basename for Content-Disposition; never empty."""
    # drop any path components (incl. Windows separators)
    name = name.replace("\\", "/").split("/")[-1]
    # strip control chars
    name = "".join(ch for ch in name if ord(ch) >= 32)
    name = _SAFE_CHARS.sub("_", name)
    name = _MULTI_SPACE.sub(" ", name).strip(" .")
    # avoid hidden/empty
    if not name:
        name = "download"
    # limit length but keep extension
    if len(name) > 180:
        stem, dot, ext = name.rpartition(".")
        if dot and stem:
            keep = 180 - (len(ext) + 1)
            name = (stem[: max(1, keep)] + "." + ext) if keep > 0 else stem[:180]
        else:
            name = name[:180]
    return name


def sanitize_title(title: str | None, original_name: str) -> str:
    if title is not None:
        t = " ".join(title.split()).strip()
        if t:
            return t[:200]
    # fall back to original name without extension noise trimmed gently
    base = sanitize_filename(original_name)
    stem = base.rsplit(".", 1)[0] if "." in base else base
    return (stem or "Untitled")[:200]


def stored_name_for(original_name: str) -> str:
    safe = sanitize_filename(original_name)
    ext = ""
    if "." in safe:
        ext = "." + safe.rsplit(".", 1)[1].lower()
        # keep extension sane
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", ext):
            ext = ""
    return secrets.token_hex(16) + ext


def file_path(files_dir: Path, stored_name: str) -> Path:
    # defence in depth: stored_name must be a plain basename
    if not stored_name or "/" in stored_name or "\\" in stored_name or ".." in stored_name:
        raise ValueError("invalid stored name")
    root = files_dir.resolve()
    target = (root / stored_name).resolve()
    # ensure target is inside root
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("path escapes file store") from exc
    return target


def ensure_files_dir(files_dir: Path) -> Path:
    files_dir.mkdir(parents=True, exist_ok=True)
    return files_dir
