"""Acceptance Gate and Corpus Provenance Verification Engine.

Provides explicit content-bound provenance validation, corpus duplicate detection,
and fail-closed three-tier gate evaluation for ResearchMind AI release acceptance.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_JSON_INPUT_ERRORS = (OSError, UnicodeDecodeError, json.JSONDecodeError)
_PDF_INPUT_ERRORS = (pymupdf.FileDataError, pymupdf.EmptyFileError, OSError, UnicodeDecodeError)

KNOWN_CORPUS_REGISTRY: dict[str, dict[str, Any]] = {
    "a29a32a9a930b52037516bd4b5708a569b0e206c72bbb7973b0f79ace7e21b91": {
        "filename": "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf",
        "title": "The current state of open access",
        "author": "Shigeki SUGITA (Kyoto University Library)",
        "source": "arXiv:2511.13754v1",
        "declared_document_type": "real_research_paper",
        "review_status": "reviewed",
        "extraction_suitability": "suitable",
        "is_generated_fixture": False,
        "page_count": 4,
        "sha256": "a29a32a9a930b52037516bd4b5708a569b0e206c72bbb7973b0f79ace7e21b91",
        "review_hash": "a29a32a9a930b52037516bd4b5708a569b0e206c72bbb7973b0f79ace7e21b91",
    }
}


def _is_non_placeholder(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    normalized = " ".join(value.strip().lower().split())
    return bool(normalized) and normalized not in {
        "unknown",
        "unspecified",
        "unknown document",
        "unknown author",
        "not specified",
        "n/a",
        "na",
    }

TIER_1_REQUIRED_ASSERTIONS: frozenset[str] = frozenset(
    {
        "disposable_env_setup",
        "real_pdf_discovery_and_hashing",
        "workspace_creation_and_management",
        "real_paper_upload",
        "real_worker_pipeline_execution",
        "real_embeddings_contract_verification",
        "real_index_faiss_bm25_contract_verification",
        "provenance_pdf_text_verification",
        "pdf_streaming_and_range_requests",
        "quality_center_pages_and_chunks",
        "assistant_grounded_answer_and_citations",
        "assistant_calibrated_honest_abstention",
        "explorer_summary_verification",
        "docx_report_generation_and_inspection",
        "path_traversal_route_guard",
        "path_traversal_stored_path_guard",
        "fail_empty_workspace_name",
        "fail_duplicate_workspace_name",
        "fail_corrupt_pdf_rejected",
        "fail_zero_byte_pdf_rejected",
        "fail_duplicate_paper_rejected",
        "fail_404_error_envelope",
        "security_sanitizer_path_guard",
    }
)

TIER_2_REQUIRED_ASSERTIONS: frozenset[str] = frozenset(
    {
        *TIER_1_REQUIRED_ASSERTIONS,
        "multi_paper_setup",
        "hybrid_retrieval_and_paper_isolation",
        "explorer_comparison_matrix_verification",
        "deletion_cleanup",
    }
)


@dataclasses.dataclass
class DocumentProvenance:
    """Document metadata and review status tied strictly to cryptographic hash."""

    filename: str
    sha256: str
    size_bytes: int
    title: str = "Unknown Document"
    author: str = "Unknown Author"
    source: str = "unknown"
    declared_document_type: str = "unknown"  # real_research_paper, synthetic_fixture, unknown
    review_status: str = "unreviewed"  # reviewed, unreviewed, rejected, mismatched_hash
    extraction_suitability: str = "suitable"  # suitable, unextractable_scanned, corrupt
    is_generated_fixture: bool = False
    page_count: int = 0
    extracted_word_count: int = 0  # Diagnostic only — not proof of authenticity
    review_hash: str | None = None  # Expected hash tied to the review

    def qualifies_as_real_paper(self) -> tuple[bool, str]:
        """Evaluates whether document qualifies for a real-document gate."""
        if self.is_generated_fixture:
            return False, "Document is marked as a generated fixture"
        if self.declared_document_type != "real_research_paper":
            return (
                False,
                f"Declared document type is '{self.declared_document_type}' (expected 'real_research_paper')",
            )
        if self.review_status != "reviewed":
            return (
                False,
                f"Review status is '{self.review_status}' (requires explicit 'reviewed' status)",
            )
        if not self.review_hash:
            return False, "Missing review hash in provenance metadata"
        if self.review_hash.lower() != self.sha256.lower():
            return False, f"Review hash mismatch: expected {self.review_hash}, actual is {self.sha256}"
        if not _is_non_placeholder(self.source):
            return False, "Provenance source is unknown or missing (requires genuine arXiv ID, DOI, or source)"
        if not _is_non_placeholder(self.title):
            return False, "Provenance title is unknown or missing"
        if not _is_non_placeholder(self.author):
            return False, "Provenance author is unknown or missing"
        if self.extraction_suitability != "suitable":
            return (
                False,
                f"Extraction suitability is '{self.extraction_suitability}' (expected 'suitable')",
            )
        return True, "Document meets explicit provenance and review requirements"

    def to_dict(self) -> dict[str, Any]:
        """Serializes provenance information for reporting."""
        qualifies, reason = self.qualifies_as_real_paper()
        return {
            "filename": self.filename,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "title": self.title,
            "author": self.author,
            "source": self.source,
            "declared_document_type": self.declared_document_type,
            "review_status": self.review_status,
            "review_hash": self.review_hash,
            "extraction_suitability": self.extraction_suitability,
            "is_generated_fixture": self.is_generated_fixture,
            "page_count": self.page_count,
            "extraction_diagnostic_word_count": self.extracted_word_count,
            "qualifies_as_real_paper": qualifies,
            "qualification_reason": reason,
            "review_evidence": {
                "content_hash_matches_review": (
                    self.review_hash.lower() == self.sha256.lower()
                    if isinstance(self.review_hash, str) and isinstance(self.sha256, str)
                    else False
                ),
                "has_declared_source": _is_non_placeholder(self.source),
                "is_reviewed_real_paper": qualifies,
            },
        }


def extract_word_count_diagnostic(pdf_bytes: bytes) -> tuple[int, int]:
    """Diagnostic extractor: returns (page_count, word_count) without inferring authenticity."""
    doc = None
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        page_count = len(doc)
        total_text = " ".join(doc[p].get_text("text") for p in range(page_count))
        word_count = len(total_text.split())
        return page_count, word_count
    except _PDF_INPUT_ERRORS:
        return 0, 0
    finally:
        if doc is not None:
            doc.close()


def inspect_document_provenance(
    pdf_bytes: bytes,
    filename: str,
    manifest_entry: dict[str, Any] | None = None,
    is_generated_fixture: bool = False,
) -> DocumentProvenance:
    """Builds a DocumentProvenance record using bytes, known registry, and optional manifest.

    Binds review status strictly to the content SHA-256 hash. A manifest entry cannot
    grant 'reviewed' status without providing a matching expected sha256.
    """
    actual_sha = hashlib.sha256(pdf_bytes).hexdigest()
    pages, words = extract_word_count_diagnostic(pdf_bytes)

    # 1. Start from known registry if available (strictly by actual SHA256)
    known = KNOWN_CORPUS_REGISTRY.get(actual_sha, {})

    # 2. Inspect manifest entry if provided
    manifest = manifest_entry or {}
    # External manifests distinguish content sha256 from an explicit review
    # binding.  Registry hashes are usable only when no external manifest exists.
    manifest_sha = manifest.get("sha256")
    explicit_review_hash = manifest.get("review_hash")
    expected_sha = explicit_review_hash if explicit_review_hash else manifest_sha
    if not manifest:
        expected_sha = known.get("sha256")

    # Evaluate review status based on hash binding
    if is_generated_fixture:
        review_status = "reviewed"
        declared_type = "synthetic_fixture"
        effective_source = manifest.get("source", "generated_fixture")
    elif known and not manifest:
        review_status = known.get("review_status", "unreviewed")
        declared_type = known.get("declared_document_type", "unknown")
        effective_source = known.get("source", "unknown")
    elif manifest:
        # Externally supplied manifest entry: MUST provide expected sha256 matching actual bytes
        if not manifest_sha or not isinstance(manifest_sha, str):
            review_status = "unreviewed"
            declared_type = manifest.get("declared_document_type", "unknown")
            effective_source = manifest.get("source", "unknown")
        elif manifest_sha.lower() != actual_sha.lower():
            review_status = "mismatched_hash"
            declared_type = manifest.get("declared_document_type", "unknown")
            effective_source = manifest.get("source", "unknown")
        elif explicit_review_hash is not None and (
            not isinstance(explicit_review_hash, str)
            or explicit_review_hash.lower() != actual_sha.lower()
        ):
            review_status = "mismatched_hash"
            declared_type = manifest.get("declared_document_type", "unknown")
            effective_source = manifest.get("source", "unknown")
        else:
            review_status = manifest.get("review_status", "unreviewed")
            declared_type = manifest.get("declared_document_type", "unknown")
            effective_source = manifest.get("source", "unknown")
    else:
        review_status = "unreviewed"
        declared_type = "unknown"
        effective_source = "unknown"

    prov = DocumentProvenance(
        filename=filename,
        sha256=actual_sha,
        size_bytes=len(pdf_bytes),
        page_count=pages or manifest.get("page_count") or known.get("page_count", 0),
        extracted_word_count=words,
        title=(manifest.get("title") or "") if manifest else known.get("title", filename),
        author=manifest.get("author") or known.get("author", "Unknown Author"),
        source=effective_source,
        declared_document_type=declared_type,
        review_status=review_status,
        review_hash=expected_sha,
        extraction_suitability=(
            manifest.get("extraction_suitability")
            or known.get("extraction_suitability", "suitable" if words > 0 else "unextractable_scanned")
        ),
        is_generated_fixture=is_generated_fixture
        or manifest.get("is_generated_fixture", known.get("is_generated_fixture", False)),
    )
    return prov


def load_corpus_manifest_file(manifest_path: Path | str) -> dict[str, dict[str, Any]]:
    """Loads a corpus manifest mapping SHA256 or filename to provenance dictionaries."""
    m_path = Path(manifest_path)
    if not m_path.exists():
        raise FileNotFoundError(f"Manifest file not found: {m_path}")
    with open(m_path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        mapping: dict[str, dict[str, Any]] = {}
        for item in data:
            if not isinstance(item, dict):
                raise ValueError("Corpus manifest list entries must be objects.")
            sha = item.get("sha256")
            filename = item.get("filename")
            key = filename or sha
            if key:
                mapping[key] = item
            if sha:
                mapping[sha] = item
        return mapping
    elif isinstance(data, dict):
        return data
    raise ValueError(f"Unsupported manifest format in {manifest_path}")


def _evaluate_tier_assertions(
    required_ids: frozenset[str],
    assertions: dict[str, str],
) -> tuple[str, str]:
    """Validates required assertion IDs against the assertion dictionary in a fail-closed manner."""
    if not assertions:
        return "NOT_RUN", "Empty assertion set; no pipeline assertions executed."

    executed = {req: assertions[req] for req in required_ids if req in assertions}
    if not executed:
        return "NOT_RUN", f"None of the required {len(required_ids)} tier assertions have been executed."

    failed = sorted(req for req, status in executed.items() if status == "FAIL")
    if failed:
        return "FAIL", f"Required assertion(s) failed: {', '.join(failed[:5])}"

    missing = [req for req in sorted(required_ids) if req not in assertions]
    if missing:
        return "PARTIAL", f"Missing {len(missing)} required tier assertion(s): {', '.join(missing[:5])}"

    blocked = [req for req in sorted(required_ids) if assertions.get(req) == "BLOCKED"]
    if blocked:
        return "BLOCKED", f"Required assertion(s) blocked: {', '.join(blocked[:5])}"

    not_run = [req for req in sorted(required_ids) if assertions.get(req) == "NOT_RUN"]
    if not_run:
        return "PARTIAL", f"Required assertion(s) not run: {', '.join(not_run[:5])}"

    invalid = [req for req in sorted(required_ids) if assertions.get(req) not in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")]
    if invalid:
        return "PARTIAL", f"Required assertion(s) have invalid status: {', '.join(invalid[:5])}"

    return "PASS", f"All {len(required_ids)} required tier assertions passed."


def validate_tier_3_evidence(
    evidence: dict[str, Any] | Path | str | None,
) -> tuple[bool, str, dict[str, Any]]:
    """Validates Tier 3 Phase 6 real-corpus evaluation evidence in a strict, fail-closed manner.

    Requires:
    1. Valid evidence dictionary or JSON file path.
    2. >= 5 distinct reviewed real documents with review_status='reviewed', review_hash==sha256,
       valid source/title/author, status='ready', and chunk_count > 0.
    3. Negative scanned control verified rejected (status='failed', chunk_count=0, rejection_verified=True).
    4. Fresh untouched held-out provenance (rejects exposed test-set re-evaluation alone).
    5. Frozen artifacts (manifest, labels, split_membership, config, targets hashes) and disjoint split IDs.
    6. Consistent query totals (30-50 across calibration + held-out, >=5 unanswerable).
    7. All three baselines (sparse, dense, hybrid) in BOTH calibration and held-out splits with finite [0,1] metrics.
    8. Structured control evidence (reference_exclusion with >0 ref chunks, selection_starvation across all 3 modes,
       stale_generation_isolation with 0 stale/deleted chunks returned).
    9. Valid performance observations (cold_start_ms, warm_query_ms, memory_rss_mb).
    10. Recomputed quality AND latency acceptance against declared calibrated_targets (no fallback thresholds,
        never trusts held_out_targets_met booleans).
    """
    import math

    if evidence is None:
        msg = "No Tier 3 evaluation evidence provided."
        return False, msg, {"criterion_results": {"evidence_input": {"passed": False, "failures": [msg]}}, "failures": [msg]}

    data: dict[str, Any] = {}
    if isinstance(evidence, (str, Path)):
        p = Path(evidence)
        if not p.exists():
            msg = f"Tier 3 evidence file does not exist: {p}"
            return False, msg, {"criterion_results": {"evidence_input": {"passed": False, "failures": [msg]}}, "failures": [msg]}
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except _JSON_INPUT_ERRORS as err:
            msg = f"Failed to parse Tier 3 evidence JSON: {err}"
            return False, msg, {"criterion_results": {"evidence_input": {"passed": False, "failures": [msg]}}, "failures": [msg]}
    elif isinstance(evidence, dict):
        data = evidence
    else:
        msg = f"Invalid Tier 3 evidence type: {type(evidence)}"
        return False, msg, {"criterion_results": {"evidence_input": {"passed": False, "failures": [msg]}}, "failures": [msg]}

    if not isinstance(data, dict):
        msg = "Tier 3 evidence report top-level JSON value must be an object."
        return False, msg, {"criterion_results": {"evidence_input": {"passed": False, "failures": [msg]}}, "failures": [msg]}

    criterion_results: dict[str, dict[str, Any]] = {}
    all_failures: list[str] = []

    def _record(name: str, errs: list[str]) -> None:
        criterion_results[name] = {"passed": len(errs) == 0, "failures": errs}
        all_failures.extend(errs)

    def _is_finite_number(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def _is_plain_int(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    def _normalized_sha256(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        normalized = value.strip().lower()
        return normalized if re.fullmatch(r"[0-9a-f]{64}", normalized) else None

    structure_errs: list[str] = []
    for section_name in (
        "frozen_artifacts",
        "calibration_results",
        "held_out_results",
        "controls_verification",
        "performance",
        "calibrated_targets",
        "split_summary",
    ):
        if section_name in data and not isinstance(data[section_name], dict):
            structure_errs.append(f"Tier 3 evidence section '{section_name}' must be a JSON object.")
    for section_name in ("documents", "papers"):
        if section_name in data and not isinstance(data[section_name], (dict, list)):
            structure_errs.append(f"Tier 3 evidence section '{section_name}' must be an object or list.")
    _record("evidence_structure", structure_errs)
    if structure_errs:
        result_data = dict(data)
        result_data["criterion_results"] = criterion_results
        result_data["failures"] = all_failures
        return False, "; ".join(all_failures), result_data

    # 1. Document provenance, count, and negative control check
    doc_errs: list[str] = []
    docs = data.get("documents") or data.get("papers") or []
    if isinstance(docs, dict):
        doc_list = list(docs.values())
    elif isinstance(docs, list):
        doc_list = docs
    else:
        doc_list = []
        doc_errs.append("Invalid documents structure in Tier 3 evidence.")

    ready_real_docs = []
    for d in doc_list:
        if not isinstance(d, dict):
            continue
        sha = d.get("sha256")
        rev_hash = d.get("review_hash")
        source = d.get("source")
        title = d.get("title")
        author = d.get("author")
        has_valid_provenance = (
            _is_non_placeholder(source)
            and _is_non_placeholder(title)
            and _is_non_placeholder(author)
        )
        if (
            d.get("status") == "ready"
            and _is_plain_int(d.get("chunk_count"))
            and d.get("chunk_count") > 0
            and not d.get("is_generated_fixture", False)
            and d.get("declared_document_type") == "real_research_paper"
            and d.get("review_status") == "reviewed"
            and isinstance(sha, str)
            and bool(sha.strip())
            and isinstance(rev_hash, str)
            and rev_hash.strip().lower() == sha.strip().lower()
            and has_valid_provenance
        ):
            ready_real_docs.append(d)

    if len(ready_real_docs) < 5:
        doc_errs.append(
            f"Evidence contains {len(ready_real_docs)} reviewed ready real documents with valid provenance (expected >= 5)."
        )

    doc_shas = {
        normalized_sha
        for d in ready_real_docs
        if (normalized_sha := _normalized_sha256(d.get("sha256") or d.get("hash_sha256"))) is not None
    }
    if len(ready_real_docs) >= 5 and len(doc_shas) < 5:
        doc_errs.append(
            f"Evidence contains duplicate document hashes: {len(doc_shas)} distinct hashes across {len(ready_real_docs)} documents."
        )

    neg_control = data.get("negative_control")
    if not neg_control and isinstance(docs, dict):
        neg_control = docs.get("scanned_negative_control")
    if not neg_control:
        doc_errs.append("Negative scanned control evidence is missing from benchmark report.")
    elif not isinstance(neg_control, dict):
        doc_errs.append("Negative scanned control evidence must be a JSON object.")
    else:
        if neg_control.get("status") != "failed":
            doc_errs.append(f"Negative control was not rejected (status: {neg_control.get('status')}).")
        chunk_count = neg_control.get("chunk_count")
        if not _is_plain_int(chunk_count) or chunk_count != 0:
            doc_errs.append(
                f"Negative control chunk_count must be the exact integer 0 (got {chunk_count!r})."
            )
        if neg_control.get("rejection_verified") is not True:
            doc_errs.append("Negative control rejection was not explicitly verified.")
    _record("documents_and_control", doc_errs)

    # 2. Provenance check
    prov_errs: list[str] = []
    eval_prov = data.get("evaluation_provenance")
    if eval_prov != "fresh_untouched_held_out":
        prov_errs.append(
            f"Held-out evaluation provenance is '{eval_prov}' (expected 'fresh_untouched_held_out'; exposed test set re-evaluation cannot grant Tier 3 pass)."
        )
    overlap = data.get("overlap_verification")
    if not isinstance(overlap, dict):
        prov_errs.append("Held-out overlap_verification evidence is missing.")
    else:
        if overlap.get("query_text_overlap_count") != 0:
            prov_errs.append("Held-out query text overlap must be exactly 0.")
        if overlap.get("gold_span_overlap_count") != 0:
            prov_errs.append("Held-out gold span overlap must be exactly 0.")
        if overlap.get("disjoint_query_ids") is not True:
            prov_errs.append("Held-out query IDs must be explicitly disjoint.")
        checked = overlap.get("checked_against_count")
        prior_ids = overlap.get("prior_query_ids")
        if isinstance(prior_ids, list):
            valid_prior_ids = all(isinstance(query_id, str) and query_id for query_id in prior_ids)
            if not valid_prior_ids or len(prior_ids) != len(set(prior_ids)):
                prov_errs.append("Held-out overlap evidence contains invalid or duplicate prior query records.")
            elif _is_plain_int(checked) and checked != len(prior_ids):
                prov_errs.append("Held-out overlap count does not match distinct prior query records.")
        elif not _is_plain_int(checked):
            prov_errs.append("Held-out overlap verification must report a plain-integer prior-record count.")

    disclosure = data.get("provenance_disclosure")
    repeat_evidence = data.get("repeat_evidence")
    single_shot_disclosed = isinstance(disclosure, str) and "single-shot" in disclosure.lower()
    repeat_count = repeat_evidence.get("scoring_runs") if isinstance(repeat_evidence, dict) else None
    single_execution_recorded = (
        _is_plain_int(repeat_count) and repeat_count == 1
        if isinstance(repeat_evidence, dict)
        else single_shot_disclosed
    )
    if not single_execution_recorded:
        prov_errs.append("Held-out provenance lacks reviewed single-execution/repeat evidence.")

    frozen = data.get("frozen_artifacts") or {}
    protocol_path = frozen.get("protocol_freeze_path") if isinstance(frozen, dict) else None
    if protocol_path is None:
        protocol_path = "docs/frozen_tier3_independent_artifacts/protocol_freeze.json"
    protocol: Any = None
    if not isinstance(protocol_path, str) or not protocol_path.strip():
        prov_errs.append("Reviewed pre-execution protocol_freeze_path must be a non-empty string.")
    else:
        protocol_file = Path(protocol_path)
        if not protocol_file.is_absolute():
            protocol_file = PROJECT_ROOT / protocol_file
        if not protocol_file.exists():
            prov_errs.append("Reviewed pre-execution protocol_freeze artifact is missing.")
        else:
            try:
                protocol = json.loads(protocol_file.read_text(encoding="utf-8"))
            except _JSON_INPUT_ERRORS as err:
                prov_errs.append(f"Failed to parse pre-execution protocol freeze: {err}")
                protocol = None
            if not isinstance(protocol, dict):
                prov_errs.append("Pre-execution protocol freeze must be a JSON object.")
            elif protocol.get("freeze_complete") is not True:
                prov_errs.append("Pre-execution protocol freeze is not marked complete.")
    if isinstance(protocol, dict) and isinstance(overlap, dict):
        source_rules = protocol.get("source_label_rules")
        overlap_rule = None
        if isinstance(source_rules, dict):
            overlap_rule = next(
                (
                    key
                    for key, enabled in source_rules.items()
                    if enabled is True and key.startswith("require_zero_overlap_with_prior_")
                ),
                None,
            )
        required_prior_count = None
        if overlap_rule:
            match = re.search(r"prior_(\d+)_queries", overlap_rule)
            if match:
                required_prior_count = int(match.group(1))
        if required_prior_count is None:
            prov_errs.append("Reviewed protocol does not specify a valid prior-query overlap threshold.")
        elif isinstance(overlap.get("prior_query_ids"), list):
            prior_ids = overlap["prior_query_ids"]
            held_q_ids = frozen.get("held_out_query_ids") if isinstance(frozen, dict) else None
            if (
                not all(isinstance(query_id, str) and query_id for query_id in prior_ids)
                or len(set(prior_ids)) < required_prior_count
            ):
                prov_errs.append(
                    f"Held-out overlap evidence must cover {required_prior_count} distinct prior query records."
                )
            elif isinstance(held_q_ids, list) and (set(prior_ids) & set(held_q_ids)):
                prov_errs.append(
                    "Held-out overlap prior_query_ids intersect frozen held-out query IDs."
                )
        elif not _is_plain_int(overlap.get("checked_against_count")) or overlap["checked_against_count"] < required_prior_count:
            prov_errs.append(
                f"Held-out overlap verification must check at least {required_prior_count} prior query records."
            )
    _record("provenance", prov_errs)

    # 3. Frozen artifacts integrity check
    art_errs: list[str] = []
    frozen = data.get("frozen_artifacts") or {}
    for req_hash in ("manifest_sha256", "labels_sha256", "split_membership_sha256", "config_sha256", "targets_sha256"):
        if _normalized_sha256(frozen.get(req_hash)) is None:
            art_errs.append(f"Missing frozen artifact hash: {req_hash}")

    def _canonical_sha256(obj: Any) -> str:
        return hashlib.sha256(
            json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()

    artifact_specs = [
        ("manifest_path", "manifest_sha256"),
        ("labels_path", "labels_sha256"),
        ("split_membership_path", "split_membership_sha256"),
        ("config_path", "config_sha256"),
        ("targets_path", "targets_sha256"),
    ]
    loaded_artifacts: dict[str, Any] = {}
    for path_key, hash_key in artifact_specs:
        art_path_raw = frozen.get(path_key)
        if not art_path_raw:
            art_errs.append(f"Missing frozen artifact file path: {path_key}")
            continue
        if not isinstance(art_path_raw, str):
            art_errs.append(f"Frozen artifact file path must be a string ({path_key}).")
            continue
        art_path = Path(art_path_raw)
        if not art_path.is_absolute():
            art_path = PROJECT_ROOT / art_path
        if not art_path.exists():
            art_errs.append(f"Frozen artifact file not found on disk ({path_key}): {art_path}")
            continue
        try:
            art_obj = json.loads(art_path.read_text(encoding="utf-8"))
        except _JSON_INPUT_ERRORS as err:
            art_errs.append(f"Failed to parse frozen artifact ({path_key}): {err}")
            continue
        loaded_artifacts[path_key] = art_obj
        recorded_hash = frozen.get(hash_key)
        normalized_recorded_hash = _normalized_sha256(recorded_hash)
        if normalized_recorded_hash is not None:
            recomputed = _canonical_sha256(art_obj)
            if recomputed != normalized_recorded_hash:
                art_errs.append(
                    f"Frozen artifact digest mismatch for {hash_key}: recorded={recorded_hash[:16]}..., recomputed={recomputed[:16]}..."
                )
        elif recorded_hash:
            art_errs.append(f"Invalid SHA-256 value for frozen artifact {hash_key}.")

    manifest_loaded = loaded_artifacts.get("manifest_path")
    if not isinstance(manifest_loaded, (dict, list)):
        art_errs.append("Frozen manifest artifact must be an object or list.")
    labels_loaded = loaded_artifacts.get("labels_path")
    if (
        not isinstance(labels_loaded, dict)
        or not isinstance(labels_loaded.get("calibration"), list)
        or not isinstance(labels_loaded.get("fresh_held_out"), list)
    ):
        art_errs.append("Frozen labels artifact must contain calibration and fresh_held_out query lists.")
    splits_loaded = loaded_artifacts.get("split_membership_path")
    if (
        not isinstance(splits_loaded, dict)
        or not isinstance(splits_loaded.get("calibration_query_ids"), list)
        or not isinstance(splits_loaded.get("held_out_query_ids"), list)
    ):
        art_errs.append("Frozen split-membership artifact must contain calibration and held-out query ID lists.")
    config_loaded = loaded_artifacts.get("config_path")
    if (
        not isinstance(config_loaded, dict)
        or not isinstance(config_loaded.get("chunk_config"), dict)
        or not isinstance(config_loaded.get("retrieval_config"), dict)
    ):
        art_errs.append("Frozen configuration artifact must contain chunk_config and retrieval_config objects.")
    targets_loaded = loaded_artifacts.get("targets_path")
    if not isinstance(targets_loaded, dict):
        art_errs.append("Frozen targets artifact must be an object.")
    elif any(
        not _is_finite_number(targets_loaded.get(key))
        for key in ("recall_at_5", "mrr_at_10", "ndcg_at_10", "max_mean_latency_ms")
    ) or not isinstance(targets_loaded.get("latency_target"), dict):
        art_errs.append("Frozen targets artifact has missing or invalid metric/latency targets.")

    if isinstance(manifest_loaded, list):
        for item in manifest_loaded:
            if not isinstance(item, dict) or _normalized_sha256(item.get("sha256")) is None:
                art_errs.append("Frozen manifest list contains malformed entries or invalid SHA-256 values.")
                break
    elif isinstance(manifest_loaded, dict):
        for key, item in manifest_loaded.items():
            if not isinstance(item, dict) or _normalized_sha256(item.get("sha256")) is None:
                art_errs.append(f"Frozen manifest entry '{key}' is malformed or has an invalid SHA-256 value.")
                break

    if not isinstance(protocol, dict) or protocol.get("freeze_complete") is not True:
        art_errs.append("Reviewed protocol is missing or incomplete for frozen artifact verification.")
    else:
        protocol_config_hash = _normalized_sha256(protocol.get("config_sha256"))
        protocol_targets_hash = _normalized_sha256(protocol.get("targets_sha256"))
        protocol_questions_hash = _normalized_sha256(protocol.get("question_set_sha256"))
        if protocol_config_hash is None or protocol_targets_hash is None or protocol_questions_hash is None:
            art_errs.append("Reviewed protocol must contain valid question, configuration, and target SHA-256 values.")
        if isinstance(config_loaded, dict) and protocol_config_hash is not None:
            if _canonical_sha256(config_loaded) != protocol_config_hash:
                art_errs.append("Frozen configuration contents do not match the reviewed protocol hash.")
        if isinstance(targets_loaded, dict) and protocol_targets_hash is not None:
            if _canonical_sha256(targets_loaded) != protocol_targets_hash:
                art_errs.append("Frozen targets contents do not match the reviewed protocol hash.")

        protocol_labels_path = protocol_file.parent / "frozen_independent_labels.json"
        protocol_splits_path = protocol_file.parent / "frozen_independent_split_membership.json"
        protocol_config_path = protocol_file.parent / "frozen_configuration.json"
        protocol_targets_path = protocol_file.parent / "frozen_targets.json"
        protocol_artifacts: dict[str, Any] = {}
        for key, artifact_path in (
            ("labels", protocol_labels_path),
            ("splits", protocol_splits_path),
            ("config", protocol_config_path),
            ("targets", protocol_targets_path),
        ):
            try:
                protocol_artifacts[key] = json.loads(artifact_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                art_errs.append(f"Reviewed protocol artifact is missing or invalid: {artifact_path.name}.")

        reviewed_labels = protocol_artifacts.get("labels")
        reviewed_splits = protocol_artifacts.get("splits")
        fresh_questions = labels_loaded.get("fresh_held_out") if isinstance(labels_loaded, dict) else None
        if not isinstance(fresh_questions, list) or not all(isinstance(q, dict) for q in fresh_questions):
            art_errs.append("Frozen fresh-held-out labels must be a list of query objects.")
        else:
            if _canonical_sha256(fresh_questions) != protocol_questions_hash:
                art_errs.append("Frozen held-out question contents do not match the reviewed protocol hash.")
            if (
                isinstance(reviewed_labels, dict)
                and _normalized_sha256(reviewed_labels.get("question_set_sha256")) != protocol_questions_hash
            ):
                art_errs.append("Reviewed independent labels are not bound to the protocol question-set hash.")
            if (
                isinstance(reviewed_splits, dict)
                and _normalized_sha256(reviewed_splits.get("question_set_sha256")) != protocol_questions_hash
            ):
                art_errs.append("Reviewed independent split membership is not bound to the protocol question-set hash.")
            if isinstance(reviewed_labels, dict) and isinstance(reviewed_labels.get("labels"), dict):
                actual_labels: dict[str, dict[str, Any]] = {}
                for query in fresh_questions:
                    query_id = query.get("id")
                    if not isinstance(query_id, str) or not query_id or query_id in actual_labels:
                        art_errs.append("Frozen fresh-held-out labels contain invalid or duplicate query IDs.")
                        continue
                    actual_labels[query_id] = {
                        "gold_span": query.get("gold_span", ""),
                        "page": query.get("page"),
                        "is_answerable": query.get("is_answerable"),
                        "relevance_grade": query.get("relevance_grade", 0),
                    }
                if actual_labels != reviewed_labels["labels"]:
                    art_errs.append("Frozen held-out question labels differ from reviewed protocol labels.")
            if isinstance(reviewed_splits, dict) and isinstance(reviewed_splits.get("splits"), dict):
                actual_splits: dict[str, dict[str, Any]] = {}
                for query in fresh_questions:
                    query_id = query.get("id")
                    if isinstance(query_id, str) and query_id:
                        actual_splits[query_id] = {
                            "document_id": query.get("document_id"),
                            "split": "independent_held_out",
                            "is_answerable": query.get("is_answerable"),
                        }
                if actual_splits != reviewed_splits["splits"]:
                    art_errs.append("Frozen held-out split membership differs from reviewed protocol splits.")
            source_rules = protocol.get("source_label_rules")
            if isinstance(source_rules, dict):
                answerable_count = sum(query.get("is_answerable") is True for query in fresh_questions)
                unanswerable_count = sum(query.get("is_answerable") is False for query in fresh_questions)
                if (
                    len(fresh_questions) != source_rules.get("total_queries")
                    or answerable_count != source_rules.get("answerable")
                    or unanswerable_count != source_rules.get("unanswerable")
                ):
                    art_errs.append("Frozen held-out question counts disagree with reviewed protocol source-label rules.")

    manifest_art = loaded_artifacts.get("manifest_path")
    if isinstance(manifest_art, list):
        normalized_manifest: dict[str, dict[str, Any]] = {}
        manifest_list_valid = True
        for item in manifest_art:
            if not isinstance(item, dict):
                manifest_list_valid = False
                continue
            sha = item.get("sha256")
            filename = item.get("filename")
            if not isinstance(sha, str) or not sha.strip():
                manifest_list_valid = False
                continue
            if filename:
                normalized_manifest[filename] = item
            normalized_manifest[sha] = item
        if not manifest_list_valid:
            art_errs.append("Frozen manifest list contains malformed non-object or missing-sha entries.")
        manifest_art = normalized_manifest
    if isinstance(manifest_art, dict):
        for d in ready_real_docs:
            fname = d.get("filename")
            sha = d.get("sha256")
            m_entry = manifest_art.get(fname) or manifest_art.get(sha)
            if not isinstance(m_entry, dict):
                art_errs.append(f"Document '{fname}' is missing from the frozen manifest.")
                continue
            m_sha = m_entry.get("sha256")
            m_review = m_entry.get("review_hash")
            if not isinstance(m_sha, str) or m_sha.strip().lower() != sha.strip().lower():
                art_errs.append(f"Document '{fname}' SHA-256 does not match frozen manifest.")
            if m_entry.get("review_status") != "reviewed":
                art_errs.append(f"Document '{fname}' is not reviewed in frozen manifest.")
            if m_entry.get("declared_document_type") != "real_research_paper":
                art_errs.append(f"Document '{fname}' is not declared as a real research paper.")
            if not _is_non_placeholder(m_entry.get("source")):
                art_errs.append(f"Document '{fname}' has missing or unspecified manifest source.")
            if not _is_non_placeholder(m_entry.get("title")):
                art_errs.append(f"Document '{fname}' has missing or unspecified manifest title.")
            if not _is_non_placeholder(m_entry.get("author")):
                art_errs.append(f"Document '{fname}' has missing or unspecified manifest author.")
            if m_review is not None and (
                not isinstance(m_review, str)
                or m_review.strip().lower() != sha.strip().lower()
            ):
                art_errs.append(f"Document '{fname}' explicit review_hash does not match its bytes.")
    _record("artifact_integrity", art_errs)

    # 4. Configuration check
    cfg_errs: list[str] = []
    from backend.app.services.chunking_service import (
        MODEL_MAX_SEQUENCE_LIMIT,
        TARGET_CHUNK_TOKENS,
        TARGET_OVERLAP_TOKENS,
        TOKENIZER_MODEL_NAME,
        TOKENIZER_REVISION,
    )

    cfg_art = loaded_artifacts.get("config_path")
    chunk_cfg = frozen.get("chunk_config")
    ret_cfg = frozen.get("retrieval_config")
    if not isinstance(chunk_cfg, dict):
        cfg_errs.append("Frozen chunk_config must be a JSON object.")
    if not isinstance(ret_cfg, dict):
        cfg_errs.append("Frozen retrieval_config must be a JSON object.")
    if isinstance(cfg_art, dict) and isinstance(chunk_cfg, dict) and cfg_art.get("chunk_config") != chunk_cfg:
        cfg_errs.append("Report chunk_config does not match frozen configuration artifact.")
    if isinstance(cfg_art, dict) and isinstance(ret_cfg, dict) and cfg_art.get("retrieval_config") != ret_cfg:
        cfg_errs.append("Report retrieval_config does not match frozen configuration artifact.")
    required_retrieval_keys = {
        "dense_model",
        "model_revision",
        "dimension",
        "normalization",
        "sparse_bm25_k1",
        "sparse_bm25_b",
        "fusion",
        "rrf_k",
        "top_k",
    }
    if not isinstance(ret_cfg, dict) or not required_retrieval_keys.issubset(ret_cfg):
        cfg_errs.append("Retrieval_config is incomplete; embedding/fusion settings are missing.")
    elif (
        ret_cfg.get("dense_model") != "sentence-transformers/all-MiniLM-L6-v2"
        or ret_cfg.get("model_revision") != "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
        or ret_cfg.get("dimension") != 384
        or ret_cfg.get("normalization") != "l2"
        or ret_cfg.get("sparse_bm25_k1") != 1.5
        or ret_cfg.get("sparse_bm25_b") != 0.75
        or ret_cfg.get("fusion") != "RRF"
        or ret_cfg.get("rrf_k") != 60
    ):
        cfg_errs.append("Retrieval_config disagrees with the reviewed run/embedding/fusion configuration.")
    if isinstance(chunk_cfg, dict) and (
        chunk_cfg.get("target_chunk_tokens") != TARGET_CHUNK_TOKENS
        or chunk_cfg.get("target_overlap_tokens") != TARGET_OVERLAP_TOKENS
        or chunk_cfg.get("max_sequence_limit_tokens") != MODEL_MAX_SEQUENCE_LIMIT
        or chunk_cfg.get("tokenizer") != TOKENIZER_MODEL_NAME
        or chunk_cfg.get("tokenizer_revision") != TOKENIZER_REVISION
    ):
        cfg_errs.append(
            f"Declared chunk_config {chunk_cfg!r} disagrees with actual chunking_service settings "
            f"(target={TARGET_CHUNK_TOKENS}, overlap={TARGET_OVERLAP_TOKENS}, max_seq={MODEL_MAX_SEQUENCE_LIMIT})."
        )
    _record("configuration", cfg_errs)

    # 5. Labels and splits consistency check
    split_errs: list[str] = []
    calib_ids = frozen.get("calibration_query_ids") or []
    held_ids = frozen.get("held_out_query_ids") or []
    splits_art = loaded_artifacts.get("split_membership_path")
    if isinstance(splits_art, dict):
        if splits_art.get("calibration_query_ids") != calib_ids or splits_art.get("held_out_query_ids") != held_ids:
            split_errs.append("Report split query IDs do not match frozen split_membership artifact.")
    if not calib_ids or not held_ids:
        split_errs.append("Frozen split query IDs (calibration_query_ids / held_out_query_ids) are missing.")
    if not isinstance(calib_ids, list) or not all(isinstance(qid, str) and qid for qid in calib_ids):
        split_errs.append("Calibration query IDs must be a list of non-empty strings.")
    if not isinstance(held_ids, list) or not all(isinstance(qid, str) and qid for qid in held_ids):
        split_errs.append("Held-out query IDs must be a list of non-empty strings.")
    calib_ids_valid = isinstance(calib_ids, list) and all(isinstance(qid, str) and qid for qid in calib_ids)
    held_ids_valid = isinstance(held_ids, list) and all(isinstance(qid, str) and qid for qid in held_ids)
    if calib_ids_valid and len(calib_ids) != len(set(calib_ids)):
        split_errs.append("Calibration query IDs contain duplicates.")
    if held_ids_valid and len(held_ids) != len(set(held_ids)):
        split_errs.append("Held-out query IDs contain duplicates.")
    if calib_ids_valid and held_ids_valid and set(calib_ids) & set(held_ids):
        split_errs.append("Calibration and held-out split query IDs overlap (splits must be disjoint).")

    q_summary = data.get("split_summary") or {}
    total_queries = q_summary.get("total_queries") or 0
    calib_count = q_summary.get("calibration") or 0
    held_count = q_summary.get("held_out") or 0
    calib_unanswerable = q_summary.get("calibration_unanswerable", 0)
    held_unanswerable = q_summary.get("held_out_unanswerable", 0)

    split_numeric_values = (total_queries, calib_count, held_count, calib_unanswerable, held_unanswerable)
    if not all(_is_plain_int(value) for value in split_numeric_values):
        split_errs.append("Split summary contains malformed non-integer query counts.")
        total_queries = calib_count = held_count = calib_unanswerable = held_unanswerable = 0
    unanswerable_count = calib_unanswerable + held_unanswerable

    if total_queries < 30 or total_queries > 50:
        split_errs.append(f"Evidence has {total_queries} queries (expected 30-50 source-grounded queries).")
    if calib_count < 10 or held_count < 15:
        split_errs.append(f"Invalid split counts: calibration={calib_count} (>=10), held-out={held_count} (>=15).")
    if calib_count + held_count != total_queries:
        split_errs.append(f"Inconsistent split total: {calib_count} + {held_count} != {total_queries}.")
    if not isinstance(calib_ids, list) or not isinstance(held_ids, list):
        pass
    elif len(calib_ids) != calib_count or len(held_ids) != held_count:
        split_errs.append("Frozen query ID list lengths do not match split_summary counts.")

    labels_art = loaded_artifacts.get("labels_path")
    if isinstance(labels_art, dict):
        for label_key, ids, label_name in (
            ("calibration", calib_ids, "calibration"),
            ("fresh_held_out", held_ids, "held-out"),
        ):
            entries = labels_art.get(label_key)
            if not isinstance(entries, list):
                entries = labels_art.get("held_out") if label_key == "fresh_held_out" else None
            if not isinstance(entries, list):
                split_errs.append(f"Frozen label artifact has no {label_name} query list.")
            else:
                label_ids = [entry.get("id") for entry in entries if isinstance(entry, dict)]
                if (
                    not all(isinstance(query_id, str) and query_id for query_id in label_ids)
                    or not isinstance(ids, list)
                    or not all(isinstance(query_id, str) and query_id for query_id in ids)
                    or set(label_ids) != set(ids)
                    or len(label_ids) != len(ids)
                ):
                    split_errs.append(
                        f"Frozen {label_name} labels do not match frozen split query IDs."
                    )
                if label_key == "fresh_held_out":
                    for entry in entries:
                        if not isinstance(entry, dict):
                            split_errs.append("Fresh held-out label entries must be query objects.")
                            continue
                        answerable = entry.get("is_answerable")
                        if (
                            not isinstance(entry.get("query"), str)
                            or not entry["query"].strip()
                            or not isinstance(entry.get("document_id"), str)
                            or not entry["document_id"].strip()
                            or not isinstance(answerable, bool)
                            or not isinstance(entry.get("gold_span"), str)
                            or (answerable and (
                                not entry["gold_span"].strip()
                                or not _is_plain_int(entry.get("page"))
                                or entry["page"] < 1
                            ))
                            or (not answerable and (entry.get("gold_span") != "" or entry.get("page") is not None))
                        ):
                            split_errs.append(
                                "Fresh held-out labels must include source-grounded queries and valid answerable/unanswerable evidence."
                            )

    calib_ans_from_labels = None
    calib_unans_from_labels = None
    held_ans_from_labels = None
    held_unans_from_labels = None
    if isinstance(labels_art, dict):
        calib_entries = labels_art.get("calibration")
        if isinstance(calib_entries, list) and all(isinstance(e, dict) and isinstance(e.get("is_answerable"), bool) for e in calib_entries):
            calib_ans_from_labels = sum(1 for e in calib_entries if e["is_answerable"] is True)
            calib_unans_from_labels = sum(1 for e in calib_entries if e["is_answerable"] is False)
            if calib_unans_from_labels != calib_unanswerable:
                split_errs.append(
                    f"Split summary calibration_unanswerable ({calib_unanswerable}) disagrees with frozen labels ({calib_unans_from_labels})."
                )
            if q_summary.get("calibration_answerable") != calib_ans_from_labels:
                split_errs.append(
                    f"Split summary calibration_answerable ({q_summary.get('calibration_answerable')}) disagrees with frozen labels ({calib_ans_from_labels})."
                )
        held_entries = labels_art.get("fresh_held_out") if isinstance(labels_art.get("fresh_held_out"), list) else labels_art.get("held_out")
        if isinstance(held_entries, list) and all(isinstance(e, dict) and isinstance(e.get("is_answerable"), bool) for e in held_entries):
            held_ans_from_labels = sum(1 for e in held_entries if e["is_answerable"] is True)
            held_unans_from_labels = sum(1 for e in held_entries if e["is_answerable"] is False)
            if held_unans_from_labels != held_unanswerable:
                split_errs.append(
                    f"Split summary held_out_unanswerable ({held_unanswerable}) disagrees with frozen labels ({held_unans_from_labels})."
                )
            if q_summary.get("held_out_answerable") != held_ans_from_labels:
                split_errs.append(
                    f"Split summary held_out_answerable ({q_summary.get('held_out_answerable')}) disagrees with frozen labels ({held_ans_from_labels})."
                )

    judgment_mode_rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
    judgments_path = frozen.get("per_query_judgments_path")
    if not isinstance(judgments_path, str) or not judgments_path:
        split_errs.append("Frozen per-query judgments file path is required.")
    else:
        judgments_file = Path(judgments_path)
        if not judgments_file.is_absolute():
            judgments_file = PROJECT_ROOT / judgments_file
        if not judgments_file.exists():
            split_errs.append("Frozen per-query judgments file is missing.")
        else:
            try:
                judgments_art = json.loads(judgments_file.read_text(encoding="utf-8"))
            except _JSON_INPUT_ERRORS as err:
                split_errs.append(f"Failed to parse frozen per-query judgments: {err}")
                judgments_art = None
            if not isinstance(judgments_art, dict) or not isinstance(judgments_art.get("splits"), dict):
                split_errs.append("Per-query judgments must contain a splits object.")
            else:
                judgments_splits = judgments_art["splits"]
                for judgment_key, ids, label_name in (
                    ("calibration", calib_ids, "calibration"),
                    ("fresh_untouched_held_out", held_ids, "held-out"),
                ):
                    entries = judgments_splits.get(judgment_key)
                    if not isinstance(entries, dict):
                        split_errs.append(f"Per-query {label_name} judgment split '{judgment_key}' is missing.")
                        continue
                    if not isinstance(ids, list) or not all(isinstance(qid, str) and qid for qid in ids):
                        continue
                    for mode in ("sparse", "dense", "hybrid"):
                        rows = entries.get(mode)
                        if not isinstance(rows, list):
                            split_errs.append(
                                f"Per-query {label_name} judgments are missing the {mode} result list."
                            )
                            continue
                        row_ids = []
                        valid_rows: list[dict[str, Any]] = []
                        for row in rows:
                            if not isinstance(row, dict):
                                split_errs.append(
                                    f"Per-query {label_name} {mode} judgment rows must be objects."
                                )
                                continue
                            qid = row.get("query_id") or row.get("id")
                            row_ids.append(qid)
                            has_obs = (
                                (
                                    row.get("is_answerable") is False
                                    and (
                                        _is_finite_number(row.get("top_score"))
                                        or isinstance(row.get("top_10_retrieved"), list)
                                    )
                                )
                                or (
                                    isinstance(row.get("top_10_retrieved"), list)
                                    and _is_finite_number(row.get("recall_at_5"))
                                    and 0.0 <= row["recall_at_5"] <= 1.0
                                    and _is_finite_number(row.get("mrr_at_10"))
                                    and 0.0 <= row["mrr_at_10"] <= 1.0
                                    and _is_finite_number(row.get("ndcg_at_10"))
                                    and 0.0 <= row["ndcg_at_10"] <= 1.0
                                )
                            )
                            if not has_obs:
                                split_errs.append(
                                    f"Per-query {label_name} {mode} judgment row {qid!r} lacks valid scoring observations."
                                )
                            else:
                                valid_rows.append(row)
                        if (
                            not all(isinstance(qid, str) and qid for qid in row_ids)
                            or len(row_ids) != len(set(row_ids))
                            or set(row_ids) != set(ids)
                            or len(row_ids) != len(ids)
                        ):
                            split_errs.append(
                                f"Per-query {label_name} {mode} judgments must contain exactly one row per frozen query ID."
                            )
                        else:
                            judgment_mode_rows[(judgment_key, mode)] = valid_rows
    if unanswerable_count < 5:
        split_errs.append(f"Evidence has {unanswerable_count} unanswerable queries (expected >= 5).")
    source_rules = protocol.get("source_label_rules") if isinstance(protocol, dict) else None
    if isinstance(source_rules, dict):
        reviewed_total = source_rules.get("total_queries")
        reviewed_answerable = source_rules.get("answerable")
        reviewed_unanswerable = source_rules.get("unanswerable")
        if (
            _is_plain_int(reviewed_total)
            and _is_plain_int(reviewed_answerable)
            and _is_plain_int(reviewed_unanswerable)
        ):
            if held_count != reviewed_total:
                split_errs.append(
                    f"Held-out split count {held_count} disagrees with reviewed protocol total {reviewed_total}."
                )
            if held_unanswerable != reviewed_unanswerable:
                split_errs.append(
                    f"Held-out unanswerable count {held_unanswerable} disagrees with reviewed protocol "
                    f"count {reviewed_unanswerable}."
                )
            held_answerable = q_summary.get("held_out_answerable")
            if held_answerable != reviewed_answerable:
                split_errs.append(
                    f"Held-out answerable count {held_answerable} disagrees with reviewed protocol "
                    f"count {reviewed_answerable}."
                )
    _record("labels_and_splits", split_errs)

    # 6. All three baselines in BOTH splits, finite [0,1] metrics, and consistent per-mode counts
    base_errs: list[str] = []
    calib_res = data.get("calibration_results") or {}
    held_res = data.get("held_out_results") or {}
    for split_label, j_key, split_dict, exp_total in (
        ("calibration_results", "calibration", calib_res, calib_count),
        ("held_out_results", "fresh_untouched_held_out", held_res, held_count),
    ):
        for req_mode in ("sparse", "dense", "hybrid"):
            if req_mode not in split_dict or not isinstance(split_dict[req_mode], dict):
                base_errs.append(f"Missing required baseline mode '{req_mode}' in {split_label}.")
                continue
            m_data = split_dict[req_mode]
            for metric_name in ("recall_at_5", "mrr_at_10", "ndcg_at_10"):
                val = m_data.get(metric_name)
                if not _is_finite_number(val) or not (0.0 <= val <= 1.0):
                    base_errs.append(f"Invalid or out-of-bounds {metric_name}={val!r} in {split_label}.{req_mode}.")
            m_counts = m_data.get("counts")
            if not isinstance(m_counts, dict):
                base_errs.append(f"Malformed or missing counts object in {split_label}.{req_mode}.")
                continue
            if not _is_plain_int(m_counts.get("total")) or m_counts.get("total") != exp_total:
                base_errs.append(
                    f"Inconsistent count total in {split_label}.{req_mode}: {m_counts.get('total')} != {exp_total}."
                )
            if split_label == "calibration_results":
                expected_answerable = (
                    calib_ans_from_labels if calib_ans_from_labels is not None else q_summary.get("calibration_answerable")
                )
                expected_unanswerable = (
                    calib_unans_from_labels if calib_unans_from_labels is not None else q_summary.get("calibration_unanswerable")
                )
            else:
                expected_answerable = (
                    held_ans_from_labels if held_ans_from_labels is not None else q_summary.get("held_out_answerable")
                )
                expected_unanswerable = (
                    held_unans_from_labels if held_unans_from_labels is not None else q_summary.get("held_out_unanswerable")
                )
            if not _is_plain_int(m_counts.get("answerable")) or m_counts.get("answerable") != expected_answerable:
                base_errs.append(
                    f"Inconsistent answerable count in {split_label}.{req_mode}: "
                    f"{m_counts.get('answerable')} != {expected_answerable}."
                )
            if not _is_plain_int(m_counts.get("unanswerable")) or m_counts.get("unanswerable") != expected_unanswerable:
                base_errs.append(
                    f"Inconsistent unanswerable count in {split_label}.{req_mode}: "
                    f"{m_counts.get('unanswerable')} != {expected_unanswerable}."
                )
            rows_for_mode = judgment_mode_rows.get((j_key, req_mode))
            if rows_for_mode:
                ans_rows = [r for r in rows_for_mode if r.get("is_answerable") is True]
                if ans_rows:
                    for metric_name in ("recall_at_5", "mrr_at_10", "ndcg_at_10"):
                        rep_val = m_data.get(metric_name)
                        if _is_finite_number(rep_val) and all(_is_finite_number(r.get(metric_name)) for r in ans_rows):
                            obs_mean = sum(r[metric_name] for r in ans_rows) / len(ans_rows)
                            if abs(obs_mean - rep_val) > 0.002:
                                base_errs.append(
                                    f"Per-query judgment mean for {split_label}.{req_mode}.{metric_name} "
                                    f"({obs_mean:.4f}) disagrees with reported aggregate ({rep_val:.4f})."
                                )
            answerable = m_counts.get("answerable")
            unanswerable = m_counts.get("unanswerable")
            if (
                _is_plain_int(answerable)
                and _is_plain_int(unanswerable)
                and answerable + unanswerable != exp_total
            ):
                base_errs.append(
                    f"Inconsistent answerable/unanswerable count in {split_label}.{req_mode}: "
                    f"{answerable} + {unanswerable} != {exp_total}."
                )
            for ids_key in ("query_ids", "scored_query_ids"):
                if ids_key in m_data:
                    mode_ids = m_data[ids_key]
                    expected_ids = calib_ids if split_label == "calibration_results" else held_ids
                    if (
                        not isinstance(mode_ids, list)
                        or len(mode_ids) != len(expected_ids)
                        or set(mode_ids) != set(expected_ids)
                        or len(mode_ids) != len(set(mode_ids))
                    ):
                        base_errs.append(
                            f"{split_label}.{req_mode} {ids_key} do not exactly match frozen split query IDs."
                        )
            per_query = m_data.get("per_query_scores")
            if per_query is not None:
                expected_ids = calib_ids if split_label == "calibration_results" else held_ids
                if not isinstance(per_query, dict):
                    base_errs.append(f"{split_label}.{req_mode} per_query_scores must be an object.")
                elif set(per_query.keys()) != set(expected_ids):
                    base_errs.append(
                        f"{split_label}.{req_mode} per-query scores do not cover exactly the frozen split IDs."
                    )
    _record("baselines_and_metrics", base_errs)

    # 7. Structured negative controls verification
    ctrl_errs: list[str] = []
    controls_ver = data.get("controls_verification") or {}
    ref_ctrl = controls_ver.get("reference_exclusion")
    if (
        not isinstance(ref_ctrl, dict)
        or not ref_ctrl.get("passed")
        or (ref_ctrl.get("reference_chunks_count") or 0) <= 0
        or ref_ctrl.get("returned_reference_chunks", -1) != 0
    ):
        ctrl_errs.append("Reference exclusion control failed or lacked actual reference chunks.")

    starv_ctrl = controls_ver.get("selection_starvation")
    if (
        not isinstance(starv_ctrl, dict)
        or not starv_ctrl.get("passed")
        or set(starv_ctrl.get("modes_tested") or []) != {"sparse", "dense", "hybrid"}
        or not starv_ctrl.get("all_returned_gold")
    ):
        ctrl_errs.append("Control 'selection_starvation' failed or did not verify sparse/dense/hybrid gold retrieval.")
    else:
        mode_results = starv_ctrl.get("mode_results")
        if not isinstance(mode_results, dict):
            ctrl_errs.append("Selection starvation lacks recorded per-mode execution observations.")
        else:
            for mode in ("sparse", "dense", "hybrid"):
                observation = mode_results.get(mode)
                competing_obs = (
                    observation.get("unscoped_competing_chunks")
                    if isinstance(observation, dict)
                    else None
                )
                if competing_obs is None and isinstance(starv_ctrl, dict):
                    competing_obs = starv_ctrl.get("unscoped_competing_chunks_in_top20")
                if (
                    not isinstance(observation, dict)
                    or observation.get("gold_returned") is not True
                    or observation.get("only_selected_paper") is not True
                    or not _is_plain_int(observation.get("scoped_returned_count"))
                    or observation.get("scoped_returned_count") < 1
                    or not _is_plain_int(competing_obs)
                    or competing_obs < 1
                ):
                    ctrl_errs.append(
                        f"Selection starvation lacks valid recorded {mode} execution observation."
                    )

    stale_ctrl = controls_ver.get("stale_generation_isolation")
    if (
        not isinstance(stale_ctrl, dict)
        or not stale_ctrl.get("passed")
        or not _is_plain_int(stale_ctrl.get("reprocessed_stale_returned"))
        or stale_ctrl.get("reprocessed_stale_returned") != 0
        or not _is_plain_int(stale_ctrl.get("deleted_returned"))
        or stale_ctrl.get("deleted_returned") != 0
        or not _is_plain_int(stale_ctrl.get("old_generation_chunks_present_during_check"))
        or stale_ctrl.get("old_generation_chunks_present_during_check") <= 0
        or not _is_plain_int(stale_ctrl.get("new_generation_chunk_count"))
        or stale_ctrl.get("new_generation_chunk_count") <= 0
        or not _is_non_placeholder(stale_ctrl.get("disposable_paper_id"))
        or not _is_non_placeholder(stale_ctrl.get("old_run_id"))
        or not _is_non_placeholder(stale_ctrl.get("new_run_id"))
        or stale_ctrl.get("old_run_id") == stale_ctrl.get("new_run_id")
        or not _is_plain_int(stale_ctrl.get("old_index_version"))
        or not _is_plain_int(stale_ctrl.get("new_index_version"))
        or stale_ctrl.get("old_index_version") == stale_ctrl.get("new_index_version")
    ):
        ctrl_errs.append("Stale/deleted generation isolation control failed or missing transition verification.")
    _record("controls", ctrl_errs)

    # 8. Performance observations check
    perf_errs: list[str] = []
    perf = data.get("performance")
    if not isinstance(perf, dict):
        perf_errs.append("Performance observations section must be a JSON object.")
        cold: Any = {}
        warm: Any = {}
        rss: Any = {}
    else:
        cold = perf.get("cold_start_ms")
        warm = perf.get("warm_query_ms")
        rss = perf.get("memory_rss_mb")
        if not isinstance(cold, dict):
            perf_errs.append("Missing or malformed cold_start_ms performance object.")
            cold = {}
        if not isinstance(warm, dict):
            perf_errs.append("Missing or malformed warm_query_ms performance object.")
            warm = {}
        if not isinstance(rss, dict):
            perf_errs.append("Missing or malformed memory_rss_mb performance object.")
            rss = {}
    cold_sample_count = cold.get("sample_count") or 0
    warmup_count = warm.get("warmup_count") or 0
    warm_sample_count = warm.get("sample_count") or 0
    if (
        not _is_plain_int(cold_sample_count)
        or cold_sample_count < 1
        or not _is_finite_number(cold.get("mean"))
        or cold.get("mean", 0) <= 0
        or any(
            key in cold
            and (not _is_finite_number(cold[key]) or cold[key] <= 0)
            for key in ("p50", "p95", "max")
        )
    ):
        perf_errs.append("Missing or invalid isolated cold_start_ms performance observations.")
    if (
        not _is_plain_int(warmup_count)
        or warmup_count < 1
        or not _is_plain_int(warm_sample_count)
        or warm_sample_count < 5
        or not _is_finite_number(warm.get("mean"))
        or warm.get("mean", 0) <= 0
        or any(
            key in warm
            and (not _is_finite_number(warm[key]) or warm[key] <= 0)
            for key in ("p50", "p95")
        )
    ):
        perf_errs.append("Missing or invalid warm_query_ms performance observations.")
    peak_rss = rss.get("peak_working_set_mb")
    if not _is_finite_number(peak_rss) or peak_rss <= 0:
        perf_errs.append("Missing or invalid memory_rss_mb (process working set) observation.")
    workload = protocol.get("performance_workload") if isinstance(protocol, dict) else None
    if not isinstance(workload, dict):
        perf_errs.append("Reviewed protocol is missing a valid performance_workload object.")
    else:
        if warmup_count != workload.get("warmup_count"):
            perf_errs.append("Warm-up sample count disagrees with reviewed protocol.")
        if warm_sample_count != workload.get("sample_count"):
            perf_errs.append("Warm-query sample count disagrees with reviewed protocol.")
    _record("performance_observations", perf_errs)

    # 9. Recompute quality acceptance strictly against calibrated_targets
    qual_errs: list[str] = []
    targets = data.get("calibrated_targets") or {}
    if isinstance(loaded_artifacts.get("targets_path"), dict) and loaded_artifacts.get("targets_path") != targets:
        qual_errs.append("Report calibrated_targets does not match frozen targets artifact.")
    targets_finite = True
    for req_t in ("recall_at_5", "mrr_at_10", "ndcg_at_10", "max_mean_latency_ms"):
        if not _is_finite_number(targets.get(req_t)):
            qual_errs.append(f"Missing or non-finite calibrated target: {req_t}")
            targets_finite = False
    reviewed_target_obj = loaded_artifacts.get("targets_path")
    if isinstance(reviewed_target_obj, dict) and reviewed_target_obj != targets:
        qual_errs.append("Calibrated targets do not exactly match the frozen/reviewed targets artifact.")

    hybrid_held = held_res.get("hybrid") if isinstance(held_res.get("hybrid"), dict) else None
    if hybrid_held is None:
        qual_errs.append("Missing held_out_results.hybrid for quality target comparison.")
    elif targets_finite:
        for metric_name in ("recall_at_5", "mrr_at_10", "ndcg_at_10"):
            actual_val = hybrid_held.get(metric_name)
            target_val = targets[metric_name]
            if not _is_finite_number(actual_val):
                qual_errs.append(f"Invalid held_out_results.hybrid.{metric_name}={actual_val!r}.")
            elif actual_val < target_val:
                qual_errs.append(
                    f"Held-out hybrid {metric_name}={actual_val:.4f} failed frozen calibrated target {target_val:.4f}."
                )
    _record("quality_targets", qual_errs)

    # 10. Governed latency target check
    lat_errs: list[str] = []
    latency_target = targets.get("latency_target")
    if not isinstance(latency_target, dict):
        lat_errs.append("Missing or malformed calibrated_targets.latency_target object.")
        governed_workload = None
        target_lat = targets.get("max_mean_latency_ms")
    else:
        governed_workload = latency_target.get("governed_workload")
        target_lat = latency_target.get("max_ms", targets.get("max_mean_latency_ms"))
    actual_lat: Any = None
    workload_label = str(governed_workload)
    if governed_workload == "warm_query_ms":
        lat_metric = latency_target.get("metric", "mean") if isinstance(latency_target, dict) else "mean"
        actual_lat = warm.get(lat_metric)
        workload_label = f"warm_query_ms.{lat_metric}"
    elif governed_workload == "held_out_hybrid_mean":
        held_lat_obj = (hybrid_held or {}).get("latency_ms")
        actual_lat = held_lat_obj.get("mean") if isinstance(held_lat_obj, dict) else None
        workload_label = "held_out_results.hybrid.latency_ms.mean"
    elif isinstance(latency_target, dict):
        lat_errs.append(f"Missing or unsupported latency_target.governed_workload: {governed_workload!r}.")

    if governed_workload in ("warm_query_ms", "held_out_hybrid_mean"):
        if not _is_finite_number(target_lat):
            lat_errs.append(f"Missing or non-finite latency target max_ms: {target_lat!r}.")
        elif not _is_finite_number(actual_lat) or actual_lat > target_lat:
            lat_errs.append(
                f"Governed latency ({workload_label}={actual_lat!r} ms) exceeded frozen target {target_lat:.2f} ms."
            )
    if not isinstance(workload, dict):
        lat_errs.append("Reviewed protocol is missing a valid performance_workload object.")
    else:
        if governed_workload != workload.get("governed_workload"):
            lat_errs.append("Latency governed workload disagrees with reviewed protocol.")
        protocol_metric = workload.get("metric")
        if (
            governed_workload == "warm_query_ms"
            and isinstance(latency_target, dict)
            and latency_target.get("metric") != protocol_metric
        ):
            lat_errs.append("Latency metric disagrees with reviewed protocol.")
    _record("latency_target", lat_errs)

    recomputed_targets_met: dict[str, bool] = {}
    for metric_name in ("recall_at_5", "mrr_at_10", "ndcg_at_10"):
        actual_val = (hybrid_held or {}).get(metric_name)
        target_val = targets.get(metric_name)
        recomputed_targets_met[f"{metric_name}_met"] = bool(
            _is_finite_number(actual_val)
            and _is_finite_number(target_val)
            and actual_val >= target_val
        )
    recomputed_targets_met["latency_met"] = bool(
        governed_workload in ("warm_query_ms", "held_out_hybrid_mean")
        and _is_finite_number(actual_lat)
        and _is_finite_number(target_lat)
        and actual_lat <= target_lat
    )
    recomputed_targets_met["all_targets_met"] = all(recomputed_targets_met.values())

    result_data = dict(data)
    result_data["criterion_results"] = criterion_results
    result_data["failures"] = all_failures
    result_data["held_out_targets_met"] = recomputed_targets_met
    result_data["validated_distinct_paper_count"] = len(doc_shas)

    if all_failures:
        return False, "; ".join(all_failures), result_data
    return True, "Tier 3 evidence satisfies all Phase 6 acceptance requirements.", result_data


def evaluate_acceptance_tiers(
    paper_a_prov: DocumentProvenance,
    paper_b_prov: DocumentProvenance,
    assertions: dict[str, str],
    tier_3_evidence: dict[str, Any] | Path | str | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Evaluates Tier 1, Tier 2, and Tier 3 statuses and compiles unresolved gates.

    Tier evaluation is strictly fail-closed: missing, empty, NOT_RUN, BLOCKED,
    or invalid assertion statuses cannot produce PASS.
    Tier 2 passing NEVER removes Tier 3 from unresolved_gates unless valid,
    verified Tier 3 evidence is provided and passes all criteria.
    """
    tiers: dict[str, dict[str, Any]] = {}
    unresolved_gates: dict[str, str] = {}

    # -------------------------------------------------------------------------
    # Tier 1: Single-Real-Paper Integration Pilot
    # -------------------------------------------------------------------------
    a_qualifies, a_reason = paper_a_prov.qualifies_as_real_paper()
    t1_assert_status, t1_assert_reason = _evaluate_tier_assertions(TIER_1_REQUIRED_ASSERTIONS, assertions)

    if not a_qualifies:
        t1_status = "BLOCKED"
        t1_reason = f"Paper A does not qualify as real paper: {a_reason}"
    elif t1_assert_status != "PASS":
        t1_status = t1_assert_status
        t1_reason = f"Tier 1 pipeline verification incomplete: {t1_assert_reason}"
    else:
        t1_status = "PASS"
        t1_reason = (
            f"Verified full ingestion pipeline, embeddings, paired indexes, retrieval, "
            f"and citations on real research paper '{paper_a_prov.filename}' ({paper_a_prov.source})."
        )

    tiers["tier_1_single_real_paper_integration_pilot"] = {
        "status": t1_status,
        "reason": t1_reason,
        "required_assertion_count": len(TIER_1_REQUIRED_ASSERTIONS),
        "paper": paper_a_prov.to_dict(),
    }
    if t1_status != "PASS":
        unresolved_gates["tier_1_single_real_paper_integration_pilot"] = t1_reason

    # -------------------------------------------------------------------------
    # Tier 2: Two-Real-Paper Operational Pilot
    # -------------------------------------------------------------------------
    b_qualifies, b_reason = paper_b_prov.qualifies_as_real_paper()
    is_duplicate = paper_b_prov.sha256.lower() == paper_a_prov.sha256.lower()
    t2_assert_status, t2_assert_reason = _evaluate_tier_assertions(TIER_2_REQUIRED_ASSERTIONS, assertions)

    if is_duplicate:
        t2_status = "BLOCKED"
        t2_reason = f"Duplicate document: Paper B SHA256 matches Paper A ({paper_a_prov.sha256[:16]}...)"
    elif not b_qualifies:
        t2_status = "BLOCKED"
        t2_reason = f"Paper B does not qualify as real research paper: {b_reason}"
    elif not a_qualifies:
        t2_status = "BLOCKED"
        t2_reason = f"Paper A does not qualify: {a_reason}"
    elif t2_assert_status != "PASS":
        t2_status = t2_assert_status
        t2_reason = f"Tier 2 operational assertions incomplete: {t2_assert_reason}"
    else:
        t2_status = "PASS"
        t2_reason = (
            f"Verified operational pilot on 2 distinct reviewed real papers: "
            f"Paper A ({paper_a_prov.source}) and Paper B ({paper_b_prov.source})."
        )

    tiers["tier_2_two_real_paper_operational_pilot"] = {
        "status": t2_status,
        "reason": t2_reason,
        "distinct_sha256": not is_duplicate,
        "required_assertion_count": len(TIER_2_REQUIRED_ASSERTIONS),
        "paper_b": paper_b_prov.to_dict(),
    }
    if t2_status != "PASS":
        unresolved_gates["tier_2_two_real_paper_operational_pilot"] = t2_reason

    # -------------------------------------------------------------------------
    # Tier 3: Full Phase 6 Retrieval Acceptance (Contract from WEEK_3_PHASES.md)
    # -------------------------------------------------------------------------
    if tier_3_evidence is not None:
        t3_valid, t3_val_reason, t3_data = validate_tier_3_evidence(tier_3_evidence)
        if t3_valid:
            t3_status = "PASS"
            validated_paper_count = t3_data.get("validated_distinct_paper_count", 0)
            t3_reason = (
                f"Verified Phase 6 full evaluation on {validated_paper_count} validated distinct reviewed real papers "
                f"with {t3_data.get('split_summary', {}).get('total_queries', 35)} labeled queries across "
                f"calibration and held-out splits. All baselines, controls, and metric targets met."
            )
            tiers["tier_3_full_phase_6_evaluation"] = {
                "status": t3_status,
                "reason": t3_reason,
                "documents_count": validated_paper_count,
                "total_queries": t3_data.get("split_summary", {}).get("total_queries", 35),
                "controls_verified": t3_data.get("controls_verification", {}),
                "targets_met": t3_data.get("held_out_targets_met", {}),
            }
        else:
            t3_status = "BLOCKED"
            t3_reason = f"Tier 3 real-corpus evaluation failed requirement: {t3_val_reason}"
            tiers["tier_3_full_phase_6_evaluation"] = {
                "status": t3_status,
                "reason": t3_reason,
                "required_documents_count": 5,
                "required_labeled_questions": "30-50",
                "criterion_results": t3_data.get("criterion_results", {}),
                "validation_failures": t3_data.get("failures", []),
            }
            unresolved_gates["tier_3_full_phase_6_evaluation"] = t3_reason
    else:
        t3_status = "BLOCKED"
        t3_reason = (
            "Phase 6 evaluation contract requires >=5 varied real documents "
            "(representing diverse forms: multi-column, reference-heavy, long papers, and a separate unextractable scanned negative control), "
            "30-50 labeled questions in separate calibration and held-out sets, "
            "measured BM25-only, dense-only, and hybrid baselines, explicit cutoffs (Recall@5, MRR, nDCG@10, latency), "
            "and frozen configuration. Tier 2 passing does not satisfy Tier 3."
        )
        tiers["tier_3_full_phase_6_evaluation"] = {
            "status": t3_status,
            "reason": t3_reason,
            "required_documents_count": 5,
            "required_labeled_questions": "30-50",
        }
        unresolved_gates["tier_3_full_phase_6_evaluation"] = t3_reason

    return tiers, unresolved_gates


