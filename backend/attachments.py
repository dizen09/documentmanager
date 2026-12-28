"""Safe attachment validation, storage and cleanup helpers.

Files are stored under random names inside a dedicated ``storage/`` directory;
a client-supplied filename is only kept as cleaned metadata and is never used
as a filesystem path. No HTTP or UI logic belongs in this module.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterable

from . import attachment_repository
from . import repository

# Deliberately excludes executable and active web formats (exe, js, html, svg...).
ALLOWED_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".rtf": "application/rtf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

MAX_FILENAME_LENGTH = 255


class AttachmentValidationError(ValueError):
    """Invalid filename, extension or empty file."""


class AttachmentTooLargeError(AttachmentValidationError):
    """Upload exceeds the configured size limit."""


def allowed_extensions() -> list[str]:
    return sorted(ALLOWED_EXTENSIONS)


def format_size(size_bytes: int) -> str:
    """Human-readable size for API error messages."""
    if size_bytes >= 1024 * 1024:
        value = size_bytes / (1024 * 1024)
        return f"{value:g} МБ"
    if size_bytes >= 1024:
        value = size_bytes / 1024
        return f"{value:g} КБ"
    return f"{size_bytes} Б"


def too_large_message(max_bytes: int) -> str:
    return (
        f"Файл превышает лимит {format_size(max_bytes)} "
        f"(разрешено до {max_bytes} байт)"
    )


def sanitize_filename(raw: str) -> str:
    """Return a safe display filename or raise AttachmentValidationError.

    Path components are stripped for both ``/`` and ``\\``, control characters
    are removed, characters unsafe on Windows are replaced, and only a strict
    extension whitelist is accepted. The extension is case-insensitive and is
    normalized to lower case in the returned name.
    """
    if not isinstance(raw, str):
        raise AttachmentValidationError("Некорректное имя файла")

    # Keep only the last path component, regardless of the client's OS.
    name = raw.replace("\\", "/").rsplit("/", 1)[-1]
    # Drop NUL and other control characters that could corrupt headers/display.
    name = "".join(ch for ch in name if ord(ch) >= 32 and ord(ch) != 127)
    # Replace characters forbidden in Windows filenames (for local saving).
    name = re.sub(r'[<>:"|?*]', "_", name)
    name = re.sub(r"\s+", " ", name).strip()
    name = name.rstrip(". ")

    if not name or name in {".", ".."}:
        raise AttachmentValidationError("Имя файла не может быть пустым")
    if len(name) > MAX_FILENAME_LENGTH:
        raise AttachmentValidationError(
            f"Имя файла слишком длинное (максимум {MAX_FILENAME_LENGTH} символов)"
        )

    extension = Path(name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(allowed_extensions())
        raise AttachmentValidationError(
            f"Недопустимый тип файла. Разрешены: {allowed}"
        )
    # Normalize only the extension so "Scan.PDF" becomes "Scan.pdf".
    return name[: -len(extension)] + extension


def content_type_for(filename: str) -> str:
    extension = Path(filename).suffix.lower()
    try:
        return ALLOWED_EXTENSIONS[extension]
    except KeyError as exc:
        raise AttachmentValidationError("Недопустимый тип файла") from exc


def resolve_stored_path(storage_dir: Path, stored_name: str) -> Path:
    """Resolve a stored name inside storage_dir, rejecting any path tricks."""
    if (
        not stored_name
        or stored_name in {".", ".."}
        or "/" in stored_name
        or "\\" in stored_name
        or Path(stored_name).name != stored_name
    ):
        raise AttachmentValidationError("Некорректное имя файла в хранилище")
    base = Path(storage_dir).resolve()
    candidate = (base / stored_name).resolve()
    if candidate.parent != base:
        raise AttachmentValidationError("Путь выходит за пределы хранилища")
    return candidate


def remove_stored_file(storage_dir: Path, stored_name: str) -> bool:
    """Remove a stored file. Never deletes anything outside storage_dir."""
    try:
        path = resolve_stored_path(storage_dir, stored_name)
        path.unlink()
        return True
    except (AttachmentValidationError, FileNotFoundError):
        return False


def sha256_file(path: Path) -> str:
    """SHA-256 of a stored file, read in chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_matches_sha256(path: Path, expected: str) -> bool:
    """Check stored content against metadata hash (constant-time compare)."""
    if not isinstance(expected, str) or len(expected) != 64:
        return False
    return hmac.compare_digest(sha256_file(path), expected)


def find_orphan_files(db_path: Path, storage_dir: Path) -> list[Path]:
    """Files in storage that have no metadata record (including temp leftovers)."""
    referenced = set(attachment_repository.list_all_stored_names(db_path))
    storage = Path(storage_dir).resolve()
    if not storage.is_dir():
        return []
    return sorted(
        (path for path in storage.iterdir()
         if path.is_file() and path.name not in referenced),
        key=lambda path: path.name,
    )


