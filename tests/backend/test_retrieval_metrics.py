"""ResearchMind AI — Retrieval Metrics Unit Tests.

Hand-calculated verification of:
- Recall@k
- Mean Reciprocal Rank (MRR@k) with explicit cutoff
- Normalized Discounted Cumulative Gain (nDCG@k)
- Unanswerable query handling (honest separation without fabricated relevant items)
"""

from __future__ import annotations

import math

import pytest


def calculate_recall_at_k(retrieved_ids: list[str], gold_ids: set[str], k: int = 5) -> float:
    """Calculate Recall@k: fraction of gold items retrieved in top-k."""
    if not gold_ids:
        return 0.0
    top_k = set(retrieved_ids[:k])
    hits = len(top_k & gold_ids)
    return hits / float(len(gold_ids))


def calculate_reciprocal_rank(retrieved_ids: list[str], gold_ids: set[str], cutoff: int = 10) -> float:
    """Calculate Reciprocal Rank (1/rank) with explicit cutoff."""
    if not gold_ids:
        return 0.0
    for rank, doc_id in enumerate(retrieved_ids[:cutoff], start=1):
        if doc_id in gold_ids:
            return 1.0 / rank
    return 0.0


def calculate_ndcg_at_k(retrieved_ids: list[str], gold_ids: set[str], k: int = 10) -> float:
    """Calculate Normalized Discounted Cumulative Gain (nDCG@k) for binary relevance."""
    if not gold_ids:
        return 0.0

    dcg = 0.0
    for rank, doc_id in enumerate(retrieved_ids[:k], start=1):
        if doc_id in gold_ids:
            dcg += 1.0 / math.log2(rank + 1)

    # Ideal DCG: all gold items ranked at the top (up to min(k, len(gold_ids)))
    ideal_hits = min(k, len(gold_ids))
    idcg = sum(1.0 / math.log2(r + 1) for r in range(1, ideal_hits + 1))

    return dcg / idcg if idcg > 0.0 else 0.0


def test_recall_at_5_hand_calculated():
    gold = {"chunk_1", "chunk_2"}
    # Hits chunk_1 at rank 1, chunk_2 not in top 5 -> 1/2 = 0.5
    retrieved = ["chunk_1", "chunk_3", "chunk_4", "chunk_5", "chunk_6", "chunk_2"]
    assert calculate_recall_at_k(retrieved, gold, k=5) == 0.5

    # Both in top 5 -> 2/2 = 1.0
    retrieved_both = ["chunk_3", "chunk_1", "chunk_4", "chunk_2", "chunk_5"]
    assert calculate_recall_at_k(retrieved_both, gold, k=5) == 1.0

    # Neither in top 5 -> 0.0
    retrieved_none = ["chunk_3", "chunk_4", "chunk_5", "chunk_6", "chunk_7"]
    assert calculate_recall_at_k(retrieved_none, gold, k=5) == 0.0


def test_mrr_at_10_hand_calculated():
    gold = {"chunk_target"}
    # Hit at rank 1 -> 1/1 = 1.0
    assert calculate_reciprocal_rank(["chunk_target"], gold, cutoff=10) == 1.0

    # Hit at rank 2 -> 1/2 = 0.5
    assert calculate_reciprocal_rank(["other", "chunk_target"], gold, cutoff=10) == 0.5

    # Hit at rank 3 -> 1/3 = 0.333333...
    assert (
        pytest.approx(calculate_reciprocal_rank(["o1", "o2", "chunk_target"], gold, cutoff=10), rel=1e-5) == 1.0 / 3.0
    )

    # Hit at rank 11 (exceeds cutoff 10) -> 0.0
    retrieved_late = [f"o{i}" for i in range(10)] + ["chunk_target"]
    assert calculate_reciprocal_rank(retrieved_late, gold, cutoff=10) == 0.0


def test_ndcg_at_10_hand_calculated():
    gold = {"c1", "c2"}
    # Perfect ranking: c1 at rank 1, c2 at rank 2 -> nDCG = 1.0
    assert calculate_ndcg_at_k(["c1", "c2", "c3"], gold, k=10) == 1.0

    # Inverted ranking: c1 at rank 2, c2 at rank 4
    # DCG = 1/log2(3) + 1/log2(5)
    # IDCG = 1/log2(2) + 1/log2(3) = 1.0 + 0.6309297 = 1.6309297
    dcg = (1.0 / math.log2(3)) + (1.0 / math.log2(5))
    idcg = (1.0 / math.log2(2)) + (1.0 / math.log2(3))
    expected_ndcg = dcg / idcg
    calculated_ndcg = calculate_ndcg_at_k(["other", "c1", "other2", "c2"], gold, k=10)
    assert pytest.approx(calculated_ndcg, rel=1e-5) == expected_ndcg


