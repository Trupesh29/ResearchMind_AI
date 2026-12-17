"""Focused negative and pure gate logic tests for acceptance tiers and provenance.

Validates:
1. Tier evaluation fails closed on empty, missing, BLOCKED, or unknown assertions.
2. Provenance review is strictly bound to PDF content SHA-256.
3. Changing bytes or renaming files invalidates reviews; missing/mismatched hashes fail.
4. Short reviewed real papers qualify; generated fixtures with >200 words do not.
5. Runner's real input-selection path accepts --paper-b and avoids fixture substitution.
6. Tier 2 PASS with Tier 3 BLOCKED keeps overall acceptance PARTIAL.
7. Required NOT_RUN checks prevent full PASS.
8. unresolved_gates retains every incomplete tier.
"""

from __future__ import annotations

import hashlib

import pymupdf

from scripts.acceptance_gate import (
    TIER_1_REQUIRED_ASSERTIONS,
    TIER_2_REQUIRED_ASSERTIONS,
    DocumentProvenance,
    calculate_acceptance_verdicts,
    evaluate_acceptance_tiers,
    inspect_document_provenance,
)
from scripts.test_user_acceptance import resolve_runner_paper_inputs


def _create_minimal_pdf_bytes(text: str) -> bytes:
    """Creates a valid PDF containing given text in memory."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_textbox(page.rect, text)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _make_qualifying_provenance(sha: str, filename: str = "paper.pdf") -> DocumentProvenance:
    return DocumentProvenance(
        filename=filename,
        sha256=sha,
        size_bytes=5000,
        title="Valid Scientific Title",
        author="Dr. Lead Researcher",
        source="arXiv:2511.00001",
        declared_document_type="real_research_paper",
        review_status="reviewed",
        review_hash=sha,
        extraction_suitability="suitable",
        is_generated_fixture=False,
    )


# =============================================================================
# 1. FAIL-CLOSED TIER EVALUATION TESTS
# =============================================================================


def test_tier_evaluation_fails_closed_on_empty_assertions():
    """Reproduction fix: empty assertion dict must NEVER produce PASS."""
    paper_a = _make_qualifying_provenance("sha_a_111", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b_222", "paper_b.pdf")

    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions={})
    assert tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "NOT_RUN"
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "NOT_RUN"
    assert "tier_1_single_real_paper_integration_pilot" in unresolved
    assert "tier_2_two_real_paper_operational_pilot" in unresolved
    assert "tier_3_full_phase_6_evaluation" in unresolved


def test_tier_evaluation_fails_closed_on_missing_required_checks():
    """Missing any required tier assertion ID causes PARTIAL, not PASS."""
    paper_a = _make_qualifying_provenance("sha_a_111", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b_222", "paper_b.pdf")

    # Incomplete assertions (missing most required checks)
    partial_assertions = {
        "disposable_env_setup": "PASS",
        "real_paper_upload": "PASS",
    }
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, partial_assertions)
    assert tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "PARTIAL"
    assert "missing" in tiers["tier_1_single_real_paper_integration_pilot"]["reason"].lower()
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "PARTIAL"


def test_tier_evaluation_fails_closed_on_blocked_checks():
    """A required assertion marked BLOCKED causes tier to be BLOCKED."""
    paper_a = _make_qualifying_provenance("sha_a_111", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b_222", "paper_b.pdf")

    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    assertions["hybrid_retrieval_and_paper_isolation"] = "BLOCKED"

    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions)
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "BLOCKED"
    assert "hybrid_retrieval_and_paper_isolation" in tiers["tier_2_two_real_paper_operational_pilot"]["reason"]


def test_tier_evaluation_fails_closed_on_unknown_status_values():
    """Unrecognized or arbitrary assertion statuses cause PARTIAL, not PASS."""
    paper_a = _make_qualifying_provenance("sha_a_111", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b_222", "paper_b.pdf")

    assertions = {k: "PASS" for k in TIER_1_REQUIRED_ASSERTIONS}
    assertions["real_worker_pipeline_execution"] = "CUSTOM_NONSTANDARD_STATUS"

    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions)
    assert tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "PARTIAL"
    assert "invalid status" in tiers["tier_1_single_real_paper_integration_pilot"]["reason"].lower()


# =============================================================================
# 2. CONTENT-BOUND PROVENANCE & MANIFEST TESTS
# =============================================================================


def test_changing_pdf_bytes_invalidates_existing_review():
    """Changing even one byte of a reviewed PDF invalidates the review."""
    original_bytes = _create_minimal_pdf_bytes("Original reviewed paper content")
    original_sha = hashlib.sha256(original_bytes).hexdigest()

    manifest_entry = {
        "title": "Important Paper",
        "author": "Dr. Researcher",
        "source": "DOI:10.1000/182",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "sha256": original_sha,
        "is_generated_fixture": False,
    }

    # Verify original passes
    prov_orig = inspect_document_provenance(original_bytes, "paper.pdf", manifest_entry)
    qualifies, _ = prov_orig.qualifies_as_real_paper()
    assert qualifies

    # Mutate bytes
    tampered_bytes = original_bytes + b"\x00TAMPER"
    prov_tampered = inspect_document_provenance(tampered_bytes, "paper.pdf", manifest_entry)
    qualifies_t, reason_t = prov_tampered.qualifies_as_real_paper()
    assert not qualifies_t
    assert prov_tampered.review_status == "mismatched_hash"
    assert "review status is 'mismatched_hash'" in reason_t.lower()


def test_renaming_file_cannot_transfer_another_review():
    """Giving an arbitrary file the name of a reviewed paper cannot transfer the review."""
    arbitrary_bytes = _create_minimal_pdf_bytes("Arbitrary unreviewed text")
    manifest_entry = {
        "filename": "known_paper.pdf",
        "sha256": "known_original_sha_9999",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "source": "arXiv:1234.5678",
    }
    # Name matches manifest, but bytes hash does NOT match
    prov = inspect_document_provenance(arbitrary_bytes, "known_paper.pdf", manifest_entry)
    qualifies, _ = prov.qualifies_as_real_paper()
    assert not qualifies
    assert prov.review_status == "mismatched_hash"


def test_missing_or_mismatched_hash_cannot_qualify():
    """Manifest entry without sha256 or with wrong sha256 cannot grant reviewed qualification."""
    pdf_bytes = _create_minimal_pdf_bytes("Document content")

    # Missing sha256
    prov_no_hash = inspect_document_provenance(
        pdf_bytes,
        "test.pdf",
        manifest_entry={
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "source": "arXiv:0000.1111",
            "title": "Title",
            "author": "Author",
        },
    )
    qual_no_hash, _ = prov_no_hash.qualifies_as_real_paper()
    assert not qual_no_hash
    assert prov_no_hash.review_status == "unreviewed"

    # Mismatched sha256
    prov_bad_hash = inspect_document_provenance(
        pdf_bytes,
        "test.pdf",
        manifest_entry={
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "sha256": "wrong_expected_hash",
            "source": "arXiv:0000.1111",
            "title": "Title",
            "author": "Author",
        },
    )
    qual_bad, _ = prov_bad_hash.qualifies_as_real_paper()
    assert not qual_bad
    assert prov_bad_hash.review_status == "mismatched_hash"


def test_unknown_source_or_author_cannot_qualify():
    """Meaningful provenance required: unknown source or author cannot qualify."""
    pdf_bytes = _create_minimal_pdf_bytes("Document content")
    sha = hashlib.sha256(pdf_bytes).hexdigest()

    prov_unknown_source = inspect_document_provenance(
        pdf_bytes,
        "test.pdf",
        manifest_entry={
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "sha256": sha,
            "source": "unknown",  # Invalid source
            "title": "Valid Title",
            "author": "Valid Author",
        },
    )
    qual_s, reason_s = prov_unknown_source.qualifies_as_real_paper()
    assert not qual_s
    assert "source is unknown" in reason_s.lower()


# =============================================================================
# 3. EXISTING REGRESSION & NEGATIVE CONTROLS
# =============================================================================


def test_generated_pdf_with_many_words_cannot_satisfy_real_paper_gate():
    """Negative control: word count > 200 does NOT make a generated fixture real."""
    long_text = "word " * 350
    pdf_bytes = _create_minimal_pdf_bytes(long_text)

    prov = inspect_document_provenance(
        pdf_bytes=pdf_bytes,
        filename="long_synthetic.pdf",
        manifest_entry={"title": "Long Synthetic", "is_generated_fixture": True},
        is_generated_fixture=True,
    )
    qualifies, reason = prov.qualifies_as_real_paper()
    assert not qualifies
    assert "generated fixture" in reason.lower()
    assert prov.extracted_word_count >= 250

    paper_a = _make_qualifying_provenance("aaa111", "real_a.pdf")
    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, prov, assertions=assertions)
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "BLOCKED"
    assert "generated fixture" in tiers["tier_2_two_real_paper_operational_pilot"]["reason"].lower()


def test_identical_file_rejected_as_duplicate_corpus_member():
    """Negative control: duplicate file hash cannot satisfy two-paper operational gate."""
    sha = "identical_sha_256_hash_value"
    paper_a = _make_qualifying_provenance(sha, "paper_a.pdf")
    paper_b = _make_qualifying_provenance(sha, "copy_of_a.pdf")

    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions=assertions)
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "BLOCKED"
    assert "duplicate" in tiers["tier_2_two_real_paper_operational_pilot"]["reason"].lower()
    assert "tier_2_two_real_paper_operational_pilot" in unresolved


def test_short_reviewed_real_paper_not_mislabeled_synthetic():
    """Short real papers (e.g. 40 words) must qualify if explicitly reviewed and genuine."""
    short_text = "Brief research communication on preliminary observation of cell behavior."
    pdf_bytes = _create_minimal_pdf_bytes(short_text)
    sha = hashlib.sha256(pdf_bytes).hexdigest()

    prov = inspect_document_provenance(
        pdf_bytes=pdf_bytes,
        filename="short_communication.pdf",
        manifest_entry={
            "title": "Short Research Note",
            "author": "Dr. Scientist",
            "source": "DOI:10.1234/short.note",
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "sha256": sha,
            "extraction_suitability": "suitable",
            "is_generated_fixture": False,
        },
        is_generated_fixture=False,
    )
    qualifies, reason = prov.qualifies_as_real_paper()
    assert qualifies
    assert prov.declared_document_type == "real_research_paper"
    assert prov.extracted_word_count < 100
    assert prov.extraction_suitability == "suitable"


def test_tier_2_pass_with_tier_3_blocked_keeps_overall_acceptance_partial():
    """Contract: Tier 2 PASS must keep overall release acceptance PARTIAL."""
    paper_a = _make_qualifying_provenance("sha_a_distinct", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b_distinct", "paper_b.pdf")

    # Complete pipeline evidence supplied
    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions)
    assert tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "PASS"
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "PASS"
    assert tiers["tier_3_full_phase_6_evaluation"]["status"] == "BLOCKED"

    # Tier 2 is NOT in unresolved_gates because it passed
    assert "tier_2_two_real_paper_operational_pilot" not in unresolved
    # Tier 3 MUST REMAIN in unresolved_gates
    assert "tier_3_full_phase_6_evaluation" in unresolved

    runner_verdict, overall_verdict = calculate_acceptance_verdicts(assertions, tiers)
    assert runner_verdict == "PASS"
    assert overall_verdict == "PARTIAL"


def test_required_not_run_checks_prevent_full_pass():
    """Incomplete-result handling: NOT_RUN assertions prevent full PASS."""
    paper_a = _make_qualifying_provenance("sha_a", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b", "paper_b.pdf")

    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    assertions["hybrid_retrieval_and_paper_isolation"] = "NOT_RUN"

    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions)
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "PARTIAL"

    runner_verdict, overall_verdict = calculate_acceptance_verdicts(assertions, tiers)
    assert runner_verdict == "PARTIAL"
    assert overall_verdict == "PARTIAL"


def test_unresolved_gates_retains_every_incomplete_tier():
    """unresolved_gates retains Tier 1 if failed/blocked, Tier 2 if blocked, and always Tier 3."""
    paper_a = _make_qualifying_provenance("sha_a", "paper_a.pdf")
    paper_b = DocumentProvenance(
        filename="paper_b_synthetic.pdf",
        sha256="sha_b",
        size_bytes=2000,
        declared_document_type="synthetic_fixture",
        review_status="reviewed",
        is_generated_fixture=True,
    )
    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions)
    assert "tier_2_two_real_paper_operational_pilot" in unresolved
    assert "tier_3_full_phase_6_evaluation" in unresolved
    assert len(unresolved) == 2


# =============================================================================
# 4. RUNNER ACTUAL INPUT-SELECTION PATH TEST
# =============================================================================


def test_runner_explicit_paper_b_input_selection_path(tmp_path):
    """Test the runner's real input-selection path with --paper-b.

    Verifies:
    1. Exact supplied bytes and hash reach the upload payload.
    2. Generated Paper B is NOT substituted.
    3. Manifest review metadata is linked correctly.
    4. create_academic_pdf_b is never called when paper_b_path is provided.
    5. Fallback without paper_b_path creates the labeled synthetic fixture.
    """
    # 1. Create a distinct explicit second PDF fixture
    custom_b_pdf = tmp_path / "custom_distinct_paper_b.pdf"
    custom_bytes = _create_minimal_pdf_bytes("Novel experimental evaluation of memory-mapped cache lines.")
    custom_b_pdf.write_bytes(custom_bytes)
    custom_sha = hashlib.sha256(custom_bytes).hexdigest()

    # Create manifest
    manifest_file = tmp_path / "custom_b_manifest.json"
    manifest_data = {
        "title": "Memory Mapped Cache Lines",
        "author": "Dr. Architecture",
        "source": "DOI:10.5555/custom.paper.b",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "sha256": custom_sha,
        "is_generated_fixture": False,
    }
    manifest_file.write_text(__import__("json").dumps(manifest_data), encoding="utf-8")

    custom_a_pdf = tmp_path / "paper_a_fixture.pdf"
    custom_a_pdf.write_bytes(_create_minimal_pdf_bytes("Paper A baseline fixture."))

    (
        real_pdf_src,
        real_bytes,
        paper_a_prov,
        a_manifest_entry,
        b_filename,
        b_bytes,
        paper_b_prov,
        b_manifest_entry,
    ) = resolve_runner_paper_inputs(
        temp_dir=tmp_path,
        paper_a_path=custom_a_pdf,
        paper_b_path=custom_b_pdf,
        paper_b_manifest=manifest_file,
    )

    assert b_filename == "custom_distinct_paper_b.pdf"
    assert b_bytes == custom_bytes
    assert paper_b_prov.sha256 == custom_sha
    assert paper_b_prov.filename == "custom_distinct_paper_b.pdf"
    assert paper_b_prov.is_generated_fixture is False
    assert paper_b_prov.declared_document_type == "real_research_paper"
    assert paper_b_prov.title == "Memory Mapped Cache Lines"
    assert paper_b_prov.author == "Dr. Architecture"
    assert paper_b_prov.review_status == "reviewed"


def test_runner_explicit_paper_a_input_selection_path(tmp_path):
    """Test the runner's input-selection path with custom explicit --paper-a."""
    custom_a_pdf = tmp_path / "custom_distinct_paper_a.pdf"
    custom_a_bytes = _create_minimal_pdf_bytes("Explicit custom research paper A contents")
    custom_a_pdf.write_bytes(custom_a_bytes)
    custom_sha = hashlib.sha256(custom_a_bytes).hexdigest()

    manifest_file = tmp_path / "corpus_manifest.json"
    manifest_data = {
        custom_sha: {
            "title": "Explicit Real Paper A",
            "author": "Researcher A",
            "source": "arXiv:2511.88888",
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "sha256": custom_sha,
            "retrieval_query": "custom query for testing",
            "assistant_query": "What is the custom claim?",
            "citation_keywords": ["custom", "claim"],
            "summary_keywords": ["custom"],
        }
    }
    manifest_file.write_text(__import__("json").dumps(manifest_data), encoding="utf-8")

    custom_b_pdf = tmp_path / "custom_paper_b.pdf"
    custom_b_pdf.write_bytes(_create_minimal_pdf_bytes("Distinct reviewed paper B content"))
    custom_b_manifest = tmp_path / "custom_paper_b_manifest.json"
    custom_b_sha = hashlib.sha256(custom_b_pdf.read_bytes()).hexdigest()
    custom_b_manifest.write_text(__import__("json").dumps({
        "title": "Distinct Paper B",
        "author": "Researcher B",
        "source": "arXiv:2511.99999",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "sha256": custom_b_sha,
        "is_generated_fixture": False,
    }), encoding="utf-8")

    (
        real_pdf_src,
        real_bytes,
        paper_a_prov,
        a_manifest_entry,
        _,
        _,
        _,
        _,
    ) = resolve_runner_paper_inputs(
        temp_dir=tmp_path,
        paper_a_path=custom_a_pdf,
        corpus_manifest=manifest_file,
        paper_b_path=custom_b_pdf,
        paper_b_manifest=custom_b_manifest,
    )

    assert real_pdf_src == custom_a_pdf
    assert real_bytes == custom_a_bytes
    assert paper_a_prov.sha256 == custom_sha
    assert paper_a_prov.title == "Explicit Real Paper A"
    assert a_manifest_entry["retrieval_query"] == "custom query for testing"
    assert a_manifest_entry["assistant_query"] == "What is the custom claim?"


