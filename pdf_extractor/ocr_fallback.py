"""
OCR fallback for scanned/image-only PDF pages.

Only invoked by extractor.py when a page has no extractable text layer
(pdfplumber returns zero words). Requires `pytesseract`, the `tesseract-ocr`
system binary, and `pdf2image` (which needs `poppler-utils`).

This is a bonus/best-effort path: OCR'd pages don't carry font-size
metadata, so headings on a scanned page can't be reliably detected the
same way as the text-layer pages. OCR'd text is appended as body content
to whatever lesson/chapter is currently open in the main pipeline.
"""

from functools import lru_cache

import pytesseract
from pdf2image import convert_from_path


@lru_cache(maxsize=1)
def _cached_pages(pdf_path_str, dpi=200):
    return convert_from_path(pdf_path_str, dpi=dpi)


def ocr_page_text(pdf_path, page_number, dpi=200):
    """page_number is 1-indexed, matching pdfplumber's page.page_number."""
    try:
        images = _cached_pages(str(pdf_path), dpi=dpi)
        image = images[page_number - 1]
        text = pytesseract.image_to_string(image)
        return text.strip()
    except Exception as exc:  # pragma: no cover - best-effort bonus path
        print(f"[ocr_fallback] OCR failed on page {page_number}: {exc}")
        return ""