def calculate_acceptance_verdicts(
    assertions: dict[str, str],
    tiers: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    """Computes (runner_scope_verdict, overall_release_acceptance).

    Rules:
    - FAIL when required executed assertions fail.
    - PARTIAL when required gates are blocked or not run.
    - PASS only for the explicitly completed scope.
    - ACCEPTED for overall release acceptance when all 3 tiers PASS and all assertions PASS.
    """
    executed_assertion_values = [
        v for k, v in assertions.items() if not k.startswith("tier_") and k != "real_multi_paper_pdf_gate"
    ]

    # 1. Runner Scope Verdict (reflects what this runner run was tasked to execute)
    if (
        any(v == "FAIL" for v in executed_assertion_values)
        or tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "FAIL"
    ):
        runner_scope = "FAIL"
    elif (
        any(v in ("NOT_RUN", "BLOCKED") for v in executed_assertion_values)
        or tiers["tier_1_single_real_paper_integration_pilot"][
        "status"
        ] in ("PARTIAL", "NOT_RUN", "BLOCKED")
    ):
        runner_scope = "PARTIAL"
    elif tiers["tier_1_single_real_paper_integration_pilot"]["status"] == "PASS":
        runner_scope = "PASS"
    else:
        runner_scope = "PARTIAL"

    # 2. Overall Release Acceptance (reflects all 3 tiers)
    required_tiers = {
        "tier_1_single_real_paper_integration_pilot",
        "tier_2_two_real_paper_operational_pilot",
        "tier_3_full_phase_6_evaluation",
    }
    if not required_tiers.issubset(tiers.keys()):
        overall_acceptance = "PARTIAL"
    elif any(v == "FAIL" for v in executed_assertion_values) or any(t["status"] == "FAIL" for t in tiers.values()):
        overall_acceptance = "FAIL"
    elif any(t["status"] in ("BLOCKED", "NOT_RUN", "PARTIAL") for t in tiers.values()) or any(
        v in ("NOT_RUN", "BLOCKED") for v in executed_assertion_values
    ):
        overall_acceptance = "PARTIAL"
    elif all(t["status"] == "PASS" for t in tiers.values()) and all(v == "PASS" for v in executed_assertion_values):
        overall_acceptance = "ACCEPTED"
    else:
        overall_acceptance = "PARTIAL"

    return runner_scope, overall_acceptance