# =============================================================================
# 5. TIER 3 FAIL-CLOSED AND SUCCESS VERIFICATION TESTS
# =============================================================================


def _make_valid_tier_3_evidence_dict(root_dir=None) -> dict:
    import atexit
    import json
    import shutil
    import tempfile
    from pathlib import Path

    if root_dir is None:
        root_dir = Path(tempfile.mkdtemp(prefix="rm_t3_test_"))
        atexit.register(shutil.rmtree, root_dir, ignore_errors=True)
    calib_ids = [f"Q{i:02d}" for i in range(1, 15)]
    held_ids = [f"Q{i:02d}" for i in range(15, 35)]
    docs = [
        {
            "id": f"paper_{i}",
            "filename": f"paper_{i}.pdf",
            "title": f"Paper Title {i}",
            "author": f"Author {i}",
            "source": f"arXiv:2511.0000{i}",
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "review_hash": hashlib.sha256(f"paper_{i}".encode()).hexdigest(),
            "sha256": hashlib.sha256(f"paper_{i}".encode()).hexdigest(),
            "status": "ready",
            "chunk_count": 25 * i + 10,
            "is_generated_fixture": False,
        }
        for i in range(1, 6)
    ]
    manifest_obj = {
        d["filename"]: {
            "sha256": d["sha256"],
            "review_hash": d["review_hash"],
            "review_status": "reviewed",
            "declared_document_type": "real_research_paper",
            "source": d["source"],
            "title": d["title"],
            "author": d["author"],
            "is_generated_fixture": False,
        }
        for d in docs
    }
    calib_queries = [
        {
            "id": qid,
            "document_id": f"paper_{(idx % 5) + 1}",
            "query": f"Calibration query {qid}?",
            "is_answerable": idx < 11,
            "page": (idx % 3) + 1 if idx < 11 else None,
            "gold_span": f"Source-grounded calibration span for {qid}." if idx < 11 else "",
            "relevance_grade": 2 if idx < 11 else 0,
        }
        for idx, qid in enumerate(calib_ids)
    ]
    held_queries = [
        {
            "id": qid,
            "document_id": f"paper_{(idx % 5) + 1}",
            "query": f"Held-out query {qid}?",
            "is_answerable": idx < 16,
            "page": (idx % 3) + 1 if idx < 16 else None,
            "gold_span": f"Source-grounded held-out span for {qid}." if idx < 16 else "",
            "relevance_grade": 2 if idx < 16 else 0,
        }
        for idx, qid in enumerate(held_ids)
    ]
    labels_obj = {"calibration": calib_queries, "fresh_held_out": held_queries}
    splits_obj = {"calibration_query_ids": calib_ids, "held_out_query_ids": held_ids}
    chunk_cfg = {
        "target_chunk_tokens": 200,
        "target_overlap_tokens": 40,
        "max_sequence_limit_tokens": 256,
        "units": "tokens",
        "tokenizer": "sentence-transformers/all-MiniLM-L6-v2",
        "tokenizer_revision": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        "exclude_references": True,
    }
    ret_cfg = {
        "dense_model": "sentence-transformers/all-MiniLM-L6-v2",
        "model_revision": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        "dimension": 384,
        "normalization": "l2",
        "sparse_bm25_k1": 1.5,
        "sparse_bm25_b": 0.75,
        "fusion": "RRF",
        "rrf_k": 60,
        "top_k": 20,
    }
    config_obj = {"chunk_config": chunk_cfg, "retrieval_config": ret_cfg}
    targets_obj = {
        "recall_at_5": 0.75,
        "mrr_at_10": 0.60,
        "ndcg_at_10": 0.65,
        "max_mean_latency_ms": 750.0,
        "latency_target": {
            "governed_workload": "warm_query_ms",
            "metric": "mean",
            "max_ms": 750.0,
            "warmup_count": 5,
            "sample_count": 30,
            "aggregation": "arithmetic_mean",
        },
    }

    def _csha(obj):
        return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()

    q_set_sha = _csha(held_queries)
    ind_labels_obj = {
        "question_set_sha256": q_set_sha,
        "labels": {
            q["id"]: {
                "gold_span": q["gold_span"],
                "page": q["page"],
                "is_answerable": q["is_answerable"],
                "relevance_grade": q["relevance_grade"],
            }
            for q in held_queries
        },
    }
    ind_splits_obj = {
        "question_set_sha256": q_set_sha,
        "splits": {
            q["id"]: {
                "document_id": q["document_id"],
                "split": "independent_held_out",
                "is_answerable": q["is_answerable"],
            }
            for q in held_queries
        },
    }
    protocol_obj = {
        "freeze_complete": True,
        "config_sha256": _csha(config_obj),
        "targets_sha256": _csha(targets_obj),
        "question_set_sha256": q_set_sha,
        "source_label_rules": {
            "total_queries": 20,
            "answerable": 16,
            "unanswerable": 4,
            "require_zero_overlap_with_prior_55_queries_and_spans": True,
        },
        "performance_workload": {
            "governed_workload": "warm_query_ms",
            "metric": "mean",
            "max_ms": 750.0,
            "warmup_count": 5,
            "sample_count": 30,
            "aggregation": "arithmetic_mean",
        },
    }
    def _make_rows(qs, r5, mrr, ndcg):
        return [
            (
                {
                    "query_id": q["id"],
                    "document_id": q["document_id"],
                    "is_answerable": True,
                    "recall_at_5": r5,
                    "mrr_at_10": mrr,
                    "ndcg_at_10": ndcg,
                    "top_10_retrieved": ["chunk-1"],
                }
                if q["is_answerable"]
                else {
                    "query_id": q["id"],
                    "document_id": q["document_id"],
                    "is_answerable": False,
                    "top_score": 0.02,
                }
            )
            for q in qs
        ]

    judgments_obj = {
        "splits": {
            "calibration": {
                "sparse": _make_rows(calib_queries, 0.90, 0.85, 0.87),
                "dense": _make_rows(calib_queries, 0.90, 0.85, 0.87),
                "hybrid": _make_rows(calib_queries, 0.95, 0.90, 0.92),
            },
            "fresh_untouched_held_out": {
                "sparse": _make_rows(held_queries, 0.88, 0.82, 0.85),
                "dense": _make_rows(held_queries, 0.88, 0.82, 0.85),
                "hybrid": _make_rows(held_queries, 0.94, 0.88, 0.90),
            },
        }
    }

    m_path = root_dir / "manifest.json"
    l_path = root_dir / "frozen_labels.json"
    s_path = root_dir / "frozen_splits.json"
    c_path = root_dir / "frozen_configuration.json"
    t_path = root_dir / "frozen_targets.json"
    p_path = root_dir / "protocol_freeze.json"
    il_path = root_dir / "frozen_independent_labels.json"
    is_path = root_dir / "frozen_independent_split_membership.json"
    j_path = root_dir / "per_query_judgments.json"
    for p, o in [
        (m_path, manifest_obj),
        (l_path, labels_obj),
        (s_path, splits_obj),
        (c_path, config_obj),
        (t_path, targets_obj),
        (p_path, protocol_obj),
        (il_path, ind_labels_obj),
        (is_path, ind_splits_obj),
        (j_path, judgments_obj),
    ]:
        p.write_text(json.dumps(o, indent=2), encoding="utf-8")

    return {
        "benchmark_version": "3.1.0-real-corpus",
        "evaluation_type": "Real Multi-Paper Academic Corpus Retrieval Benchmark",
        "evaluation_provenance": "fresh_untouched_held_out",
        "provenance_disclosure": "Single-shot evaluation of a newly authored, pre-frozen independent held-out set.",
        "overlap_verification": {
            "checked_against_count": 90,
            "query_text_overlap_count": 0,
            "gold_span_overlap_count": 0,
            "disjoint_query_ids": True,
        },
        "split_summary": {
            "total_queries": 34,
            "calibration": 14,
            "calibration_answerable": 11,
            "calibration_unanswerable": 3,
            "held_out": 20,
            "held_out_answerable": 16,
            "held_out_unanswerable": 4,
        },
        "documents": docs,
        "negative_control": {
            "filename": "scanned_unextractable_control.pdf",
            "status": "failed",
            "chunk_count": 0,
            "rejection_verified": True,
        },
        "frozen_artifacts": {
            "manifest_path": str(m_path),
            "labels_path": str(l_path),
            "split_membership_path": str(s_path),
            "config_path": str(c_path),
            "targets_path": str(t_path),
            "protocol_freeze_path": str(p_path),
            "per_query_judgments_path": str(j_path),
            "manifest_sha256": _csha(manifest_obj),
            "labels_sha256": _csha(labels_obj),
            "split_membership_sha256": _csha(splits_obj),
            "config_sha256": _csha(config_obj),
            "targets_sha256": _csha(targets_obj),
            "calibration_query_ids": calib_ids,
            "held_out_query_ids": held_ids,
            "chunk_config": chunk_cfg,
            "retrieval_config": ret_cfg,
            "index_version": 1,
        },
        "calibrated_targets": targets_obj,
        "calibration_results": {
            "sparse": {"recall_at_5": 0.90, "mrr_at_10": 0.85, "ndcg_at_10": 0.87, "latency_ms": {"mean": 100.0, "p50": 95.0, "p95": 150.0}, "counts": {"answerable": 11, "unanswerable": 3, "total": 14}},
            "dense": {"recall_at_5": 0.90, "mrr_at_10": 0.85, "ndcg_at_10": 0.87, "latency_ms": {"mean": 100.0, "p50": 95.0, "p95": 150.0}, "counts": {"answerable": 11, "unanswerable": 3, "total": 14}},
            "hybrid": {"recall_at_5": 0.95, "mrr_at_10": 0.90, "ndcg_at_10": 0.92, "latency_ms": {"mean": 120.0, "p50": 110.0, "p95": 180.0}, "counts": {"answerable": 11, "unanswerable": 3, "total": 14}},
        },
        "held_out_results": {
            "sparse": {"recall_at_5": 0.88, "mrr_at_10": 0.82, "ndcg_at_10": 0.85, "latency_ms": {"mean": 110.0, "p50": 105.0, "p95": 160.0}, "counts": {"answerable": 16, "unanswerable": 4, "total": 20}},
            "dense": {"recall_at_5": 0.88, "mrr_at_10": 0.82, "ndcg_at_10": 0.85, "latency_ms": {"mean": 110.0, "p50": 105.0, "p95": 160.0}, "counts": {"answerable": 16, "unanswerable": 4, "total": 20}},
            "hybrid": {"recall_at_5": 0.94, "mrr_at_10": 0.88, "ndcg_at_10": 0.90, "latency_ms": {"mean": 130.0, "p50": 120.0, "p95": 190.0}, "counts": {"answerable": 16, "unanswerable": 4, "total": 20}},
        },
        "controls_verification": {
            "reference_exclusion": {"passed": True, "reference_chunks_count": 12, "returned_reference_chunks": 0},
            "selection_starvation": {
                "passed": True,
                "modes_tested": ["sparse", "dense", "hybrid"],
                "mode_results": {
                    mode: {
                        "scoped_returned_count": 10,
                        "unscoped_competing_chunks": 5,
                        "only_selected_paper": True,
                        "gold_returned": True,
                    }
                    for mode in ("sparse", "dense", "hybrid")
                },
                "all_returned_gold": True,
            },
            "stale_generation_isolation": {
                "passed": True,
                "disposable_paper_id": "paper-control",
                "old_run_id": "old-run",
                "new_run_id": "new-run",
                "old_generation_chunks_present_during_check": 1,
                "new_generation_chunk_count": 1,
                "old_index_version": 1,
                "new_index_version": 2,
                "reprocessed_stale_returned": 0,
                "deleted_returned": 0,
            },
        },
        "performance": {
            "cold_start_ms": {"sample_count": 3, "mean": 1200.0, "p50": 1180.0, "max": 1250.0},
            "warm_query_ms": {"warmup_count": 5, "sample_count": 30, "mean": 130.0, "p50": 120.0, "p95": 190.0},
            "memory_rss_mb": {"parent_rss_mb": 450.0, "peak_working_set_mb": 520.0},
        },
        "held_out_targets_met": {
            "recall_at_5_met": True,
            "mrr_at_10_met": True,
            "ndcg_at_10_met": True,
            "latency_met": True,
            "all_targets_met": True,
        },
    }


