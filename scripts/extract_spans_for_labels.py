"""Extract source passages from the 5 papers for label creation."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent

PAPERS = {
    "sugita": PROJECT_ROOT / "data" / "pdfs" / "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf",
    "cohan": PROJECT_ROOT / "data" / "candidate_corpus" / "cohan_2019_structural_scaffolds.pdf",
    "karpukhin": PROJECT_ROOT / "data" / "candidate_corpus" / "karpukhin_2020_dpr.pdf",
    "raffel": PROJECT_ROOT / "data" / "candidate_corpus" / "raffel_2020_t5.pdf",
    "lee": PROJECT_ROOT / "data" / "candidate_corpus" / "lee_2022_ten_tips.pdf",
}


def normalize_layout_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return " ".join(text.replace("\u00ad", "").split()).lower()

def search_in_paper(doc_path: Path, queries: list[str]) -> dict:
    doc = pymupdf.open(str(doc_path))
    findings = {q: [] for q in queries}
    normalized_queries = [(q, normalize_layout_text(q)) for q in queries]
    for p_idx, page in enumerate(doc):
        normalized = normalize_layout_text(page.get_text("text"))
        for q, q_low in normalized_queries:
            if q_low in normalized:
                # find start index
                idx = normalized.find(q_low)
                snippet = normalized[max(0, idx - 100): min(len(normalized), idx + len(q_low) + 150)]
                findings[q].append({
                    "page": p_idx + 1,
                    "snippet": snippet,
                })
    doc.close()
    return findings

def main():
    queries_by_paper = {
        "sugita": [
            "gold open access",
            "green open access",
            "institutional repository",
            "kyoto university",
            "apc",
            "open access mandate",
        ],
        "cohan": [
            "scicite",
            "background",
            "method",
            "result comparison",
            "bilstm",
            "scaffold",
            "citation worthiness",
            "section title",
        ],
        "karpukhin": [
            "dual-encoder",
            "dense passage retrieval",
            "bm25",
            "in-batch negatives",
            "triviaqa",
            "natural questions",
            "dot product",
        ],
        "raffel": [
            "colossal clean crawled corpus",
            "c4",
            "encoder-decoder",
            "denoising",
            "span corruption",
            "11 billion",
            "text-to-text",
        ],
        "lee": [
            "tip 1",
            "tip 2",
            "tip 3",
            "tip 4",
            "tip 5",
            "tip 6",
            "tip 7",
            "tip 8",
            "tip 9",
            "tip 10",
            "data leakage",
            "hyperparameter",
        ],
    }

    results = {}
    for key, p_path in PAPERS.items():
        results[key] = search_in_paper(p_path, queries_by_paper[key])

    print(json.dumps(results, indent=2))

if __name__ == "__main__":
    main()
