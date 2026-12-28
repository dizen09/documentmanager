"""Backend configuration."""

import os
from pathlib import Path

# Keep the first API version connected to the existing DocumentManager database.
# DOCUMENT_MANAGER_DB_PATH can override this for tests or another deployment.
try:
    from database import DB_NAME as EXISTING_DB_NAME
except ImportError:  # Allows importing the package for tooling outside the project root.
    EXISTING_DB_NAME = str(Path(__file__).resolve().parent.parent / "documents.db")

DB_PATH = Path(os.getenv("DOCUMENT_MANAGER_DB_PATH", EXISTING_DB_NAME)).expanduser().resolve()
API_TITLE = "DocumentManager API"
API_VERSION = "1.0.0"
API_PREFIX = "/api/v1"

# Cookie flag "Secure". False keeps local HTTP (127.0.0.1:8000) working;
# set DOCUMENT_MANAGER_COOKIE_SECURE=true when served over HTTPS.
COOKIE_SECURE = os.getenv("DOCUMENT_MANAGER_COOKIE_SECURE", "").strip().lower() in {
    "1", "true", "yes", "on",
}

# How long an attachment may be, in bytes. The default is 10 MiB.
ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
_MAX_ENV = os.getenv("DOCUMENT_MANAGER_MAX_ATTACHMENT_BYTES")
if _MAX_ENV:
    try:
        _parsed_max = int(_MAX_ENV)
    except ValueError:
        _parsed_max = 0
    if _parsed_max > 0:
        ATTACHMENT_MAX_BYTES = _parsed_max


def resolve_storage_path(db_path: Path) -> Path:
    """Return the attachment storage directory for the selected database.

    By default files are kept next to the database in a separate ``storage/``
    directory. DOCUMENT_MANAGER_STORAGE_PATH can override it for deployment.
    """
    override = os.getenv("DOCUMENT_MANAGER_STORAGE_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return Path(db_path).expanduser().resolve().parent / "storage"


STORAGE_PATH = resolve_storage_path(DB_PATH)