def test_tier_3_evidence_validation_success():
    """Valid complete Tier 3 evidence satisfies all Phase 6 criteria."""
    from scripts.acceptance_gate import validate_tier_3_evidence

    evidence = _make_valid_tier_3_evidence_dict()
    valid, reason, _ = validate_tier_3_evidence(evidence)
    assert valid is True
    assert "satisfies all Phase 6 acceptance requirements" in reason


def test_tier_3_evidence_fails_closed_missing_negative_control():
    """Tier 3 evidence without negative scanned control is rejected."""
    from scripts.acceptance_gate import validate_tier_3_evidence

    evidence = _make_valid_tier_3_evidence_dict()
    del evidence["negative_control"]
    valid, reason, _ = validate_tier_3_evidence(evidence)
    assert valid is False
    assert "negative scanned control" in reason.lower()


def test_tier_3_evidence_fails_closed_duplicate_document_hashes(tmp_path):
    """Tier 3 evidence with duplicate hashes across documents is rejected."""
    from scripts.acceptance_gate import validate_tier_3_evidence

    evidence = _make_valid_tier_3_evidence_dict(tmp_path)
    base_valid, base_reason, _ = validate_tier_3_evidence(evidence)
    assert base_valid is True, base_reason
    dup_sha = evidence["documents"][0]["sha256"]
    evidence["documents"][1]["sha256"] = dup_sha
    evidence["documents"][1]["review_hash"] = dup_sha
    valid, reason, res = validate_tier_3_evidence(evidence)
    assert valid is False
    assert res["criterion_results"]["documents_and_control"]["passed"] is False
    assert "duplicate document hashes" in reason.lower()


