"""Script to ingest the 5 real papers and 1 scanned negative control.

Records:
- document hashes
- processing generations (run_id)
- chunk mappings and counts
- index publication status
- timings and memory usage
- rejection of scanned control
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys
import tempfile
import time
import tracemalloc
import uuid
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
import sys
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.core.config import Settings
from backend.app.db.bootstrap import bootstrap_default_user
from backend.app.db.models import Chunk, Paper, ProcessingJob
from backend.app.db.session import get_session_factory, set_session_factory
from backend.app.main import app
from backend.app.services.index_service import get_active_workspace_index
from worker.engine import WorkerEngine

CORPUS_PAPERS = [
    {
        "id_key": "sugita_2025_open_access",
        "path": PROJECT_ROOT / "data" / "pdfs" / "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf",
        "title": "The current state of open access",
    },
    {
        "id_key": "cohan_2019_structural_scaffolds",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "cohan_2019_structural_scaffolds.pdf",
        "title": "Structural Scaffolds for Citation Intent Classification in Scientific Publications",
    },
    {
        "id_key": "karpukhin_2020_dpr",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "karpukhin_2020_dpr.pdf",
        "title": "Dense Passage Retrieval for Open-Domain Question Answering",
    },
    {
        "id_key": "raffel_2020_t5",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "raffel_2020_t5.pdf",
        "title": "Exploring the Limits of Transfer Learning with a Unified Text-to-Text Transformer",
    },
    {
        "id_key": "lee_2022_ten_tips",
        "path": PROJECT_ROOT / "data" / "candidate_corpus" / "lee_2022_ten_tips.pdf",
        "title": "Ten quick tips for deep learning in biology",
    },
]

SCANNED_CONTROL = {
    "id_key": "scanned_unextractable_control",
    "path": PROJECT_ROOT / "data" / "test_controls" / "scanned_unextractable_control.pdf",
    "title": "Scanned Unextractable Control",
}


def run_full_corpus_ingestion():
    for p_info in [*CORPUS_PAPERS, SCANNED_CONTROL]:
        if not p_info["path"].exists():
            raise FileNotFoundError(f"Required corpus file missing: {p_info['path']}")
    corpus_bytes = {p_info["id_key"]: p_info["path"].read_bytes() for p_info in [*CORPUS_PAPERS, SCANNED_CONTROL]}

    previous_env = {key: os.environ.get(key) for key in ("DATABASE_URL", "DATA_DIR", "DISPOSABLE_TEST_ENV")}
    previous_settings = getattr(app.state, "settings", None)
    previous_app_session_factory = getattr(app.state, "session_factory", None)
    previous_session_factory = get_session_factory()
    cleanup_state = {
        "temp": None,
        "client": None,
        "engine": None,
        "started_tracemalloc": False,
    }
    had_app_settings = hasattr(app.state, "settings")
    had_app_session_factory = hasattr(app.state, "session_factory")

    try:
        return _run_full_corpus_ingestion(corpus_bytes, cleanup_state)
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

        restores = [
            _restore_app_state,
            lambda: set_session_factory(previous_session_factory),
        ]
        if cleanup_state["started_tracemalloc"] and tracemalloc.is_tracing():
            restores.append(tracemalloc.stop)
        for restore in restores:
            try:
                restore()
            except BaseException as exc:
                cleanup_errors.append(exc)
        if cleanup_errors and not active_exception:
            raise cleanup_errors[0]


def _run_full_corpus_ingestion(corpus_bytes, cleanup_state):
    if not tracemalloc.is_tracing():
        tracemalloc.start()
        cleanup_state["started_tracemalloc"] = True
    t_start = time.perf_counter()

    temp_dir_context = tempfile.TemporaryDirectory(prefix="rm_corpus_ingest_", dir=PROJECT_ROOT)
    cleanup_state["temp"] = temp_dir_context
    temp_dir = Path(temp_dir_context.name)
    db_path = temp_dir / "corpus_ingest.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    data_dir = temp_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    pdfs_dir = data_dir / "pdfs"
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    print(f"[Setup] Temp dir: {temp_dir}")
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
        print(f"[Setup] Bootstrapped user: {user.email}")

    client = TestClient(app)
    cleanup_state["client"] = client
    res_ws = client.post("/api/workspaces", json={"name": "RealCorpusAcceptanceWS"})
    assert res_ws.status_code in (200, 201)
    ws_id = res_ws.json()["id"]

    worker = WorkerEngine(worker_id="worker-real-eval", poll_interval=0.05, settings=settings)

    ingestion_records = {}

    # Ingest 5 real papers
    for p_info in CORPUS_PAPERS:
        t_paper_start = time.perf_counter()
        pdf_path = p_info["path"]
        assert pdf_path.exists(), f"Missing file: {pdf_path}"
        pdf_bytes = corpus_bytes[p_info["id_key"]]
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()

        print(f"\n[Ingest] Uploading '{p_info['id_key']}' ({len(pdf_bytes):,} bytes)...")
        res_up = client.post(
            f"/api/papers?workspace_id={ws_id}",
            files=[("files", (pdf_path.name, pdf_bytes, "application/pdf"))],
        )
        assert res_up.status_code == 202, f"Upload failed: {res_up.text}"
        paper_id = res_up.json()["papers"][0]["id"]

        # Run worker until ready or max iterations
        max_steps = 100
        step = 0
        while step < max_steps:
            if not worker.run_once():
                break
            step += 1

        t_paper_elapsed = time.perf_counter() - t_paper_start

        res_st = client.get(f"/api/papers/{paper_id}/status")
        assert res_st.status_code == 200, f"Status request failed: HTTP {res_st.status_code}: {res_st.text}"
        st_data = res_st.json()

        with SessionLocal() as db:
            paper_row = db.get(Paper, paper_id)
            published_run_id = paper_row.published_run_id if paper_row else None
            chunks = db.query(Chunk).filter(Chunk.paper_id == paper_id, Chunk.run_id == published_run_id).all()
            chunk_count = len(chunks)

        ingestion_records[p_info["id_key"]] = {
            "paper_id": paper_id,
            "filename": pdf_path.name,
            "title": p_info["title"],
            "sha256": sha256,
            "status": st_data.get("status"),
            "published_run_id": published_run_id,
            "chunk_count": chunk_count,
            "ingest_time_seconds": round(t_paper_elapsed, 2),
            "worker_steps": step,
        }
        print(f"[Done] {p_info['id_key']}: status={st_data.get('status')}, chunks={chunk_count}, time={t_paper_elapsed:.2f}s")

    # Ingest scanned negative control
    print(f"\n[Ingest] Testing scanned negative control '{SCANNED_CONTROL['path'].name}'...")
    scanned_bytes = corpus_bytes[SCANNED_CONTROL["id_key"]]
    scanned_sha = hashlib.sha256(scanned_bytes).hexdigest()
    t_scan_start = time.perf_counter()
    res_scan_up = client.post(
        f"/api/papers?workspace_id={ws_id}",
        files=[("files", (SCANNED_CONTROL["path"].name, scanned_bytes, "application/pdf"))],
    )
    assert res_scan_up.status_code == 202
    scanned_paper_id = res_scan_up.json()["papers"][0]["id"]

    for _ in range(20):
        if not worker.run_once():
            break

    t_scan_elapsed = time.perf_counter() - t_scan_start
    res_scan_st = client.get(f"/api/papers/{scanned_paper_id}/status")
    assert res_scan_st.status_code == 200, f"Scanned-control status request failed: HTTP {res_scan_st.status_code}: {res_scan_st.text}"
    scan_st_data = res_scan_st.json()

    with SessionLocal() as db:
        scan_paper_row = db.get(Paper, scanned_paper_id)
        scan_chunks = db.query(Chunk).filter(Chunk.paper_id == scanned_paper_id).all()
        scan_job = (
            db.query(ProcessingJob)
            .filter(ProcessingJob.paper_id == scanned_paper_id)
            .order_by(ProcessingJob.created_at.desc())
            .first()
        )
        scan_error = scan_st_data.get("error_message") or (scan_job.error_message if scan_job else None)
        extraction_rejected = (
            scan_st_data.get("status") == "failed"
            and len(scan_chunks) == 0
            and bool(scan_error)
            and any(
                marker in scan_error.lower()
                for marker in ("unsupported_text", "no selectable text", "zero extractable")
            )
        )

    ingestion_records["scanned_negative_control"] = {
        "paper_id": scanned_paper_id,
        "filename": SCANNED_CONTROL["path"].name,
        "title": SCANNED_CONTROL["title"],
        "sha256": scanned_sha,
        "status": scan_st_data.get("status"),
        "error_message": scan_error,
        "chunk_count": len(scan_chunks),
        "time_seconds": round(t_scan_elapsed, 2),
        "rejection_verified": extraction_rejected,
    }
    print(f"[Done] Scanned control: status={scan_st_data.get('status')}, chunks={len(scan_chunks)}, error={ingestion_records['scanned_negative_control']['error_message']}")

    # Verify active index for workspace
    with SessionLocal() as db:
        active_idx = get_active_workspace_index(db, ws_id)
        active_index_info = None
        if active_idx:
            active_index_info = {
                "version": active_idx.version,
                "status": active_idx.status,
                "dimension": active_idx.dimension,
                "model_name": active_idx.model_name,
                "model_revision": active_idx.model_revision,
                "total_chunks": active_idx.chunk_count,
            }

    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    total_time = time.perf_counter() - t_start

    result = {
        "workspace_id": ws_id,
        "total_time_seconds": round(total_time, 2),
        "peak_tracemalloc_mb": round(peak_mem / (1024 * 1024), 2),
        "active_index": active_index_info,
        "papers": ingestion_records,
    }

    print("\n" + "=" * 80)
    print("FULL REAL CORPUS INGESTION SUMMARY")
    print("=" * 80)
    print(json.dumps(result, indent=2))

    failed_papers = [r for r in ingestion_records if r.get("status") == "failed"]
    if failed_papers:
        raise RuntimeError(
            f"Corpus ingestion failed for required papers: {[r.get('filename') for r in failed_papers]}"
        )

    # Save to disk as evidence
    out_path = PROJECT_ROOT / "docs" / "real_corpus_ingestion_summary.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(f"[Saved] Ingestion evidence saved to: {out_path}")
    return result


if __name__ == "__main__":
    run_full_corpus_ingestion()
