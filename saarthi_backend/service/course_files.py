"""Local course-upload paths shared by the viewer and syllabus."""

import os
from pathlib import Path

UPLOAD_DIR = Path(os.environ.get("SAARTHI_UPLOAD_DIR", Path(__file__).resolve().parent.parent.parent / "uploads"))
MATERIAL_EXTENSIONS = frozenset({".pdf", ".doc", ".docx", ".ppt", ".pptx", ".txt", ".jpg", ".jpeg", ".png", ".gif", ".webp"})
VIDEO_EXTENSIONS = frozenset({".mp4", ".m4v", ".webm", ".mov", ".ogv", ".ogg", ".mkv", ".avi", ".mpeg", ".mpg", ".3gp"})


def uploads_filename(url: str) -> str | None:
    if not url or "/uploads/" not in url:
        return None
    name = url.split("/uploads/", 1)[1].split("?")[0].strip()
    if not name or ".." in name or "/" in name or "\\" in name:
        return None
    return name


def material_extension_allowed(filename: str) -> bool:
    return Path(filename).suffix.lower() in MATERIAL_EXTENSIONS


def video_extension_allowed(filename: str) -> bool:
    return Path(filename).suffix.lower() in VIDEO_EXTENSIONS


def video_upload_filename(url: str) -> str | None:
    name = uploads_filename(url)
    return name if name and video_extension_allowed(name) else None


def resolve_upload(filename: str) -> Path | None:
    try:
        base = UPLOAD_DIR.resolve()
        candidate = (base / filename).resolve()
    except (OSError, ValueError):
        return None
    return candidate if base in candidate.parents else None


def file_size(path: Path) -> int | None:
    try:
        return path.stat().st_size if path.is_file() else None
    except OSError:
        return None
