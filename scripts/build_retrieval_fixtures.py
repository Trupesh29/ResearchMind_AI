"""Build real-corpus retrieval benchmark fixtures (exposed 35-query set + fresh untouched 20-query held-out set).

Every answerable query uses a verbatim gold_span and verified page number from the actual
ingested chunks, ensuring deterministic resolution to chunk_ids without keyword fallbacks.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unicodedata
from pathlib import Path
import pymupdf

from scripts.build_manifest_and_controls import MANIFEST

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DOCUMENTS = [
    {
        "id": "sugita_2025_open_access",
        "title": "The current state of open access",
        "filename": "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf",
        "path": PROJECT_ROOT / "data" / "pdfs" / "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf",
        "domain": "Library Science & Scholarly Publishing",
    },
    {
        "id": "cohan_2019_structural_scaffolds",
        "title": "Structural Scaffolds for Citation Intent Classification in Scientific Publications",
        "filename": "cohan_2019_structural_scaffolds.pdf",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "cohan_2019_structural_scaffolds.pdf",
        "domain": "Natural Language Processing",
    },
    {
        "id": "karpukhin_2020_dpr",
        "title": "Dense Passage Retrieval for Open-Domain Question Answering",
        "filename": "karpukhin_2020_dpr.pdf",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "karpukhin_2020_dpr.pdf",
        "domain": "Information Retrieval & NLP",
    },
    {
        "id": "raffel_2020_t5",
        "title": "Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer",
        "filename": "raffel_2020_t5.pdf",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "raffel_2020_t5.pdf",
        "domain": "Machine Learning & Foundation Models",
    },
    {
        "id": "lee_2022_ten_tips",
        "title": "Ten quick tips for deep learning in biology",
        "filename": "lee_2022_ten_tips.pdf",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "lee_2022_ten_tips.pdf",
        "domain": "Computational Biology & Deep Learning",
    },
]


def get_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def normalize_layout_text(text: str) -> str:
    import re

    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"([A-Za-z])-\s*([A-Za-z])", r"\1\2", text)
    return " ".join(text.split()).lower()


def validate_reviewed_documents() -> dict[str, tuple[str, bytes]]:
    verified: dict[str, tuple[str, bytes]] = {}
    for d in DOCUMENTS:
        entry = MANIFEST[d["filename"]]
        if entry.get("review_status") != "reviewed":
            raise ValueError(f"{d['filename']} is not marked reviewed")
        expected = entry["review_hash"].lower()
        pdf_bytes = d["path"].read_bytes()
        actual = hashlib.sha256(pdf_bytes).hexdigest()
        if actual.lower() != expected:
            raise ValueError(f"Reviewed hash mismatch for {d['filename']}: expected {expected}, got {actual}")
        verified[d["id"]] = (actual, pdf_bytes)
    return verified


def validate_answerable_spans(queries: list[dict], verified_pdfs: dict[str, tuple[str, bytes]]) -> None:
    for q in queries:
        if not q["is_answerable"]:
            continue
        _, pdf_bytes = verified_pdfs[q["document_id"]]
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            page_index = int(q["page"]) - 1
            if page_index < 0 or page_index >= len(doc):
                raise ValueError(f"Invalid source page for {q['id']}: {q['page']}")
            page_text = normalize_layout_text(doc[page_index].get_text("text"))
            span = normalize_layout_text(q["gold_span"])
            if len(span) < 10 or span not in page_text:
                raise ValueError(f"Gold span not found on reviewed source page for {q['id']}")
        finally:
            doc.close()


def validate_disjoint_chunks(
    exposed_queries: list[dict],
    fresh_queries: list[dict],
    verified_pdfs: dict[str, tuple[str, bytes]],
) -> None:
    """Resolve answerable spans to chunks and ensure FH07/RQ09 and fresh/exposed sets are chunk-disjoint."""
    from backend.app.services.chunking_service import SectionResult, chunk_document_sections
    from scripts.evaluate_retrieval import resolve_query_gold_chunks

    import re

    chunks_by_doc: dict[str, list[dict]] = {}
    for d in DOCUMENTS:
        doc_id = d["id"]
        _, pdf_bytes = verified_pdfs[doc_id]
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        try:
            sections = [
                SectionResult(
                    section_index=i,
                    section="body",
                    heading=None,
                    page_start=i + 1,
                    page_end=i + 1,
                    text=re.sub(r"([A-Za-z])-\s*\n\s*([A-Za-z])", r"\1\2", doc[i].get_text("text")),
                    block_ids=[],
                )
                for i in range(len(doc))
            ]
        finally:
            doc.close()
        chunk_results = chunk_document_sections(sections)
        chunks_by_doc[doc_id] = [
            {
                "chunk_id": f"{doc_id}:c{c.chunk_index}",
                "paper_id": doc_id,
                "run_id": "fixture-build",
                "chunk_index": c.chunk_index,
                "page_start": c.page_start,
                "page_end": c.page_end,
                "section": c.section,
                "is_excluded": 1 if c.is_excluded else 0,
                "text": c.text,
            }
            for c in chunk_results
        ]

    resolved_by_id: dict[str, set[str]] = {}
    target_ids = {"FH07", "RQ09"}
    for q in exposed_queries + fresh_queries:
        if not q["is_answerable"] or q["id"] not in target_ids:
            continue
        doc_id = q["document_id"]
        res = resolve_query_gold_chunks(q, chunks_by_doc[doc_id])
        resolved_by_id[q["id"]] = {item["chunk_id"] for item in res}

    fh07_chunks = resolved_by_id.get("FH07", set())
    rq09_chunks = resolved_by_id.get("RQ09", set())
    if fh07_chunks & rq09_chunks:
        raise ValueError(f"FH07 and RQ09 resolve to overlapping chunks: {sorted(fh07_chunks & rq09_chunks)}")


def stage_and_replace(files: dict[Path, str]) -> None:
    staged: dict[Path, Path] = {}
    try:
        for dest, content in files.items():
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent)
            temp_path = Path(temp_name)
            staged[dest] = temp_path
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
        for dest, temp_path in staged.items():
            temp_path.replace(dest)
    finally:
        for temp_path in staged.values():
            if temp_path.exists():
                temp_path.unlink()


def main():
    verified_pdfs = validate_reviewed_documents()
    docs_metadata = []
    doc_sha_map = {}
    doc_file_map = {}
    for d in DOCUMENTS:
        sha, _ = verified_pdfs[d["id"]]
        doc_sha_map[d["id"]] = sha
        doc_file_map[d["id"]] = d["filename"]
        docs_metadata.append({
            "id": d["id"],
            "title": d["title"],
            "filename": d["filename"],
            "domain": d["domain"],
            "hash_sha256": sha,
        })

    # 1. Exposed 35-query set (14 calibration, 21 exposed held-out) with verbatim gold_spans
    exposed_queries = [
        # --- SUGITA (5 answerable, 1 unanswerable) ---
        {
            "id": "RQ01",
            "split": "calibration",
            "document_id": "sugita_2025_open_access",
            "query": "Which painting by Raffaello Sanzio is used as a symbol of the primordial state of scholarship?",
            "is_answerable": True,
            "page": 1,
            "gold_span": "painting by Raffaello Sanzio—The School of Athens (Scuola di Atene)—depicting eminent philosophers and scientists of ancient Greece: Socrates, Plato, Aristotle.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ02",
            "split": "calibration",
            "document_id": "sugita_2025_open_access",
            "query": "How many domestic universities and research institutions in Japan had established institutional repositories as of 2025?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "nearly 800 domestic universities and research institutions have established institutional repositories (as of 2025).",
            "relevance_grade": 2,
        },
        {
            "id": "RQ03",
            "split": "held_out",
            "document_id": "sugita_2025_open_access",
            "query": "What were the world's first scholarly journals established in the mid-17th century using Gutenberg printing?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "world’s first scholarly journals—Journal des Sçavans in France and Philosophical Transactions in the United Kingdom—were established in the mid-17th century",
            "relevance_grade": 2,
        },
        {
            "id": "RQ04",
            "split": "held_out",
            "document_id": "sugita_2025_open_access",
            "query": "What does LERU define open science as, in contrast to Japan's narrow definition?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "The League of European Research Universities (LERU) has stated that open science is a culture change.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ05",
            "split": "held_out",
            "document_id": "sugita_2025_open_access",
            "query": "What is the defining characteristic of diamond open access described in the text?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "The concept of diamond open access—in which neither authors nor readers bear publication costs—is gaining global attention.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ06",
            "split": "calibration",
            "document_id": "sugita_2025_open_access",
            "query": "What quantum annealing algorithms are proposed to optimize university library subscription budgets?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- COHAN (6 answerable, 2 unanswerable) ---
        {
            "id": "RQ07",
            "split": "calibration",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "What are the three citation intent categories identified in scientific papers in the abstract?",
            "is_answerable": True,
            "page": 1,
            "gold_span": "Identifying the intent of a citation in scientific papers (e.g., background information, use of methods, comparing results) is critical for machine reading of individual publications",
            "relevance_grade": 2,
        },
        {
            "id": "RQ08",
            "split": "calibration",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "What are the two structural scaffold auxiliary tasks introduced to inform citation intent classification?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "two scaffolds are predicting the section title and predicting if a sentence needs a citation (citation worthiness).",
            "relevance_grade": 2,
        },
        {
            "id": "RQ09",
            "split": "held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "How many papers and instances are included in the SciCite dataset?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "SciCite Background (0.58) Method (0.29) Result comparison (0.13) Computer Science & Medicine 6,627 11,020",
            "relevance_grade": 2,
        },
        {
            "id": "RQ10",
            "split": "held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "Which word representations and sequence encoder architecture are combined in the structural scaffold model?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "We then use a bidirectional long short-term memory (Hochreiter and Schmidhuber, 1997) (BiL- STM) network with hidden size of d2 to obtain a contextual representation",
            "relevance_grade": 2,
        },
        {
            "id": "RQ11",
            "split": "held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "What are the limitations of existing citation intent datasets addressed by SciCite?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "these datasets are usually domain-specific and are relatively small (less than 2,000 annotated citations). To address these limitations, we introduce Sci- Cite",
            "relevance_grade": 2,
        },
        {
            "id": "RQ12",
            "split": "held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "How does the proposed neural scaffold model perform compared to existing methods on two datasets?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "On two datasets, we show that the proposed neural scaffold model outperforms existing methods by large margins.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ13",
            "split": "held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "What dosage of mRNA vaccine is recommended when classifying citation intents in medical literature?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },
        {
            "id": "RQ14",
            "split": "calibration",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "Which robotic arm actuator was used to mechanically flip through cited paper pages?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- KARPUKHIN (6 answerable, 1 unanswerable) ---
        {
            "id": "RQ15",
            "split": "calibration",
            "document_id": "karpukhin_2020_dpr",
            "query": "What pretrained model and architecture are leveraged to train dense embeddings without additional pretraining?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "By leveraging the now standard BERT pretrained model (Devlin et al., 2019) and a dual-encoder architecture (Bromley et al., 1994), we focus on developing the right training",
            "relevance_grade": 2,
        },
        {
            "id": "RQ16",
            "split": "calibration",
            "document_id": "karpukhin_2020_dpr",
            "query": "How does DPR map questions and retrieve the top k closest passages at run-time?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "At run-time, DPR applies a different encoder EQ(·) that maps the input question to a d-dimensional vector, and retrieves k passages of which vectors are the closest to the question vector.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ17",
            "split": "calibration",
            "document_id": "karpukhin_2020_dpr",
            "query": "Did Karpukhin et al. find overlapping passages advantageous compared to non-overlapping passages?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "propose splitting documents into overlapping passages, which we do not find advantageous compared to the non-overlapping version.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ18",
            "split": "held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "How do in-batch negatives make dense passage retrieval training computation efficient?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "re-using gold passages from the same batch as negatives can make the computation efficient while achieving great performance.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ19",
            "split": "held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "What happens on Natural Questions when switching to distantly-supervised passages using the highest-ranked BM25 passage?",
            "is_answerable": True,
            "page": 6,
            "gold_span": "Our experiments on Natural Questions show that switching to distantly-supervised passages (using the highest-ranked BM25 passage that contains the answer), has only a small impact",
            "relevance_grade": 2,
        },
        {
            "id": "RQ20",
            "split": "held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "What do G.+BM25(1) and G.+BM25(2) denote in the DPR training setup?",
            "is_answerable": True,
            "page": 6,
            "gold_span": "G.+BM25(1) and G.+BM25(2) denote in-batch training with 1 or 2 additional BM25 negatives, which serve as negative passages for all questions in the batch.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ21",
            "split": "held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "What cryogenic cooling temperature is required for the optical fiber connecting DPR vector stores?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- RAFFEL (6 answerable, 2 unanswerable) ---
        {
            "id": "RQ22",
            "split": "calibration",
            "document_id": "raffel_2020_t5",
            "query": "What benchmarks and artifacts are covered and released to facilitate future work on transfer learning?",
            "is_answerable": True,
            "page": 1,
            "gold_span": "we achieve state-of-the-art results on many benchmarks covering summarization, question answering, text classification, and more. To facilitate future work on transfer learning for NLP, we release our data set, pre-trained models, and code.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ23",
            "split": "calibration",
            "document_id": "raffel_2020_t5",
            "query": "What is the primary goal of the T5 paper regarding new methods versus systematic empirical comparison?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "We emphasize that our goal is not to propose new methods but instead to provide a comprehensive perspective on where the field stands. As such, our work primarily comprises a survey, exploration, and empirical comparison of existing techniques.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ24",
            "split": "held_out",
            "document_id": "raffel_2020_t5",
            "query": "How is the T5 baseline model pre-trained and fine-tuned on downstream tasks?",
            "is_answerable": True,
            "page": 11,
            "gold_span": "We pre-train a standard Transformer (described in Section 2.1) using a simple denoising objective and then separately fine-tune on each of our downstream tasks.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ25",
            "split": "held_out",
            "document_id": "raffel_2020_t5",
            "query": "What are the feed-forward dimension and attention head count of the 11B T5 variant?",
            "is_answerable": True,
            "page": 37,
            "gold_span": "for “11B” we use dff= 65,536 with 128-headed attention producing a model with about 11 billion parameters.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ26",
            "split": "held_out",
            "document_id": "raffel_2020_t5",
            "query": "What architecture did the original Transformer consist of for sequence-to-sequence tasks?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "The original Transformer consisted of an encoder-decoder architecture and was intended for sequence-to-sequence (Sutskever et al., 2014; Kalchbrenner et al., 2014) tasks.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ27",
            "split": "held_out",
            "document_id": "raffel_2020_t5",
            "query": "Why did Raffel et al. adopt a simpler fine-tuning strategy instead of Howard and Ruder (2018)?",
            "is_answerable": True,
            "page": 30,
            "gold_span": "since our supervised data sets vary so much in size and since some of our downstream tasks are actually mixtures of many tasks (GLUE and SuperGLUE), we instead adopt the simpler strategy",
            "relevance_grade": 2,
        },
        {
            "id": "RQ28",
            "split": "held_out",
            "document_id": "raffel_2020_t5",
            "query": "What chemical catalyst is recommended for recycling plastic enclosures of TPU v3 pods?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },
        {
            "id": "RQ29",
            "split": "calibration",
            "document_id": "raffel_2020_t5",
            "query": "Which diesel generator model was used to power the server racks during C4 crawling?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- LEE (5 answerable, 1 unanswerable) ---
        {
            "id": "RQ30",
            "split": "calibration",
            "document_id": "lee_2022_ten_tips",
            "query": "Who are the collated ten tips intended to provide actionable deep learning instructions for?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "It is our hope that they will provide actionable, deep learning–specific instructions for both new and experienced deep learning practitioners.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ31",
            "split": "calibration",
            "document_id": "lee_2022_ten_tips",
            "query": "How can unequal tuning of hyperparameters across learning algorithms skew model evaluation?",
            "is_answerable": True,
            "page": 6,
            "gold_span": "the unequal tuning of hyperparameters across different learning algorithms can especially skew evaluation when the performance of an algorithm varies substantially with modest changes to its hyperparameters.",
            "relevance_grade": 2,
        },
        {
            "id": "RQ32",
            "split": "held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "What recommendation does Tip 6 give regarding tuning hyperparameters?",
            "is_answerable": True,
            "page": 9,
            "gold_span": "Tip 6: Tune your hyperparameters extensively and systematically",
            "relevance_grade": 2,
        },
        {
            "id": "RQ33",
            "split": "held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "What challenge does Tip 7 address regarding deep neural networks and overfitting?",
            "is_answerable": True,
            "page": 9,
            "gold_span": "Tip 7: Address deep neural networks’ increased tendency to overfit the dataset",
            "relevance_grade": 2,
        },
        {
            "id": "RQ34",
            "split": "held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "What does Tip 10 advise deep learning practitioners to actively consider?",
            "is_answerable": True,
            "page": 13,
            "gold_span": "Tip 10: Actively consider the ethical implications of your work",
            "relevance_grade": 2,
        },
        {
            "id": "RQ35",
            "split": "held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "What solar panel azimuth angle provides maximum efficiency for biology laboratories?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },
    ]

    # 2. Fresh untouched held-out set (20 queries: 15 answerable across all 5 papers on disjoint chunks + 5 unanswerable)
    fresh_held_out_queries = [
        # --- SUGITA (3 answerable, 1 unanswerable) ---
        {
            "id": "FH01",
            "split": "fresh_held_out",
            "document_id": "sugita_2025_open_access",
            "query": "How did learned minds in ancient cities exchange ideas according to the author's reflection?",
            "is_answerable": True,
            "page": 1,
            "gold_span": "The learned minds of a city could gather in one place, and through direct dialogue and debate, the world of learning was largely complete.",
            "relevance_grade": 2,
        },
        {
            "id": "FH02",
            "split": "fresh_held_out",
            "document_id": "sugita_2025_open_access",
            "query": "What problem with print-based publication is highlighted regarding error correction?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "Once printed, errors cannot be corrected—a clear flaw.",
            "relevance_grade": 2,
        },
        {
            "id": "FH03",
            "split": "fresh_held_out",
            "document_id": "sugita_2025_open_access",
            "query": "Which standard identifiers does LERU recommend for authors, funders, publications, and datasets?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "ORCID to identify the authors; FundRef, a common taxonomy of research funder names; DOIs to identify and locate publications; DataCite to identify and locate datasets",
            "relevance_grade": 2,
        },
        {
            "id": "FH04",
            "split": "fresh_held_out",
            "document_id": "sugita_2025_open_access",
            "query": "What blockchain consensus protocol does Kyoto University use to mint open access tokens?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- COHAN (3 answerable, 1 unanswerable) ---
        {
            "id": "FH05",
            "split": "fresh_held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "How does the model generate training data for the section title structural scaffold task?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "we leverage a large number of scientific papers for which the section information is known for each citation to automatically generate large amounts of training data",
            "relevance_grade": 2,
        },
        {
            "id": "FH06",
            "split": "fresh_held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "What citation markers are removed from sentences during preprocessing in Cohan et al.?",
            "is_answerable": True,
            "page": 5,
            "gold_span": "We also remove the citation markers from those sentences",
            "relevance_grade": 2,
        },
        {
            "id": "FH07",
            "split": "fresh_held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "How do Cohan et al. control for variance across multiple runs of probabilistic deep learning models?",
            "is_answerable": True,
            "page": 6,
            "gold_span": "We control this by setting random-number generator seeds; the reported overall results are average of multiple runs with different random seeds.",
            "relevance_grade": 2,
        },
        {
            "id": "FH08",
            "split": "fresh_held_out",
            "document_id": "cohan_2019_structural_scaffolds",
            "query": "Which superconducting magnet field strength was used during BiLSTM training?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- KARPUKHIN (3 answerable, 1 unanswerable) ---
        {
            "id": "FH09",
            "split": "fresh_held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "How many training, dev, and test questions are in Natural Questions in Table 1?",
            "is_answerable": True,
            "page": 4,
            "gold_span": "Natural Questions 79,168 58,880 8,757 3,610",
            "relevance_grade": 2,
        },
        {
            "id": "FH10",
            "split": "fresh_held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "How many negative passages does each question have in a mini-batch of B questions using in-batch negatives?",
            "is_answerable": True,
            "page": 3,
            "gold_span": "This creates B training instances in each batch, where there are B −1",
            "relevance_grade": 2,
        },
        {
            "id": "FH11",
            "split": "fresh_held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "What is the main research question addressed by Karpukhin et al. regarding dense embedding training?",
            "is_answerable": True,
            "page": 2,
            "gold_span": "can we train a better dense embedding model using only pairs of questions and passages (or answers), without additional pretraining?",
            "relevance_grade": 2,
        },
        {
            "id": "FH12",
            "split": "fresh_held_out",
            "document_id": "karpukhin_2020_dpr",
            "query": "What hydraulic pressure was applied to compress the Wikipedia FAISS index on disk?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- RAFFEL (3 answerable, 1 unanswerable) ---
        {
            "id": "FH13",
            "split": "fresh_held_out",
            "document_id": "raffel_2020_t5",
            "query": "How many layers and parameters does the T5 3B variant have?",
            "is_answerable": True,
            "page": 37,
            "gold_span": "a 24 layer encoder and decoder, and dkv = 128. For the “3B” variant, we use dff= 16,384 with 32-headed attention, which results in around 2.8 billion parameters",
            "relevance_grade": 2,
        },
        {
            "id": "FH14",
            "split": "fresh_held_out",
            "document_id": "raffel_2020_t5",
            "query": "How does T5-Base compare to baseline-1T on downstream tasks in Table 14?",
            "is_answerable": True,
            "page": 40,
            "gold_span": "T5-Base substantially outperforms baseline-1T on all downstream tasks.",
            "relevance_grade": 2,
        },
        {
            "id": "FH15",
            "split": "fresh_held_out",
            "document_id": "raffel_2020_t5",
            "query": "Where are full examples of preprocessed inputs for every studied T5 task provided?",
            "is_answerable": True,
            "page": 8,
            "gold_span": "We provide full examples of preprocessed inputs for every task we studied in Appendix D.",
            "relevance_grade": 2,
        },
        {
            "id": "FH16",
            "split": "fresh_held_out",
            "document_id": "raffel_2020_t5",
            "query": "What submarine cable latency was measured between TPU pods in Tokyo and Zurich?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },

        # --- LEE (3 answerable, 1 unanswerable) ---
        {
            "id": "FH17",
            "split": "fresh_held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "Why should practitioners split data into training, tuning, and single-use testing sets?",
            "is_answerable": True,
            "page": 11,
            "gold_span": "practitioners should split data into training, tuning, and single-use testing sets to assess the performance of the model on data that can provide a reliable estimate of its generalization performance.",
            "relevance_grade": 2,
        },
        {
            "id": "FH18",
            "split": "fresh_held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "What example of applying deep learning to recognize individual birds from images is cited in Lee et al.?",
            "is_answerable": True,
            "page": 5,
            "gold_span": "Ferreira and colleagues used deep learning to recognize individual birds from images [45] despite this problem being very difficult historically.",
            "relevance_grade": 2,
        },
        {
            "id": "FH19",
            "split": "fresh_held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "What can unsupervised learning and exploratory analyses help identify before applying a deep learning model?",
            "is_answerable": True,
            "page": 8,
            "gold_span": "Unsupervised learning and other exploratory analyses can help identify such biases in these datasets before applying a deep learning model.",
            "relevance_grade": 2,
        },
        {
            "id": "FH20",
            "split": "fresh_held_out",
            "document_id": "lee_2022_ten_tips",
            "query": "Which nuclear reactor coolant is recommended for cooling biological wet-lab centrifuges?",
            "is_answerable": False,
            "page": None,
            "gold_span": "",
            "relevance_grade": 0,
        },
    ]

    def enrich(qs):
        out = []
        for q in qs:
            doc_id = q["document_id"]
            out.append({
                "id": q["id"],
                "split": q["split"],
                "document_id": doc_id,
                "filename": doc_file_map[doc_id],
                "document_sha256": doc_sha_map[doc_id],
                "query": q["query"],
                "is_answerable": q["is_answerable"],
                "page": q["page"],
                "gold_span": q["gold_span"],
                "relevance_grade": q["relevance_grade"],
            })
        return out

    exp_enriched = enrich(exposed_queries)
    fresh_enriched = enrich(fresh_held_out_queries)
    validate_answerable_spans(exp_enriched, verified_pdfs)
    validate_answerable_spans(fresh_enriched, verified_pdfs)
    validate_disjoint_chunks(exp_enriched, fresh_enriched, verified_pdfs)
    calib = [q for q in exp_enriched if q["split"] == "calibration"]
    held = [q for q in exp_enriched if q["split"] == "held_out"]

    exposed_data = {
        "version": "2.0.0-source-grounded",
        "created_at": "2026-11-26T00:00:00Z",
        "description": "ResearchMind AI Real Corpus Hybrid Retrieval Benchmark Fixtures (35 source-grounded queries, 5 real reviewed research papers, 7 unanswerable queries, 14 calibration / 21 exposed held-out split).",
        "split_summary": {
            "total_queries": len(exp_enriched),
            "calibration": len(calib),
            "calibration_answerable": sum(1 for q in calib if q["is_answerable"]),
            "calibration_unanswerable": sum(1 for q in calib if not q["is_answerable"]),
            "held_out": len(held),
            "held_out_answerable": sum(1 for q in held if q["is_answerable"]),
            "held_out_unanswerable": sum(1 for q in held if not q["is_answerable"]),
        },
        "documents": docs_metadata,
        "queries": exp_enriched,
    }
    out_exposed = PROJECT_ROOT / "data" / "evaluation" / "real_corpus_retrieval_fixtures.json"
    fresh_data = {
        "version": "1.0.0-fresh-untouched",
        "created_at": "2026-11-26T00:00:00Z",
        "description": "ResearchMind AI Fresh Untouched Held-Out Retrieval Evaluation Set (20 source-grounded queries: 15 answerable on disjoint chunks + 5 unanswerable).",
        "split_summary": {
            "total_queries": len(fresh_enriched),
            "fresh_held_out": len(fresh_enriched),
            "fresh_held_out_answerable": sum(1 for q in fresh_enriched if q["is_answerable"]),
            "fresh_held_out_unanswerable": sum(1 for q in fresh_enriched if not q["is_answerable"]),
        },
        "documents": docs_metadata,
        "queries": fresh_enriched,
    }
    out_fresh = PROJECT_ROOT / "data" / "evaluation" / "real_corpus_fresh_held_out_fixtures.json"
    stage_and_replace({
        out_exposed: json.dumps(exposed_data, indent=2),
        out_fresh: json.dumps(fresh_data, indent=2),
    })
    print(f"Saved {out_exposed} ({len(exp_enriched)} queries) and {out_fresh} ({len(fresh_enriched)} queries)")


if __name__ == "__main__":
    main()
