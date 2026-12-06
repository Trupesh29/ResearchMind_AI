"""Detailed PyMuPDF inspection of downloaded candidate PDFs."""

from __future__ import annotations

import json
from pathlib import Path
import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = PROJECT_ROOT / "data" / "candidate_corpus"

FILES = [
    "cohan_2019_structural_scaffolds.pdf",
    "karpukhin_2020_dpr.pdf",
    "raffel_2020_t5.pdf",
    "lee_2022_ten_tips.pdf",
]


def inspect_pdf(pdf_path: Path) -> dict:
    doc = pymupdf.open(str(pdf_path))
    page_count = len(doc)
    page_words = []
    sample_text = {}
    total_words = 0

    for idx, page in enumerate(doc):
        text = page.get_text("text")
        words = len(text.split())
        page_words.append(words)
        total_words += words
        if idx in (0, 1, page_count - 1):
            sample_text[f"page_{idx+1}"] = text[:600]

    meta = doc.metadata
    doc.close()

    return {
        "filename": pdf_path.name,
        "page_count": page_count,
        "total_words": total_words,
        "page_words": page_words,
        "metadata": meta,
        "sample_text": sample_text,
    }


def main():
    report = {}
    missing = []
    for fname in FILES:
        p = CORPUS_DIR / fname
        if p.exists():
            report[fname] = inspect_pdf(p)
        else:
            missing.append(fname)
    report["_status"] = "complete" if not missing else "incomplete"
    report["_missing"] = missing

    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
