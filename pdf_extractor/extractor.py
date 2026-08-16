#!/usr/bin/env python3
"""
PDF Chapter & Lesson Extraction Pipeline
=========================================

Reads an educational textbook PDF, detects Chapters (Units) and Lessons
(sub-sections) using font-based heading detection, extracts clean text
for each lesson, and writes a structured JSON output suitable for
downstream use (RAG, MCQ generation, summaries, etc.)

Usage:
    python extractor.py <input.pdf> [--output output.json] [--title "Book Title"]

Falls back to OCR (pytesseract) automatically for pages that contain no
extractable text layer (scanned pages), if ocr_fallback.py + tesseract
are available.
"""

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import pdfplumber

try:
    from ocr_fallback import ocr_page_text
    OCR_AVAILABLE = True
except Exception:
    OCR_AVAILABLE = False


# ---------------------------------------------------------------------------
# Tunable heading-detection parameters.
#
# These were derived by inspecting the sample PDF's embedded font metadata:
#   - Chapter ("Unit N") headings render in Arial-BoldMT @ 14pt
#   - Lesson/section headings ("Reading I", "Speaking", ...) render in a
#     Cambria-Bold family @ 14pt, while normal body text using the SAME
#     font family renders at 13pt. Font *size* is what discriminates a
#     heading from bold body text here, not the bold flag alone.
#
# For a different textbook, re-run inspect_fonts.py against a few sample
# pages and adjust these values / regexes accordingly.
# ---------------------------------------------------------------------------
CHAPTER_FONT_HINT = "Arial-BoldMT"
CHAPTER_FONT_SIZE = 14.0
CHAPTER_REGEX = re.compile(r"^(?:Unit|Chapter)\s+(\d+)$", re.IGNORECASE)

LESSON_FONT_HINT = "Cambria-Bold"
LESSON_FONT_SIZE = 14.0
LESSON_MAX_WORDS = 6  # headings are short; guards against misclassifying bold sentences

# Back-matter sections (Glossary, Appendix, Index...) use yet another heading
# style in this book: bold, all-caps, larger size, different font entirely.
# Treated as their own top-level (non-numbered) chapter.
BACKMATTER_FONT_HINT = "Arial-Black"
BACKMATTER_FONT_SIZE = 16.0
BACKMATTER_MAX_WORDS = 3

# Running header/footer: "<Book Title> <n>" repeated on every page.
# Detected generically below by frequency, not hardcoded to this book.


def group_words_into_lines(words, tol=2.0):
    """Cluster words on a page into visual lines based on their 'top' position."""
    lines = defaultdict(list)
    for w in words:
        key = round(w["top"] / tol)
        lines[key].append(w)
    ordered = []
    for key in sorted(lines):
        line_words = sorted(lines[key], key=lambda w: w["x0"])
        ordered.append(line_words)
    return ordered


def line_text(line_words):
    return " ".join(w["text"] for w in line_words)


def classify_line(line_words):
    """Return ('chapter', number) / ('lesson', title) / (None, None) for a line."""
    fonts = {w["fontname"] for w in line_words}
    sizes = {round(w["size"], 1) for w in line_words}
    text = line_text(line_words).strip()

    if len(fonts) == 1 and len(sizes) == 1:
        font = next(iter(fonts))
        size = next(iter(sizes))

        if CHAPTER_FONT_HINT in font and size == CHAPTER_FONT_SIZE:
            m = CHAPTER_REGEX.match(text)
            if m:
                return "chapter", int(m.group(1))

        if LESSON_FONT_HINT in font and size == LESSON_FONT_SIZE:
            if 0 < len(line_words) <= LESSON_MAX_WORDS and not text.endswith((".", "?", "!")):
                return "lesson", text

        if (BACKMATTER_FONT_HINT in font and size == BACKMATTER_FONT_SIZE
                and 0 < len(line_words) <= BACKMATTER_MAX_WORDS and text.isupper()):
            return "backmatter", text.title()

    return None, None


def detect_running_header_footer(all_pages_lines):
    """
    Find text lines that repeat near-identically across most pages
    (page headers/footers like 'Book Title  <page-number>'), so they can
    be stripped from extracted lesson text. Works generically instead of
    hardcoding a specific header string.
    """
    from collections import Counter

    counter = Counter()
    for lines in all_pages_lines:
        if not lines:
            continue
        # only look at the topmost and bottommost line of each page
        candidates = [lines[0], lines[-1]]
        for line_words in candidates:
            text = line_text(line_words)
            # normalise away page numbers so "Book 12" and "Book 13" count as the same pattern
            normalized = re.sub(r"\d+", "#", text).strip()
            if normalized:
                counter[normalized] += 1

    total_pages = len(all_pages_lines)
    repeated = {norm for norm, count in counter.items() if count >= max(3, total_pages * 0.5)}
    return repeated