def test_real_corpus_metrics_hand_calculated():
    """Verify scripts/evaluate_retrieval.py real corpus metrics with hand-calculated regression cases.

    Covers:
    - deduplication of retrieved results
    - missed relevant evidence (partial recall)
    - zero hits
    - multiple relevance grades (suboptimal vs optimal DCG/IDCG)
    - exclusion of unanswerable queries from answerable denominators
    """
    from scripts.evaluate_retrieval import (
        calculate_real_mrr_at_k,
        calculate_real_ndcg_at_k,
        calculate_real_recall_at_k,
        deduplicate_retrieved_items,
        evaluate_split,
    )

    # 1. Deduplication preserves first-occurrence order
    raw_list = ["c1", "c2", "c1", "c3", "c2", "c4"]
    assert deduplicate_retrieved_items(raw_list) == ["c1", "c2", "c3", "c4"]

    # 2. Recall@5: missed relevant evidence & deduplication
    gold_units = [
        {"unit_id": "u1", "relevance": 2},
        {"unit_id": "u2", "relevance": 1},
        {"unit_id": "u3", "relevance": 1},
    ]
    # Retrieved has duplicates of u1 and irrelevant items, but only retrieves u1
    # Deduped top 5: ["u1", "irr1", "irr2", "irr3", "irr4"] -> 1 hit out of 3 gold -> 1/3
    retrieved_with_dups = ["u1", "u1", "u1", "irr1", "irr2", "irr3", "irr4"]
    assert pytest.approx(calculate_real_recall_at_k(retrieved_with_dups, gold_units, k=5), rel=1e-5) == 1.0 / 3.0

    # All 3 retrieved within top 5 -> 3/3 = 1.0
    retrieved_all = ["irr1", "u2", "u1", "u3", "irr2"]
    assert calculate_real_recall_at_k(retrieved_all, gold_units, k=5) == 1.0

    # Zero hits -> 0.0
    assert calculate_real_recall_at_k(["irr1", "irr2"], gold_units, k=5) == 0.0

    # Empty gold -> 0.0
    assert calculate_real_recall_at_k(["u1", "u2"], [], k=5) == 0.0

    # 3. MRR@10: rank reciprocal preserving original ranks
    # If duplicates precede the hit: ["irr1", "irr1", "u1"]
    # Ranks are preserved -> u1 is at rank 3 -> 1/3
    assert pytest.approx(calculate_real_mrr_at_k(["irr1", "irr1", "u1"], gold_units, cutoff=10), rel=1e-5) == 1.0 / 3.0

    # Hit at rank 1 -> 1.0
    assert calculate_real_mrr_at_k(["u3", "irr1"], gold_units, cutoff=10) == 1.0

    # Hit beyond cutoff -> 0.0
    past_cutoff = [f"irr_{i}" for i in range(10)] + ["u1"]
    assert calculate_real_mrr_at_k(past_cutoff, gold_units, cutoff=10) == 0.0

    # 4. Graded nDCG@10: multiple relevance grades
    # Gold: u1 (grade 2), u2 (grade 1)
    gold_graded = [
        {"unit_id": "u1", "relevance": 2},
        {"unit_id": "u2", "relevance": 1},
    ]
    # Optimal ordering: [u1, u2]
    # IDCG = (2^2 - 1)/log2(1+1) + (2^1 - 1)/log2(2+1) = 3/1 + 1/log2(3) = 3 + 0.63092975 = 3.63092975
    idcg = 3.0 + 1.0 / math.log2(3)
    assert calculate_real_ndcg_at_k(["u1", "u2"], gold_graded, k=10) == 1.0

    # Suboptimal ordering: [u2, u1]
    # DCG = (2^1 - 1)/log2(1+1) + (2^2 - 1)/log2(2+1) = 1/1 + 3/log2(3) = 1 + 3*0.63092975 = 2.89278926
    dcg_suboptimal = 1.0 + 3.0 / math.log2(3)
    expected_ndcg = dcg_suboptimal / idcg
    assert pytest.approx(calculate_real_ndcg_at_k(["u2", "u1"], gold_graded, k=10), rel=1e-5) == expected_ndcg

    # Duplicates in retrieved list must NOT inflate DCG and must preserve ranks:
    # ["u1", "u1", "u2"] -> u1 at rank 1 (gain 3), rank 2 dup (gain 0), u2 at rank 3 (gain 1/log2(4))
    dcg_dup_preserved = 3.0 + (1.0 / math.log2(4))
    assert pytest.approx(calculate_real_ndcg_at_k(["u1", "u1", "u2"], gold_graded, k=10), rel=1e-5) == (
        dcg_dup_preserved / idcg
    )

    # 5. Unanswerable query exclusion from answerable denominator
    # Suppose evaluation has 2 answerable queries (recalls: 1.0 and 0.5) and 1 unanswerable query (no gold)
    # Answerable macro recall = (1.0 + 0.5) / 2 = 0.75
    # If unanswerable was improperly included: (1.0 + 0.5 + 0.0) / 3 = 0.50 (corrupted)
    queries = [
        {"id": "q1", "is_answerable": True, "gold": ["u1"]},
        {"id": "q2", "is_answerable": True, "gold": ["u2", "u3"]},
        {"id": "q3_unanswerable", "is_answerable": False, "gold": []},
    ]
    results = {
        "q1": ["u1"],  # Recall 1.0
        "q2": ["u2"],  # Recall 0.5
        "q3_unanswerable": ["u1"],  # unanswerable query retrieved some chunks, but has no gold
    }
    split_metrics = evaluate_split(queries, results, k=5)
    assert split_metrics["answerable_count"] == 2
    assert split_metrics["recall_at_5"] == 0.75