def find_missing_files(db_path: Path, storage_dir: Path) -> list[dict]:
    """Metadata records whose stored file is missing or has an unsafe path."""
    missing: list[dict] = []
    for record in attachment_repository.list_all_attachments(db_path):
        try:
            path = resolve_stored_path(storage_dir, record["stored_name"])
        except AttachmentValidationError:
            missing.append(record)
            continue
        if not path.is_file():
            missing.append(record)
    return missing


async def save_stream(
    chunks: AsyncIterable[bytes],
    storage_dir: Path,
    extension: str,
    max_bytes: int,
) -> tuple[str, int, str]:
    """Stream an upload to a random file, enforcing the byte limit.

    Returns ``(stored_name, size_bytes, sha256)``. On any error (including an
    oversized upload) temporary and final files are removed.
    """
    if extension not in ALLOWED_EXTENSIONS:
        raise AttachmentValidationError("Недопустимый тип файла")

    storage_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{extension}"
    temporary_path = storage_dir / f".upload-{uuid.uuid4().hex}.tmp"
    final_path = resolve_stored_path(storage_dir, stored_name)
    total = 0
    digest = hashlib.sha256()
    try:
        with temporary_path.open("wb") as target:
            async for chunk in chunks:
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise AttachmentTooLargeError(too_large_message(max_bytes))
                digest.update(chunk)
                target.write(chunk)
        if total == 0:
            raise AttachmentValidationError("Пустой файл загружать нельзя")
        temporary_path.replace(final_path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        raise
    return stored_name, total, digest.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def delete_attachment_with_file(
    db_path: Path, storage_dir: Path, document_id: int, attachment_id: int
) -> dict | None:
    """Remove the stored file first, then metadata.

    Missing or unsafe stored names do not block metadata removal (there is
    nothing that can be deleted safely). A real filesystem error propagates
    before the metadata is touched, so the record stays consistent for retry.

    If the metadata delete fails (for example ``sqlite3.Error``) after the
    file has already been removed, the exception propagates and the record
    stays in the DB without a file. Repeating this same call skips the missing
    file and deletes the record; ``reconcile_missing_files`` can also repair
    that state explicitly for this exact document/attachment.
    """
    record = attachment_repository.get_attachment(
        db_path, document_id, attachment_id
    )
    if record is None:
        return None
    remove_stored_file(storage_dir, record["stored_name"])
    return attachment_repository.delete_attachment(
        db_path, document_id, attachment_id
    )


def delete_document_with_files(
    db_path: Path, storage_dir: Path, document_id: int
) -> bool:
    """Remove stored attachment files first, then the document (meta cascades).

    A filesystem error leaves the document and its metadata untouched so the
    operation can be retried. Missing/unsafe stored names are skipped, so a
    retry after a partial file cleanup finishes the deletion.

    If removing the document/metadata from SQLite fails after files were
    removed, the exception propagates: the document and all metadata rows stay
    (the DB operation is a single transaction), only some files may be gone.
    Repeating the call skips the missing files and completes the deletion;
    ``reconcile_missing_files`` can reconcile the target document's records.
    """
    if repository.get_document(db_path, document_id) is None:
        return False
    records = attachment_repository.list_attachments(db_path, document_id)
    for record in records:
        remove_stored_file(storage_dir, record["stored_name"])
    return repository.delete_document(db_path, document_id)


def reconcile_missing_files(
    db_path: Path, storage_dir: Path, document_id: int,
    attachment_id: int | None = None,
) -> int:
    """Drop metadata rows whose file is already missing for one target only.

    Scope is strictly ``document_id`` (and ``attachment_id`` when given). Only
    rows whose stored file no longer exists (or whose ``stored_name`` is unsafe
    and therefore cannot point inside storage) are removed; existing files are
    never touched and the storage directory is not scanned. This makes a
    partial deletion (file removed, metadata delete failed) reconcilable
    without risking files that could belong to other records. Returns the
    number of removed metadata rows.
    """
    if attachment_id is not None:
        record = attachment_repository.get_attachment(
            db_path, document_id, attachment_id
        )
        records = [record] if record is not None else []
    else:
        records = attachment_repository.list_attachments(db_path, document_id)

    removed = 0
    for record in records:
        try:
            path = resolve_stored_path(storage_dir, record["stored_name"])
        except AttachmentValidationError:
            file_exists = False
        else:
            file_exists = path.is_file()
        if file_exists:
            continue
        if attachment_repository.delete_attachment(
            db_path, document_id, record["id"]
        ) is not None:
            removed += 1
    return removed
