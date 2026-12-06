"""API and Pipeline Integration Verification Runner (ResearchMind AI).

Validates end-to-end ingestion, paired index generation, retrieval isolation,
assistant citations, and failure handling. Uses FastAPI TestClient against
disposable SQLite databases and file storage.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import traceback
import unicodedata
import uuid
from pathlib import Path
from typing import Any

import faiss
import numpy as np
import pymupdf
from alembic import command
from alembic.config import Config
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.core.config import Settings  # noqa: E402
from backend.app.db.bootstrap import bootstrap_default_user  # noqa: E402
from backend.app.db.models import Chunk, Paper, Report  # noqa: E402
from backend.app.db.session import get_session_factory, set_session_factory  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.services.embedding_service import (  # noqa: E402
    EMBEDDING_MODEL_NAME,
    EMBEDDING_MODEL_REVISION,
)
from scripts.acceptance_gate import (  # noqa: E402
    DocumentProvenance,
    KNOWN_CORPUS_REGISTRY,
    calculate_acceptance_verdicts,
    evaluate_acceptance_tiers,
    inspect_document_provenance,
    load_corpus_manifest_file,
)
from worker.engine import WorkerEngine, sanitize_error_message  # noqa: E402

REAL_PDF_NAME = "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf"
PINNED_MODEL_NAME = EMBEDDING_MODEL_NAME
PINNED_MODEL_REVISION = EMBEDDING_MODEL_REVISION


def normalize_layout_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return " ".join(text.replace("\u00ad", "").split()).lower()


def get_git_baseline() -> tuple[str, str, bool]:
    try:
        head_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        branch = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip() != ""
        return head_sha or "unknown", branch or "detached", dirty
    except (OSError, subprocess.SubprocessError):
        return "unknown", "unknown", True


def resolve_runner_paper_inputs(
    temp_dir: Path,
    paper_a_path: Path | str | None = None,
    paper_b_path: Path | str | None = None,
    paper_b_manifest: Path | str | None = None,
    corpus_manifest: Path | str | None = None,
) -> tuple[
    Path,
    bytes,
    DocumentProvenance,
    dict[str, Any],
    str,
    bytes,
    DocumentProvenance,
    dict[str, Any] | None,
]:
    """Resolve and inspect input PDFs and manifest metadata for runner execution."""
    manifest_data: dict[str, Any] = {}
    if corpus_manifest:
        manifest_data = load_corpus_manifest_file(corpus_manifest)

    # 1. Resolve Paper A
    real_pdf_src = Path(paper_a_path) if paper_a_path else (PROJECT_ROOT / "data" / "pdfs" / REAL_PDF_NAME)
    assert real_pdf_src.exists(), f"Real PDF missing at {real_pdf_src}"
    with open(real_pdf_src, "rb") as f:
        real_bytes = f.read()
    real_sha256 = hashlib.sha256(real_bytes).hexdigest()

    a_manifest_entry = manifest_data.get(real_pdf_src.name) or manifest_data.get(real_sha256) or {}
    paper_a_prov = inspect_document_provenance(
        pdf_bytes=real_bytes,
        filename=real_pdf_src.name,
        manifest_entry=a_manifest_entry,
        is_generated_fixture=False,
    )

    # 2. Resolve Paper B
    b_manifest_entry: dict[str, Any] | None = None
    if paper_b_manifest:
        b_manifest_path = Path(paper_b_manifest)
        if not b_manifest_path.exists():
            raise FileNotFoundError(f"Supplied Paper B manifest does not exist: {b_manifest_path}")
        with open(b_manifest_path, encoding="utf-8") as f:
            b_manifest_entry = json.load(f)

    if paper_b_path:
        b_file = Path(paper_b_path)
        assert b_file.exists(), f"Supplied Paper B does not exist: {b_file}"
        with open(b_file, "rb") as f:
            b_bytes = f.read()
        b_filename = b_file.name
        if not b_manifest_entry and not paper_b_manifest and corpus_manifest:
            b_manifest_entry = manifest_data.get(b_filename) or manifest_data.get(hashlib.sha256(b_bytes).hexdigest())
        paper_b_prov = inspect_document_provenance(
            pdf_bytes=b_bytes,
            filename=b_filename,
            manifest_entry=b_manifest_entry,
            is_generated_fixture=False,
        )
    else:
        import pymupdf

        syn_doc = pymupdf.open()
        syn_page = syn_doc.new_page()
        syn_page.insert_textbox(
            syn_page.rect,
            "Synthetic Paper B Fixture for Single-Paper Integration Pilot. "
            "Covers transformer attention mechanisms and baseline evaluation.",
        )
        b_bytes = syn_doc.tobytes()
        syn_doc.close()
        b_filename = "synthetic_paper_b_fixture.pdf"
        b_manifest_entry = {
            "title": "Synthetic Paper B Fixture",
            "author": "ResearchMind Integration Pilot",
            "source": "generated_fixture",
            "declared_document_type": "synthetic_fixture",
            "review_status": "reviewed",
            "is_generated_fixture": True,
        }
        paper_b_prov = inspect_document_provenance(
            pdf_bytes=b_bytes,
            filename=b_filename,
            manifest_entry=b_manifest_entry,
            is_generated_fixture=True,
        )

    return (
        real_pdf_src,
        real_bytes,
        paper_a_prov,
        a_manifest_entry,
        b_filename,
        b_bytes,
        paper_b_prov,
        b_manifest_entry,
    )


def run_api_pipeline_integration_verification(
    paper_a_path: Path | str | None = None,
    paper_b_path: Path | str | None = None,
    paper_b_manifest: Path | str | None = None,
    corpus_manifest: Path | str | None = None,
    tier_3_evidence: dict[str, Any] | Path | str | None = None,
) -> int:
    previous_env = {key: os.environ.get(key) for key in ("DATABASE_URL", "DATA_DIR", "DISPOSABLE_TEST_ENV")}
    had_app_settings = hasattr(app.state, "settings")
    had_app_session_factory = hasattr(app.state, "session_factory")
    previous_settings = getattr(app.state, "settings", None)
    previous_app_session_factory = getattr(app.state, "session_factory", None)
    previous_session_factory = get_session_factory()
    cleanup_state = {"temp": None, "client": None, "engine": None}
    try:
        resolved_inputs = resolve_runner_paper_inputs(
            temp_dir=PROJECT_ROOT,
            paper_a_path=paper_a_path,
            paper_b_path=paper_b_path,
            paper_b_manifest=paper_b_manifest,
            corpus_manifest=corpus_manifest,
        )
        return _run_api_pipeline_integration_verification(
            paper_a_path,
            paper_b_path,
            paper_b_manifest,
            corpus_manifest,
            tier_3_evidence,
            resolved_inputs,
            cleanup_state,
        )
    finally:
        active_exception = sys.exc_info()[0] is not None
        cleanup_errors = []
        for resource, cleanup_method in (
            (cleanup_state["client"], "close"),
            (cleanup_state["engine"], "dispose"),
            (cleanup_state["temp"], "cleanup"),
        ):
            if resource is not None:
                try:
                    getattr(resource, cleanup_method)()
                except BaseException as exc:
                    cleanup_errors.append(exc)

        for key, value in previous_env.items():
            try:
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            except BaseException as exc:
                cleanup_errors.append(exc)
        def _restore_app_state() -> None:
            if had_app_settings:
                setattr(app.state, "settings", previous_settings)
            elif hasattr(app.state, "settings"):
                delattr(app.state, "settings")
            if had_app_session_factory:
                setattr(app.state, "session_factory", previous_app_session_factory)
            elif hasattr(app.state, "session_factory"):
                delattr(app.state, "session_factory")

        for restore in (
            _restore_app_state,
            lambda: set_session_factory(previous_session_factory),
        ):
            try:
                restore()
            except BaseException as exc:
                cleanup_errors.append(exc)
        cleanup_success = not cleanup_errors and not (
            cleanup_state["temp"] is not None and Path(cleanup_state["temp"].name).exists()
        )
        print(f"[Cleanup] Disposable environment removed: {cleanup_success}")
        if cleanup_errors and not active_exception:
            raise cleanup_errors[0]


def _run_api_pipeline_integration_verification(
    paper_a_path: Path | str | None,
    paper_b_path: Path | str | None,
    paper_b_manifest: Path | str | None,
    corpus_manifest: Path | str | None,
    tier_3_evidence: dict[str, Any] | Path | str | None,
    resolved_inputs: tuple[
        Path,
        bytes,
        DocumentProvenance,
        dict[str, Any],
        str,
        bytes,
        DocumentProvenance,
        dict[str, Any] | None,
    ],
    cleanup_state: dict[str, Any],
) -> int:
    if not __debug__:
        raise RuntimeError("test_user_acceptance.py requires __debug__=True (do not run with python -O)")
    run_timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
    code_baseline_sha, code_baseline_branch, code_baseline_dirty = get_git_baseline()
    print("=" * 80)
    print("STARTING API & PIPELINE INTEGRATION VERIFICATION")
    print(f"Timestamp: {run_timestamp}")
    print(f"Code Baseline: {code_baseline_sha}")
    print("=" * 80)

    # Initialize execution status tracking
    assertions: dict[str, str] = {
        "disposable_env_setup": "NOT_RUN",
        "real_pdf_discovery_and_hashing": "NOT_RUN",
        "workspace_creation_and_management": "NOT_RUN",
        "real_paper_upload": "NOT_RUN",
        "real_worker_pipeline_execution": "NOT_RUN",
        "real_embeddings_contract_verification": "NOT_RUN",
        "real_index_faiss_bm25_contract_verification": "NOT_RUN",
        "provenance_pdf_text_verification": "NOT_RUN",
        "multi_paper_setup": "NOT_RUN",
        "pdf_streaming_and_range_requests": "NOT_RUN",
        "quality_center_pages_and_chunks": "NOT_RUN",
        "hybrid_retrieval_and_paper_isolation": "NOT_RUN",
        "assistant_grounded_answer_and_citations": "NOT_RUN",
        "assistant_calibrated_honest_abstention": "NOT_RUN",
        "explorer_summary_verification": "NOT_RUN",
        "explorer_comparison_matrix_verification": "NOT_RUN",
        "explorer_experiment_extraction_verification": "NOT_RUN",
        "model_lab_reports_verification": "NOT_RUN",
        "docx_report_generation_and_inspection": "NOT_RUN",
        "path_traversal_route_guard": "NOT_RUN",
        "path_traversal_stored_path_guard": "NOT_RUN",
        "fail_empty_workspace_name": "NOT_RUN",
        "fail_duplicate_workspace_name": "NOT_RUN",
        "fail_corrupt_pdf_rejected": "NOT_RUN",
        "fail_zero_byte_pdf_rejected": "NOT_RUN",
        "fail_duplicate_paper_rejected": "NOT_RUN",
        "fail_404_error_envelope": "NOT_RUN",
        "security_sanitizer_path_guard": "NOT_RUN",
        "deletion_cleanup": "NOT_RUN",
        "tier_1_single_paper_pilot": "NOT_RUN",
        "tier_2_two_paper_pilot": "NOT_RUN",
        "tier_3_full_phase_6_evaluation": "BLOCKED",
        "real_multi_paper_pdf_gate": "BLOCKED",
    }
    failure_details: dict[str, Any] = {}
    corpus_info: dict[str, Any] = {}
    current_check = "disposable_env_setup"

    temp_dir_context = tempfile.TemporaryDirectory(prefix="rm_acceptance_", dir=PROJECT_ROOT)
    cleanup_state["temp"] = temp_dir_context
    temp_dir = Path(temp_dir_context.name)
    db_path = temp_dir / "acceptance.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    data_dir = temp_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    pdfs_dir = data_dir / "pdfs"
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    print(f"[Setup] Disposable DB: {db_url}")
    print(f"[Setup] Disposable Data: {data_dir}")

    os.environ["DATABASE_URL"] = db_url
    os.environ["DATA_DIR"] = str(data_dir)
    os.environ["DISPOSABLE_TEST_ENV"] = "1"

    settings = Settings(
        DATABASE_URL=db_url,
        DATA_DIR=data_dir,
        AUTH_DISABLED=True,
    )
    app.state.settings = settings

    alembic_cfg = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(PROJECT_ROOT / "backend" / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    cleanup_state["engine"] = engine
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    app.state.session_factory = SessionLocal
    set_session_factory(SessionLocal)

    with SessionLocal() as db:
        user = bootstrap_default_user(db)
        print(f"[Setup] Bootstrapped default user: {user.email} ({user.id})")

    (
        real_pdf_src,
        real_bytes,
        paper_a_prov,
        a_manifest_entry,
        b_filename,
        b_bytes,
        paper_b_prov,
        b_manifest_entry,
    ) = resolved_inputs
    is_known_paper_a = paper_a_prov.sha256 in KNOWN_CORPUS_REGISTRY

    client = TestClient(app)
    cleanup_state["client"] = client
    assertions["disposable_env_setup"] = "PASS"

    try:
        # =====================================================================
        # 1. Real PDF Discovery & Corpus Tracking
        # =====================================================================
        current_check = "real_pdf_discovery_and_hashing"
        corpus_info["paper_a"] = paper_a_prov.to_dict()
        print(f"[Real PDF] Verified paper: {paper_a_prov.filename} (SHA256: {paper_a_prov.sha256[:16]}...)")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 2. Workspace Management
        # =====================================================================
        current_check = "workspace_creation_and_management"
        res_ws = client.post("/api/workspaces", json={"name": "Acceptance Workspace"})
        assert res_ws.status_code in (200, 201), res_ws.text
        ws_id = res_ws.json()["id"]

        # Rename workspace
        res_ren = client.patch(f"/api/workspaces/{ws_id}", json={"name": "Renamed Workspace"})
        assert res_ren.status_code == 200, res_ren.text
        assert res_ren.json()["name"] == "Renamed Workspace"

        # List workspaces
        res_list = client.get("/api/workspaces")
        assert res_list.status_code == 200
        assert any(w["id"] == ws_id for w in res_list.json()["items"])
        assertions[current_check] = "PASS"

        # =====================================================================
        # 3. Real Paper Upload
        # =====================================================================
        current_check = "real_paper_upload"
        upload_filename = (
            paper_a_prov.filename if paper_a_prov.filename.endswith(".pdf") else f"{paper_a_prov.filename}.pdf"
        )
        res_up = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", (upload_filename, real_bytes, "application/pdf"))],
        )
        assert res_up.status_code == 202, res_up.text
        real_paper_id = res_up.json()["papers"][0]["id"]
        print(f"[Upload] Real paper uploaded with ID: {real_paper_id}")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 4. Pipeline Execution via WorkerEngine
        # =====================================================================
        current_check = "real_worker_pipeline_execution"
        worker = WorkerEngine(worker_id="worker-acc-verify", poll_interval=0.1, settings=settings)
        print("[Worker] Running pipeline for real paper...")
        max_steps = 25
        steps = 0
        while steps < max_steps:
            if not worker.run_once():
                break
            steps += 1

        res_st = client.get(f"/api/papers/{real_paper_id}/status")
        assert res_st.status_code == 200, res_st.text
        st_data = res_st.json()
        assert st_data["status"] == "ready", f"Pipeline did not reach ready: {st_data}"
        assertions[current_check] = "PASS"

        # =====================================================================
        # 5. Strengthened Embeddings Contract Verification
        # =====================================================================
        current_check = "real_embeddings_contract_verification"
        with SessionLocal() as db:
            paper_rec = db.get(Paper, real_paper_id)
            assert paper_rec is not None
            assert paper_rec.published_run_id is not None
            run_id = paper_rec.published_run_id
            db_chunks = db.query(Chunk).filter(Chunk.paper_id == real_paper_id, Chunk.run_id == run_id).all()
            assert len(db_chunks) > 0, "No chunks found in database for published run"

        vec_path = data_dir / "embeddings" / real_paper_id / f"{run_id}_vectors.npy"
        meta_path = data_dir / "embeddings" / real_paper_id / f"{run_id}_meta.json"
        assert vec_path.exists(), f"Vectors numpy file missing at {vec_path}"
        assert meta_path.exists(), f"Embedding metadata missing at {meta_path}"

        with open(meta_path, encoding="utf-8") as f:
            emb_meta = json.load(f)
        assert emb_meta["model_name"] == PINNED_MODEL_NAME
        assert emb_meta["model_revision"] == PINNED_MODEL_REVISION
        assert emb_meta["dimension"] == 384
        assert emb_meta["normalization"] == "l2"
        assert emb_meta["count"] == len(db_chunks)

        with open(vec_path, "rb") as f:
            vectors = np.load(f)

        assert vectors.ndim == 2, f"Expected 2D array, got {vectors.ndim}D"
        assert vectors.shape[0] == len(db_chunks), f"Vectors count mismatch: {vectors.shape[0]} vs {len(db_chunks)}"
        assert vectors.shape[1] == 384, f"Vectors dimension mismatch: {vectors.shape[1]} vs 384"
        assert np.all(np.isfinite(vectors)), "Embeddings contain NaN or Inf values!"

        # Verify unit L2 normalization
        l2_norms = np.linalg.norm(vectors, axis=1)
        assert np.allclose(l2_norms, 1.0, atol=1e-3), (
            f"Embeddings are not unit L2 normalized! Min: {np.min(l2_norms)}, Max: {np.max(l2_norms)}"
        )
        print(f"[Embeddings] Verified: {vectors.shape[0]} vectors, 384-dim, finite, unit L2 norms")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 6. Strengthened Paired Index & Membership Contract
        # =====================================================================
        current_check = "real_index_faiss_bm25_contract_verification"
        index_dir = data_dir / "indexes" / ws_id / "v1"
        manifest_path = index_dir / "manifest.json"
        faiss_path = index_dir / "index.faiss"
        bm25_path = index_dir / "bm25.json"

        assert manifest_path.exists(), "Index manifest missing"
        assert faiss_path.exists(), "FAISS index file missing"
        assert bm25_path.exists(), "BM25 index file missing"

        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        with open(bm25_path, encoding="utf-8") as f:
            bm25_data = json.load(f)

        assert manifest["version"] == 1
        assert manifest["model_name"] == PINNED_MODEL_NAME
        assert manifest["chunk_count"] == len(manifest["chunks"])

        # Inspect FAISS index binary
        faiss_index = faiss.read_index(str(faiss_path))
        assert faiss_index.ntotal == manifest["chunk_count"], (
            f"FAISS ntotal mismatch: {faiss_index.ntotal} vs {manifest['chunk_count']}"
        )
        assert faiss_index.d == 384, f"FAISS dimension mismatch: {faiss_index.d}"

        # Inspect BM25 membership
        manifest_chunk_ids = [c["chunk_id"] for c in manifest["chunks"]]
        assert manifest["chunk_count"] == len(manifest_chunk_ids)
        assert bm25_data["doc_ids"] == manifest_chunk_ids, "BM25 doc_ids and manifest chunk IDs diverged!"
        eligible_db_chunk_ids = {
            chunk.id for chunk in db_chunks if chunk.is_excluded == 0 and chunk.is_deleted == 0
        }
        assert set(manifest_chunk_ids) == eligible_db_chunk_ids, (
            "Manifest chunk IDs do not match eligible database chunks!"
        )
        print(
            f"[Index] Verified paired FAISS ({faiss_index.ntotal} items) and BM25 ({len(bm25_data['doc_ids'])} items)"
        )
        assertions[current_check] = "PASS"

        # =====================================================================
        # 7. Strengthened Provenance Verification vs Original PDF
        # =====================================================================
        current_check = "provenance_pdf_text_verification"
        actual_page_count = paper_a_prov.page_count
        if "expected_page_count" in a_manifest_entry:
            assert actual_page_count == a_manifest_entry["expected_page_count"]

        with pymupdf.open(stream=real_bytes, filetype="pdf") as doc:
            pdf_page_texts = [doc[p].get_text("text").lower() for p in range(len(doc))]

        # Check that extracted chunks map to authentic text on their reported page
        verified_provenance_chunks = 0
        failed_provenance_chunks: list[str] = []
        for chunk in db_chunks:
            assert 1 <= chunk.page_start <= chunk.page_end <= actual_page_count, (
                f"Invalid chunk pages: {chunk.page_start}-{chunk.page_end}"
            )
            page_text_parts = [
                normalize_layout_text(pdf_page_texts[page_index])
                for page_index in range(chunk.page_start - 1, chunk.page_end)
            ]
            normalized_chunk = normalize_layout_text(chunk.text)
            meaningful_anchors = [
                anchor
                for anchor in (
                    normalized_chunk[:64],
                    normalized_chunk[-64:] if len(normalized_chunk) >= 64 else normalized_chunk,
                )
                if len(anchor) >= 32
            ]
            if any(anchor in page_text for anchor in meaningful_anchors for page_text in page_text_parts):
                verified_provenance_chunks += 1
            else:
                failed_provenance_chunks.append(chunk.id)

        assert verified_provenance_chunks > 0 and not failed_provenance_chunks, (
            f"PDF provenance verification failed for chunks: {failed_provenance_chunks}"
        )
        print(f"[Provenance] Verified {verified_provenance_chunks} chunks against original PDF page text")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 8. Multi-Paper Setup (Paper B: Explicit PDF or Labeled Generated Fixture)
        # =====================================================================
        current_check = "multi_paper_setup"
        corpus_info["paper_b"] = paper_b_prov.to_dict()
        if paper_b_prov.is_generated_fixture:
            print("[Paper B] Generated academic fixture created for integration pilot (label: synthetic_fixture)")
        else:
            print(f"[Paper B] Explicit input provided: {b_filename} (SHA256: {paper_b_prov.sha256[:16]}...)")

        res_up_b = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", (paper_b_prov.filename, b_bytes, "application/pdf"))],
        )
        assert res_up_b.status_code == 202, res_up_b.text
        paper_b_id = res_up_b.json()["papers"][0]["id"]

        steps = 0
        while steps < max_steps:
            if not worker.run_once():
                break
            steps += 1

        res_st_b = client.get(f"/api/papers/{paper_b_id}/status")
        assert res_st_b.json()["status"] == "ready", f"Paper B did not reach ready: {res_st_b.json()}"
        print(f"[Upload] Paper B processed to ready with ID: {paper_b_id}")
        with SessionLocal() as db:
            paper_b_row = db.get(Paper, paper_b_id)
            assert paper_b_row is not None and paper_b_row.published_run_id is not None
            paper_b_chunks = (
                db.query(Chunk)
                .filter(
                    Chunk.paper_id == paper_b_id,
                    Chunk.run_id == paper_b_row.published_run_id,
                    Chunk.is_excluded == 0,
                    Chunk.is_deleted == 0,
                )
                .all()
            )
        assert paper_b_chunks, "Paper B has no eligible chunks in its published run"
        assertions[current_check] = "PASS"

        # =====================================================================
        # 8b. Three-Tier Gate Status Evaluation
        # =====================================================================
        tiers, unresolved_gates = evaluate_acceptance_tiers(
            paper_a_prov=paper_a_prov,
            paper_b_prov=paper_b_prov,
            assertions=assertions,
        )
        assertions["tier_1_single_paper_pilot"] = tiers["tier_1_single_real_paper_integration_pilot"]["status"]
        assertions["tier_2_two_paper_pilot"] = tiers["tier_2_two_real_paper_operational_pilot"]["status"]
        assertions["tier_3_full_phase_6_evaluation"] = tiers["tier_3_full_phase_6_evaluation"]["status"]
        assertions["real_multi_paper_pdf_gate"] = tiers["tier_2_two_real_paper_operational_pilot"]["status"]
        print(f"[Gate] Tier 1 Pilot: {tiers['tier_1_single_real_paper_integration_pilot']['status']}")
        print(
            f"[Gate] Tier 2 Pilot: {tiers['tier_2_two_real_paper_operational_pilot']['status']} — "
            f"{tiers['tier_2_two_real_paper_operational_pilot']['reason']}"
        )
        print(f"[Gate] Tier 3 Full Evaluation: {tiers['tier_3_full_phase_6_evaluation']['status']}")

        # =====================================================================
        # 9. PDF Streaming & Range Requests
        # =====================================================================
        current_check = "pdf_streaming_and_range_requests"
        res_pdf = client.get(f"/api/papers/{real_paper_id}/file")
        assert res_pdf.status_code == 200
        assert res_pdf.headers["content-type"] == "application/pdf"
        assert res_pdf.content == real_bytes

        res_range = client.get(f"/api/papers/{real_paper_id}/file", headers={"Range": "bytes=0-1023"})
        assert res_range.status_code == 206
        assert res_range.content == real_bytes[:1024]
        assert res_range.headers.get("content-range") == f"bytes 0-1023/{len(real_bytes)}"
        assertions[current_check] = "PASS"

        # =====================================================================
        # 10. Quality Center Inspection
        # =====================================================================
        current_check = "quality_center_pages_and_chunks"
        res_pg = client.get(f"/api/papers/{real_paper_id}/pages")
        assert res_pg.status_code == 200
        pg_data = res_pg.json()
        assert pg_data["total_pages"] == actual_page_count
        assert len(pg_data["items"]) == actual_page_count

        res_chk = client.get(f"/api/papers/{real_paper_id}/chunks")
        assert res_chk.status_code == 200
        chk_data = res_chk.json()
        assert len(chk_data["items"]) == len(db_chunks)
        assertions[current_check] = "PASS"

        # =====================================================================
        # 11. Scoped Hybrid Retrieval & Paper Isolation
        # =====================================================================
        current_check = "hybrid_retrieval_and_paper_isolation"
        retrieval_query = a_manifest_entry.get("retrieval_query") or (
            "open access scholarly publishing Kyoto university" if is_known_paper_a else None
        )
        if not retrieval_query:
            assertions[current_check] = "BLOCKED"
            failure_details[current_check] = "No retrieval_query configured for supplied Paper A"
            print("[Retrieval] BLOCKED: No retrieval_query in manifest for supplied Paper A")
        else:
            res_ret = client.post(
                "/api/retrieval/query",
                json={
                    "workspace_id": ws_id,
                    "query": retrieval_query,
                    "selected_paper_ids": [real_paper_id],
                    "k": 5,
                },
            )
            assert res_ret.status_code == 200, res_ret.text
            ret_data = res_ret.json()
            passages = ret_data["data"]["passages"]
            assert len(passages) > 0
            assert all(p["paper_id"] == real_paper_id for p in passages)

            # Query Paper B with isolation
            b_retrieval_query = (
                b_manifest_entry.get("retrieval_query")
                if b_manifest_entry and isinstance(b_manifest_entry, dict)
                else None
            ) or "bidirectional transformers BERT pre-training"
            res_ret_b = client.post(
                "/api/retrieval/query",
                json={
                    "workspace_id": ws_id,
                    "query": b_retrieval_query,
                    "selected_paper_ids": [paper_b_id],
                    "k": 5,
                },
            )
            assert res_ret_b.status_code == 200
            ret_b_data = res_ret_b.json()
            passages_b = ret_b_data["data"]["passages"]
            assert len(passages_b) > 0
            assert all(p["paper_id"] == paper_b_id for p in passages_b)
            print("[Retrieval] Verified scoped filtering and strict multi-paper isolation")
            assertions[current_check] = "PASS"

        # =====================================================================
        # 12. Grounded Assistant & Claim Verification
        # =====================================================================
        current_check = "assistant_grounded_answer_and_citations"
        assistant_query = a_manifest_entry.get("assistant_query") or (
            "What is discussed regarding open access in the paper?" if is_known_paper_a else None
        )
        citation_keywords = a_manifest_entry.get("citation_keywords") or (
            ["open access", "scholarly"] if is_known_paper_a else None
        )
        if not assistant_query or not citation_keywords:
            assertions[current_check] = "BLOCKED"
            failure_details[current_check] = (
                "No assistant_query or citation_keywords configured in manifest for supplied Paper A"
            )
            print("[Assistant] BLOCKED: Missing assistant_query or citation_keywords for supplied Paper A")
        else:
            res_ast = client.post(
                "/api/research/query",
                json={
                    "workspace_id": ws_id,
                    "selected_paper_ids": [real_paper_id],
                    "query": assistant_query,
                },
            )
            assert res_ast.status_code == 200, res_ast.text
            ast_data = res_ast.json()
            assert ast_data["is_abstention"] is False
            assert len(ast_data["answer"]) > 20
            assert len(ast_data["citations"]) > 0

            # Strengthened citation verification: check citations reference real paper chunks and content
            for cite in ast_data["citations"]:
                assert cite["paper_id"] == real_paper_id
                assert 1 <= cite["page_number"] <= actual_page_count
                matching_chunk = next((c for c in db_chunks if c.id == cite["passage_id"]), None)
                assert matching_chunk is not None, f"Cited chunk {cite['passage_id']} not found in database!"
                assert matching_chunk.page_start <= cite["page_number"] <= matching_chunk.page_end, (
                    f"Cited page {cite['page_number']} outside chunk range {matching_chunk.page_start}-{matching_chunk.page_end}"
                )
                assert any(kw.lower() in matching_chunk.text.lower() for kw in citation_keywords)

            print(f"[Assistant] Verified grounded citations ({len(ast_data['citations'])}) against database chunk text")

            # Strengthened Paper B grounding: verify Paper B assistant query with Paper A strictly excluded
            b_assistant_query = (
                b_manifest_entry.get("assistant_query")
                if b_manifest_entry and isinstance(b_manifest_entry, dict)
                else None
            )
            b_citation_keywords = (
                b_manifest_entry.get("citation_keywords")
                if b_manifest_entry and isinstance(b_manifest_entry, dict)
                else None
            )
            paper_b_real_qualifies, _ = paper_b_prov.qualifies_as_real_paper()
            if paper_b_real_qualifies and not (b_assistant_query and b_citation_keywords):
                assertions[current_check] = "BLOCKED"
                failure_details[current_check] = (
                    "Reviewed Paper B manifest lacks assistant_query or citation_keywords for Tier 2 grounding."
                )
            elif b_assistant_query or b_citation_keywords:
                assert b_assistant_query and b_citation_keywords, (
                    "Paper B manifest must include both assistant_query and citation_keywords"
                )
                res_ast_b = client.post(
                    "/api/research/query",
                    json={
                        "workspace_id": ws_id,
                        "selected_paper_ids": [paper_b_id],  # Paper A strictly excluded!
                        "query": b_assistant_query,
                    },
                )
                assert res_ast_b.status_code == 200, res_ast_b.text
                ast_b_data = res_ast_b.json()
                assert ast_b_data["is_abstention"] is False, "Paper B assistant query unexpectedly abstained"
                assert len(ast_b_data["answer"]) > 20
                assert len(ast_b_data["citations"]) > 0, "No citations returned for Paper B query"
                for cite in ast_b_data["citations"]:
                    assert cite["paper_id"] == paper_b_id, f"Citation references wrong paper: {cite['paper_id']} != {paper_b_id}"
                    assert 1 <= cite["page_number"] <= (paper_b_prov.page_count or 100)
                    matching_chunk = next((c for c in paper_b_chunks if c.id == cite["passage_id"]), None)
                    assert matching_chunk is not None, (
                        f"Paper B citation chunk {cite['passage_id']} is not in its published run"
                    )
                    assert matching_chunk.page_start <= cite["page_number"] <= matching_chunk.page_end, (
                        f"Paper B cited page {cite['page_number']} outside chunk range "
                        f"{matching_chunk.page_start}-{matching_chunk.page_end}"
                    )
                    assert any(kw.lower() in matching_chunk.text.lower() for kw in b_citation_keywords), (
                        f"Paper B citation does not support configured keywords: {cite['passage_id']}"
                    )
                print(f"[Assistant] Verified Paper B grounded citations ({len(ast_b_data['citations'])}) with Paper A strictly excluded")
                assertions[current_check] = "PASS"
            else:
                assertions[current_check] = "PASS"

        # =====================================================================
        # 13. Calibrated Honest Abstention
        # =====================================================================
        current_check = "assistant_calibrated_honest_abstention"
        res_abs = client.post(
            "/api/research/query",
            json={
                "workspace_id": ws_id,
                "selected_paper_ids": [real_paper_id],
                "query": "What is the capital of Mars and the atmospheric composition of Jupiter?",
            },
        )
        assert res_abs.status_code == 200
        abs_data = res_abs.json()
        assert abs_data["is_abstention"] is True
        assert "insufficient evidence" in abs_data["answer"].lower()
        assertions[current_check] = "PASS"

        # =====================================================================
        # 14. Research Explorer Technical Summary
        # =====================================================================
        current_check = "explorer_summary_verification"
        res_sum = client.post(
            "/api/explorer/summaries",
            json={
                "paper_id": real_paper_id,
                "style": "technical",
            },
        )
        assert res_sum.status_code == 200, res_sum.text
        sum_data = res_sum.json()
        assert len(sum_data["overview"]) > 10
        summary_keywords = a_manifest_entry.get("summary_keywords") or (["open access"] if is_known_paper_a else [])
        if not summary_keywords:
            assertions[current_check] = "BLOCKED"
            failure_details[current_check] = "Explicit Paper A manifest lacks summary_keywords for summary verification."
        else:
            assert any(kw.lower() in sum_data["overview"].lower() for kw in summary_keywords)
            assert len(sum_data["points"]) > 0
            assertions[current_check] = "PASS"

        # =====================================================================
        # 15. Two-Paper Comparison Matrix
        # =====================================================================
        current_check = "explorer_comparison_matrix_verification"
        res_cmp = client.post(
            "/api/comparison/matrix",
            json={
                "workspace_id": ws_id,
                "paper_a_id": real_paper_id,
                "paper_b_id": paper_b_id,
            },
        )
        assert res_cmp.status_code == 200, res_cmp.text
        cmp_data = res_cmp.json()
        assert cmp_data["paper_a_id"] == real_paper_id
        assert cmp_data["paper_b_id"] == paper_b_id
        assert len(cmp_data["dimensions"]) > 0
        assertions[current_check] = "PASS"

        # =====================================================================
        # 16. Experiment Intelligence Extraction
        # =====================================================================
        current_check = "explorer_experiment_extraction_verification"
        res_exp = client.post(
            "/api/experiments/extract",
            json={
                "paper_id": real_paper_id,
            },
        )
        assert res_exp.status_code == 200, res_exp.text
        exp_data = res_exp.json()
        # For policy/overview paper, assert explicit supported empty state
        assert exp_data["status"] in ("no_experiments_detected", "experiments_extracted")
        assert isinstance(exp_data["experiments"], list)
        assertions[current_check] = "PASS"

        # =====================================================================
        # 17. Model Lab Reports Verification
        # =====================================================================
        current_check = "model_lab_reports_verification"
        res_ml = client.get("/api/model-lab/reports")
        assert res_ml.status_code == 200, res_ml.text
        ml_data = res_ml.json()
        assert "readiness" in ml_data
        assert "test_evaluation" in ml_data
        # Verify artifact presence on disk matches reported readiness
        tfidf_path = PROJECT_ROOT / "data" / "models" / "scicite" / "tfidf_baseline.joblib"
        if tfidf_path.exists():
            assert ml_data["readiness"]["status"] in ("ready_for_baselines", "training_ready", "evaluated")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 18. DOCX Report Generation & Deep Inspection
        # =====================================================================
        current_check = "docx_report_generation_and_inspection"
        report_title = a_manifest_entry.get("report_title") or (
            "Open Access Research Dossier" if is_known_paper_a else f"{paper_a_prov.title} Research Dossier"
        )
        res_doc = client.post(
            "/api/reports/generate",
            json={
                "workspace_id": ws_id,
                "title": report_title,
                "paper_ids": [real_paper_id, paper_b_id],
                "summary_style": "technical",
                "include_comparison": True,
                "include_experiments": True,
            },
        )
        assert res_doc.status_code == 200, res_doc.text
        doc_data = res_doc.json()
        report_id = doc_data["report_id"]
        assert doc_data["status"] == "completed"

        res_dl = client.get(f"/api/reports/{report_id}/download")
        assert res_dl.status_code == 200
        assert "officedocument.wordprocessingml" in res_dl.headers["content-type"]
        dl_docx_path = temp_dir / "downloaded_report.docx"
        with open(dl_docx_path, "wb") as f:
            f.write(res_dl.content)

        doc_obj = Document(str(dl_docx_path))
        doc_paras = [p.text for p in doc_obj.paragraphs if p.text.strip()]
        assert any(report_title in p for p in doc_paras)
        assert len(doc_obj.tables) >= 1  # Comparison matrix table present
        print(f"[DOCX] Verified generated report: {len(doc_paras)} paragraphs, {len(doc_obj.tables)} tables")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 19. Path Traversal Route Guard (Separate routing check)
        # =====================================================================
        current_check = "path_traversal_route_guard"
        res_trav = client.get("/api/reports/..%2F..%2Fetc%2Fpasswd/download")
        assert res_trav.status_code in (400, 404, 422)
        assertions[current_check] = "PASS"

        # =====================================================================
        # 20. Stored Path Traversal Protection
        # =====================================================================
        current_check = "path_traversal_stored_path_guard"
        # Create outside secret file
        secret_file = temp_dir / "outside_confidential.txt"
        with open(secret_file, "w") as f:
            f.write("SUPER_SECRET_PAYLOAD_DO_NOT_SERVE")

        with SessionLocal() as db:
            traversal_rep = Report(
                id=str(uuid.uuid4()),
                workspace_id=ws_id,
                title="Manipulated Traversal Report",
                summary_style="technical",
                paper_ids_json=json.dumps([real_paper_id]),
                status="completed",
                storage_path=str(secret_file),
                file_size_bytes=len("SUPER_SECRET_PAYLOAD_DO_NOT_SERVE"),
            )
            db.add(traversal_rep)
            db.commit()
            traversal_rep_id = traversal_rep.id

        res_trav_stored = client.get(f"/api/reports/{traversal_rep_id}/download")
        # Assert the outside file is strictly NOT served (raises HTTP 403)
        assert res_trav_stored.status_code == 403, (
            f"Expected 403 on stored path traversal, got {res_trav_stored.status_code}"
        )
        assert "SUPER_SECRET_PAYLOAD_DO_NOT_SERVE" not in res_trav_stored.text
        print("[Security] Verified stored path traversal strictly rejected with HTTP 403")
        assertions[current_check] = "PASS"

        # =====================================================================
        # 21-28. User Input Mistakes, Sanitizer & Cleanup
        # =====================================================================
        current_check = "fail_empty_workspace_name"
        res_err_ws = client.post("/api/workspaces", json={"name": "   "})
        assert res_err_ws.status_code in (400, 422)
        assertions[current_check] = "PASS"

        current_check = "fail_duplicate_workspace_name"
        res_dup_ws = client.post("/api/workspaces", json={"name": "Renamed Workspace"})
        assert res_dup_ws.status_code == 409
        assertions[current_check] = "PASS"

        current_check = "fail_corrupt_pdf_rejected"
        res_corrupt = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", ("corrupt.pdf", b"NOT_A_PDF_CONTENT", "application/pdf"))],
        )
        assert res_corrupt.status_code == 202
        assert len(res_corrupt.json()["rejected"]) == 1
        assertions[current_check] = "PASS"

        current_check = "fail_zero_byte_pdf_rejected"
        res_zero = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", ("zero.pdf", b"", "application/pdf"))],
        )
        assert res_zero.status_code == 202
        assert len(res_zero.json()["rejected"]) == 1
        assertions[current_check] = "PASS"

        current_check = "fail_duplicate_paper_rejected"
        res_dup_paper = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", ("duplicate.pdf", real_bytes, "application/pdf"))],
        )
        assert res_dup_paper.status_code == 202
        assert len(res_dup_paper.json()["duplicates"]) == 1
        assertions[current_check] = "PASS"

        current_check = "fail_404_error_envelope"
        fake_id = str(uuid.uuid4())
        res_404 = client.get(f"/api/papers/{fake_id}/status")
        assert res_404.status_code == 404
        assert "error" in res_404.json() or "detail" in res_404.json()
        assertions[current_check] = "PASS"

        current_check = "security_sanitizer_path_guard"
        err_leak = RuntimeError("Fatal error at F:/confidential/keys.pem token=super-secret-xyz")
        safe_msg = sanitize_error_message(err_leak)
        assert "confidential" not in safe_msg
        assert "super-secret" not in safe_msg
        assert "token=" not in safe_msg
        assertions[current_check] = "PASS"

        current_check = "deletion_cleanup"
        res_del = client.delete(f"/api/papers/{paper_b_id}")
        assert res_del.status_code == 204
        res_del_st = client.get(f"/api/papers/{paper_b_id}/status")
        assert res_del_st.status_code == 404
        assertions[current_check] = "PASS"

    except Exception as exc:
        assertions[current_check] = "FAIL"
        failure_details[current_check] = {
            "error_type": type(exc).__name__,
            "error_message": str(exc),
            "traceback": traceback.format_exc(),
        }
        print(f"\n[FAIL] Assertion failed at '{current_check}': {exc}", file=sys.stderr)
        traceback.print_exc()

    # Re-evaluate tiers with final assertion states
    tiers, unresolved_gates = evaluate_acceptance_tiers(
        paper_a_prov=paper_a_prov,
        paper_b_prov=paper_b_prov,
        assertions=assertions,
        tier_3_evidence=tier_3_evidence,
    )
    assertions["tier_1_single_paper_pilot"] = tiers["tier_1_single_real_paper_integration_pilot"]["status"]
    assertions["tier_2_two_paper_pilot"] = tiers["tier_2_two_real_paper_operational_pilot"]["status"]
    assertions["tier_3_full_phase_6_evaluation"] = tiers["tier_3_full_phase_6_evaluation"]["status"]
    assertions["real_multi_paper_pdf_gate"] = tiers["tier_2_two_real_paper_operational_pilot"]["status"]

    runner_scope_verdict, overall_release_acceptance = calculate_acceptance_verdicts(assertions, tiers)

    # Build persistent acceptance report
    pass_count = sum(1 for v in assertions.values() if v == "PASS")
    fail_count = sum(1 for v in assertions.values() if v == "FAIL")
    blocked_count = sum(1 for v in assertions.values() if v == "BLOCKED")
    not_run_count = sum(1 for v in assertions.values() if v == "NOT_RUN")

    report_data = {
        "report_type": "API_and_Pipeline_Integration_Verification",
        "timestamp": run_timestamp,
        "code_baseline": {
            "head_sha": code_baseline_sha,
            "branch": code_baseline_branch,
            "dirty": code_baseline_dirty,
        },
        "model_and_index": {
            "model_name": PINNED_MODEL_NAME,
            "model_revision": PINNED_MODEL_REVISION,
            "index_generation": "v1",
            "dimension": 384,
            "normalization": "l2",
        },
        "corpus_manifest": corpus_info,
        "tiers": tiers,
        "unresolved_gates": unresolved_gates,
        "summary": {
            "total_assertions": len(assertions),
            "pass": pass_count,
            "fail": fail_count,
            "blocked": blocked_count,
            "not_run": not_run_count,
            "runner_scope_verdict": runner_scope_verdict,
            "overall_release_acceptance": overall_release_acceptance,
            "verdict": overall_release_acceptance,
        },
        "assertions": assertions,
        "failure_details": failure_details,
        "artifact_paths": [
            "docs/user_acceptance_report.json",
            "artifacts/acceptance_report.json",
        ],
    }

    # Save report to docs/ and artifacts/ (preserve historical ACCEPTED release artifacts on non-ACCEPTED reruns)
    if overall_release_acceptance == "ACCEPTED":
        report_paths = [
            PROJECT_ROOT / "docs" / "user_acceptance_report.json",
            PROJECT_ROOT / "artifacts" / "acceptance_report.json",
        ]
    else:
        report_paths = [
            PROJECT_ROOT / "docs" / "user_acceptance_report_latest_run.json",
            PROJECT_ROOT / "artifacts" / "acceptance_report_latest_run.json",
        ]
    for rpath in report_paths:
        rpath.parent.mkdir(parents=True, exist_ok=True)
        with open(rpath, "w", encoding="utf-8") as f:
            json.dump(report_data, f, indent=2)
        print(f"[Report] Saved persistent JSON report: {rpath}")

    print("\n" + "=" * 80)
    print("API & PIPELINE INTEGRATION VERIFICATION SUMMARY")
    print(f"  PASS:    {pass_count}")
    print(f"  FAIL:    {fail_count}")
    print(f"  BLOCKED: {blocked_count}")
    print(f"  NOT_RUN: {not_run_count}")
    print(f"  RUNNER SCOPE VERDICT:       {runner_scope_verdict}")
    print(f"  OVERALL RELEASE ACCEPTANCE: {overall_release_acceptance}")
    print("=" * 80)

    return 0 if overall_release_acceptance == "ACCEPTED" else 1


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="API & Pipeline Integration Verification Runner (ResearchMind AI)")
    parser.add_argument("--paper-a", help="Explicit path to Paper A PDF", default=None)
    parser.add_argument("--paper-b", help="Explicit path to Paper B PDF (real paper to evaluate)", default=None)
    parser.add_argument("--paper-b-manifest", help="Path to JSON manifest for Paper B provenance", default=None)
    parser.add_argument("--corpus-manifest", help="Path to corpus manifest JSON", default=None)
    parser.add_argument("--tier-3-evidence", help="Path to Tier 3 real-corpus evaluation benchmark JSON", default=None)
    cli_args = parser.parse_args()

    exit_code = run_api_pipeline_integration_verification(
        paper_a_path=cli_args.paper_a,
        paper_b_path=cli_args.paper_b,
        paper_b_manifest=cli_args.paper_b_manifest,
        corpus_manifest=cli_args.corpus_manifest,
        tier_3_evidence=cli_args.tier_3_evidence,
    )
    sys.exit(exit_code)