def test_duplicate_retrieved_chunks_preserve_ranks_without_promotion():
    """Duplicates at earlier ranks must NOT be stripped to promote later results."""
    from scripts.evaluate_retrieval import (
        calculate_real_mrr_at_k,
        calculate_real_ndcg_at_k,
        calculate_real_recall_at_k,
    )

    gold_graded = [
        {"unit_id": "c_gold_1", "relevance": 2},
        {"unit_id": "c_gold_2", "relevance": 1},
    ]

    # Case A: Duplicate irrelevant chunks precede the gold hit.
    # Rank 1: irr_1, Rank 2: irr_1 (duplicate), Rank 3: c_gold_1.
    # c_gold_1 MUST remain at rank 3 (MRR = 1/3, NOT 1/2!).
    retrieved_irr_dups = ["irr_1", "irr_1", "c_gold_1"]
    assert pytest.approx(calculate_real_mrr_at_k(retrieved_irr_dups, gold_graded, cutoff=10), rel=1e-5) == 1.0 / 3.0

    # nDCG: c_gold_1 at rank 3 -> DCG = (2^2 - 1) / log2(3 + 1) = 3.0 / 2.0 = 1.5
    # IDCG = 3.0 / log2(2) + 1.0 / log2(3) = 3.0 + 0.63092975
    idcg = 3.0 + 1.0 / math.log2(3)
    expected_dcg_rank3 = 3.0 / math.log2(4)
    assert pytest.approx(calculate_real_ndcg_at_k(retrieved_irr_dups, gold_graded, k=10), rel=1e-5) == (
        expected_dcg_rank3 / idcg
    )

    # Case B: Duplicate gold chunk at rank 1 and rank 2, second gold at rank 3.
    # Recall@5 counts distinct gold chunks in top 5 -> 2/2 = 1.0 (not 3/2).
    # Recall@2 has only c_gold_1 (counted once) -> 1/2 = 0.5.
    # nDCG@10 credits c_gold_1 at rank 1 ONLY, rank 2 gets 0 gain, c_gold_2 at rank 3 gets log2(4) discount!
    retrieved_gold_dups = ["c_gold_1", "c_gold_1", "c_gold_2"]
    assert calculate_real_recall_at_k(retrieved_gold_dups, gold_graded, k=2) == 0.5
    assert calculate_real_recall_at_k(retrieved_gold_dups, gold_graded, k=5) == 1.0
    expected_dcg_gold_dups = (3.0 / math.log2(2)) + (1.0 / math.log2(4))
    assert pytest.approx(calculate_real_ndcg_at_k(retrieved_gold_dups, gold_graded, k=10), rel=1e-5) == (
        expected_dcg_gold_dups / idcg
    )


