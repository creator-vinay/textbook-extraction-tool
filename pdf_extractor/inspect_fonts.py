#!/usr/bin/env python3
"""
Quick utility to inspect the (fontname, size) signature of lines on a few
sample pages of a new PDF, so you can identify which signature corresponds
to chapter headings vs. lesson headings vs. body text before adjusting the
constants at the top of extractor.py.

Usage:
    python inspect_fonts.py book.pdf --pages 0 1 2 15 16
"""

import argparse
from collections import defaultdict

import pdfplumber


def group_words_into_lines(words, tol=2.0):
    lines = defaultdict(list)
    for w in words:
        key = round(w["top"] / tol)
        lines[key].append(w)
    ordered = []
    for key in sorted(lines):
        ordered.append(sorted(lines[key], key=lambda w: w["x0"]))
    return ordered


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf_path")
    parser.add_argument("--pages", type=int, nargs="+", default=[0, 1, 2])
    args = parser.parse_args()

    with pdfplumber.open(args.pdf_path) as pdf:
        for i in args.pages:
            if i >= len(pdf.pages):
                continue
            page = pdf.pages[i]
            words = page.extract_words(extra_attrs=["size", "fontname"])
            print(f"\n=== page {i} ===")
            for line in group_words_into_lines(words):
                fonts = {w["fontname"] for w in line}
                sizes = {round(w["size"], 1) for w in line}
                text = " ".join(w["text"] for w in line)
                sig = f"[{','.join(fonts)} @ {','.join(str(s) for s in sizes)}]"
                print(f"{sig:55s} {text[:80]}")


if __name__ == "__main__":
    main()
