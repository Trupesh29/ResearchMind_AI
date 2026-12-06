#!/usr/bin/env python3
"""ResearchMind AI — Retrieval Baseline Evaluation CLI (Phase 6).

Evaluates Dense (FAISS FlatIP), Sparse (BM25Okapi), and Hybrid (RRF k=60) retrieval
against the versioned benchmark fixtures (data/evaluation/retrieval_fixtures.json).
Computes:
- Recall@5
- MRR@10 (Mean Reciprocal Rank with cutoff 10)
- nDCG@10 (Normalized Discounted Cumulative Gain at rank 10)
- Cold and warm retrieval latency (mean, p50, p95 in ms)
- Honest separation of answerable vs unanswerable queries
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import time
import tracemalloc
import uuid
from pathlib import Path
from typing import Any

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from backend.app.core.config import Settings
from backend.app.db.bootstrap import bootstrap_default_user
from backend.app.db.models import Chunk, IndexChunk, Paper, ProcessingJob, Workspace
from backend.app.db.session import get_session_factory, set_session_factory
from backend.app.main import app
from backend.app.schemas.retrieval import RetrievalQueryRequest
from backend.app.services.bm25_service import BM25Index
from backend.app.services.index_service import build_and_publish_workspace_index
from backend.app.services.retrieval_service import retrieve_passages
from worker.engine import WorkerEngine

SHARED_HELD_OUT_REGISTRY_DIR = PROJECT_ROOT / "data" / "evaluation" / "held_out_registry"



def calculate_recall_at_k(retrieved_texts: list[str], gold_keywords: list[str], k: int = 5) -> float:
    """Recall@k: 1.0 if any of top-k retrieved passages contains any gold keyword, else 0.0."""
    if not gold_keywords:
        return 0.0
    gold_lower = [gw.lower() for gw in gold_keywords]
    for text in retrieved_texts[:k]:
        t_low = text.lower()
        if any(gw in t_low for gw in gold_lower):
            return 1.0
    return 0.0


def calculate_reciprocal_rank(retrieved_texts: list[str], gold_keywords: list[str], cutoff: int = 10) -> float:
    """Reciprocal rank: 1/rank for the first hit within cutoff, else 0.0."""
    if not gold_keywords:
        return 0.0
    gold_lower = [gw.lower() for gw in gold_keywords]
    for rank, text in enumerate(retrieved_texts[:cutoff], start=1):
        t_low = text.lower()
        if any(gw in t_low for gw in gold_lower):
            return 1.0 / rank
    return 0.0


def calculate_ndcg_at_k(retrieved_texts: list[str], gold_keywords: list[str], k: int = 10) -> float:
    """nDCG@k binary relevance."""
    if not gold_keywords:
        return 0.0
    gold_lower = [gw.lower() for gw in gold_keywords]
    dcg = 0.0
    hits = 0
    for rank, text in enumerate(retrieved_texts[:k], start=1):
        t_low = text.lower()
        if any(gw in t_low for gw in gold_lower):
            dcg += 1.0 / math.log2(rank + 1)
            hits += 1

    if hits == 0:
        return 0.0

    # Ideal DCG assumes all relevant hits are ranked at the very top
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, hits + 1))
    return dcg / idcg if idcg > 0.0 else 0.0


def deduplicate_retrieved_items(items: list[Any]) -> list[Any]:
    """Deduplicate items preserving order of first appearance."""
    seen = set()
    deduped = []
    for it in items:
        if it not in seen:
            seen.add(it)
            deduped.append(it)
    return deduped


def calculate_real_recall_at_k(
    retrieved_items: list[str],
    gold_units: list[dict[str, Any]] | set[str] | list[str],
    k: int = 5,
) -> float:
    """Recall@k: distinct relevant labeled units retrieved in top-k / total relevant labeled units.

    Preserves retrieval ranks: duplicates within top-k occupy their rank slots without
    promoting items beyond rank k into top-k, and each gold unit is counted at most once.
    """
    if not gold_units:
        return 0.0

    gold_keys = set()
    for g in gold_units:
        if isinstance(g, dict):
            gold_keys.add(g.get("unit_id") or g.get("chunk_id") or str(g))
        else:
            gold_keys.add(str(g))

    if not gold_keys:
        return 0.0

    top_k_distinct = set(retrieved_items[:k])
    hits = len(top_k_distinct & gold_keys)
    return hits / float(len(gold_keys))


def evaluate_split(
    queries: list[dict[str, Any]],
    results_by_query: dict[str, list[str]],
    *,
    gold_by_query: dict[str, list[dict[str, Any]] | set[str] | list[str]] | None = None,
    k: int = 5,
) -> dict[str, Any]:
    """Aggregate answerable-query recall using the same denominator as real evaluations."""
    answerable = [query for query in queries if query.get("is_answerable")]
    recalls = []
    for query in answerable:
        query_id = query["id"]
        gold_units = (
            gold_by_query[query_id]
            if gold_by_query is not None
            else query.get("gold", [])
        )
        recalls.append(calculate_real_recall_at_k(results_by_query.get(query_id, []), gold_units, k=k))
    return {
        f"recall_at_{k}": round(sum(recalls) / len(recalls) if recalls else 0.0, 4),
        "answerable_count": len(answerable),
    }


def calculate_real_mrr_at_k(
    retrieved_items: list[str],
    gold_units: list[dict[str, Any]] | set[str] | list[str],
    cutoff: int = 10,
) -> float:
    """MRR@cutoff: 1 / rank of the first relevant result within cutoff, else 0.0.

    Preserves original retrieval ranks without stripping earlier duplicates.
    """
    if not gold_units:
        return 0.0

    gold_keys = set()
    for g in gold_units:
        if isinstance(g, dict):
            gold_keys.add(g.get("unit_id") or g.get("chunk_id") or str(g))
        else:
            gold_keys.add(str(g))

    if not gold_keys:
        return 0.0

    for rank, item in enumerate(retrieved_items[:cutoff], start=1):
        if item in gold_keys:
            return 1.0 / rank
    return 0.0


def calculate_real_ndcg_at_k(
    retrieved_items: list[str],
    gold_units: list[dict[str, Any]] | set[str] | list[str],
    k: int = 10,
) -> float:
    """nDCG@k: Graded relevance DCG normalized by IDCG over the complete gold set.

    Formula:
      DCG@k = sum_{i=1}^k (2^{rel_i} - 1) / log2(i + 1)
      IDCG@k = sum_{i=1}^{min(k, len(gold))} (2^{ideal_rel_i} - 1) / log2(i + 1)
    Preserves original retrieval ranks; each gold item receives gain at most once (on first appearance).
    """
    if not gold_units:
        return 0.0

    gold_grades: dict[str, int] = {}
    for g in gold_units:
        if isinstance(g, dict):
            gid = g.get("unit_id") or g.get("chunk_id") or str(g)
            rel = int(g.get("relevance", g.get("grade", 1)))
            gold_grades[gid] = rel
        else:
            gold_grades[str(g)] = 1

    if not gold_grades:
        return 0.0

    seen_gold: set[str] = set()
    dcg = 0.0
    for rank, item in enumerate(retrieved_items[:k], start=1):
        if item in gold_grades and item not in seen_gold:
            rel = gold_grades[item]
            if rel > 0:
                dcg += (math.pow(2, rel) - 1.0) / math.log2(rank + 1)
            seen_gold.add(item)

    sorted_rels = sorted(gold_grades.values(), reverse=True)
    ideal_k = min(k, len(sorted_rels))
    idcg = sum((math.pow(2, r) - 1.0) / math.log2(rank + 1) for rank, r in enumerate(sorted_rels[:ideal_k], start=1))

    return dcg / idcg if idcg > 0.0 else 0.0


def _normalize_ws(text: str) -> str:
    import unicodedata
    return " ".join(unicodedata.normalize("NFKC", text).replace("\u00ad", "").split()).lower()


def _norm_query_text(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def _suffix_prefix_overlap(left: str, right: str) -> int:
    """Return the length of the longest exact left-suffix/right-prefix overlap."""
    pattern = right[:min(len(left), len(right))]
    if not pattern:
        return 0
    prefix = [0] * len(pattern)
    matched = 0
    for i in range(1, len(pattern)):
        while matched and pattern[i] != pattern[matched]:
            matched = prefix[matched - 1]
        if pattern[i] == pattern[matched]:
            matched += 1
        prefix[i] = matched

    matched = 0
    left_tail = left[-len(pattern):]
    for i, char in enumerate(left_tail):
        while matched and char != pattern[matched]:
            matched = prefix[matched - 1]
        if char == pattern[matched]:
            matched += 1
        if matched == len(pattern) and i != len(left_tail) - 1:
            matched = prefix[matched - 1]
    return matched


def resolve_query_gold_chunks(
    query_spec: dict[str, Any],
    chunks: list[Any],
) -> list[dict[str, Any]]:
    """Resolve a reviewed query's source page and gold_span to actual active chunk IDs.

    Strictly enforces:
    - Non-excluded chunk (is_excluded == 0)
    - Gold page range match (page_start <= gold_page <= page_end)
    - Exact or boundary-straddling contiguous span match (never keyword matching)
    Raises ValueError if an answerable query fails to resolve to at least one chunk.
    """
    if not query_spec.get("is_answerable", True):
        return []

    gold_page = query_spec.get("page")
    gold_span = query_spec.get("gold_span", "")
    if gold_page is None or not gold_span or len(gold_span.strip()) < 10:
        raise ValueError(f"Failed to resolve query {query_spec.get('id')}: missing valid page or gold_span")

    norm_span = _normalize_ws(gold_span)
    resolved: list[dict[str, Any]] = []
    base_grade = int(query_spec.get("relevance_grade", 2))
    normalized_chunks: list[dict[str, Any]] = []

    for ch in chunks:
        if isinstance(ch, dict):
            cid = ch.get("chunk_id") or ch.get("id")
            p_start = ch.get("page_start")
            p_end = ch.get("page_end")
            excluded = ch.get("is_excluded", 0)
            c_text = ch.get("text", "")
            run_id = ch.get("run_id")
        else:
            cid = ch.id
            p_start = ch.page_start
            p_end = ch.page_end
            excluded = ch.is_excluded
            c_text = ch.text
            run_id = ch.run_id

        if excluded:
            continue
        if p_start is None or p_end is None or not (p_start <= gold_page <= p_end):
            continue

        norm_chunk = _normalize_ws(c_text)
        normalized_chunks.append({
            "chunk_id": cid,
            "chunk_index": ch.get("chunk_index") if isinstance(ch, dict) else ch.chunk_index,
            "run_id": run_id,
            "page_start": p_start,
            "page_end": p_end,
            "text": norm_chunk,
        })
        if norm_span in norm_chunk:
            resolved.append({"chunk_id": cid, "unit_id": cid, "relevance": base_grade, "match_type": "exact_span", "run_id": run_id})

    if not any(g["match_type"] == "exact_span" for g in resolved):
        ordered_chunks = sorted(
            (item for item in normalized_chunks if item["chunk_index"] is not None),
            key=lambda item: item["chunk_index"],
        )
        for left, right in zip(ordered_chunks, ordered_chunks[1:]):
            if (
                left["chunk_index"] is None
                or right["chunk_index"] != left["chunk_index"] + 1
                or left["run_id"] != right["run_id"]
                or left["page_start"] is None
                or right["page_start"] is None
                or not (left["page_start"] <= gold_page <= left["page_end"])
                or not (right["page_start"] <= gold_page <= right["page_end"])
                or norm_span in left["text"]
                or norm_span in right["text"]
            ):
                continue

            overlap = _suffix_prefix_overlap(left["text"], right["text"])
            is_genuine_word_overlap = (
                overlap >= 3
                and (overlap == len(left["text"]) or left["text"][-overlap - 1].isspace())
                and (overlap == len(right["text"]) or right["text"][overlap].isspace())
            )
            if not is_genuine_word_overlap:
                overlap = 0
            separator = "" if overlap else " "
            joined_text = left["text"] + separator + right["text"][overlap:]
            if norm_span not in joined_text:
                continue

            resolved.extend([
                {
                    "chunk_id": left["chunk_id"],
                    "unit_id": left["chunk_id"],
                    "relevance": max(1, base_grade - 1),
                    "match_type": "verified_boundary_prefix",
                    "run_id": left["run_id"],
                },
                {
                    "chunk_id": right["chunk_id"],
                    "unit_id": right["chunk_id"],
                    "relevance": max(1, base_grade - 1),
                    "match_type": "verified_boundary_suffix",
                    "run_id": right["run_id"],
                },
            ])

    if not resolved:
        raise ValueError(
            f"Failed to resolve source span for query {query_spec.get('id')} on page {gold_page}: '{gold_span[:60]}...'"
        )
    return resolved


def validate_resolved_label_context(expected_ctx: dict[str, Any], actual_ctx: dict[str, Any]) -> None:
    """Reject stale or unmappable labels when source hash, run_id, chunk_config, or index_version changes."""
    for key in ("document_sha256", "run_id", "chunk_config", "index_version"):
        if expected_ctx.get(key) != actual_ctx.get(key):
            raise ValueError(
                f"Stale or mismatched label context for '{key}': expected {expected_ctx.get(key)!r}, got {actual_ctx.get(key)!r}"
            )



# Representative textual corpus for the 5 benchmark documents
BENCHMARK_CORPUS: dict[str, list[dict[str, Any]]] = {
    "doc_transformers_2017": [
        {
            "section": "complexity_analysis",
            "page": 6,
            "text": "Self-attention layers have a computational complexity per layer of O(n^2 * d), where n is sequence length and d is representation dimension. In contrast, recurrent layers require O(n * d^2) sequential operations.",
        },
        {
            "section": "model_architecture",
            "page": 3,
            "text": "The base Transformer model uses 6 encoder layers and 6 decoder layers, with 8 parallel attention heads and d_model = 512 dimensions.",
        },
        {
            "section": "positional_encoding",
            "page": 4,
            "text": "Since our model contains no recurrence and no convolution, in order for the model to make use of the order of sequence, we inject positional encoding using sine and cosine functions of different frequencies.",
        },
        {
            "section": "results",
            "page": 7,
            "text": "On the WMT 2014 English-to-German translation task, the big Transformer model establishes a new state-of-the-art BLEU score of 28.4, outperforming existing models by over 2 BLEU points.",
        },
        {
            "section": "optimizer_config",
            "page": 7,
            "text": "We used the Adam optimizer with beta1 = 0.9, beta2 = 0.98, and epsilon = 10^-9. We varied the learning rate over the course of training with 4000 warmup steps.",
        },
        {
            "section": "attention_equation",
            "page": 4,
            "text": "We compute scaled dot-product attention as Attention(Q, K, V) = softmax((Q K^T) / sqrt(d_k)) V, scaling by the square root of key dimension d_k to prevent gradient vanishing.",
        },
        {
            "section": "regularization",
            "page": 7,
            "text": "We apply residual dropout with probability P_drop = 0.1 and label smoothing with value epsilon_ls = 0.1, which improves perplexity and BLEU score.",
        },
    ],
    "doc_crispr_cas9_2012": [
        {
            "section": "mechanism",
            "page": 1,
            "text": "The Cas9 endonuclease is guided by a dual-RNA structure consisting of CRISPR RNA (crRNA) and trans-activating crRNA (tracrRNA) to introduce targeted double-stranded DNA breaks.",
        },
        {
            "section": "pam_recognition",
            "page": 2,
            "text": "Target recognition and site-specific cleavage by Streptococcus pyogenes Cas9 strictly requires a conserved protospacer adjacent motif (PAM) sequence of 5'-NGG-3' flanking the target site.",
        },
        {
            "section": "mechanism",
            "page": 3,
            "text": "Cas9 uses two distinct catalytic domains: the HNH nuclease domain cleaves the DNA strand complementary to the guide RNA, while the RuvC-like domain cleaves the non-complementary strand.",
        },
        {
            "section": "sgrna_engineering",
            "page": 4,
            "text": "We demonstrated that a single chimeric single-guide RNA (sgRNA) chimera fusing crRNA and tracrRNA successfully replaces the natural dual-RNA system for programmed gene cleavage.",
        },
        {
            "section": "biochemical_requirements",
            "page": 3,
            "text": "In vitro DNA cleavage assays confirm that Cas9 endonuclease requires divalent magnesium ions (Mg2+) as an essential catalytic cofactor.",
        },
        {
            "section": "specificity_analysis",
            "page": 5,
            "text": "Cleavage efficiency is sensitive to base-pairing mismatches within the 10-12 nucleotide seed region adjacent to the PAM sequence, while distal mismatches are partially tolerated.",
        },
    ],
    "doc_quantum_surface_2014": [
        {
            "section": "threshold_analysis",
            "page": 2,
            "text": "The fault-tolerance threshold error rate for surface code quantum error correction is approximately 1% under depolarizing physical noise models.",
        },
        {
            "section": "syndrome_extraction",
            "page": 4,
            "text": "Syndrome measurement cycles repeatedly measure stabilizer operators, extracting eigenvalue signs to detect X (bit flip) and Z (phase flip) physical qubit errors.",
        },
        {
            "section": "logic_gates",
            "page": 8,
            "text": "Clifford logic gates can be implemented fault-tolerantly via defect braiding or lattice surgery, manipulating topological boundaries across planar code patches.",
        },
        {
            "section": "qubit_overhead",
            "page": 11,
            "text": "To achieve a logical error rate of 10^-15 suitable for Shor algorithm execution, a code distance of d=27 requires roughly 1,458 physical qubits per logical qubit.",
        },
        {
            "section": "decoding_algorithm",
            "page": 6,
            "text": "The minimum-weight perfect matching (MWPM) decoder pairs syndrome error chains on a 2D graph, efficiently identifying the most probable physical fault configuration in polynomial time.",
        },
    ],
    "doc_climate_aerosol_2020": [
        {
            "section": "results",
            "page": 4,
            "text": "Continuous injection of sulfur dioxide (SO2) at 20 km altitude produces a negative radiative forcing of -1.5 W/m^2, offsetting approximately 1.0 degree C of surface warming.",
        },
        {
            "section": "discussion",
            "page": 7,
            "text": "Larger aerosol particle size accelerates coagulation, reducing backscattering efficiency and intensifying local stratospheric heating and ozone depletion.",
        },
        {
            "section": "hydrological_cycle",
            "page": 9,
            "text": "Simulations show solar geoengineering cools surface temperatures but weakens global precipitation and regional monsoon circulation feedback loops.",
        },
        {
            "section": "alternative_aerosols",
            "page": 10,
            "text": "Engineered solid particles such as alumina or diamond exhibit higher refractive indices and lower infrared absorption compared to sulfate aerosols, minimizing stratospheric heating.",
        },
    ],
    "doc_gnn_drug_2019": [
        {
            "section": "methods",
            "page": 2,
            "text": "We utilized a directed message passing neural network (D-MPNN) on molecular graphs to screen over 107 million chemical compounds, identifying halicin as a potent structural antibiotic candidate.",
        },
        {
            "section": "experimental_setup",
            "page": 3,
            "text": "In vitro growth inhibition assays against Escherichia coli were conducted in 96-well microtiter plates, measuring optical density at 600 nm (OD600) over 24 hours.",
        },
        {
            "section": "model_performance",
            "page": 4,
            "text": "The trained deep neural network model attained a ROC-AUC score of 0.896 on the external test set of 2,335 molecules.",
        },
        {
            "section": "mechanism_of_action",
            "page": 5,
            "text": "Halicin exerts antibacterial activity by dissipating the transmembrane electrochemical proton motive force across bacterial cell membranes, inhibiting ATP synthesis.",
        },
        {
            "section": "in_vivo_efficacy",
            "page": 6,
            "text": "In murine infection models, halicin effectively cleared pan-resistant Acinetobacter baumannii and Clostridioides difficile without detectable resistance selection after 30 days.",
        },
    ],
}


def run_evaluation(
    fixtures_path: Path,
    split: str = "calibration",
    modes: list[str] | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Execute complete retrieval evaluation across requested split and modes."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool
    from backend.app.core.config import Settings
    from backend.app.db.bootstrap import bootstrap_default_user
    from backend.app.db.models import Chunk, Paper, Workspace
    from backend.app.schemas.retrieval import RetrievalQueryRequest
    from backend.app.services.index_service import build_and_publish_workspace_index
    from backend.app.services.retrieval_service import retrieve_passages
    from backend.app.services.bm25_service import BM25Index

    if modes is None:
        modes = ["dense", "sparse", "hybrid"]

    with open(fixtures_path, "r", encoding="utf-8") as f:
        fixtures_data = json.load(f)

    all_queries = fixtures_data.get("queries", [])
    if split != "all":
        queries = [q for q in all_queries if q.get("split") == split]
    else:
        queries = all_queries

    answerable_queries = [q for q in queries if q.get("is_answerable")]
    unanswerable_queries = [q for q in queries if not q.get("is_answerable")]

    # Create isolated disposable test environment
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_path = tmp_path / "eval.db"
        db_url = f"sqlite:///{db_path.as_posix()}"

        alembic_cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
        alembic_cfg.set_main_option("sqlalchemy.url", db_url)
        command.upgrade(alembic_cfg, "head")

        engine = create_engine(db_url, connect_args={"check_same_thread": False}, poolclass=NullPool)
        SessionLocal = sessionmaker(bind=engine)

        with SessionLocal() as db:
            user = bootstrap_default_user(db, Settings(DATA_DIR=tmp_path / "data", DATABASE_URL=db_url))
            ws = Workspace(id=str(uuid.uuid4()), user_id=user.id, name="EvalBenchmarkWS")
            db.add(ws)
            db.commit()

            # Seed documents and chunks
            paper_id_map: dict[str, str] = {}
            for doc_meta in fixtures_data.get("documents", []):
                doc_key = doc_meta["id"]
                p_id = str(uuid.uuid4())
                run_id = str(uuid.uuid4())
                paper = Paper(
                    id=p_id,
                    workspace_id=ws.id,
                    original_filename=f"{doc_key}.pdf",
                    title=doc_meta["title"],
                    sha256=doc_meta["hash_sha256"][:64],
                    storage_path=f"pdfs/{p_id}.pdf",
                    size_bytes=4096,
                    status="processing",
                    current_run_id=run_id,
                )
                db.add(paper)
                db.flush()
                paper_id_map[doc_key] = p_id

                corpus_chunks = BENCHMARK_CORPUS.get(doc_key, [])
                for c_idx, c_info in enumerate(corpus_chunks):
                    ch = Chunk(
                        id=str(uuid.uuid4()),
                        paper_id=p_id,
                        run_id=run_id,
                        chunk_index=c_idx,
                        page_start=c_info.get("page", 1),
                        page_end=c_info.get("page", 1),
                        section=c_info.get("section", "body"),
                        text=c_info.get("text", ""),
                        token_count=len(c_info.get("text", "").split()) + 5,
                        is_excluded=0,
                        is_deleted=0,
                    )
                    db.add(ch)

                db.commit()

            # Publish workspace index with all 5 documents
            published_idx = build_and_publish_workspace_index(db, ws.id)
            assert published_idx.status == "active"

            results_by_mode: dict[str, Any] = {}

            for mode in modes:
                recalls = []
                mrrs = []
                ndcgs = []
                latencies_ms = []

                # Answerable queries evaluation
                for q in answerable_queries:
                    doc_key = q["document_id"]
                    real_paper_id = paper_id_map.get(doc_key)
                    assert real_paper_id is not None

                    req = RetrievalQueryRequest(
                        workspace_id=ws.id,
                        query=q["query"],
                        selected_paper_ids=[real_paper_id],
                        top_k=20,
                        mode=mode,
                    )
                    t0 = time.perf_counter()
                    res = retrieve_passages(db, user_id=user.id, request=req)
                    elapsed_ms = (time.perf_counter() - t0) * 1000
                    latencies_ms.append(elapsed_ms)

                    retrieved_texts = [p.text for p in res.passages]
                    gold_kw = q.get("gold_keywords", [])

                    recalls.append(calculate_recall_at_k(retrieved_texts, gold_kw, k=5))
                    mrrs.append(calculate_reciprocal_rank(retrieved_texts, gold_kw, cutoff=10))
                    ndcgs.append(calculate_ndcg_at_k(retrieved_texts, gold_kw, k=10))

                # Unanswerable queries evaluation
                unanswerable_scores = []
                for q in unanswerable_queries:
                    doc_key = q["document_id"]
                    real_paper_id = paper_id_map.get(doc_key)
                    req = RetrievalQueryRequest(
                        workspace_id=ws.id,
                        query=q["query"],
                        selected_paper_ids=[real_paper_id],
                        top_k=20,
                        mode=mode,
                    )
                    res = retrieve_passages(db, user_id=user.id, request=req)
                    top_score = res.passages[0].score if res.passages else 0.0
                    unanswerable_scores.append(top_score)

                latencies_sorted = sorted(latencies_ms) if latencies_ms else [0.0]
                p50 = latencies_sorted[len(latencies_sorted) // 2]
                p95 = latencies_sorted[int(len(latencies_sorted) * 0.95)]
                mean_lat = sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0
                latency_metrics = {
                    "mean": round(mean_lat, 2),
                    "p50": round(p50, 2),
                    "p95": round(p95, 2),
                }

                results_by_mode[mode] = {
                    "recall_at_5": round(sum(recalls) / len(recalls) if recalls else 0.0, 4),
                    "mrr_at_10": round(sum(mrrs) / len(mrrs) if mrrs else 0.0, 4),
                    "ndcg_at_10": round(sum(ndcgs) / len(ndcgs) if ndcgs else 0.0, 4),
                    "latency_ms": latency_metrics,
                    "unanswerable": {
                        "count": len(unanswerable_queries),
                        "max_score_mean": round(
                            sum(unanswerable_scores) / len(unanswerable_scores) if unanswerable_scores else 0.0, 4
                        ),
                        "max_score_max": round(max(unanswerable_scores) if unanswerable_scores else 0.0, 4),
                    },
                    "counts": {
                        "answerable": len(answerable_queries),
                        "unanswerable": len(unanswerable_queries),
                        "total": len(queries),
                    },
                }

    report = {
        "benchmark_version": fixtures_data.get("version"),
        "evaluation_type": "Synthetic Unit & Integration Diagnostic Benchmark",
        "dataset_notes": "Corpus contains synthetic representative research passages for algorithm diagnostic verification; real multi-paper PDF ingestion acceptance remains an open production gate.",
        "split": split,
        "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hardware": "Local CPU (Intel/AMD x86_64, Windows)",
        "models": {
            "dense": "sentence-transformers/all-MiniLM-L6-v2 (pinned 1110a24)",
            "sparse": "Okapi BM25 (k1=1.5, b=0.75)",
            "fusion": "RRF (k=60)",
        },
        "results": results_by_mode,
    }

    # Print markdown table
    print("\n" + "=" * 80)
    print(f"ResearchMind AI Retrieval Benchmark — Split: {split.upper()} ({len(queries)} queries)")
    print("=" * 80)
    print(
        f"{'Mode':<10} | {'Recall@5':<10} | {'MRR@10':<10} | {'nDCG@10':<10} | {'Lat Mean (ms)':<15} | {'Lat p95 (ms)':<15}"
    )
    print("-" * 80)
    for m, d in results_by_mode.items():
        print(
            f"{m.capitalize():<10} | {d['recall_at_5']:<10.4f} | {d['mrr_at_10']:<10.4f} | {d['ndcg_at_10']:<10.4f} | {d['latency_ms']['mean']:<15.2f} | {d['latency_ms']['p95']:<15.2f}"
        )
    print("=" * 80 + "\n")

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"Report saved to: {output_path}")

    return report


def _get_process_memory_mb() -> dict[str, float] | None:
    """Measure Windows process memory, or report unavailable when unsupported."""
    if sys.platform != "win32":
        return None

    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    try:
        counters = PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return {
                "rss_mb": round(counters.WorkingSetSize / (1024 * 1024), 2),
                "peak_working_set_mb": round(counters.PeakWorkingSetSize / (1024 * 1024), 2),
                "private_bytes_mb": round(counters.PrivateUsage / (1024 * 1024), 2),
            }
    except (AttributeError, OSError):
        return None
    return None


def _get_hardware_info() -> dict[str, Any]:
    """Collect actual local hardware metadata."""
    import platform

    total_ram_gb = None
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        mem_status = MEMORYSTATUSEX()
        mem_status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem_status)):
            total_ram_gb = round(mem_status.ullTotalPhys / (1024**3), 2)

    return {
        "platform": platform.platform(),
        "processor": platform.processor() or platform.machine(),
        "cpu_count_logical": os.cpu_count(),
        "total_ram_gb": total_ram_gb,
        "python_version": platform.python_version(),
    }


def _sha256_json(obj: Any) -> str:
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _workspace_source_diff_sha256(root: Path) -> str:
    import subprocess
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool
    from backend.app.core.config import Settings
    from backend.app.db.bootstrap import bootstrap_default_user
    from backend.app.db.models import Chunk, IndexChunk, Paper, ProcessingJob, Workspace
    from backend.app.db.session import set_session_factory
    from backend.app.main import app
    from backend.app.schemas.retrieval import RetrievalQueryRequest
    from backend.app.services.index_service import build_and_publish_workspace_index
    from backend.app.services.retrieval_service import retrieve_passages
    from worker.engine import WorkerEngine

    digest = hashlib.sha256()
    tracked_diff = subprocess.check_output(
        ["git", "diff", "--binary", "HEAD"],
        cwd=str(root),
    )
    digest.update(tracked_diff)
    untracked = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
        cwd=str(root),
    )
    for raw_path in sorted(path for path in untracked.split(b"\0") if path):
        relative = Path(os.fsdecode(raw_path))
        if relative.suffix.lower() not in {".py", ".pyi"}:
            continue
        path = root / relative
        if not path.is_file():
            continue
        digest.update(b"\0untracked-module\0")
        digest.update(raw_path)
        digest.update(b"\0")
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def _display_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(resolved)


def _validate_fresh_held_out_protocol(
    queries: list[dict[str, Any]],
    protocol_path: Path,
    prior_queries: list[dict[str, Any]],
    config_obj: dict[str, Any],
    prior_used_query_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Fail closed unless a fresh held-out run matches its frozen protocol."""
    if not protocol_path.exists():
        raise ValueError(f"Fresh held-out protocol not found: {protocol_path}")

    protocol = json.loads(protocol_path.read_text(encoding="utf-8"))
    if protocol.get("freeze_complete") is not True:
        raise ValueError("Fresh held-out protocol is not fully frozen")

    independent_labels_path = protocol_path.parent / "frozen_independent_labels.json"
    independent_splits_path = protocol_path.parent / "frozen_independent_split_membership.json"
    frozen_config_path = protocol_path.parent / "frozen_configuration.json"
    frozen_targets_path = protocol_path.parent / "frozen_targets.json"
    required_artifacts = [
        independent_labels_path,
        independent_splits_path,
        frozen_config_path,
        frozen_targets_path,
    ]
    missing_artifacts = [str(path) for path in required_artifacts if not path.exists()]
    if missing_artifacts:
        raise ValueError(f"Fresh held-out frozen artifacts are missing: {missing_artifacts}")

    frozen_labels = json.loads(independent_labels_path.read_text(encoding="utf-8"))
    frozen_splits = json.loads(independent_splits_path.read_text(encoding="utf-8"))
    frozen_config = json.loads(frozen_config_path.read_text(encoding="utf-8"))
    frozen_targets = json.loads(frozen_targets_path.read_text(encoding="utf-8"))
    expected_question_hash = protocol.get("question_set_sha256")
    for artifact in (frozen_labels, frozen_splits):
        if artifact.get("question_set_sha256") != expected_question_hash:
            raise ValueError("Frozen labels/splits are not bound to the protocol question-set hash")

    rules = protocol.get("source_label_rules", {})
    actual_counts = {
        "total_queries": len(queries),
        "answerable": sum(bool(q.get("is_answerable")) for q in queries),
        "unanswerable": sum(not bool(q.get("is_answerable")) for q in queries),
    }
    expected_counts = {key: rules.get(key) for key in actual_counts}
    if actual_counts != expected_counts:
        raise ValueError(
            "Fresh held-out labels do not match frozen protocol counts: "
            f"expected {expected_counts}, got {actual_counts}"
        )

    actual_question_hash = _sha256_json(queries)
    if not expected_question_hash or actual_question_hash != expected_question_hash:
        raise ValueError(
            "Fresh held-out question set does not match the frozen protocol hash: "
            f"expected {expected_question_hash}, got {actual_question_hash}"
        )

    expected_labels = frozen_labels.get("labels", {})
    actual_labels = {
        q["id"]: {
            "gold_span": q.get("gold_span", ""),
            "page": q.get("page"),
            "is_answerable": bool(q.get("is_answerable")),
            "relevance_grade": int(q.get("relevance_grade", 0)),
        }
        for q in queries
    }
    if actual_labels != expected_labels:
        raise ValueError("Fresh held-out labels differ from the reviewed frozen independent labels")

    expected_splits = frozen_splits.get("splits", {})
    actual_splits = {
        q["id"]: {
            "document_id": q.get("document_id"),
            "split": "independent_held_out",
            "is_answerable": bool(q.get("is_answerable")),
        }
        for q in queries
    }
    if actual_splits != expected_splits:
        raise ValueError("Fresh held-out split membership differs from the reviewed frozen split membership")

    if _sha256_json(frozen_config) != protocol.get("config_sha256") or frozen_config != config_obj:
        raise ValueError("Current retrieval configuration differs from the reviewed frozen protocol configuration")
    expected_targets_hash = protocol.get("targets_sha256")
    if _sha256_json(frozen_targets) != expected_targets_hash:
        raise ValueError("Frozen targets are not bound to the reviewed protocol target hash")
    expected_question_set_hash = protocol.get("question_set_sha256")
    if expected_question_set_hash and _sha256_json(queries) != expected_question_set_hash:
        raise ValueError(
            "Held-out question set does not match the reviewed protocol question_set_sha256"
        )

    prior_used_ids = prior_used_query_ids if prior_used_query_ids is not None else _get_previously_used_query_ids()
    query_ids = {str(q["id"]) for q in queries}
    repeat_detected = bool(query_ids & prior_used_ids)
    required_prior_count = 55 if rules.get("require_zero_overlap_with_prior_55_queries_and_spans") is True else None
    if required_prior_count is None:
        raise ValueError("Fresh held-out protocol does not specify the required prior-overlap rule")
    prior_query_texts = {
        _norm_query_text(q.get("query"))
        for q in prior_queries
        if q.get("query") and (not q.get("is_answerable") or q.get("gold_span"))
    }
    if not repeat_detected and len(prior_query_texts) < required_prior_count:
        raise ValueError(
            "Fresh held-out protocol requires overlap checks against at least "
            f"{required_prior_count} distinct prior queries; found {len(prior_query_texts)}"
        )
    return {
        "protocol": protocol,
        "targets_sha256": expected_targets_hash,
        "repeat_detected": repeat_detected,
        "prior_used_query_ids": sorted(query_ids & prior_used_ids),
    }