def test_source_label_resolution_rejects_wrong_page_topical_only_and_stale_identity():
    """Source-span resolver must reject wrong-page keywords, topical non-supporting text, and identity drift."""
    from scripts.evaluate_retrieval import (
        resolve_query_gold_chunks,
        validate_resolved_label_context,
    )

    chunks = [
        {
            "chunk_id": "c_wrong_page",
            "paper_id": "p1",
            "run_id": "run_1",
            "page_start": 3,
            "page_end": 3,
            "is_excluded": 0,
            "text": "In this work, we classify citation intents into three categories: Method, Background, and Result Comparison.",
        },
        {
            "chunk_id": "c_topical_no_answer",
            "paper_id": "p1",
            "run_id": "run_1",
            "page_start": 1,
            "page_end": 1,
            "is_excluded": 0,
            "text": "Citation intent classification in the SciCite dataset is an important NLP task.",
        },
        {
            "chunk_id": "c_actual_support",
            "paper_id": "p1",
            "run_id": "run_1",
            "page_start": 1,
            "page_end": 1,
            "is_excluded": 0,
            "text": "In this work, we classify citation intents into three categories: Method, Background, and Result Comparison.",
        },
    ]

    query_spec = {
        "id": "Q_TEST",
        "document_id": "cohan",
        "document_sha256": "sha_expected_123",
        "page": 1,
        "gold_span": "we classify citation intents into three categories: Method, Background, and Result Comparison",
        "is_answerable": True,
        "relevance_grade": 2,
    }

    resolved = resolve_query_gold_chunks(query_spec, chunks)
    # Must resolve ONLY to c_actual_support, rejecting c_wrong_page and c_topical_no_answer
    assert [r["chunk_id"] for r in resolved] == ["c_actual_support"]

    # Unmappable span must raise ValueError (fail closed)
    unmappable_query = dict(query_spec, gold_span="completely absent sentence not in any chunk")
    with pytest.raises(ValueError, match="Failed to resolve"):
        resolve_query_gold_chunks(unmappable_query, chunks)

    # Changed source hash, chunk config, or generation run_id must fail validation
    baseline_ctx = {
        "document_sha256": "sha_expected_123",
        "run_id": "run_1",
        "chunk_config": {"chunk_size": 450, "chunk_overlap": 75},
        "index_version": 1,
    }
    validate_resolved_label_context(baseline_ctx, baseline_ctx)  # valid

    with pytest.raises(ValueError, match="sha256"):
        validate_resolved_label_context(baseline_ctx, dict(baseline_ctx, document_sha256="sha_changed"))
    with pytest.raises(ValueError, match="run_id"):
        validate_resolved_label_context(baseline_ctx, dict(baseline_ctx, run_id="run_2"))
    with pytest.raises(ValueError, match="chunk_config"):
        validate_resolved_label_context(
            baseline_ctx, dict(baseline_ctx, chunk_config={"chunk_size": 300, "chunk_overlap": 50})
        )
    with pytest.raises(ValueError, match="index_version"):
        validate_resolved_label_context(baseline_ctx, dict(baseline_ctx, index_version=2))



def test_evaluate_retrieval_script_metrics():
    """Verify metrics calculation directly from scripts/evaluate_retrieval.py."""
    from scripts.evaluate_retrieval import (
        calculate_ndcg_at_k as script_ndcg,
    )
    from scripts.evaluate_retrieval import (
        calculate_recall_at_k as script_recall,
    )
    from scripts.evaluate_retrieval import (
        calculate_reciprocal_rank as script_mrr,
    )

    texts = [
        "First passage introduces general context.",
        "Second passage contains self-attention mechanism details.",
        "Third passage has irrelevant details.",
    ]
    gold = ["self-attention"]

    # Recall: target is in rank 2 (within k=5) -> 1.0
    assert script_recall(texts, gold, k=5) == 1.0
    assert script_recall(texts, ["quantum"], k=5) == 0.0

    # MRR: target is at rank 2 -> 1/2 = 0.5
    assert script_mrr(texts, gold, cutoff=10) == 0.5
    assert script_mrr(texts, ["nonexistent"], cutoff=10) == 0.0

    # nDCG: target is at rank 2 -> DCG = 1/log2(3), IDCG = 1/log2(2) = 1.0
    expected_ndcg = (1.0 / math.log2(3)) / (1.0 / math.log2(2))
    assert pytest.approx(script_ndcg(texts, gold, k=10), rel=1e-5) == expected_ndcg