def is_running_header_footer(line_words, repeated_patterns):
    text = line_text(line_words)
    normalized = re.sub(r"\d+", "#", text).strip()
    return normalized in repeated_patterns


def clean_lesson_text(raw_lines):
    """
    Join extracted body lines into clean paragraph text:
      - fixes words broken across a line-wrap with a hyphen
      - collapses redundant whitespace
      - preserves paragraph-ish breaks
    """
    joined = ""
    for line in raw_lines:
        line = line.rstrip()
        if not line:
            continue
        if joined.endswith("-"):
            # broken word across the line wrap -> join directly, no space/hyphen
            joined = joined[:-1] + line.lstrip()
        elif joined:
            joined += " " + line.strip()
        else:
            joined = line.strip()

    joined = re.sub(r"[ \t]+", " ", joined)
    joined = re.sub(r"\s+\n", "\n", joined)
    return joined.strip()


def extract_book_title(pdf, fallback="Untitled Book"):
    meta_title = (pdf.metadata or {}).get("Title")
    if meta_title and meta_title.strip():
        return meta_title.strip()
    # fall back to the largest text on the cover page
    try:
        page = pdf.pages[0]
        words = page.extract_words(extra_attrs=["size"])
        if words:
            max_size = max(round(w["size"], 1) for w in words)
            title_words = [w["text"] for w in words if round(w["size"], 1) == max_size]
            candidate = " ".join(title_words).strip()
            if candidate:
                return candidate
    except Exception:
        pass
    return fallback


