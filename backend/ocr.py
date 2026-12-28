"""OCR for scanned PDF documents and images attached to documents.

RapidOCR (ONNX Runtime, PP-OCRv5 cyrillic recognition model) is loaded lazily on
the first recognition request, so the API starts fast and works even if OCR
dependencies or model files are unavailable (the attachment then gets status
``error`` while upload itself still succeeds).

Supported inputs: PDF (embedded text layer is used when present; otherwise
pages are rasterized and recognized) and images (png, jpg, jpeg, gif, webp).
The extracted text is stored next to the attachment metadata and is included
in document search.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp"}
MAX_OCR_CHARS = 20000
MAX_PDF_PAGES = 10
PDF_RENDER_DPI = 200
# A PDF page with at least this many characters of embedded text is treated
# as a digital document and is not sent through OCR.
MIN_EMBEDDED_TEXT_CHARS = 40

logger = logging.getLogger(__name__)

_engine = None
_engine_lock = threading.Lock()
_recognize_lock = threading.Lock()


def is_supported(filename: str) -> bool:
    return Path(filename).suffix.lower() in SUPPORTED_EXTENSIONS


def _create_engine():
    from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

    return RapidOCR(
        params={
            "Rec.lang_type": LangRec.CYRILLIC,
            "Rec.model_type": ModelType.MOBILE,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Global.log_level": "error",
        }
    )


def get_engine():
    """Return the shared RapidOCR engine, creating it on first use."""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = _create_engine()
    return _engine


def normalize_text(text: str) -> str:
    """Collapse whitespace inside lines, drop empty lines, limit length."""
    lines: list[str] = []
    for raw_line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = re.sub(r"[ \t\u00a0]+", " ", raw_line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)[:MAX_OCR_CHARS].strip()


def _result_text(result) -> str:
    texts = getattr(result, "txts", None) or ()
    return "\n".join(str(item) for item in texts if str(item).strip())


def _recognize_image_bytes(engine, content: bytes) -> str:
    result = engine(content)
    return _result_text(result)


def _recognize_pdf_bytes(engine, content: bytes) -> str:
    import pymupdf

    parts: list[str] = []
    document = None
    try:
        # Open from memory so OCR never keeps a filesystem handle to the
        # stored attachment (on Windows that would block later deletion).
        document = pymupdf.open(stream=content, filetype="pdf")
        total_pages = min(document.page_count, MAX_PDF_PAGES)
        for index in range(total_pages):
            page = document.load_page(index)
            try:
                embedded = normalize_text(page.get_text("text"))
            except Exception:  # pragma: no cover - damaged text layer
                embedded = ""
            if len(embedded) >= MIN_EMBEDDED_TEXT_CHARS:
                parts.append(embedded)
                continue
            pixmap = page.get_pixmap(dpi=PDF_RENDER_DPI, alpha=False)
            recognized = normalize_text(
                _recognize_image_bytes(engine, pixmap.tobytes("png"))
            )
            if recognized:
                parts.append(recognized)
    finally:
        if document is not None:
            document.close()
    return normalize_text("\n".join(parts))


def recognize_attachment(path: Path, filename: str) -> tuple[str, str]:
    """Extract text from an attachment file.

    Returns ``(text, status)`` where status is one of ``done`` (text found),
    ``empty`` (nothing recognized), ``unsupported`` (file type is not an image
    or PDF) or ``error`` (OCR engine failed).
    """
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        return "", "unsupported"
    try:
        content = Path(path).read_bytes()
        with _recognize_lock:
            engine = get_engine()
            if extension == ".pdf":
                text = _recognize_pdf_bytes(engine, content)
            else:
                text = normalize_text(_result_text(engine(content)))
    except Exception as exc:  # OCR must never break attachment upload
        # Log only the message: keeping the exception object (with its
        # traceback/frames) alive in log records may retain the input file
        # handle on Windows and block later deletion of the attachment.
        logger.warning("OCR failed for %s: %s: %s", filename, type(exc).__name__, exc)
        return "", "error"
    text = normalize_text(text)
    return (text, "done") if text else ("", "empty")