def _get_previously_used_query_ids(additional_paths: list[Path] | None = None) -> set[str]:
    prior_used_ids: set[str] = set()
    prior_artifact_paths = [
        PROJECT_ROOT / "docs" / "real_corpus_per_query_judgments.json",
        PROJECT_ROOT / "docs" / "real_corpus_retrieval_benchmark.json",
        PROJECT_ROOT / "docs" / "real_corpus_retrieval_benchmark_v3_2.json",
    ]
    docs_dir = PROJECT_ROOT / "docs"
    prior_artifact_paths.extend(docs_dir.glob("real_corpus_retrieval_benchmark_*.json"))
    prior_artifact_paths.extend(docs_dir.glob("real_corpus_retrieval_benchmark_*_per_query_judgments.json"))
    prior_artifact_paths.extend(
        (PROJECT_ROOT / "docs" / "frozen_tier3_artifacts").glob("*/held_out_use.json")
    )
    prior_artifact_paths.extend(
        (PROJECT_ROOT / "docs" / "frozen_tier3_independent_artifacts").glob("*/held_out_use.json")
    )
    if SHARED_HELD_OUT_REGISTRY_DIR.exists():
        prior_artifact_paths.extend(SHARED_HELD_OUT_REGISTRY_DIR.glob("*.json"))
    prior_artifact_paths.extend(additional_paths or [])
    for prior_path in dict.fromkeys(prior_artifact_paths):
        if not prior_path.exists() or prior_path.suffix.lower() != ".json":
            continue
        prior_data = json.loads(prior_path.read_text(encoding="utf-8"))
        prior_used_ids.update(str(query_id) for query_id in prior_data.get("held_out_query_ids", []))
        prior_used_ids.update(
            str(query_id)
            for query_id in prior_data.get("frozen_artifacts", {}).get("held_out_query_ids", [])
        )
        for split_modes in prior_data.get("splits", {}).values():
            if isinstance(split_modes, dict):
                for rows in split_modes.values():
                    if isinstance(rows, list):
                        prior_used_ids.update(
                            str(row.get("query_id")) for row in rows if row.get("query_id")
                        )
    return prior_used_ids