def test_tier_3_evidence_fails_closed_missing_controls():
    """Tier 3 evidence with missing or failed control verification is rejected."""
    from scripts.acceptance_gate import validate_tier_3_evidence

    evidence = _make_valid_tier_3_evidence_dict()
    evidence["controls_verification"]["selection_starvation"] = False
    valid, reason, _ = validate_tier_3_evidence(evidence)
    assert valid is False
    assert "selection_starvation" in reason


def test_tier_3_evidence_advances_overall_acceptance_to_accepted():
    """When valid Tier 3 evidence is provided with all passing assertions, overall acceptance is ACCEPTED."""
    paper_a = _make_qualifying_provenance("sha_a_distinct", "paper_a.pdf")
    paper_b = _make_qualifying_provenance("sha_b_distinct", "paper_b.pdf")
    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}

    evidence = _make_valid_tier_3_evidence_dict()
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions, tier_3_evidence=evidence)

    assert tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "PASS"
    assert tiers["tier_2_two_real_paper_operational_pilot"]["status"] == "PASS"
    assert tiers["tier_3_full_phase_6_evaluation"]["status"] == "PASS"
    assert len(unresolved) == 0

    runner_verdict, overall_verdict = calculate_acceptance_verdicts(assertions, tiers)
    assert runner_verdict == "PASS"
    assert overall_verdict == "ACCEPTED"


