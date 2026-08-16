# PDF Chapter & Lesson Extraction Pipeline

A small prototype that reads an educational textbook PDF, detects **Chapters**
and **Lessons/Topics**, extracts clean text for each lesson, and writes a
structured JSON file ready to feed into a RAG pipeline / MCQ generator /
question bank.

Tested on the sample PDF: **English Grade 7** (Government of Nepal,
Curriculum Development Centre) — 228 pages, 19 units.

---

## 1. How to run it

### Install dependencies

```bash
pip install -r requirements.txt
```

OCR is optional (bonus feature, see §5). If you want it, you also need the
system binaries:

```bash
# Debian/Ubuntu
sudo apt-get install tesseract-ocr poppler-utils
```

### Run

```bash
python extractor.py path/to/book.pdf --output output.json --title "English Grade 7"
```

Arguments:

| Flag | Meaning |
|---|---|
| `pdf_path` | (required, positional) path to the input PDF |
| `--output / -o` | where to write the structured JSON (default `output.json`) |
| `--title` | override the book title (otherwise inferred from PDF metadata or cover page) |
| `--no-ocr` | skip OCR fallback even if a page has no text layer |

Example output (truncated):

```json
{
  "book": {
    "title": "English Grade 7 (Nepal Curriculum Development Centre)",
    "source_file": "1786890102767_nepal_class_7_subjet_english.pdf",
    "total_pages": 228,
    "chapters": [
      {
        "chapter_number": 1,
        "chapter_title": "Unit 1",
        "lessons": [
          {
            "lesson_number": 1,
            "lesson_title": "Getting started",
            "text": "A. Look at the pictures below and talk about them. ..."
          },
          {
            "lesson_number": 2,
            "lesson_title": "Reading I",
            "text": "Look at the picture below and answer the questions. ... A Job Interview Mike : Good morning, John. I am Mike. ..."
          }
        ]
      }
    ]
  }
}
```

Full extracted output for the sample PDF is in `output.json` (21 chapters,
224 lessons).

---

## 2. How chapters/lessons are identified