def extract_structure(pdf_path, title_override=None, use_ocr_fallback=True):
    pdf_path = Path(pdf_path)

    if not pdf_path.exists():
        raise FileNotFoundError(f"Input PDF not found: {pdf_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError(f"Expected a .pdf file, got: {pdf_path.name}")

    try:
        pdf_handle = pdfplumber.open(pdf_path)
    except Exception as exc:
        raise RuntimeError(
            f"Could not open '{pdf_path.name}' — it may be corrupted, "
            f"password-protected, or not a valid PDF. Original error: {exc}"
        ) from exc

    with pdf_handle as pdf:
        if len(pdf.pages) == 0:
            raise ValueError(f"'{pdf_path.name}' has no pages.")

        book_title = title_override or extract_book_title(pdf, fallback=pdf_path.stem)

        # Pass 1: gather lines for every page (also used to detect running headers/footers)
        pages_lines = []
        pages_had_text = []
        for page in pdf.pages:
            try:
                words = page.extract_words(extra_attrs=["size", "fontname"])
            except Exception as exc:
                print(f"[warning] Failed to extract text on page {page.page_number}: {exc}. Skipping page.")
                pages_lines.append([])
                pages_had_text.append(False)
                continue

            if not words and use_ocr_fallback and OCR_AVAILABLE:
                ocr_text = ocr_page_text(pdf_path, page.page_number)
                # Wrap OCR text as a single pseudo-line/pseudo-word so downstream
                # logic still works; headings can't be reliably detected via OCR
                # font metadata, so OCR'd pages are treated as body-only content
                # appended to the current lesson.
                pseudo_line = [{"text": ocr_text, "x0": 0, "top": 9999,
                                 "size": 0, "fontname": "OCR"}] if ocr_text else []
                pages_lines.append([pseudo_line] if pseudo_line else [])
                pages_had_text.append(bool(ocr_text))
                continue

            if not words:
                print(f"[warning] Page {page.page_number} has no extractable text "
                      f"(likely scanned) and OCR is unavailable/disabled — content on "
                      f"this page will be missing from the output.")

            lines = group_words_into_lines(words)
            pages_lines.append(lines)
            pages_had_text.append(bool(words))

        repeated_patterns = detect_running_header_footer(pages_lines)

        # Pass 2: walk through in reading order, splitting into chapters/lessons
        chapters = []
        current_chapter = None
        current_lesson = None

        def flush_lesson():
            if current_lesson is not None:
                current_lesson["text"] = clean_lesson_text(current_lesson.pop("_raw_lines"))

        for page_index, lines in enumerate(pages_lines):
            for line_words in lines:
                if not line_words:
                    continue
                if is_running_header_footer(line_words, repeated_patterns):
                    continue

                kind, value = classify_line(line_words)

                if kind == "chapter":
                    flush_lesson()
                    current_lesson = None
                    current_chapter = {
                        "chapter_number": value,
                        # Many textbooks don't print a single distinctive title on a
                        # chapter's opening page (here every unit opens with a generic
                        # "Getting started" warm-up, identical across all units) - so we
                        # default to "Unit N" rather than mislabel the chapter using that
                        # first lesson heading. See README "Limitations".
                        "chapter_title": f"Unit {value}",
                        "lessons": [],
                        "_start_page": page_index + 1,
                    }
                    chapters.append(current_chapter)
                    continue

                if kind == "backmatter":
                    flush_lesson()
                    current_chapter = {
                        "chapter_number": None,
                        "chapter_title": value,
                        "is_back_matter": True,
                        "lessons": [],
                        "_start_page": page_index + 1,
                    }
                    chapters.append(current_chapter)
                    current_lesson = {
                        "lesson_number": 1,
                        "lesson_title": value,
                        "_raw_lines": [],
                        "_page": page_index + 1,
                    }
                    current_chapter["lessons"].append(current_lesson)
                    continue

                if kind == "lesson":
                    if current_chapter is None:
                        # lesson heading found before any chapter marker (e.g. front matter) -
                        # create an implicit chapter to hold it
                        current_chapter = {
                            "chapter_number": 0,
                            "chapter_title": "Front Matter",
                            "lessons": [],
                            "_start_page": page_index + 1,
                        }
                        chapters.append(current_chapter)

                    flush_lesson()
                    lesson_number = len(current_chapter["lessons"]) + 1
                    current_lesson = {
                        "lesson_number": lesson_number,
                        "lesson_title": value,
                        "_raw_lines": [],
                        "_page": page_index + 1,
                    }
                    current_chapter["lessons"].append(current_lesson)
                    continue

                # ordinary body line
                text = line_text(line_words)
                if current_lesson is not None:
                    current_lesson["_raw_lines"].append(text)
                elif current_chapter is not None:
                    # body text that appears before the first lesson heading of a chapter
                    # (e.g. an intro paragraph) - stash it in an "Introduction" lesson
                    if not current_chapter["lessons"] or current_chapter["lessons"][0]["lesson_title"] != "Introduction":
                        intro = {
                            "lesson_number": 0,
                            "lesson_title": "Introduction",
                            "_raw_lines": [],
                            "_page": page_index + 1,
                        }
                        current_chapter["lessons"].insert(0, intro)
                        current_lesson = intro
                    current_lesson["_raw_lines"].append(text)
                # else: body text before any chapter detected at all (cover/TOC) -> discarded

        flush_lesson()

        # cleanup private fields, renumber lessons, drop empty lessons/chapters
        clean_chapters = []
        for ch in chapters:
            ch.pop("_start_page", None)
            lessons = []
            for idx, ls in enumerate(ch["lessons"], start=1):
                ls.pop("_page", None)
                if "_raw_lines" in ls:
                    ls["text"] = clean_lesson_text(ls.pop("_raw_lines"))
                if ls["text"]:
                    ls["lesson_number"] = idx
                    lessons.append(ls)
            ch["lessons"] = lessons
            if lessons or ch["chapter_title"]:
                clean_chapters.append(ch)

        return {
            "book": {
                "title": book_title,
                "source_file": pdf_path.name,
                "total_pages": len(pdf.pages),
                "chapters": clean_chapters,
            }
        }


def main():
    parser = argparse.ArgumentParser(description="Extract chapters/lessons from an educational PDF.")
    parser.add_argument("pdf_path", help="Path to the input PDF")
    parser.add_argument("--output", "-o", default="output.json", help="Path to write structured JSON")
    parser.add_argument("--title", default=None, help="Override book title")
    parser.add_argument("--no-ocr", action="store_true", help="Disable OCR fallback for scanned pages")
    args = parser.parse_args()

    try:
        result = extract_structure(args.pdf_path, title_override=args.title, use_ocr_fallback=not args.no_ocr)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # unexpected failure - still fail gracefully, no raw traceback
        print(f"Unexpected error while processing '{args.pdf_path}': {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        out_path = Path(args.output)
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        print(f"Error: could not write output file '{args.output}': {exc}", file=sys.stderr)
        sys.exit(1)

    n_chapters = len(result["book"]["chapters"])
    n_lessons = sum(len(c["lessons"]) for c in result["book"]["chapters"])
    print(f"Book: {result['book']['title']}")
    print(f"Chapters detected: {n_chapters}")
    print(f"Lessons detected: {n_lessons}")
    print(f"Output written to: {out_path.resolve()}")

    if n_chapters == 0:
        print(
            "[warning] No chapters were detected. This PDF's heading style likely "
            "doesn't match the font/size patterns configured in extractor.py — run "
            "inspect_fonts.py on this file and adjust CHAPTER_FONT_HINT / "
            "LESSON_FONT_HINT accordingly (see README 'How chapters/lessons are "
            "identified')."
        )


if __name__ == "__main__":
    main()
