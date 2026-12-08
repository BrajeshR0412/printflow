"""Lightweight in-memory PDF page counter for PrintFlow."""

from __future__ import annotations

import io

MAX_UPLOAD_MB = 5
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024


def count_pdf_pages(data: bytes) -> int:
    """Validate an uploaded PDF byte payload and return its total page count."""
    if not data:
        raise ValueError("Uploaded PDF file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"File exceeds the {MAX_UPLOAD_MB} MB upload limit.")
    if not data.startswith(b"%PDF"):
        raise ValueError("File is not a valid PDF document.")

    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError as exc:
        raise ValueError("PDF inspection library (pypdf) is not installed.") from exc

    try:
        reader = PdfReader(io.BytesIO(data))
        is_encrypted = bool(reader.is_encrypted)
    except (PyPdfError, OSError, KeyError, TypeError, RecursionError, ValueError) as exc:
        raise ValueError("Could not read this PDF file; it may be damaged or incomplete.") from exc

    if is_encrypted:
        raise ValueError("Password-protected or encrypted PDFs are not supported.")

    try:
        page_count = len(reader.pages)
    except (PyPdfError, OSError, KeyError, TypeError, RecursionError, ValueError) as exc:
        raise ValueError("Could not count pages in this PDF file.") from exc

    if page_count <= 0:
        raise ValueError("Uploaded PDF has 0 pages.")

    return int(page_count)