Rather than regex-matching on visible text alone (fragile — "Reading" could
appear inside a sentence too), the pipeline uses **embedded font metadata**
(`pdfplumber`'s `extract_words(extra_attrs=["size","fontname"])`), which is
far more reliable for structured documents like textbooks:

1. **Inspect the fonts first.** A quick scan of a few pages
   (`inspect_fonts.py`) showed this book uses a consistent visual language:
   - `Unit N` headings render in **Arial-BoldMT @ 14pt**
   - Sub-section headings ("Reading I", "Speaking", "Grammar I", "Listening",
     "Writing", "Project work", "Extra bit", "Pronunciation" ...) render in a
     **Cambria-Bold family @ 14pt** — while ordinary body text using the
     *same* font family renders at **13pt**. So it's the font *size*, not
     just boldness, that discriminates a heading from bold body text.
   - Back-matter ("GLOSSARY") uses yet another style: **Arial-Black @ 16pt,
     all-caps**.
2. **Group words into visual lines** by clustering on their vertical (`top`)
   position, then classify each line by its (font, size) signature.
3. **Strip running headers/footers** generically: any short line that
   repeats near-identically (after normalising digits) across ≥50% of pages
   is treated as a header/footer and dropped, rather than hardcoding the
   literal string "English Grade 7".
4. **Walk the document in reading order**: a `Unit N` line opens a new
   chapter; a Cambria-Bold-14pt line opens a new lesson inside the current
   chapter; an Arial-Black-16pt all-caps line opens a new back-matter
   section; everything else is body text appended to whichever
   lesson/section is currently open.
5. **Clean the text**: line-wrap hyphenation is rejoined (`gov-\nernment` →
   `government`), repeated headers/footers are removed, and whitespace is
   normalised — without touching actual sentence punctuation or content.

This approach generalises reasonably well to *other* textbooks **as long as
their headings are visually distinct by font/size**, which is true of almost
all professionally typeset textbooks. For a new book, re-run
`inspect_fonts.py` on a couple of sample pages, note the font/size pattern
for its chapter and lesson headings, and adjust the constants at the top of
`extractor.py` (`CHAPTER_FONT_HINT`, `LESSON_FONT_HINT`, etc.).

---

## 3. Files in this project

```
extractor.py        # main pipeline (chapter/lesson detection + text cleaning)
ocr_fallback.py      # OCR fallback for scanned pages (bonus, optional)
inspect_fonts.py     # small utility to inspect font/size patterns on a new PDF
requirements.txt
output.json          # structured output for the provided sample PDF
README.md
```

---

## 4. Limitations found

- **Heading detection is font-based, not semantic.** It works because this
  textbook is consistently typeset. A textbook with inconsistent styling
  (mixed fonts per unit, hand-formatted headings, headings as images) would
  need a different/hybrid approach (e.g. a layout-aware ML model, or
  heuristics on numbering patterns like "Unit 1", "1.1", "Lesson 3").
- **No single descriptive chapter title exists in the source.** Every unit
  in this book opens with an identical generic "Getting started" warm-up
  section rather than a unique printed title (the *real* per-unit theme,
  e.g. "Job Interview" or "Festivals of Nepal", only appears in the Table of
  Contents table, not as a heading on the unit's own pages). The pipeline
  therefore labels chapters `"Unit N"` rather than guessing a theme from the
  first lesson's heading, which would have been misleading (every chapter
  would've been titled "Getting Started"). A production version could
  optionally parse the Table of Contents page to attach the thematic title.
- **Back matter beyond the Glossary** (e.g. an index, if present) would need
  its own heading-style rule the same way Glossary did — the pipeline
  doesn't try to guess unknown heading styles automatically.
- **Tables are flattened to text**, not preserved as structured cells (the
  TOC page and the vocabulary-matching table both extract as running text).
  Fine for RAG-style text chunks; not fine if the downstream use needs the
  original tabular structure.
- **OCR fallback is best-effort.** On a scanned page, font metadata (which
  drives chapter/lesson detection) doesn't exist, so OCR'd pages are
  appended as body text to whichever chapter/lesson is currently open
  rather than having their own headings detected. Good enough for search/
  RAG indexing; not a substitute for a proper scanned-document layout model.
- **Multi-column layouts** aren't explicitly handled. This book is
  single-column throughout, so it wasn't tested against two-column
  textbooks — `pdfplumber`'s default top-to-bottom/left-to-right line
  grouping can interleave columns incorrectly on such layouts.

---

## 5a. Error handling

The script fails gracefully (clean message + exit code 1, no raw traceback)
for the common failure cases: missing file, non-PDF file, corrupted/
password-protected PDF, zero-page PDF, and unwritable output path. Per-page
extraction errors don't kill the whole run — a bad page is skipped with a
warning and processing continues. If a PDF's heading style doesn't match the
configured font/size patterns and zero chapters are detected, the script
still writes valid (empty) output and prints a warning pointing at
`inspect_fonts.py` rather than silently producing a wrong result.

## 5. Bonus: scanned PDFs (OCR)

If a page returns zero extractable words (i.e. it's a scanned image),
`extractor.py` automatically falls back to `ocr_fallback.py`, which
rasterizes the page (`pdf2image`) and runs `pytesseract` OCR on it. This is
enabled by default; disable with `--no-ocr`. As noted above, OCR'd content
can't be split into chapters/lessons by font — it's appended as plain body
text to the currently-open lesson.

---

## 6. Scaling to hundreds/thousands of textbooks

For a one-off prototype, the current font-heuristic approach is fast, free,
and accurate for well-typeset PDFs. To productionize it across a large,
heterogeneous library (different publishers, languages, layouts, scan
quality), I'd change:

1. **Layout classification per book, not per line.** Before extraction, run
   a quick per-book "font fingerprint" pass (like `inspect_fonts.py`) to
   auto-detect the heading styles for *that specific* book/publisher, cache
   it, and only fall back to a general-purpose layout model
   (e.g. LayoutLM/Donut-style document understanding, or an LLM given a page
   image) for books where the fingerprint doesn't cleanly separate
   chapters/lessons.
2. **LLM-assisted structuring as a fallback, not the default.** Font
   heuristics are cheap and auditable; reserve an LLM call (page images +
   extracted text → structured JSON) for the subset of pages/books where
   heuristics fail or produce low-confidence splits, to control cost.
3. **A processing queue** (e.g. Celery/SQS) so PDFs are ingested
   asynchronously: text extraction → structure detection → OCR fallback (if
   needed) → chunk/store → embedding generation for RAG, with retries and a
   per-book status so failures don't block the batch.
4. **Validation & human-in-the-loop review** for a sample of each new
   publisher/format, since silent mis-splits (like the Glossary bug we
   found and fixed here) are easy to miss at scale without spot-checking.
5. **Storage**: write structured JSON straight into whatever DB backs the
   RAG/question-bank system (e.g. Postgres + a vector store keyed by
   `book_id/chapter_number/lesson_number`) instead of flat JSON files, and
   chunk lesson text further (e.g. by paragraph or token count) for
   embedding.
6. **Caching/idempotency** keyed on a PDF hash, so re-processing the same
   file (e.g. after a pipeline bugfix) doesn't require redoing OCR/LLM calls
   for unaffected books.
