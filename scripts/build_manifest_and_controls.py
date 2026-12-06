"""Generates manifest.json and separate scanned negative control PDF."""

from __future__ import annotations

import json
from pathlib import Path
import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CANDIDATE_DIR = PROJECT_ROOT / "data" / "candidate_corpus"
TEST_CONTROLS_DIR = PROJECT_ROOT / "data" / "test_controls"

MANIFEST = {
    "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf": {
        "filename": "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf",
        "sha256": "a29a32a9a930b52037516bd4b5708a569b0e206c72bbb7973b0f79ace7e21b91",
        "review_hash": "a29a32a9a930b52037516bd4b5708a569b0e206c72bbb7973b0f79ace7e21b91",
        "title": "The current state of open access",
        "author": "Shigeki SUGITA (Kyoto University Library)",
        "source": "arXiv:2511.13754v1",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "extraction_suitability": "suitable",
        "is_generated_fixture": False,
        "page_count": 4,
        "retrieval_query": "open access scholarly publishing Kyoto university",
        "assistant_query": "What is discussed regarding open access in the paper?",
        "citation_keywords": ["open access", "scholarly"],
        "summary_keywords": ["open access"],
        "report_title": "Open Access Research Dossier",
    },
    "cohan_2019_structural_scaffolds.pdf": {
        "filename": "cohan_2019_structural_scaffolds.pdf",
        "sha256": "01a4727c45f7418c0135124f4ebe61dc13e4bfebba616cef1a43cde1cf56c32f",
        "review_hash": "01a4727c45f7418c0135124f4ebe61dc13e4bfebba616cef1a43cde1cf56c32f",
        "title": "Structural Scaffolds for Citation Intent Classification in Scientific Publications",
        "author": "Arman Cohan, Waleed Ammar, Madeleine van Zuylen, Field Cady",
        "source": "ACL Anthology N19-1361",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "extraction_suitability": "suitable",
        "is_generated_fixture": False,
        "page_count": 11,
        "retrieval_query": "citation intent classification structural scaffolds scicite background method result",
        "assistant_query": "What are the primary citation intent categories classified in the SciCite dataset?",
        "citation_keywords": ["citation", "intent", "scaffold", "scicite", "background", "method", "result"],
        "summary_keywords": ["citation", "intent", "scaffold", "scicite"],
        "report_title": "Citation Intent Classification Dossier",
    },
    "karpukhin_2020_dpr.pdf": {
        "filename": "karpukhin_2020_dpr.pdf",
        "sha256": "2abfc7991519be2b8ce30215905516fdb593218b7bf59e50ece0d8a088a7c4d5",
        "review_hash": "2abfc7991519be2b8ce30215905516fdb593218b7bf59e50ece0d8a088a7c4d5",
        "title": "Dense Passage Retrieval for Open-Domain Question Answering",
        "author": "Vladimir Karpukhin et al.",
        "source": "ACL Anthology 2020.emnlp-main.550",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "extraction_suitability": "suitable",
        "is_generated_fixture": False,
        "page_count": 13,
        "retrieval_query": "dense passage retrieval open domain question answering dual encoder bm25",
        "assistant_query": "How does Dense Passage Retrieval compare to BM25 in open-domain question answering?",
        "citation_keywords": ["dense", "retrieval", "passage", "dual-encoder", "bm25"],
        "summary_keywords": ["dense", "retrieval", "dpr"],
        "report_title": "Dense Passage Retrieval Dossier",
    },
    "raffel_2020_t5.pdf": {
        "filename": "raffel_2020_t5.pdf",
        "sha256": "66cf9f77e46691853703eb6982dea337a53361d509fb99be719b5410c5467e41",
        "review_hash": "66cf9f77e46691853703eb6982dea337a53361d509fb99be719b5410c5467e41",
        "title": "Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer",
        "author": "Colin Raffel et al.",
        "source": "JMLR Volume 21, Issue 140",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "extraction_suitability": "suitable",
        "is_generated_fixture": False,
        "page_count": 67,
        "retrieval_query": "unified text-to-text transformer C4 clean crawled corpus transfer learning",
        "assistant_query": "What pre-training objective and dataset were introduced for the T5 model?",
        "citation_keywords": ["transformer", "transfer", "text-to-text", "c4"],
        "summary_keywords": ["transfer", "transformer", "t5"],
        "report_title": "T5 Transfer Learning Dossier",
    },
    "lee_2022_ten_tips.pdf": {
        "filename": "lee_2022_ten_tips.pdf",
        "sha256": "4f213ac79bfd0ef7f01431bae567a54c74ab9aa8d8f6ea62577517892d496380",
        "review_hash": "4f213ac79bfd0ef7f01431bae567a54c74ab9aa8d8f6ea62577517892d496380",
        "title": "Ten quick tips for deep learning in biology",
        "author": "Benjamin D. Lee et al.",
        "source": "PLoS Comput Biol 18(3): e1009803",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "extraction_suitability": "suitable",
        "is_generated_fixture": False,
        "page_count": 20,
        "retrieval_query": "deep learning biology baseline models data leakage hyperparameters",
        "assistant_query": "What baseline recommendations does this paper make before applying deep learning in biology?",
        "citation_keywords": ["biology", "deep learning", "baseline", "overfitting"],
        "summary_keywords": ["biology", "tips", "deep learning"],
        "report_title": "Deep Learning in Biology Dossier",
    },
}


def create_scanned_control():
    TEST_CONTROLS_DIR.mkdir(parents=True, exist_ok=True)
    control_path = TEST_CONTROLS_DIR / "scanned_unextractable_control.pdf"
    doc = pymupdf.open()
    # Create a page of size A4
    page = doc.new_page(width=595, height=842)
    # Draw non-text graphics (simulating a raster scan rectangle)
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(50, 50, 545, 792))
    shape.finish(color=(0.3, 0.3, 0.3), fill=(0.95, 0.95, 0.92))
    shape.commit()
    doc.save(str(control_path))
    doc.close()

    # Verify zero text words
    doc_chk = pymupdf.open(str(control_path))
    assert len(doc_chk[0].get_text("text").strip()) == 0, "Control document contains unexpected text!"
    doc_chk.close()
    print(f"[Success] Created scanned negative control: {control_path}")


def main():
    CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = CANDIDATE_DIR / "manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(MANIFEST, f, indent=2)
    print(f"[Success] Created corpus manifest: {manifest_path}")

    create_scanned_control()


if __name__ == "__main__":
    main()