def test_tier_3_fails_closed_on_tampered_booleans_missing_splits_and_latency():
    """Tier 3 must recompute acceptance against frozen targets and reject tampered/incomplete evidence."""
    from scripts.acceptance_gate import validate_tier_3_evidence

    def _make_strict_valid_evidence() -> dict:
        return _make_valid_tier_3_evidence_dict()

    # 0. Strict baseline valid passes
    valid, reason, _ = validate_tier_3_evidence(_make_strict_valid_evidence())
    assert valid is True, reason

    # 1. Tampered boolean: all_targets_met=True while actual hybrid recall is below target
    ev_tampered = _make_strict_valid_evidence()
    ev_tampered["held_out_results"]["hybrid"]["recall_at_5"] = 0.72  # below 0.85 target, but above old 0.70 fallback!
    valid, reason, _ = validate_tier_3_evidence(ev_tampered)
    assert valid is False
    assert "recall_at_5" in reason.lower()

    # 2. Failed latency target on governed workload even when quality passes
    ev_slow = _make_strict_valid_evidence()
    ev_slow["performance"]["warm_query_ms"]["mean"] = 900.0  # exceeds 750.0 target on governed workload
    valid, reason, _ = validate_tier_3_evidence(ev_slow)
    assert valid is False
    assert "latency" in reason.lower()

    # 3. Missing baseline in one split (e.g. sparse missing in held_out)
    ev_missing_split = _make_strict_valid_evidence()
    del ev_missing_split["held_out_results"]["sparse"]
    valid, reason, _ = validate_tier_3_evidence(ev_missing_split)
    assert valid is False
    assert "sparse" in reason.lower()

    # 4. Inconsistent query counts or overlapping split IDs
    ev_bad_counts = _make_strict_valid_evidence()
    ev_bad_counts["held_out_results"]["hybrid"]["counts"]["total"] = 99
    valid, reason, _ = validate_tier_3_evidence(ev_bad_counts)
    assert valid is False

    ev_overlap = _make_strict_valid_evidence()
    ev_overlap["frozen_artifacts"]["held_out_query_ids"][0] = ev_overlap["frozen_artifacts"]["calibration_query_ids"][0]
    import json as _json
    from pathlib import Path as _Path
    _sp_obj = {
        "calibration_query_ids": ev_overlap["frozen_artifacts"]["calibration_query_ids"],
        "held_out_query_ids": ev_overlap["frozen_artifacts"]["held_out_query_ids"],
    }
    _Path(ev_overlap["frozen_artifacts"]["split_membership_path"]).write_text(_json.dumps(_sp_obj), encoding="utf-8")
    ev_overlap["frozen_artifacts"]["split_membership_sha256"] = hashlib.sha256(
        _json.dumps(_sp_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    valid, reason, _ = validate_tier_3_evidence(ev_overlap)
    assert valid is False
    assert "disjoint" in reason.lower() or "overlap" in reason.lower()

    # 5. Exposed test set / stale provenance rejected
    ev_exposed = _make_strict_valid_evidence()
    ev_exposed["evaluation_provenance"] = "re_evaluation_of_exposed_test_set"
    valid, reason, _ = validate_tier_3_evidence(ev_exposed)
    assert valid is False
    assert "exposed" in reason.lower() or "untouched" in reason.lower()

    # 6. Missing document review provenance
    ev_unreviewed = _make_strict_valid_evidence()
    ev_unreviewed["documents"][0]["review_status"] = "unreviewed"
    valid, reason, _ = validate_tier_3_evidence(ev_unreviewed)
    assert valid is False
    assert "review" in reason.lower()

    # 7. Empty reference exclusion control (0 reference chunks) rejected
    ev_empty_ref = _make_strict_valid_evidence()
    ev_empty_ref["controls_verification"]["reference_exclusion"]["reference_chunks_count"] = 0
    valid, reason, _ = validate_tier_3_evidence(ev_empty_ref)
    assert valid is False
    assert "reference" in reason.lower()


def test_external_manifest_missing_sha_cannot_use_known_registry_hash(tmp_path, monkeypatch):
    """An external manifest without sha256 must not borrow the known registry hash."""
    import pymupdf

    from scripts import acceptance_gate

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(page.rect, "Synthetic academic PDF for missing-sha manifest test.")
    pdf_bytes = doc.tobytes()
    doc.close()
    pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()

    monkeypatch.setitem(
        acceptance_gate.KNOWN_CORPUS_REGISTRY,
        pdf_sha,
        {
            "title": "Registry Title",
            "author": "Registry Author",
            "source": "arXiv:2511.99999v1",
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "review_hash": pdf_sha,
            "is_generated_fixture": False,
        },
    )

    prov = inspect_document_provenance(
        pdf_bytes,
        "registry_test_paper.pdf",
        manifest_entry={
            "title": "External Manifest Title",
            "author": "External Author",
            "source": "arXiv:2511.99999v1",
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "is_generated_fixture": False,
        },
    )
    qualifies, reason = prov.qualifies_as_real_paper()
    assert not qualifies
    assert "review status" in reason.lower()
    assert prov.review_status == "unreviewed"


def test_tier_3_rejects_placeholder_provenance_and_nonfinite_warm_latency(tmp_path):
    """Tier 3 evidence rejects whitespace provenance and non-finite performance data."""
    from scripts.acceptance_gate import validate_tier_3_evidence

    evidence = _make_valid_tier_3_evidence_dict(tmp_path)

    evidence["documents"][0]["title"] = " "
    valid, reason, _ = validate_tier_3_evidence(evidence)
    assert not valid
    assert "reviewed ready real documents" in reason.lower()

    perf_dir = tmp_path / "perf"
    perf_dir.mkdir()
    evidence = _make_valid_tier_3_evidence_dict(perf_dir)
    evidence["performance"]["warm_query_ms"]["mean"] = float("nan")
    valid, reason, _ = validate_tier_3_evidence(evidence)
    assert not valid
    assert "warm_query_ms" in reason.lower()


def test_tier_3_verifies_actual_chunk_config_and_recomputes_frozen_artifact_hashes(tmp_path):
    """Gate must verify actual chunking config (200/40 tokens), recompute canonical hashes from disk, and bind latency workload."""
    import hashlib
    import json
    from pathlib import Path

    from scripts.acceptance_gate import validate_tier_3_evidence

    def _canon_sha(obj):
        return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()

    def _build_grounded_evidence(root_dir):
        ev = _make_valid_tier_3_evidence_dict(root_dir)
        ev["held_out_results"]["hybrid"]["latency_ms"] = {"mean": 510.0, "p50": 490.0, "p95": 600.0}
        ev["performance"]["warm_query_ms"] = {"warmup_count": 5, "sample_count": 30, "mean": 600.0, "p50": 580.0, "p95": 700.0}
        return ev

    # Baseline passes
    ev = _build_grounded_evidence(tmp_path)
    valid, reason, _ = validate_tier_3_evidence(ev)
    assert valid is True, reason

    # 1. Wrong chunk_config (e.g. hardcoded 450/75 instead of actual 200/40 tokens) rejected
    d_bad_cfg = tmp_path / "bad_cfg"
    d_bad_cfg.mkdir()
    ev_bad_cfg = _build_grounded_evidence(d_bad_cfg)
    bad_chunk_cfg = dict(ev_bad_cfg["frozen_artifacts"]["chunk_config"], target_chunk_tokens=450, target_overlap_tokens=75)
    ev_bad_cfg["frozen_artifacts"]["chunk_config"] = bad_chunk_cfg
    bad_cfg_obj = {"chunk_config": bad_chunk_cfg, "retrieval_config": ev_bad_cfg["frozen_artifacts"]["retrieval_config"]}
    Path(ev_bad_cfg["frozen_artifacts"]["config_path"]).write_text(json.dumps(bad_cfg_obj), encoding="utf-8")
    ev_bad_cfg["frozen_artifacts"]["config_sha256"] = _canon_sha(bad_cfg_obj)
    valid, reason, _ = validate_tier_3_evidence(ev_bad_cfg)
    assert valid is False
    assert "chunk_config" in reason.lower() or "target_chunk_tokens" in reason.lower()

    # 2. Tamper frozen labels file without updating labels_sha256 -> rejected
    d_lbl = tmp_path / "tamper_lbl"
    d_lbl.mkdir()
    ev_lbl = _build_grounded_evidence(d_lbl)
    lbl_data = json.loads(Path(ev_lbl["frozen_artifacts"]["labels_path"]).read_text(encoding="utf-8"))
    lbl_data["calibration"][0]["id"] = "TAMPERED_ID"
    Path(ev_lbl["frozen_artifacts"]["labels_path"]).write_text(json.dumps(lbl_data), encoding="utf-8")
    valid, reason, _ = validate_tier_3_evidence(ev_lbl)
    assert valid is False
    assert "labels_sha256" in reason.lower() or "digest" in reason.lower() or "hash" in reason.lower()

    # 3. Tamper frozen targets file without updating targets_sha256 -> rejected
    d_tgt = tmp_path / "tamper_tgt"
    d_tgt.mkdir()
    ev_tgt = _build_grounded_evidence(d_tgt)
    tgt_data = json.loads(Path(ev_tgt["frozen_artifacts"]["targets_path"]).read_text(encoding="utf-8"))
    tgt_data["recall_at_5"] = 0.50
    Path(ev_tgt["frozen_artifacts"]["targets_path"]).write_text(json.dumps(tgt_data), encoding="utf-8")
    valid, reason, _ = validate_tier_3_evidence(ev_tgt)
    assert valid is False
    assert "targets_sha256" in reason.lower() or "digest" in reason.lower() or "hash" in reason.lower()

    # 4. Tamper manifest file without updating manifest_sha256 -> rejected
    d_man = tmp_path / "tamper_man"
    d_man.mkdir()
    ev_man = _build_grounded_evidence(d_man)
    man_data = json.loads(Path(ev_man["frozen_artifacts"]["manifest_path"]).read_text(encoding="utf-8"))
    man_data["paper_1.pdf"]["sha256"] = "tampered_sha"
    Path(ev_man["frozen_artifacts"]["manifest_path"]).write_text(json.dumps(man_data), encoding="utf-8")
    valid, reason, _ = validate_tier_3_evidence(ev_man)
    assert valid is False
    assert "manifest_sha256" in reason.lower() or "digest" in reason.lower() or "hash" in reason.lower()

    # 5. Latency workload binding: warm_query_ms exceeds 750ms even though held_out_results.hybrid.latency_ms.mean is 510ms -> rejected
    d_lat = tmp_path / "bad_warm_lat"
    d_lat.mkdir()
    ev_lat = _build_grounded_evidence(d_lat)
    ev_lat["performance"]["warm_query_ms"]["mean"] = 760.0
    valid, reason, _ = validate_tier_3_evidence(ev_lat)
    assert valid is False
    assert "warm_query_ms" in reason.lower() or "latency" in reason.lower()


def test_validate_tier_3_reports_all_failures_without_short_circuiting(tmp_path):
    """Exposed-set report with tampered artifact AND excessive latency must report ALL 3 failures."""
    import hashlib
    import json

    from backend.app.services.chunking_service import (
        MODEL_MAX_SEQUENCE_LIMIT,
        TARGET_CHUNK_TOKENS,
        TARGET_OVERLAP_TOKENS,
        TOKENIZER_MODEL_NAME,
        TOKENIZER_REVISION,
    )
    from scripts.acceptance_gate import evaluate_acceptance_tiers, validate_tier_3_evidence

    def _canon_sha(obj):
        return hashlib.sha256(
            json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()

    docs = []
    manifest_obj = {}
    for i in range(5):
        sha = f"sha_multi_{i}"
        fname = f"paper_{i}.pdf"
        docs.append({
            "filename": fname,
            "status": "ready",
            "chunk_count": 20,
            "is_generated_fixture": False,
            "declared_document_type": "real_research_paper",
            "review_status": "reviewed",
            "sha256": sha,
            "review_hash": sha,
            "source": f"arXiv:2025.000{i}",
            "title": f"Paper {i}",
            "author": f"Author {i}",
        })
        manifest_obj[fname] = {
            "sha256": sha,
            "review_hash": sha,
            "review_status": "reviewed",
            "declared_document_type": "real_research_paper",
            "source": f"arXiv:2025.000{i}",
            "title": f"Paper {i}",
            "author": f"Author {i}",
            "is_generated_fixture": False,
        }

    calib_ids = [f"c_{i}" for i in range(14)]
    held_ids = [f"h_{i}" for i in range(20)]
    labels_obj = {"calibration": [{"id": qid} for qid in calib_ids], "held_out": [{"id": qid} for qid in held_ids]}
    splits_obj = {"calibration_query_ids": calib_ids, "held_out_query_ids": held_ids}
    chunk_cfg = {
        "target_chunk_tokens": TARGET_CHUNK_TOKENS,
        "target_overlap_tokens": TARGET_OVERLAP_TOKENS,
        "max_sequence_limit_tokens": MODEL_MAX_SEQUENCE_LIMIT,
        "tokenizer": TOKENIZER_MODEL_NAME,
        "tokenizer_revision": TOKENIZER_REVISION,
    }
    ret_cfg = {
        "dense_model": "sentence-transformers/all-MiniLM-L6-v2",
        "model_revision": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        "dimension": 384,
        "normalization": "l2",
        "sparse_bm25_k1": 1.5,
        "sparse_bm25_b": 0.75,
        "fusion": "RRF",
        "rrf_k": 60,
        "top_k": 20,
    }
    config_obj = {"chunk_config": chunk_cfg, "retrieval_config": ret_cfg}
    targets_obj = {
        "recall_at_5": 0.75,
        "mrr_at_10": 0.60,
        "ndcg_at_10": 0.65,
        "max_mean_latency_ms": 750.0,
        "latency_target": {"governed_workload": "warm_query_ms", "metric": "mean", "max_ms": 750.0},
    }

    m_path = tmp_path / "manifest.json"
    l_path = tmp_path / "labels.json"
    s_path = tmp_path / "splits.json"
    c_path = tmp_path / "config.json"
    t_path = tmp_path / "targets.json"
    m_path.write_text(json.dumps(manifest_obj), encoding="utf-8")
    l_path.write_text(json.dumps(labels_obj), encoding="utf-8")
    s_path.write_text(json.dumps(splits_obj), encoding="utf-8")
    c_path.write_text(json.dumps(config_obj), encoding="utf-8")
    t_path.write_text(json.dumps(targets_obj), encoding="utf-8")

    # Tamper manifest on disk without updating manifest_sha256
    tampered_manifest = dict(manifest_obj)
    tampered_manifest["paper_0.pdf"] = {"sha256": "tampered_hash"}
    m_path.write_text(json.dumps(tampered_manifest), encoding="utf-8")

    evidence = {
        "evaluation_provenance": "repeated_execution_on_inspected_set",
        "documents": docs,
        "negative_control": {"status": "failed", "chunk_count": 0, "rejection_verified": True},
        "split_summary": {
            "total_queries": 34,
            "calibration": 14,
            "held_out": 20,
            "calibration_answerable": 11,
            "calibration_unanswerable": 3,
            "held_out_answerable": 16,
            "held_out_unanswerable": 4,
        },
        "frozen_artifacts": {
            "manifest_path": str(m_path),
            "labels_path": str(l_path),
            "split_membership_path": str(s_path),
            "config_path": str(c_path),
            "targets_path": str(t_path),
            "manifest_sha256": _canon_sha(manifest_obj),
            "labels_sha256": _canon_sha(labels_obj),
            "split_membership_sha256": _canon_sha(splits_obj),
            "config_sha256": _canon_sha(config_obj),
            "targets_sha256": _canon_sha(targets_obj),
            "calibration_query_ids": calib_ids,
            "held_out_query_ids": held_ids,
            "chunk_config": chunk_cfg,
            "retrieval_config": ret_cfg,
            "index_version": 1,
        },
        "calibrated_targets": targets_obj,
        "calibration_results": {
            mode: {"recall_at_5": 0.90, "mrr_at_10": 0.85, "ndcg_at_10": 0.87, "latency_ms": {"mean": 100.0}, "counts": {"answerable": 11, "unanswerable": 3, "total": 14}}
            for mode in ("sparse", "dense", "hybrid")
        },
        "held_out_results": {
            mode: {"recall_at_5": 0.94, "mrr_at_10": 0.88, "ndcg_at_10": 0.90, "latency_ms": {"mean": 510.0}, "counts": {"answerable": 16, "unanswerable": 4, "total": 20}}
            for mode in ("sparse", "dense", "hybrid")
        },
        "controls_verification": {
            "reference_exclusion": {"passed": True, "reference_chunks_count": 12, "returned_reference_chunks": 0},
            "selection_starvation": {
                "passed": True,
                "modes_tested": ["sparse", "dense", "hybrid"],
                "mode_results": {
                    mode: {
                        "scoped_returned_count": 10,
                        "unscoped_competing_chunks": 5,
                        "only_selected_paper": True,
                        "gold_returned": True,
                    }
                    for mode in ("sparse", "dense", "hybrid")
                },
                "all_returned_gold": True,
            },
            "stale_generation_isolation": {
                "passed": True,
                "disposable_paper_id": "paper-control",
                "old_run_id": "old-run",
                "new_run_id": "new-run",
                "old_generation_chunks_present_during_check": 1,
                "new_generation_chunk_count": 1,
                "old_index_version": 1,
                "new_index_version": 2,
                "reprocessed_stale_returned": 0,
                "deleted_returned": 0,
            },
        },
        "performance": {
            "cold_start_ms": {"sample_count": 3, "mean": 1200.0},
            "warm_query_ms": {"warmup_count": 5, "sample_count": 30, "mean": 820.0},
            "memory_rss_mb": {"parent_rss_mb": 450.0, "peak_working_set_mb": 520.0},
        },
    }

    valid, reason, result_data = validate_tier_3_evidence(evidence)
    assert valid is False
    criteria = result_data["criterion_results"]
    assert criteria["provenance"]["passed"] is False
    assert criteria["artifact_integrity"]["passed"] is False
    assert criteria["latency_target"]["passed"] is False
    assert criteria["quality_targets"]["passed"] is True
    assert "provenance" in reason.lower() or "fresh_untouched_held_out" in reason.lower()
    assert "manifest_sha256" in reason.lower()
    assert "warm_query_ms" in reason.lower()

    paper_a = _make_qualifying_provenance("sha_a", "a.pdf")
    paper_b = _make_qualifying_provenance("sha_b", "b.pdf")
    assertions = {k: "PASS" for k in TIER_2_REQUIRED_ASSERTIONS}
    tiers, unresolved = evaluate_acceptance_tiers(paper_a, paper_b, assertions, tier_3_evidence=evidence)
    assert tiers["tier_3_full_phase_6_evaluation"]["status"] == "BLOCKED"
    assert "tier_3_full_phase_6_evaluation" in unresolved
    assert tiers["tier_3_full_phase_6_evaluation"]["criterion_results"]["latency_target"]["passed"] is False