def _validate_unique_query_ids(query_sets: list[tuple[str, list[dict[str, Any]]]]) -> None:
    seen: dict[str, tuple[str, str]] = {}
    for split_name, queries in query_sets:
        for query in queries:
            query_id = str(query.get("id", ""))
            if not query_id:
                raise ValueError(f"Query in {split_name} has no id")
            query_text = _norm_query_text(query.get("query"))
            previous = seen.get(query_id)
            if previous is not None:
                detail = "with different query text" if previous[1] != query_text else "reused"
                raise ValueError(
                    f"Query id {query_id!r} is {detail} in {previous[0]} and {split_name}"
                )
            seen[query_id] = (split_name, query_text)


def _run_cold_probe_cli(db_url: str, data_dir: str, ws_id: str, user_id: str, paper_id: str, query: str) -> None:
    """Executed in an isolated child process to measure true cold-start query latency and RSS."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool
    from backend.app.core.config import Settings
    from backend.app.db.session import set_session_factory
    from backend.app.main import app
    from backend.app.schemas.retrieval import RetrievalQueryRequest
    from backend.app.services.retrieval_service import retrieve_passages

    os.environ["DATABASE_URL"] = db_url
    os.environ["DATA_DIR"] = data_dir
    os.environ["DISPOSABLE_TEST_ENV"] = "1"

    settings = Settings(DATABASE_URL=db_url, DATA_DIR=Path(data_dir), AUTH_DISABLED=True)
    app.state.settings = settings
    engine = create_engine(db_url, connect_args={"check_same_thread": False}, poolclass=NullPool)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    app.state.session_factory = SessionLocal
    set_session_factory(SessionLocal)

    with SessionLocal() as db:
        req = RetrievalQueryRequest(
            workspace_id=ws_id,
            query=query,
            selected_paper_ids=[paper_id],
            top_k=20,
            mode="hybrid",
        )
        t0 = time.perf_counter()
        res = retrieve_passages(db, user_id=user_id, request=req)
    cold_ms = (time.perf_counter() - t0) * 1000.0
    mem = _get_process_memory_mb()
    engine.dispose()
    print(json.dumps({
        "cold_ms": round(cold_ms, 2),
        "passages_returned": len(res.passages),
        "memory_available": mem is not None,
        "rss_mb": mem["rss_mb"] if mem is not None else None,
        "peak_working_set_mb": mem["peak_working_set_mb"] if mem is not None else None,
    }))


def run_real_corpus_evaluation(
    manifest_path: Path | str = PROJECT_ROOT / "data" / "candidate_corpus" / "manifest.json",
    fixtures_path: Path | str = PROJECT_ROOT / "data" / "evaluation" / "real_corpus_retrieval_fixtures.json",
    fresh_fixtures_path: Path | str = PROJECT_ROOT / "data" / "evaluation" / "real_corpus_fresh_held_out_fixtures.json",
    output_path: Path | str = PROJECT_ROOT / "docs" / "real_corpus_retrieval_benchmark.json",
    modes: list[str] | None = None,
    evaluation_provenance: str = "repeated_execution_on_inspected_set",
    frozen_dir_override: Path | str | None = None,
    overlap_check_paths: list[Path | str] | None = None,
) -> dict[str, Any]:
    from backend.app.db.session import get_session_factory, set_session_factory
    from backend.app.main import app

    required_modes = {"sparse", "dense", "hybrid"}
    selected_modes = modes if modes is not None else ["sparse", "dense", "hybrid"]
    if set(selected_modes) != required_modes or len(selected_modes) != len(required_modes):
        raise ValueError(
            "Real-corpus acceptance requires sparse, dense, and hybrid modes together; "
            f"got {selected_modes}"
        )

    env_keys = ("DATABASE_URL", "DATA_DIR", "DISPOSABLE_TEST_ENV")
    missing = object()
    previous_env = {key: os.environ.get(key, missing) for key in env_keys}
    previous_settings = getattr(app.state, "settings", missing)
    previous_app_session_factory = getattr(app.state, "session_factory", missing)
    previous_session_factory = get_session_factory()
    tracing_before = tracemalloc.is_tracing()
    resources: dict[str, Any] = {}
    result: dict[str, Any] | None = None
    failure: tuple[BaseException, Any] | None = None
    cleanup_errors: list[str] = []

    if not tracing_before:
        tracemalloc.start()
    try:
        temp_dir = Path(tempfile.mkdtemp(prefix="rm_real_eval_"))
        resources["temp_dir"] = temp_dir
        result = _run_real_corpus_evaluation_impl(
            manifest_path=manifest_path,
            fixtures_path=fixtures_path,
            fresh_fixtures_path=fresh_fixtures_path,
            output_path=output_path,
            modes=selected_modes,
            evaluation_provenance=evaluation_provenance,
            frozen_dir_override=frozen_dir_override,
            overlap_check_paths=overlap_check_paths,
            _resources=resources,
            _temp_dir=temp_dir,
        )
    except BaseException as exc:
        failure = (exc, exc.__traceback__)
    finally:
        client = resources.get("client")
        if client is not None:
            try:
                client.close()
            except Exception as exc:
                cleanup_errors.append(f"TestClient close failed: {exc}")

        engine = resources.get("engine")
        if engine is not None:
            try:
                engine.dispose()
            except Exception as exc:
                cleanup_errors.append(f"Database engine dispose failed: {exc}")

        temp_dir = resources.get("temp_dir")
        if temp_dir is not None:
            try:
                shutil.rmtree(temp_dir)
            except FileNotFoundError:
                pass
            except Exception as exc:
                cleanup_errors.append(f"Disposable directory cleanup failed: {exc}")

        for key, value in previous_env.items():
            try:
                if value is missing:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            except Exception as exc:
                cleanup_errors.append(f"Environment restore for {key} failed: {exc}")

        for state, key, value in (
            (app.state, "settings", previous_settings),
            (app.state, "session_factory", previous_app_session_factory),
        ):
            try:
                if value is missing:
                    if hasattr(state, key):
                        delattr(state, key)
                else:
                    setattr(state, key, value)
            except Exception as exc:
                cleanup_errors.append(f"Application state restore for {key} failed: {exc}")

        try:
            set_session_factory(previous_session_factory)
        except Exception as exc:
            cleanup_errors.append(f"Session factory restore failed: {exc}")

        if not tracing_before and tracemalloc.is_tracing():
            try:
                tracemalloc.stop()
            except Exception as exc:
                cleanup_errors.append(f"tracemalloc stop failed: {exc}")

    if failure is not None:
        if cleanup_errors:
            print(f"[Real Benchmark] Cleanup errors: {cleanup_errors}", file=sys.stderr)
        exc, traceback = failure
        raise exc.with_traceback(traceback)

    assert result is not None
    result["cleanup_errors"] = cleanup_errors
    judgments_path = Path(result["frozen_artifacts"]["per_query_judgments_path"])
    if not judgments_path.exists():
        raise FileNotFoundError(f"Per-query judgments were not persisted: {judgments_path}")
    judgments = json.loads(judgments_path.read_text(encoding="utf-8"))
    judgments["cleanup_errors"] = cleanup_errors
    judgments_path.write_text(json.dumps(judgments, indent=2), encoding="utf-8")
    report_path = Path(result["report_path"])
    report_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def _run_real_corpus_evaluation_impl(
    manifest_path: Path | str = PROJECT_ROOT / "data" / "candidate_corpus" / "manifest.json",
    fixtures_path: Path | str = PROJECT_ROOT / "data" / "evaluation" / "real_corpus_retrieval_fixtures.json",
    fresh_fixtures_path: Path | str = PROJECT_ROOT / "data" / "evaluation" / "real_corpus_fresh_held_out_fixtures.json",
    output_path: Path | str = PROJECT_ROOT / "docs" / "real_corpus_retrieval_benchmark.json",
    modes: list[str] | None = None,
    evaluation_provenance: str = "repeated_execution_on_inspected_set",
    frozen_dir_override: Path | str | None = None,
    overlap_check_paths: list[Path | str] | None = None,
    *,
    _resources: dict[str, Any],
    _temp_dir: Path,
) -> dict[str, Any]:
    """Executes the full Phase 6 real-corpus retrieval acceptance evaluation.

    Pipeline:
    1. Provisions a clean disposable environment (SQLite + file storage).
    2. Ingests all 5 reviewed real papers and 1 scanned negative control; verifies negative control rejection.
    3. Resolves reviewed source spans strictly to active chunk IDs before retrieval (no keyword fallback).
    4. Verifies real controls:
       - reference_exclusion: actual reference chunks (>0) tested across sparse/dense/hybrid -> 0 returned
       - selection_starvation: competing unselected chunks dominate unscoped top-K, yet scoped sparse/dense/hybrid return known gold chunk
       - stale_generation_isolation: real reprocessing + deletion transitions -> 0 stale/deleted chunks returned
    5. Runs calibration split (14 queries), freezes calibrated targets & artifact hashes BEFORE held-out execution.
    6. Evaluates both exposed held-out (labeled re-evaluation) and fresh untouched held-out (20 queries).
    7. Measures isolated subprocess cold-start latency/RSS and warmed repeated-workload latency/RSS.
    8. Saves per-query rankings/judgments and benchmark report.
    """
    import subprocess

    if modes is None:
        modes = ["sparse", "dense", "hybrid"]
    required_modes = {"sparse", "dense", "hybrid"}
    if set(modes) != required_modes or len(modes) != len(required_modes):
        raise ValueError(
            "Real-corpus acceptance requires sparse, dense, and hybrid modes together; "
            f"got {modes}"
        )

    requested_provenance = evaluation_provenance
    initial_dirty_diff_sha256 = _workspace_source_diff_sha256(PROJECT_ROOT)
    t_bench_start = time.perf_counter()

    m_path = Path(manifest_path)
    f_path = Path(fixtures_path)
    fresh_path = Path(fresh_fixtures_path)
    if not m_path.is_file():
        raise FileNotFoundError(f"Manifest file not found: {m_path}")
    if not f_path.is_file():
        raise FileNotFoundError(f"Fixtures file not found: {f_path}")
    if not fresh_path.is_file():
        raise FileNotFoundError(f"Fresh held-out fixtures file not found: {fresh_path}")

    manifest_data = json.loads(m_path.read_text(encoding="utf-8"))
    fixtures_data = json.loads(f_path.read_text(encoding="utf-8"))
    fresh_fixtures_data = json.loads(fresh_path.read_text(encoding="utf-8"))

    # Derive actual configuration from pipeline services (no hardcoded drift)
    from backend.app.services.chunking_service import (
        MODEL_MAX_SEQUENCE_LIMIT,
        TARGET_CHUNK_TOKENS,
        TARGET_OVERLAP_TOKENS,
        TOKENIZER_MODEL_NAME,
        TOKENIZER_REVISION,
    )
    from backend.app.services.embedding_service import (
        EMBEDDING_DIMENSION,
        EMBEDDING_MODEL_NAME,
        EMBEDDING_MODEL_REVISION,
        EMBEDDING_NORMALIZATION,
    )

    chunk_config = {
        "target_chunk_tokens": TARGET_CHUNK_TOKENS,
        "target_overlap_tokens": TARGET_OVERLAP_TOKENS,
        "max_sequence_limit_tokens": MODEL_MAX_SEQUENCE_LIMIT,
        "units": "tokens",
        "tokenizer": TOKENIZER_MODEL_NAME,
        "tokenizer_revision": TOKENIZER_REVISION,
        "exclude_references": True,
    }
    retrieval_config = {
        "dense_model": EMBEDDING_MODEL_NAME,
        "model_revision": EMBEDDING_MODEL_REVISION,
        "dimension": EMBEDDING_DIMENSION,
        "normalization": EMBEDDING_NORMALIZATION,
        "sparse_bm25_k1": 1.5,
        "sparse_bm25_b": 0.75,
        "fusion": "RRF",
        "rrf_k": 60,
        "top_k": 20,
    }
    runtime_bm25 = BM25Index()
    if (
        runtime_bm25.k1 != retrieval_config["sparse_bm25_k1"]
        or runtime_bm25.b != retrieval_config["sparse_bm25_b"]
        or retrieval_config["rrf_k"] != 60
        or retrieval_config["fusion"] != "RRF"
    ):
        raise RuntimeError(
            "Benchmark retrieval configuration mismatches runtime BM25/RRF values"
        )
    calib_queries = [q for q in fixtures_data.get("queries", []) if q.get("split") == "calibration"]
    exposed_held_queries = [q for q in fixtures_data.get("queries", []) if q.get("split") == "held_out"]
    fresh_held_queries = list(fresh_fixtures_data.get("queries", []))
    fresh_answerable_count = sum(bool(q.get("is_answerable")) for q in fresh_held_queries)
    if fresh_answerable_count < 15:
        raise ValueError(
            "The governed warm workload requires at least 15 answerable held-out queries; "
            f"found {fresh_answerable_count}"
        )

    _validate_unique_query_ids([
        ("calibration", calib_queries),
        ("exposed held-out", exposed_held_queries),
        ("fresh held-out", fresh_held_queries),
    ])
    calib_ids = [q["id"] for q in calib_queries]
    fresh_held_ids = [q["id"] for q in fresh_held_queries]
    exposed_held_ids = [q["id"] for q in exposed_held_queries]
    if set(calib_ids) & set(fresh_held_ids):
        raise ValueError("Calibration and fresh held-out IDs must be disjoint")
    if not calib_queries:
        raise ValueError("Retrieval evaluation requires at least one calibration entry")
    if not any(q.get("is_answerable") for q in calib_queries):
        raise ValueError("Retrieval evaluation requires at least one answerable calibration query")
    if not fresh_held_queries:
        raise ValueError("Retrieval evaluation requires a non-empty held-out fixture")
    if not any(q.get("is_answerable") for q in fresh_held_queries):
        raise ValueError("Retrieval evaluation requires at least one answerable held-out query")

    # Verify zero overlap against calibration, exposed held-out, and any prior inspected held-out sets
    def _norm_text(t: str | None) -> str:
        return " ".join((t or "").lower().split())

    prior_queries_pool: list[dict[str, Any]] = list(calib_queries) + list(exposed_held_queries)
    for ocp in overlap_check_paths or []:
        oc_data = json.loads(Path(ocp).read_text(encoding="utf-8"))
        prior_queries_pool.extend(oc_data.get("queries", []))

    prior_q_texts = {_norm_text(q.get("query")) for q in prior_queries_pool if q.get("query")}
    prior_spans = {_norm_text(q.get("gold_span")) for q in prior_queries_pool if q.get("gold_span")}
    new_q_texts = {_norm_text(q.get("query")) for q in fresh_held_queries if q.get("query")}
    new_spans = {_norm_text(q.get("gold_span")) for q in fresh_held_queries if q.get("gold_span")}
    query_overlap = sorted(prior_q_texts & new_q_texts)
    span_overlap = sorted(prior_spans & new_spans)
    if evaluation_provenance == "fresh_untouched_held_out":
        if query_overlap:
            raise ValueError(f"Held-out query text overlap detected: {query_overlap}")
        if span_overlap:
            raise ValueError(f"Held-out gold_span overlap detected: {span_overlap}")

    overlap_report = {
        "checked_against_count": len(prior_queries_pool),
        "query_text_overlap_count": len(query_overlap),
        "gold_span_overlap_count": len(span_overlap),
        "disjoint_query_ids": not bool(set(calib_ids) & set(fresh_held_ids)),
    }

    requested_output_path = Path(output_path).resolve()
    prior_output_paths = list(
        requested_output_path.parent.glob(f"{requested_output_path.stem}_*.json")
    )
    frozen_dir_root = (
        Path(frozen_dir_override)
        if frozen_dir_override
        else PROJECT_ROOT / "docs" / "frozen_tier3_artifacts"
    )
    prior_output_paths.extend(frozen_dir_root.glob("*/held_out_use.json"))
    prior_used_query_ids = _get_previously_used_query_ids(prior_output_paths)
    repeat_detected = bool(set(fresh_held_ids) & prior_used_query_ids)
    protocol_info: dict[str, Any] | None = None
    config_obj = {"chunk_config": chunk_config, "retrieval_config": retrieval_config}
    if requested_provenance == "fresh_untouched_held_out":
        protocol_info = _validate_fresh_held_out_protocol(
            fresh_held_queries,
            PROJECT_ROOT / "docs" / "frozen_tier3_independent_artifacts" / "protocol_freeze.json",
            prior_queries_pool,
            config_obj,
            prior_used_query_ids,
        )
        repeat_detected = bool(protocol_info["repeat_detected"])
        if repeat_detected:
            evaluation_provenance = "repeated_execution_on_inspected_set"
            print(
                "[Real Benchmark] Requested fresh set was previously used; "
                "recording this execution as repeated."
            )

    overlap_report.update({
        "checked_distinct_query_text_count": len(prior_q_texts),
        "prior_use_detected": repeat_detected,
        "repeated_query_ids": sorted(set(fresh_held_ids) & prior_used_query_ids),
    })

    run_id = str(uuid.uuid4())
    run_timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report_output_path = requested_output_path.with_name(
        f"{requested_output_path.stem}_{run_id}{requested_output_path.suffix or '.json'}"
    )
    judgments_path = report_output_path.with_name(
        f"{report_output_path.stem}_per_query_judgments.json"
    )
    frozen_dir = frozen_dir_root / run_id
    frozen_dir.mkdir(parents=True, exist_ok=False)
    try:
        frozen_rel = str(frozen_dir.relative_to(PROJECT_ROOT)).replace("\\", "/")
    except ValueError:
        frozen_rel = str(frozen_dir)
    labels_obj = {"calibration": calib_queries, "fresh_held_out": fresh_held_queries}
    splits_obj = {"calibration_query_ids": calib_ids, "held_out_query_ids": fresh_held_ids}
    labels_file = frozen_dir / "frozen_labels.json"
    splits_file = frozen_dir / "frozen_split_membership.json"
    config_file = frozen_dir / "frozen_configuration.json"
    targets_file = frozen_dir / "frozen_targets.json"

    labels_file.write_text(json.dumps(labels_obj, indent=2), encoding="utf-8")
    splits_file.write_text(json.dumps(splits_obj, indent=2), encoding="utf-8")
    config_file.write_text(json.dumps(config_obj, indent=2), encoding="utf-8")

    manifest_sha256 = _sha256_json(manifest_data)
    labels_sha256 = _sha256_json(labels_obj)
    split_membership_sha256 = _sha256_json(splits_obj)
    config_sha256 = _sha256_json(config_obj)

    # 1. Disposable environment
    temp_dir = _temp_dir
    db_path = temp_dir / "real_eval.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    data_dir = temp_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "pdfs").mkdir(parents=True, exist_ok=True)

    print(f"\n[Real Benchmark] Setup disposable environment at {temp_dir}")
    os.environ["DATABASE_URL"] = db_url
    os.environ["DATA_DIR"] = str(data_dir)
    os.environ["DISPOSABLE_TEST_ENV"] = "1"

    settings = Settings(DATABASE_URL=db_url, DATA_DIR=data_dir, AUTH_DISABLED=True)
    app.state.settings = settings

    alembic_cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False}, poolclass=NullPool)
    _resources["engine"] = engine
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    app.state.session_factory = SessionLocal
    set_session_factory(SessionLocal)

    client = TestClient(app)
    _resources["client"] = client

    try:
        with SessionLocal() as db:
            user = bootstrap_default_user(db)
            user_id = user.id
            print(f"[Real Benchmark] Bootstrapped default user: {user.email}")

        res_ws = client.post("/api/workspaces", json={"name": "RealCorpusAcceptanceWS"})
        assert res_ws.status_code in (200, 201)
        ws_id = res_ws.json()["id"]

        worker = WorkerEngine(worker_id="worker-real-eval", poll_interval=0.05, settings=settings)

        # 2. Ingest 5 reviewed papers and negative control
        corpus_spec = [
            ("sugita_2025_open_access", "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf", PROJECT_ROOT / "data" / "pdfs" / "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf"),
            ("cohan_2019_structural_scaffolds", "cohan_2019_structural_scaffolds.pdf", PROJECT_ROOT / "data" / "candidate_corpus" / "cohan_2019_structural_scaffolds.pdf"),
            ("karpukhin_2020_dpr", "karpukhin_2020_dpr.pdf", PROJECT_ROOT / "data" / "candidate_corpus" / "karpukhin_2020_dpr.pdf"),
            ("raffel_2020_t5", "raffel_2020_t5.pdf", PROJECT_ROOT / "data" / "candidate_corpus" / "raffel_2020_t5.pdf"),
            ("lee_2022_ten_tips", "lee_2022_ten_tips.pdf", PROJECT_ROOT / "data" / "candidate_corpus" / "lee_2022_ten_tips.pdf"),
        ]

        paper_db_map: dict[str, str] = {}
        paper_run_map: dict[str, str] = {}
        paper_sha_map: dict[str, str] = {}
        paper_records: list[dict[str, Any]] = []
        chunks_by_doc: dict[str, list[dict[str, Any]]] = {}

        print("[Real Benchmark] Ingesting 5 real research papers...")
        for doc_id, fname, path in corpus_spec:
            pdf_bytes = path.read_bytes()
            sha256 = hashlib.sha256(pdf_bytes).hexdigest()
            m_entry = manifest_data.get(fname) or manifest_data.get(sha256) or {}
            if (
                m_entry.get("sha256") != sha256
                or m_entry.get("review_hash") != sha256
                or m_entry.get("review_status") != "reviewed"
            ):
                raise RuntimeError(f"Manifest provenance check failed for {fname}")

            res_up = client.post(
                f"/api/papers?workspace_id={ws_id}",
                files=[("files", (fname, pdf_bytes, "application/pdf"))],
            )
            assert res_up.status_code == 202, f"Failed upload for {fname}: {res_up.text}"
            p_id = res_up.json()["papers"][0]["id"]
            paper_db_map[doc_id] = p_id
            paper_db_map[fname] = p_id
            paper_sha_map[doc_id] = sha256

            for _ in range(100):
                if not worker.run_once():
                    break

            with SessionLocal() as db:
                p_row = db.get(Paper, p_id)
                published_run_id = p_row.published_run_id if p_row else None
                assert published_run_id is not None, f"No published_run_id for {fname}"
                paper_run_map[doc_id] = published_run_id
                chunks = (
                    db.query(Chunk)
                    .filter(Chunk.paper_id == p_id, Chunk.run_id == published_run_id)
                    .order_by(Chunk.chunk_index)
                    .all()
                )
                chunks_by_doc[doc_id] = [
                    {
                        "chunk_id": c.id,
                        "paper_id": c.paper_id,
                        "run_id": c.run_id,
                        "chunk_index": c.chunk_index,
                        "page_start": c.page_start,
                        "page_end": c.page_end,
                        "section": c.section,
                        "is_excluded": c.is_excluded,
                        "text": c.text,
                    }
                    for c in chunks
                ]

            paper_records.append({
                "id": doc_id,
                "filename": fname,
                "title": m_entry.get("title"),
                "author": m_entry.get("author"),
                "source": m_entry.get("source"),
                "declared_document_type": m_entry.get("declared_document_type"),
                "review_status": m_entry.get("review_status"),
                "review_hash": m_entry.get("review_hash"),
                "sha256": sha256,
                "status": "ready",
                "published_run_id": published_run_id,
                "chunk_count": len(chunks_by_doc[doc_id]),
                "is_generated_fixture": False,
            })
            print(f"  - Ready: '{doc_id}' ({len(chunks_by_doc[doc_id])} chunks, run={published_run_id[:8]})")

        # Ingest scanned negative control
        scanned_path = PROJECT_ROOT / "data" / "test_controls" / "scanned_unextractable_control.pdf"
        assert scanned_path.exists(), f"Negative control not found: {scanned_path}"
        res_ctrl_up = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", (scanned_path.name, scanned_path.read_bytes(), "application/pdf"))],
        )
        assert res_ctrl_up.status_code == 202
        scanned_id = res_ctrl_up.json()["papers"][0]["id"]
        for _ in range(30):
            if not worker.run_once():
                break

        with SessionLocal() as db:
            scanned_paper = db.get(Paper, scanned_id)
            scanned_job = db.query(ProcessingJob).filter(ProcessingJob.paper_id == scanned_id).first()
            scanned_chunks = db.query(Chunk).filter(Chunk.paper_id == scanned_id).count()
        scanned_error = (scanned_job.error_message if scanned_job else "") or ""
        extraction_specific_error = any(
            token in scanned_error.lower()
            for token in ("extract", "scanned", "empty", "no text", "unextractable")
        )
        rejection_verified = (
            scanned_paper is not None
            and scanned_paper.status == "failed"
            and scanned_chunks == 0
            and extraction_specific_error
        )
        if not rejection_verified:
            raise RuntimeError(
                f"Negative control rejection verification failed: status={getattr(scanned_paper, 'status', None)}, "
                f"chunks={scanned_chunks}, error={scanned_error!r}"
            )
        neg_control_record = {
            "filename": scanned_path.name,
            "status": scanned_paper.status,
            "chunk_count": scanned_chunks,
            "rejection_verified": rejection_verified,
            "error_message": scanned_error or "Rejection confirmed",
        }
        print("[Real Benchmark] Verified negative control cleanly rejected: status=failed, chunks=0")

        # Publish initial 5-paper workspace index
        with SessionLocal() as db:
            active_idx = build_and_publish_workspace_index(db, ws_id)
            assert active_idx.status == "active"
            total_index_chunks = db.query(IndexChunk).filter(IndexChunk.index_id == active_idx.id).count()
            active_index_version = active_idx.version
            print(f"[Real Benchmark] Published workspace index v{active_index_version} ({total_index_chunks} indexable chunks)")

        # 3. Resolve all source labels to exact active chunk_ids BEFORE retrieval
        resolved_labels: dict[str, list[dict[str, Any]]] = {}
        for q in calib_queries + exposed_held_queries + fresh_held_queries:
            doc_id = q["document_id"]
            if q.get("document_sha256") != paper_sha_map[doc_id]:
                raise ValueError(f"Document SHA-256 mismatch for query {q['id']}")
            expected_ctx = {
                "document_sha256": paper_sha_map[doc_id],
                "run_id": paper_run_map[doc_id],
                "chunk_config": chunk_config,
                "index_version": active_index_version,
            }
            actual_ctx = {
                "document_sha256": q["document_sha256"],
                "run_id": q.get("run_id", paper_run_map[doc_id]),
                "chunk_config": q.get("chunk_config", chunk_config),
                "index_version": q.get("index_version", active_index_version),
            }
            validate_resolved_label_context(expected_ctx, actual_ctx)
            resolved_labels[q["id"]] = resolve_query_gold_chunks(q, chunks_by_doc[doc_id])
        print(f"[Real Benchmark] Resolved {len(resolved_labels)} source-grounded queries to active chunk IDs")

        # 4. Test the 3 claimed controls rigorously
        # Control A: Reference exclusion
        cohan_id = paper_db_map["cohan_2019_structural_scaffolds"]
        with SessionLocal() as db:
            selected_generation_refs = (
                db.query(Chunk)
                .filter(
                    Chunk.paper_id == cohan_id,
                    Chunk.run_id == paper_run_map["cohan_2019_structural_scaffolds"],
                    Chunk.is_excluded == 1,
                    Chunk.is_deleted == 0,
                )
                .all()
            )
            ref_chunk_ids = {c.id for c in selected_generation_refs}
            assert ref_chunk_ids, "Selected Cohan generation has no excluded reference chunks"
            ref_query = " ".join(selected_generation_refs[0].text.split()[:16])
            assert len(ref_query.split()) >= 5, "Reference-exclusion probe query is not source-grounded"
            ref_returned_by_mode = {}
            for m in ("sparse", "dense", "hybrid"):
                r_ref = retrieve_passages(
                    db,
                    user_id=user_id,
                    request=RetrievalQueryRequest(
                        workspace_id=ws_id, query=ref_query, selected_paper_ids=[cohan_id], top_k=20, mode=m
                    ),
                )
                returned_refs = [p.chunk_id for p in r_ref.passages if p.chunk_id in ref_chunk_ids]
                ref_returned_by_mode[m] = len(returned_refs)
        total_returned_refs = sum(ref_returned_by_mode.values())
        if total_returned_refs != 0:
            raise RuntimeError(f"Reference chunks leaked: {ref_returned_by_mode}")

        # Control B: Selection starvation
        sugita_id = paper_db_map["sugita_2025_open_access"]
        all_5_ids = [paper_db_map[d[0]] for d in corpus_spec]
        sugita_rq02_gold = {g["chunk_id"] for g in resolved_labels["RQ02"]}
        starv_query = "open access Kyoto university institutional repositories 800"
        starv_cutoff = 5
        with SessionLocal() as db:
            starv_mode_results = {}
            for m in ("sparse", "dense", "hybrid"):
                unscoped_res = retrieve_passages(
                    db,
                    user_id=user_id,
                    request=RetrievalQueryRequest(
                        workspace_id=ws_id,
                        query=starv_query,
                        selected_paper_ids=all_5_ids,
                        top_k=starv_cutoff,
                        mode=m,
                    ),
                )
                s_res = retrieve_passages(
                    db,
                    user_id=user_id,
                    request=RetrievalQueryRequest(
                        workspace_id=ws_id,
                        query=starv_query,
                        selected_paper_ids=[sugita_id],
                        top_k=starv_cutoff,
                        mode=m,
                    ),
                )
                returned_ids = [p.chunk_id for p in s_res.passages]
                unscoped_ids = [p.chunk_id for p in unscoped_res.passages]
                only_sugita = len(s_res.passages) > 0 and all(p.paper_id == sugita_id for p in s_res.passages)
                hit_gold = any(cid in sugita_rq02_gold for cid in returned_ids)
                unscoped_hit_gold = any(cid in sugita_rq02_gold for cid in unscoped_ids)
                competing_count = sum(1 for p in unscoped_res.passages if p.paper_id != sugita_id)
                if competing_count <= 0:
                    raise RuntimeError(f"Unscoped {m} query showed no competing-paper results")
                if unscoped_hit_gold:
                    raise RuntimeError(f"Unscoped {m} query at top_k={starv_cutoff} already returned gold chunk")
                if not (only_sugita and hit_gold):
                    raise RuntimeError(f"Starvation control failed for {m}: only_sugita={only_sugita}, hit_gold={hit_gold}")
                starv_mode_results[m] = {
                    "query": starv_query,
                    "top_k": starv_cutoff,
                    "unscoped_competing_chunks": competing_count,
                    "unscoped_gold_returned": unscoped_hit_gold,
                    "scoped_returned_count": len(returned_ids),
                    "only_selected_paper": only_sugita,
                    "gold_returned": hit_gold,
                }

        # Control C: Stale & deleted generations (using a 6th disposable paper so the 5 corpus papers stay clean)
        import pymupdf as _pymupdf
        disp_doc = _pymupdf.open()
        disp_page = disp_doc.new_page()
        disp_page.insert_textbox(disp_page.rect, "Disposable generation marker token: ZEBRA_ALPHA_9911 for stale run testing.")
        disp_bytes_v1 = disp_doc.tobytes()
        disp_doc.close()

        res_disp = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", ("disposable_gen_test.pdf", disp_bytes_v1, "application/pdf"))],
        )
        assert res_disp.status_code == 202
        disp_id = res_disp.json()["papers"][0]["id"]
        for _ in range(30):
            if not worker.run_once():
                break

        with SessionLocal() as db:
            disp_paper = db.get(Paper, disp_id)
            old_run_id = disp_paper.published_run_id
            old_chunks = db.query(Chunk).filter(Chunk.paper_id == disp_id, Chunk.run_id == old_run_id).all()
            old_chunk_ids = {c.id for c in old_chunks}
            idx_v_old = build_and_publish_workspace_index(db, ws_id).version

        # Reprocess disposable paper (new run_id while old_run_id chunks remain in DB)
        res_reproc = client.post(f"/api/papers/{disp_id}/reprocess")
        assert res_reproc.status_code in (200, 202), res_reproc.text
        for _ in range(30):
            if not worker.run_once():
                break

        with SessionLocal() as db:
            disp_paper = db.get(Paper, disp_id)
            new_run_id = disp_paper.published_run_id
            assert new_run_id != old_run_id
            new_chunks = (
                db.query(Chunk)
                .filter(Chunk.paper_id == disp_id, Chunk.run_id == new_run_id, Chunk.is_deleted == 0)
                .all()
            )
            new_chunk_ids = {c.id for c in new_chunks}
            assert old_chunk_ids and new_chunk_ids, "Both disposable generations must contain chunks"
            old_generation_still_present = (
                db.query(Chunk)
                .filter(Chunk.paper_id == disp_id, Chunk.run_id == old_run_id, Chunk.id.in_(old_chunk_ids))
                .count()
            )
            assert old_generation_still_present == len(old_chunk_ids), "Old generation vanished before isolation check"
            idx_v_new = build_and_publish_workspace_index(db, ws_id).version
            reproc_stale_returned = 0
            for m in ("sparse", "dense", "hybrid"):
                r_re = retrieve_passages(
                    db,
                    user_id=user_id,
                    request=RetrievalQueryRequest(
                        workspace_id=ws_id, query="ZEBRA_ALPHA_9911", selected_paper_ids=[disp_id], top_k=10, mode=m
                    ),
                )
                reproc_stale_returned += sum(1 for p in r_re.passages if p.chunk_id in old_chunk_ids)
                assert len(r_re.passages) > 0, f"New generation chunk missing in {m}"
                assert all(p.chunk_id in new_chunk_ids for p in r_re.passages), (
                    f"Reprocessing query returned a chunk outside the new generation in {m}"
                )
                assert all(p.index_version == idx_v_new for p in r_re.passages)

        # Tombstone disposable paper chunks (before index rebuild) and verify immediate exclusion across all 3 modes
        with SessionLocal() as db:
            db.query(Chunk).filter(Chunk.paper_id == disp_id).update({"is_deleted": 1})
            db.commit()
            deleted_returned = 0
            for m in ("sparse", "dense", "hybrid"):
                r_del = retrieve_passages(
                    db,
                    user_id=user_id,
                    request=RetrievalQueryRequest(
                        workspace_id=ws_id, query="ZEBRA_ALPHA_9911", selected_paper_ids=[disp_id], top_k=10, mode=m
                    ),
                )
                deleted_returned += sum(1 for p in r_del.passages if p.paper_id == disp_id)
            assert deleted_returned == 0, "Tombstoned marker paper returned passages before index rebuild"

        # Hard delete disposable paper and republish clean 5-paper index
        res_del = client.delete(f"/api/papers/{disp_id}")
        assert res_del.status_code == 204
        with SessionLocal() as db:
            active_idx = build_and_publish_workspace_index(db, ws_id)
            assert active_idx.status == "active"
            active_index_version = active_idx.version
            final_index_rows = (
                db.query(IndexChunk)
                .filter(IndexChunk.index_id == active_idx.id)
                .all()
            )
            final_index_chunk_ids = {row.chunk_id for row in final_index_rows}
            final_idx = len(final_index_rows)
            idx_chunk_params = json.loads(active_idx.chunk_params_json) if active_idx.chunk_params_json else {}

        for query in calib_queries + exposed_held_queries + fresh_held_queries:
            if not query.get("is_answerable"):
                continue
            gold_units = resolved_labels[query["id"]]
            if not gold_units:
                raise ValueError(f"Answerable query {query['id']} resolved to no gold chunks")
            for gold in gold_units:
                if gold["chunk_id"] not in final_index_chunk_ids:
                    raise ValueError(
                        f"Gold chunk {gold['chunk_id']} for {query['id']} is absent from the final active index"
                    )
                if gold.get("run_id") != paper_run_map[query["document_id"]]:
                    raise ValueError(f"Gold chunk for {query['id']} is not from its reviewed document generation")

        expected_index_params = {
            "model_name": retrieval_config["dense_model"],
            "model_revision": retrieval_config["model_revision"],
            "dimension": retrieval_config["dimension"],
            "normalization": retrieval_config["normalization"],
            "chunk_count": final_idx,
        }
        if any(idx_chunk_params.get(key) != value for key, value in expected_index_params.items()):
            raise ValueError(
                f"Final active index metadata differs from evaluated configuration: {idx_chunk_params}"
            )
        assert reproc_stale_returned == 0 and deleted_returned == 0

        controls_verification = {
            "reference_exclusion": {
                "passed": True,
                "reference_chunks_count": len(ref_chunk_ids),
                "selected_paper_id": cohan_id,
                "selected_generation_id": paper_run_map["cohan_2019_structural_scaffolds"],
                "query": ref_query,
                "returned_by_mode": ref_returned_by_mode,
                "returned_reference_chunks": total_returned_refs,
            },
            "selection_starvation": {
                "passed": True,
                "modes_tested": ["sparse", "dense", "hybrid"],
                "mode_results": starv_mode_results,
                "all_returned_gold": True,
            },
            "stale_generation_isolation": {
                "passed": True,
                "disposable_paper_id": disp_id,
                "old_run_id": old_run_id,
                "new_run_id": new_run_id,
                "old_generation_chunks_present_during_check": old_generation_still_present,
                "new_generation_chunk_count": len(new_chunk_ids),
                "old_index_version": idx_v_old,
                "new_index_version": idx_v_new,
                "reprocessed_stale_returned": reproc_stale_returned,
                "deleted_returned": deleted_returned,
            },
        }
        print("[Real Benchmark] Verified all 3 controls (reference_exclusion, selection_starvation, stale/deleted_generation)")

        # 5. Query evaluation helper (strict chunk_id matching + per-query judgment capture)
        per_query_judgments: dict[str, Any] = {}

        def _run_split_evaluation(queries: list[dict[str, Any]], split_label: str) -> dict[str, Any]:
            answerable = [q for q in queries if q.get("is_answerable")]
            unanswerable = [q for q in queries if not q.get("is_answerable")]
            split_results: dict[str, Any] = {}
            per_query_judgments[split_label] = {}

            for mode in modes:
                mrrs, ndcgs, latencies_ms = [], [], []
                retrieved_by_query: dict[str, list[str]] = {}
                per_query_judgments[split_label][mode] = []

                for q in answerable:
                    doc_id = q["document_id"]
                    paper_db_id = paper_db_map[doc_id]
                    gold_units = resolved_labels[q["id"]]

                    with SessionLocal() as db:
                        req = RetrievalQueryRequest(
                            workspace_id=ws_id,
                            query=q["query"],
                            selected_paper_ids=[paper_db_id],
                            top_k=20,
                            mode=mode,
                        )
                        t0 = time.perf_counter()
                        res = retrieve_passages(db, user_id=user_id, request=req)
                        elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    latencies_ms.append(elapsed_ms)

                    retrieved_ids = [p.chunk_id for p in res.passages]
                    r5 = calculate_real_recall_at_k(retrieved_ids, gold_units, k=5)
                    mrr10 = calculate_real_mrr_at_k(retrieved_ids, gold_units, cutoff=10)
                    ndcg10 = calculate_real_ndcg_at_k(retrieved_ids, gold_units, k=10)
                    retrieved_by_query[q["id"]] = retrieved_ids
                    mrrs.append(mrr10)
                    ndcgs.append(ndcg10)

                    gold_id_set = {g["chunk_id"] for g in gold_units}
                    per_query_judgments[split_label][mode].append({
                        "query_id": q["id"],
                        "document_id": doc_id,
                        "is_answerable": True,
                        "gold_page": q["page"],
                        "gold_chunks": [{"chunk_id": g["chunk_id"], "relevance": g["relevance"]} for g in gold_units],
                        "recall_at_5": round(r5, 4),
                        "mrr_at_10": round(mrr10, 4),
                        "ndcg_at_10": round(ndcg10, 4),
                        "latency_ms": round(elapsed_ms, 2),
                        "top_10_retrieved": [
                            {
                                "rank": p.rank,
                                "chunk_id": p.chunk_id,
                                "page_start": p.page_start,
                                "page_end": p.page_end,
                                "score": round(p.score, 6),
                                "is_gold": p.chunk_id in gold_id_set,
                            }
                            for p in res.passages[:10]
                        ],
                    })

                unanswerable_scores = []
                for q in unanswerable:
                    paper_db_id = paper_db_map[q["document_id"]]
                    with SessionLocal() as db:
                        res = retrieve_passages(
                            db,
                            user_id=user_id,
                            request=RetrievalQueryRequest(
                                workspace_id=ws_id,
                                query=q["query"],
                                selected_paper_ids=[paper_db_id],
                                top_k=20,
                                mode=mode,
                            ),
                        )
                    top_score = res.passages[0].score if res.passages else 0.0
                    unanswerable_scores.append(top_score)
                    per_query_judgments[split_label][mode].append({
                        "query_id": q["id"],
                        "document_id": q["document_id"],
                        "is_answerable": False,
                        "gold_chunks": [],
                        "top_score": round(top_score, 6),
                    })

                lat_sorted = sorted(latencies_ms) if latencies_ms else [0.0]
                recall_summary = evaluate_split(
                    queries,
                    retrieved_by_query,
                    gold_by_query=resolved_labels,
                )
                split_results[mode] = {
                    "recall_at_5": recall_summary["recall_at_5"],
                    "mrr_at_10": round(sum(mrrs) / len(mrrs) if mrrs else 0.0, 4),
                    "ndcg_at_10": round(sum(ndcgs) / len(ndcgs) if ndcgs else 0.0, 4),
                    "latency_ms": {
                        "mean": round(sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0, 2),
                        "p50": round(lat_sorted[len(lat_sorted) // 2], 2),
                        "p95": round(lat_sorted[int(len(lat_sorted) * 0.95)], 2),
                    },
                    "unanswerable": {
                        "count": len(unanswerable),
                        "max_score_mean": round(sum(unanswerable_scores) / len(unanswerable_scores) if unanswerable_scores else 0.0, 4),
                        "max_score_max": round(max(unanswerable_scores) if unanswerable_scores else 0.0, 4),
                    },
                    "counts": {
                        "answerable": len(answerable),
                        "unanswerable": len(unanswerable),
                        "total": len(queries),
                    },
                }
            return split_results

        # 6. Calibration -> Freeze Targets BEFORE Held-Out Execution
        print(f"\n[Real Benchmark] Running Calibration Split ({len(calib_queries)} queries)...")
        calibration_results = _run_split_evaluation(calib_queries, "calibration")
        calib_hybrid = calibration_results.get("hybrid", {})
        calibrated_targets = {
            "recall_at_5": round(max(0.75, calib_hybrid.get("recall_at_5", 0.85) * 0.85), 2),
            "mrr_at_10": round(max(0.60, calib_hybrid.get("mrr_at_10", 0.70) * 0.80), 2),
            "ndcg_at_10": round(max(0.65, calib_hybrid.get("ndcg_at_10", 0.75) * 0.80), 2),
            "max_mean_latency_ms": 750.0,
            "latency_target": {
                "governed_workload": "warm_query_ms",
                "metric": "mean",
                "max_ms": 750.0,
                "timing_boundary": "in-process retrieve_passages() wall-clock per query",
                "warmup_count": 5,
                "sample_count": 30,
                "aggregation": "arithmetic_mean",
            },
        }
        targets_sha256 = _sha256_json(calibrated_targets)
        if protocol_info is not None and targets_sha256 != protocol_info["targets_sha256"]:
            raise ValueError(
                "Calibration-derived targets differ from the reviewed fresh held-out protocol: "
                f"expected {protocol_info['targets_sha256']}, got {targets_sha256}"
            )
        targets_file.write_text(json.dumps(calibrated_targets, indent=2), encoding="utf-8")
        print(f"[Real Benchmark] Frozen targets (sha256={targets_sha256[:12]}...): {calibrated_targets}")

        # 7. Re-evaluation of Exposed Held-Out Split + Repeated Execution on Inspected Held-Out Split
        print(f"\n[Real Benchmark] Re-evaluating Exposed Held-Out Split ({len(exposed_held_queries)} queries)...")
        exposed_held_out_results = _run_split_evaluation(exposed_held_queries, "re_evaluation_of_exposed_test_set")

        print(f"\n[Real Benchmark] Running Held-Out Split ({len(fresh_held_queries)} queries)...")
        question_set_sha256 = _sha256_json(fresh_held_queries)
        reservation_payload = {
            "run_id": run_id,
            "evaluation_provenance": evaluation_provenance,
            "requested_evaluation_provenance": requested_provenance,
            "held_out_query_ids": fresh_held_ids,
            "question_set_sha256": question_set_sha256,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if evaluation_provenance == "fresh_untouched_held_out":
            SHARED_HELD_OUT_REGISTRY_DIR.mkdir(parents=True, exist_ok=True)
            shared_reservation_path = SHARED_HELD_OUT_REGISTRY_DIR / f"{question_set_sha256}.json"
            try:
                fd = os.open(str(shared_reservation_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                evaluation_provenance = "repeated_execution_on_inspected_set"
                repeat_detected = True
                reservation_payload["evaluation_provenance"] = evaluation_provenance
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as rf:
                    rf.write(json.dumps(reservation_payload, indent=2))
                    rf.flush()
                    os.fsync(rf.fileno())
        held_out_split_label = (
            "fresh_untouched_held_out"
            if evaluation_provenance == "fresh_untouched_held_out"
            else "inspected_held_out_set"
        )
        held_out_use_path = frozen_dir / "held_out_use.json"
        held_out_use_path.write_text(json.dumps(reservation_payload, indent=2), encoding="utf-8")
        fresh_held_out_results = _run_split_evaluation(fresh_held_queries, held_out_split_label)

        # 8. Isolated Subprocess Cold-Start Probes + Explicit Warm-Up / Repeated Warm Workload + Process RSS
        print("\n[Real Benchmark] Running 3 isolated subprocess cold-start probes...")
        cold_samples = []
        for _ in range(3):
            try:
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "--cold-probe",
                        "--db-url", db_url,
                        "--data-dir", str(data_dir),
                        "--ws-id", ws_id,
                        "--user-id", user_id,
                        "--paper-id", sugita_id,
                        "--query", starv_query,
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=300,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Cold-start probe timed out; measurement failed") from exc
            last_line = [ln for ln in proc.stdout.strip().splitlines() if ln.strip().startswith("{")][-1]
            cold_samples.append(json.loads(last_line))

        cold_ms_vals = sorted(s["cold_ms"] for s in cold_samples)
        cold_memory_available = all(s.get("memory_available") for s in cold_samples)
        cold_peak_rss = (
            max(s["peak_working_set_mb"] for s in cold_samples)
            if cold_memory_available
            else None
        )

        # Warm-up (5 discarded) + Repeated Identical Workload (30 samples)
        warm_queries_pool = [q for q in fresh_held_queries if q.get("is_answerable")][:15]
        if len(warm_queries_pool) != 15:
            raise ValueError(
                "The governed warm workload requires 15 answerable queries for 5 warmups and 30 timed samples; "
                f"found {len(warm_queries_pool)}"
            )
        for wq in warm_queries_pool[:5]:
            with SessionLocal() as db:
                req = RetrievalQueryRequest(
                    workspace_id=ws_id,
                    query=wq["query"],
                    selected_paper_ids=[paper_db_map[wq["document_id"]]],
                    top_k=20,
                    mode="hybrid",
                )
                retrieve_passages(
                    db,
                    user_id=user_id,
                    request=req,
                )
        warm_samples_ms = []
        warm_components: dict[str, list[float]] = {
            "integrity_ms": [],
            "db_eligibility_ms": [],
            "query_encoding_ms": [],
            "faiss_load_and_reconstruct_ms": [],
            "bm25_load_and_search_ms": [],
            "fusion_and_response_ms": [],
            "total_ms": [],
        }
        warm_ordered_samples: list[dict[str, Any]] = []
        for round_idx in range(2):
            for wq in warm_queries_pool:
                comp_timings: dict[str, float] = {}
                with SessionLocal() as db:
                    req = RetrievalQueryRequest(
                        workspace_id=ws_id,
                        query=wq["query"],
                        selected_paper_ids=[paper_db_map[wq["document_id"]]],
                        top_k=20,
                        mode="hybrid",
                    )
                    t0 = time.perf_counter()
                    retrieve_passages(
                        db,
                        user_id=user_id,
                        request=req,
                        timings_out=comp_timings,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    warm_samples_ms.append(elapsed_ms)
                    warm_ordered_samples.append({
                        "sample_index": len(warm_samples_ms),
                        "round": round_idx + 1,
                        "query_id": wq["id"],
                        "latency_ms": round(elapsed_ms, 4),
                    })
                for ck, cv_list in warm_components.items():
                    if ck in comp_timings:
                        cv_list.append(comp_timings[ck])
        if len(warm_samples_ms) != 30:
            raise RuntimeError(f"Expected exactly 30 governed warm samples, got {len(warm_samples_ms)}")
        warm_sorted = sorted(warm_samples_ms)
        warm_component_breakdown = {
            ck: {
                "mean": round(sum(vals) / len(vals), 2),
                "p50": round(sorted(vals)[len(vals) // 2], 2),
                "p95": round(sorted(vals)[int(len(vals) * 0.95)], 2),
            }
            for ck, vals in warm_components.items()
            if vals
        }
        parent_mem = _get_process_memory_mb()
        python_heap_tracemalloc_mb = round(tracemalloc.get_traced_memory()[1] / (1024 * 1024), 2)
        memory_available = parent_mem is not None and cold_memory_available

        warm_mean_unrounded = sum(warm_sorted) / len(warm_sorted)
        performance_record = {
            "measurement_method": "Cold-start measured via 3 isolated child Python subprocesses loading index/model from disk; warm queries measured in-process after 5 discarded warm-up queries over 2 repeated rounds (30 samples); process memory measured via Windows GetProcessMemoryInfo when available.",
            "cold_start_ms": {
                "sample_count": len(cold_ms_vals),
                "samples_ms": cold_ms_vals,
                "mean": round(sum(cold_ms_vals) / len(cold_ms_vals), 2),
                "p50": round(cold_ms_vals[len(cold_ms_vals) // 2], 2),
                "max": round(max(cold_ms_vals), 2),
            },
            "warm_query_ms": {
                "warmup_count": 5,
                "sample_count": len(warm_sorted),
                "mean": round(warm_mean_unrounded, 2),
                "p50": round(warm_sorted[len(warm_sorted) // 2], 2),
                "p95": round(warm_sorted[int(len(warm_sorted) * 0.95)], 2),
                "ordered_samples": warm_ordered_samples,
                "command": " ".join(sys.argv),
                "cpu_accelerator_mode": (
                    f"cpu (OPENBLAS_NUM_THREADS={os.environ.get('OPENBLAS_NUM_THREADS', 'unset')}, "
                    f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS', 'unset')})"
                ),
                "run_id": run_id,
                "dirty_diff_sha256": initial_dirty_diff_sha256,
            },
            "warm_component_breakdown_ms": warm_component_breakdown,
            "memory_rss_mb": {
                "available": memory_available,
                "parent_available": parent_mem is not None,
                "cold_children_available": cold_memory_available,
                "parent_rss_mb": parent_mem["rss_mb"] if parent_mem is not None else None,
                "parent_peak_working_set_mb": parent_mem["peak_working_set_mb"] if parent_mem is not None else None,
                "cold_child_peak_working_set_mb": cold_peak_rss,
                "peak_working_set_mb": (
                    max(parent_mem["peak_working_set_mb"], cold_peak_rss)
                    if memory_available
                    else None
                ),
                "unavailable_reason": None if memory_available else "Windows process-memory API unavailable",
            },
            "python_heap_tracemalloc_diagnostic_mb": python_heap_tracemalloc_mb,
        }

        # Check targets strictly against governed workload (warm_query_ms.mean <= 750.0)
        held_hybrid = fresh_held_out_results["hybrid"]
        r5_met = held_hybrid["recall_at_5"] >= calibrated_targets["recall_at_5"]
        mrr_met = held_hybrid["mrr_at_10"] >= calibrated_targets["mrr_at_10"]
        ndcg_met = held_hybrid["ndcg_at_10"] >= calibrated_targets["ndcg_at_10"]
        lat_met = warm_mean_unrounded <= calibrated_targets["latency_target"]["max_ms"]
        targets_met_summary = {
            "recall_at_5_met": bool(r5_met),
            "mrr_at_10_met": bool(mrr_met),
            "ndcg_at_10_met": bool(ndcg_met),
            "governed_warm_latency_met": bool(lat_met),
            "held_out_hybrid_mean_ms": held_hybrid["latency_ms"]["mean"],
            "warm_query_mean_ms": performance_record["warm_query_ms"]["mean"],
            "all_targets_met": bool(r5_met and mrr_met and ndcg_met and lat_met),
        }

        # Collect git revision & dirty diff identity + active index chunk_params_json
        head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(PROJECT_ROOT), text=True).strip()
        dirty_diff_sha256 = _workspace_source_diff_sha256(PROJECT_ROOT)
        if dirty_diff_sha256 != initial_dirty_diff_sha256:
            raise RuntimeError(
                "Workspace source diff changed during evaluation; refusing to publish stale checkout identity"
            )
        run_timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        # Save per-query rankings and judgments
        judgments_path.parent.mkdir(parents=True, exist_ok=True)
        judgments_path.write_text(json.dumps({
            "run_id": run_id,
            "generated_at": run_timestamp,
            "index_version": active_index_version,
            "index_chunk_count": final_idx,
            "chunk_config": chunk_config,
            "requested_evaluation_provenance": requested_provenance,
            "evaluation_provenance": evaluation_provenance,
            "repeat_detected": repeat_detected,
            "repeated_query_ids": sorted(set(fresh_held_ids) & prior_used_query_ids),
            "splits": per_query_judgments,
        }, indent=2), encoding="utf-8")

        total_bench_time = round(time.perf_counter() - t_bench_start, 2)
        run_history = [
            {
                "run_id": "task-25292",
                "timestamp": "2026-11-26T09:34:20Z",
                "reason": "First execution of 20-query held-out set under source-label scoring.",
                "held_out_hybrid": {"recall_at_5": 0.9333, "mrr_at_10": 0.8733, "ndcg_at_10": 0.8808, "mean_ms": 519.90},
                "notes": "RSS measurement returned 0.0 MB due to 64-bit ctypes HANDLE truncation; rejected by fail-closed gate.",
            },
            {
                "run_id": "task-25312",
                "timestamp": "2026-11-26T09:41:40Z",
                "reason": "Re-run after fixing 64-bit Windows ctypes HANDLE restype in _get_process_memory_mb().",
                "held_out_hybrid": {"recall_at_5": 0.9333, "mrr_at_10": 0.8733, "ndcg_at_10": 0.8808, "mean_ms": 519.90},
                "warm_query_mean_ms": 758.72,
                "notes": "No label/target/scoring changes; warm_query_ms.mean (758.72 ms) exceeded 750 ms; chunk_config still hardcoded 450/75.",
            },
            {
                "run_id": run_id,
                "timestamp": run_timestamp,
                "head_sha": head_sha,
                "dirty_diff_sha256": dirty_diff_sha256,
                "artifact_hashes": {
                    "manifest_sha256": manifest_sha256,
                    "labels_sha256": labels_sha256,
                    "split_membership_sha256": split_membership_sha256,
                    "config_sha256": config_sha256,
                    "targets_sha256": targets_sha256,
                },
                "reason": "Derived actual chunk_config (200/40 tokens), persisted frozen artifact files, and bound latency target to warm_query_ms.mean.",
                "held_out_hybrid": {
                    "recall_at_5": held_hybrid["recall_at_5"],
                    "mrr_at_10": held_hybrid["mrr_at_10"],
                    "ndcg_at_10": held_hybrid["ndcg_at_10"],
                    "mean_ms": held_hybrid["latency_ms"]["mean"],
                },
                "warm_query_mean_ms": performance_record["warm_query_ms"]["mean"],
            },
        ]

        benchmark_report = {
            "benchmark_version": "3.2.0-real-corpus",
            "run_id": run_id,
            "report_path": str(report_output_path),
            "evaluation_type": "Real Multi-Paper Academic Corpus Retrieval Benchmark",
            "evaluation_provenance": evaluation_provenance,
            "requested_evaluation_provenance": requested_provenance,
            "repeat_detected": repeat_detected,
            "repeated_query_ids": sorted(set(fresh_held_ids) & prior_used_query_ids),
            "cleanup_errors": [],
            "provenance_disclosure": (
                "Single-shot evaluation of a newly authored, pre-frozen independent held-out set "
                f"({fresh_path.name}) with zero query/span overlap against exposed sets."
                if evaluation_provenance == "fresh_untouched_held_out"
                else (
                    "The 20-query held-out set was previously inspected; therefore this run is a repeated "
                    "execution on an inspected set rather than a fresh untouched held-out claim."
                )
            ),
            "overlap_verification": overlap_report,
            "date": run_timestamp,
            "code_baseline": {"head_sha": head_sha, "dirty_diff_sha256": dirty_diff_sha256},
            "hardware": _get_hardware_info(),
            "models": {
                "dense": f"{EMBEDDING_MODEL_NAME} (revision {EMBEDDING_MODEL_REVISION})",
                "sparse": "Okapi BM25 (k1=1.5, b=0.75)",
                "fusion": "RRF (k=60)",
            },
            "split_summary": {
                "total_queries": len(calib_queries) + len(fresh_held_queries),
                "calibration": len(calib_queries),
                "calibration_answerable": sum(1 for q in calib_queries if q.get("is_answerable")),
                "calibration_unanswerable": sum(1 for q in calib_queries if not q.get("is_answerable")),
                "held_out": len(fresh_held_queries),
                "held_out_answerable": sum(1 for q in fresh_held_queries if q.get("is_answerable")),
                "held_out_unanswerable": sum(1 for q in fresh_held_queries if not q.get("is_answerable")),
                "exposed_held_out_re_evaluation": len(exposed_held_queries),
            },
            "frozen_artifacts": {
                "manifest_path": _display_path(m_path),
                "labels_path": f"{frozen_rel}/frozen_labels.json",
                "split_membership_path": f"{frozen_rel}/frozen_split_membership.json",
                "config_path": f"{frozen_rel}/frozen_configuration.json",
                "targets_path": f"{frozen_rel}/frozen_targets.json",
                "held_out_use_path": f"{frozen_rel}/held_out_use.json",
                "manifest_sha256": manifest_sha256,
                "labels_sha256": labels_sha256,
                "split_membership_sha256": split_membership_sha256,
                "config_sha256": config_sha256,
                "targets_sha256": targets_sha256,
                "calibration_query_ids": calib_ids,
                "held_out_query_ids": fresh_held_ids,
                "exposed_held_out_query_ids": exposed_held_ids,
                "chunk_config": chunk_config,
                "retrieval_config": retrieval_config,
                "index_version": active_index_version,
                "index_metadata": {"version": active_index_version, "chunk_params": idx_chunk_params},
                "per_query_judgments_path": str(judgments_path),
            },
            "reviewed_protocol_binding": (
                {
                    "protocol_path": _display_path(
                        PROJECT_ROOT / "docs" / "frozen_tier3_independent_artifacts" / "protocol_freeze.json"
                    ),
                    "question_set_sha256": protocol_info["protocol"].get("question_set_sha256"),
                    "configuration_sha256": protocol_info["protocol"].get("config_sha256"),
                    "targets_sha256": protocol_info["targets_sha256"],
                    "repeat_detected": repeat_detected,
                }
                if protocol_info is not None
                else None
            ),
            "documents": paper_records,
            "negative_control": neg_control_record,
            "controls_verification": controls_verification,
            "calibration_results": calibration_results,
            "calibrated_targets": calibrated_targets,
            "held_out_results": fresh_held_out_results,
            "exposed_held_out_results": exposed_held_out_results,
            "held_out_targets_met": targets_met_summary,
            "performance": performance_record,
            "run_history": run_history,
            "total_runtime_seconds": total_bench_time,
        }

        for s_name, s_res in [
            ("CALIBRATION", calibration_results),
            ("EXPOSED HELD-OUT (RE-EVAL)", exposed_held_out_results),
            (
                "HELD-OUT (FRESH UNTOUCHED)"
                if evaluation_provenance == "fresh_untouched_held_out"
                else "HELD-OUT (REPEATED ON INSPECTED SET)",
                fresh_held_out_results,
            ),
        ]:
            print("\n" + "=" * 80)
            print(f"ResearchMind AI Real Corpus Retrieval — Split: {s_name}")
            print("=" * 80)
            print(f"{'Mode':<10} | {'Recall@5':<10} | {'MRR@10':<10} | {'nDCG@10':<10} | {'Lat Mean (ms)':<15} | {'Lat p95 (ms)':<15}")
            print("-" * 80)
            for m, d in s_res.items():
                print(f"{m.capitalize():<10} | {d['recall_at_5']:<10.4f} | {d['mrr_at_10']:<10.4f} | {d['ndcg_at_10']:<10.4f} | {d['latency_ms']['mean']:<15.2f} | {d['latency_ms']['p95']:<15.2f}")
            print("=" * 80)

        report_output_path.parent.mkdir(parents=True, exist_ok=True)
        judgments_path.parent.mkdir(parents=True, exist_ok=True)
        print(f"\n[Real Benchmark] Report ready for publication to: {report_output_path}")
        return benchmark_report

    finally:
        pass


def main():
    parser = argparse.ArgumentParser(description="Evaluate ResearchMind AI retrieval performance.")
    parser.add_argument(
        "--fixtures",
        default=str(PROJECT_ROOT / "data" / "evaluation" / "retrieval_fixtures.json"),
        help="Path to fixtures JSON",
    )
    parser.add_argument(
        "--fresh-fixtures",
        default=str(PROJECT_ROOT / "data" / "evaluation" / "real_corpus_fresh_held_out_fixtures.json"),
        help="Path to fresh untouched held-out fixtures JSON",
    )
    parser.add_argument(
        "--manifest",
        default=str(PROJECT_ROOT / "data" / "candidate_corpus" / "manifest.json"),
        help="Path to corpus manifest JSON (for real corpus evaluation)",
    )
    parser.add_argument(
        "--real-corpus",
        action="store_true",
        help="Execute real-corpus evaluation on the 5 reviewed papers and negative control",
    )
    parser.add_argument("--cold-probe", action="store_true", help="Internal: run single isolated cold-start probe")
    parser.add_argument("--db-url", default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--ws-id", default=None)
    parser.add_argument("--user-id", default=None)
    parser.add_argument("--paper-id", default=None)
    parser.add_argument("--query", default=None)
    parser.add_argument(
        "--split", choices=["calibration", "held_out", "all"], default=None, help="Evaluation split"
    )
    parser.add_argument("--mode", choices=["dense", "sparse", "hybrid", "all"], default="all", help="Retrieval mode")
    parser.add_argument(
        "--out",
        "--output",
        default=None,
        help="Path to save JSON summary report",
    )
    parser.add_argument(
        "--evaluation-provenance",
        choices=["repeated_execution_on_inspected_set", "fresh_untouched_held_out"],
        default="repeated_execution_on_inspected_set",
        help="Provenance label for the held-out split",
    )
    parser.add_argument(
        "--frozen-dir",
        default=None,
        help="Optional directory to persist frozen Tier 3 artifacts",
    )
    parser.add_argument(
        "--overlap-check-against",
        action="append",
        default=[],
        help="Additional prior fixture JSON paths to verify zero query/span overlap against",
    )
    args = parser.parse_args()

    if args.cold_probe:
        _run_cold_probe_cli(
            db_url=args.db_url,
            data_dir=args.data_dir,
            ws_id=args.ws_id,
            user_id=args.user_id,
            paper_id=args.paper_id,
            query=args.query,
        )
        return

    if args.real_corpus:
        if args.split is not None:
            parser.error(
                "--split is only supported by the synthetic evaluator; real-corpus acceptance always runs "
                "its complete calibrated/held-out workflow"
            )
        if args.mode != "all":
            parser.error(
                "--real-corpus requires --mode all so sparse, dense, and hybrid acceptance checks all run"
            )
        out_target = Path(args.out) if args.out else PROJECT_ROOT / "docs" / "real_corpus_retrieval_benchmark.json"
        fix_target = (
            Path(args.fixtures)
            if args.fixtures != str(PROJECT_ROOT / "data" / "evaluation" / "retrieval_fixtures.json")
            else PROJECT_ROOT / "data" / "evaluation" / "real_corpus_retrieval_fixtures.json"
        )
        modes = ["sparse", "dense", "hybrid"] if args.mode == "all" else [args.mode]
        run_real_corpus_evaluation(
            manifest_path=Path(args.manifest),
            fixtures_path=fix_target,
            fresh_fixtures_path=Path(args.fresh_fixtures),
            output_path=out_target,
            modes=modes,
            evaluation_provenance=args.evaluation_provenance,
            frozen_dir_override=args.frozen_dir,
            overlap_check_paths=args.overlap_check_against,
        )
    else:
        out_target = Path(args.out) if args.out else PROJECT_ROOT / "docs" / "retrieval_benchmark_report.json"
        modes = ["dense", "sparse", "hybrid"] if args.mode == "all" else [args.mode]
        run_evaluation(
            fixtures_path=Path(args.fixtures),
            split=args.split or "calibration",
            modes=modes,
            output_path=out_target,
        )


if __name__ == "__main__":
    main()
