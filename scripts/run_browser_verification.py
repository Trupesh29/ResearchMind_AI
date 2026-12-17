"""
ResearchMind AI — Phase 1 Live Browser Acceptance Verification Script.

Executes automated end-to-end browser acceptance checks against Google Chrome.
Validates:
- Viewport responsiveness (Desktop 1440px, Tablet 768px, Mobile 375px) and horizontal overflow
- Semantic route rendering and navigation history (back, forward, refresh, 404 recovery action)
- Mobile drawer accessibility (focus trapping, initial focus, Escape restoration, background inertness)
- Visual styling (dual focus rings, text contrast measurements)
- Reduced motion suppression (CSS transition/animation suppression under prefers-reduced-motion)
- API states (healthy operational pill, offline alert banner, retry recovery)
- Clean operation (zero unexpected console errors, zero unexpected failed requests)

Configurable via CLI arguments and environment variables.
Fails with exit code 1 when any acceptance criterion is unsatisfied.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
venv_site = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
if venv_site.exists() and str(venv_site) not in sys.path:
    sys.path.insert(0, str(venv_site))


def _request_method_and_endpoint(url: str, method: str = "") -> tuple[str, str]:
    """Return a stable (method, endpoint) tuple for narrow browser exemptions."""
    parsed = urlparse(url)
    return ((method or "").upper(), parsed.path or "/")


def is_planned_request_cancellation(
    method: str,
    url: str,
    planned_cancellations: set[tuple[str, str]],
) -> bool:
    return _request_method_and_endpoint(url, method) in planned_cancellations


def is_expected_simulation_request(
    method: str,
    url: str,
    allowed_endpoints: set[tuple[str, str]],
) -> bool:
    return _request_method_and_endpoint(url, method) in allowed_endpoints


def is_expected_not_found_request(method: str, url: str) -> bool:
    return _request_method_and_endpoint(url, method) == ("GET", "/non-existent-test-route")


def is_expected_simulation_console_error(
    message: str,
    allowed_requests: set[tuple[str, str]],
    location_url: str | None = None,
) -> bool:
    """Match simulated network errors only when their explicit URL is allow-listed."""
    if not any(marker in message for marker in ("net::ERR_", "Failed to load resource")):
        return False

    urls = re.findall(r"https?://[^\s\"'<>]+", message)
    if location_url:
        urls.append(location_url)
    for candidate in urls:
        url = candidate.rstrip(".,);]")
        path = urlparse(url).path or "/"
        # Console messages do not expose the HTTP method; only permit an exact URL
        # when its allow-list contains exactly one method for that endpoint.
        allowed_methods = {method for method, endpoint in allowed_requests if endpoint == path}
        if len(allowed_methods) == 1:
            return True
    return False


def runner_runtime_profile() -> dict[str, str]:
    """Report runtime settings from the runner process without importing app helpers."""
    return {
        key: os.environ.get(key, "")
        for key in (
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MODEL_ASSET_MODE",
            "HF_HUB_OFFLINE",
            "TRANSFORMERS_OFFLINE",
        )
    }
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"


def create_academic_pdf(target_path: Path) -> None:
    """Generate a rich 2-page academic PDF with selectable text using PyMuPDF."""
    try:
        import pymupdf

        doc = pymupdf.open()
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((50, 60), "Attention Is All You Need")
        p1.insert_text((50, 100), "Abstract")
        p1.insert_text(
            (50, 130),
            "We propose the Transformer architecture based entirely on self-attention mechanisms, dispensing with recurrence and convolutions entirely.",
        )
        p1.insert_text((50, 200), "1. Introduction")
        p1.insert_text(
            (50, 230),
            "Recurrent neural networks have been firmly established as state of the art approaches in sequence modeling.",
        )
        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((50, 60), "2. Methodology")
        p2.insert_text(
            (50, 90),
            "The Transformer model architecture follows an encoder-decoder structure using stacked self-attention and point-wise fully connected layers.",
        )
        p2.insert_text((50, 160), "3. References")
        p2.insert_text((50, 190), "[1] Vaswani, A., et al. Attention is all you need. NeurIPS 2017.")
        doc.save(str(target_path))
        doc.close()
    except ImportError:
        escaped_target = str(target_path).replace("\\", "\\\\")
        code = (
            "import pymupdf; "
            "doc = pymupdf.open(); "
            "p1 = doc.new_page(width=612, height=792); "
            "p1.insert_text((50, 60), 'Attention Is All You Need'); "
            "p1.insert_text((50, 100), 'Abstract'); "
            "p1.insert_text((50, 130), 'We propose the Transformer architecture based entirely on self-attention mechanisms.'); "
            "p1.insert_text((50, 200), '1. Introduction'); "
            "p1.insert_text((50, 230), 'Recurrent neural networks have been firmly established as state of the art.'); "
            "p2 = doc.new_page(width=612, height=792); "
            "p2.insert_text((50, 60), '2. Methodology'); "
            "p2.insert_text((50, 90), 'The Transformer model architecture follows an encoder-decoder structure.'); "
            "p2.insert_text((50, 160), '3. References'); "
            "p2.insert_text((50, 190), '[1] Vaswani, A., et al. Attention is all you need. NeurIPS 2017.'); "
            f"doc.save(r'{escaped_target}'); doc.close()"
        )
        subprocess.run([str(VENV_PYTHON), "-c", code], check=True, cwd=str(PROJECT_ROOT), env=os.environ)


def create_academic_pdf_b(target_path: Path) -> None:
    """Generate a rich 2-page academic PDF for Paper B with distinct selectable text using PyMuPDF."""
    try:
        import pymupdf

        doc = pymupdf.open()
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((50, 60), "BERT: Pre-training of Deep Bidirectional Transformers")
        p1.insert_text((50, 100), "Abstract")
        p1.insert_text(
            (50, 130),
            "We introduce BERT, designed to pre-train deep bidirectional representations from unlabeled text by conditioning on both left and right context.",
        )
        p1.insert_text((50, 200), "1. Introduction")
        p1.insert_text(
            (50, 230),
            "Language representation models pre-trained on corpora have revolutionized NLP.",
        )
        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((50, 60), "2. Architecture")
        p2.insert_text(
            (50, 90),
            "The architecture is a multi-layer bidirectional Transformer encoder based on the original Transformer model.",
        )
        p2.insert_text((50, 160), "3. References")
        p2.insert_text((50, 190), "[1] Devlin, J., et al. BERT. NAACL 2019.")
        doc.save(str(target_path))
        doc.close()
    except ImportError:
        escaped_target = str(target_path).replace("\\", "\\\\")
        code = (
            "import pymupdf; "
            "doc = pymupdf.open(); "
            "p1 = doc.new_page(width=612, height=792); "
            "p1.insert_text((50, 60), 'BERT: Pre-training of Deep Bidirectional Transformers\\n\\nAbstract\\nWe introduce BERT, designed to pre-train deep bidirectional representations.\\n\\n1. Introduction\\nLanguage representation models pre-trained on corpora have revolutionized NLP.'); "
            "p2 = doc.new_page(width=612, height=792); "
            "p2.insert_text((50, 60), '2. Architecture\\nThe architecture is a multi-layer bidirectional Transformer encoder.\\n\\n3. References\\n[1] Devlin, J., et al. BERT. NAACL 2019.'); "
            f"doc.save(r'{escaped_target}'); doc.close()"
        )
        subprocess.run([str(VENV_PYTHON), "-c", code], check=True, cwd=str(PROJECT_ROOT), env=os.environ)


def create_cross_page_academic_pdf(target_path: Path) -> None:
    """Generate a 2-page PDF whose multi-line section spans pages 1-2 in a single chunk."""
    import pymupdf

    doc = pymupdf.open()
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((50, 60), "Sparse Attention Efficiency Study")
    p1.insert_text((50, 110), "1. Methodology")
    p1.insert_text((50, 140), "This paper describes the experimental setup.")
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text(
        (50, 60),
        "Sparse attention [2] reduces memory usage on long sequences.\nThis approach scales cleanly across contexts.",
    )
    doc.save(str(target_path))
    doc.close()


def compute_local_database_identity() -> str | None:
    """Compute normalized SHA256 database identity from local environment / settings."""
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        try:
            from backend.app.core.config import get_settings

            db_url = get_settings().DATABASE_URL
        except Exception:
            return None
    if not db_url:
        return None

    db_url_str = str(db_url).strip()
    if db_url_str.startswith("sqlite:///"):
        path_part = db_url_str[len("sqlite:///") :]
        if not path_part.startswith(":memory:"):
            norm_path = Path(path_part).resolve().as_posix().lower()
            db_url_str = f"sqlite:///{norm_path}"
    return hashlib.sha256(db_url_str.encode("utf-8")).hexdigest()


def verify_disposable_database_ownership(base_url: str) -> str:
    """
    Verify that the local runtime environment owns and points to the exact same disposable
    database as the target backend server before executing any mutations or worker drains.
    Fails closed if:
    1. Local DISPOSABLE_TEST_ENV is not '1' or 'true'
    2. Remote /api/config/public disposable_test_env is not True
    3. Remote database_identity is missing
    4. Local database_identity does not match remote database_identity
    """
    local_disp = os.environ.get("DISPOSABLE_TEST_ENV", "").strip().lower()
    if local_disp not in ("1", "true"):
        raise RuntimeError(
            "Local environment is not configured as disposable (DISPOSABLE_TEST_ENV is not '1' or 'true'). "
            "Refusing to execute worker drain or chunk seeding against unverified local data."
        )

    cfg_url = f"{base_url.rstrip('/')}/api/config/public"
    try:
        req = urllib.request.Request(cfg_url, headers={"User-Agent": "ResearchMind-OwnershipVerifier/1.0"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=5) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Remote backend responded with HTTP {resp.status} at {cfg_url}")
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Failed to query backend disposable configuration at {cfg_url}: {exc}") from exc

    if not data.get("disposable_test_env"):
        raise RuntimeError(
            f"Remote backend at {base_url} is not in a disposable test environment (disposable_test_env is False). "
            "Refusing to execute mutating operations."
        )

    remote_identity = data.get("database_identity")
    if not remote_identity:
        raise RuntimeError(
            f"Remote backend at {base_url} did not provide a database_identity token. "
            "Refusing to execute mutating operations."
        )

    local_identity = compute_local_database_identity()
    if not local_identity:
        raise RuntimeError(
            "Local environment has no identifiable DATABASE_URL configured. "
            "Cannot bind local worker/seeding to backend database."
        )

    if local_identity != remote_identity:
        raise RuntimeError(
            f"Mismatched database configuration between local caller and remote backend!\n"
            f"Local database identity:  {local_identity}\n"
            f"Remote database identity: {remote_identity}\n"
            "Worker drain and seeding aborted to protect database integrity."
        )

    return local_identity


def drain_worker_engine(max_cycles: int = 15, base_url: str | None = None, lease_timeout_seconds: int = 30) -> int:
    """Run disposable worker engine iterations to process queued document stages."""
    if base_url:
        verify_disposable_database_ownership(base_url)
    try:
        from worker.engine import WorkerEngine

        worker = WorkerEngine(lease_timeout_seconds=lease_timeout_seconds)
        cycles = 0
        for _ in range(max_cycles):
            if not worker.run_once():
                break
            cycles += 1
            time.sleep(0.1)
        return cycles
    except ImportError:
        code = f"""
import time
from worker.engine import WorkerEngine

worker = WorkerEngine(lease_timeout_seconds={lease_timeout_seconds})
cycles = 0
for _ in range({max_cycles}):
    if not worker.run_once():
        break
    cycles += 1
    time.sleep(0.1)
print(f"WORKER_CYCLES:{{cycles}}")
"""
        try:
            proc = subprocess.run(
                [str(VENV_PYTHON), "-c", code],
                capture_output=True,
                text=True,
                check=True,
                cwd=str(PROJECT_ROOT),
                env=os.environ,
            )
            for line in proc.stdout.splitlines():
                if line.startswith("WORKER_CYCLES:"):
                    return int(line.split(":")[1])
            return 0
        except subprocess.CalledProcessError as err:
            print(
                f"[WORKER SUBPROCESS ERROR]\nSTDOUT:\n{err.stdout}\nSTDERR:\n{err.stderr}",
                file=sys.stderr,
            )
            raise


def seed_additional_chunks(paper_id: str, target_count: int = 105, base_url: str | None = None) -> int:
    """Seed additional chunks for paper_id up to target_count to test >100 pagination."""
    if base_url:
        verify_disposable_database_ownership(base_url)
    try:
        import json
        import uuid

        from backend.app.db.models import Chunk, Paper, utcnow_iso
        from backend.app.db.session import get_session_factory

        factory = get_session_factory()
        with factory() as db:
            paper = db.query(Paper).filter(Paper.id == paper_id).first()
            if not paper or not paper.published_run_id:
                return 0
            pub_run = paper.published_run_id
            existing = db.query(Chunk).filter(Chunk.paper_id == paper_id, Chunk.run_id == pub_run).all()
            max_idx = max([c.chunk_index for c in existing], default=-1)
            now_str = utcnow_iso()
            added = 0
            for idx in range(max_idx + 1, target_count):
                pg = 2 if idx >= 50 else 1
                sec = "methodology" if pg == 2 else "abstract"
                c = Chunk(
                    id=str(uuid.uuid4()),
                    paper_id=paper_id,
                    run_id=pub_run,
                    chunk_index=idx,
                    page_start=pg,
                    page_end=pg,
                    section=sec,
                    text=f"Synthesized research chunk {idx} discussing academic methodology, token bounds, and verified findings.",
                    token_count=120,
                    block_ids_json=json.dumps(["b1", "b2"]),
                    is_excluded=0,
                    tokenizer_name="sentence-transformers/all-MiniLM-L6-v2",
                    tokenizer_revision="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
                    created_at=now_str,
                )
                db.add(c)
                added += 1
            db.commit()
            return added
    except ImportError:
        code = f"""
import sys
import json
import uuid
from backend.app.db.session import get_session_factory
from backend.app.db.models import Paper, Chunk, utcnow_iso

factory = get_session_factory()
with factory() as db:
    paper = db.query(Paper).filter(Paper.id == '{paper_id}').first()
    if not paper or not paper.published_run_id:
        print("SEED_COUNT:0")
        sys.exit(0)
    pub_run = paper.published_run_id
    existing = db.query(Chunk).filter(Chunk.paper_id == '{paper_id}', Chunk.run_id == pub_run).all()
    max_idx = max([c.chunk_index for c in existing], default=-1)
    now_str = utcnow_iso()
    added = 0
    for idx in range(max_idx + 1, {target_count}):
        pg = 2 if idx >= 50 else 1
        sec = "methodology" if pg == 2 else "abstract"
        c = Chunk(
            id=str(uuid.uuid4()),
            paper_id='{paper_id}',
            run_id=pub_run,
            chunk_index=idx,
            page_start=pg,
            page_end=pg,
            section=sec,
            text=f"Synthesized research chunk {{idx}} discussing academic methodology, token bounds, and verified findings.",
            token_count=120,
            block_ids_json=json.dumps(["b1", "b2"]),
            is_excluded=0,
            tokenizer_name="sentence-transformers/all-MiniLM-L6-v2",
            tokenizer_revision="1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
            created_at=now_str,
        )
        db.add(c)
        added += 1
    db.commit()
    print(f"SEED_COUNT:{{added}}")
"""
        try:
            proc = subprocess.run(
                [str(VENV_PYTHON), "-c", code],
                capture_output=True,
                text=True,
                check=True,
                cwd=str(PROJECT_ROOT),
                env=os.environ,
            )
            for line in proc.stdout.splitlines():
                if line.startswith("SEED_COUNT:"):
                    return int(line.split(":")[1])
            return 0
        except subprocess.CalledProcessError as err:
            print(
                f"[SEEDING SUBPROCESS ERROR]\nSTDOUT:\n{err.stdout}\nSTDERR:\n{err.stderr}",
                file=sys.stderr,
            )
            raise


def get_workspace_index_details(workspace_id: str) -> dict:
    """Retrieve active index metadata, version, and membership count via project venv."""
    code = f"""
import sys, os, json
from backend.app.services.index_service import get_active_workspace_index, verify_index_artifacts_integrity
from backend.app.db.models import IndexChunk
from backend.app.db.session import get_session_factory

factory = get_session_factory()
with factory() as db:
    act_idx = get_active_workspace_index(db, '{workspace_id}')
    if act_idx and act_idx.version >= 1:
        ok = verify_index_artifacts_integrity(act_idx, db=db)
        chunk_count = db.query(IndexChunk).filter(IndexChunk.index_id == act_idx.id).count()
        print("INDEX_DETAILS:" + json.dumps({{
            "verified": ok,
            "version": act_idx.version,
            "model_name": act_idx.model_name,
            "dimension": act_idx.dimension,
            "chunk_count": chunk_count,
        }}))
    else:
        print("INDEX_DETAILS:" + json.dumps({{"verified": False}}))
"""
    try:
        proc = subprocess.run(
            [str(VENV_PYTHON), "-c", code],
            capture_output=True,
            text=True,
            check=True,
            cwd=str(PROJECT_ROOT),
            env=os.environ,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("INDEX_DETAILS:"):
                return json.loads(line[len("INDEX_DETAILS:") :].strip())
        return {"verified": False}
    except Exception as err:
        print(f"[Phase 5 details error] {err}", file=sys.stderr)
        return {"verified": False}


def check_workspace_index_published(workspace_id: str) -> bool:
    """Verify active published index and artifact integrity via project venv."""
    details = get_workspace_index_details(workspace_id)
    return details.get("verified") is True


def check_late_response_isolation(
    qc_dialog,
    expected_paper_title: str,
    reprocess_btn,
    expected_chunk_text: str | None = None,
    prohibited_chunk_text: str | list[str] | tuple[str, ...] | None = None,
    min_chunks: int = 1,
    expected_status_not_failed: bool = True,
    expected_chunks: list[str] | None = None,
    exact_chunk_count: int | None = None,
) -> tuple[bool, dict[str, bool]]:
    """Evaluates whether the active modal state for Paper B remained completely uncorrupted

    after Paper A's delayed reprocess response settled in the background.

    Verifies:
    1. Document title belongs to Paper B (expected_paper_title is visible in dialog).
    2. Reprocess button belongs to Paper B, is enabled, and is not stranded in 'Enqueueing...'.
    3. No success feedback banner from Paper A leaked into Paper B (the actual UI contract text:
       'Reprocessing job enqueued successfully. Pipeline restarted.').
    4. No error feedback banner from Paper A leaked into Paper B.
    5. No stale generation warning ('Reprocessing in Progress (Old Bundle Shown)') leaked into Paper B.
    6. Paper B chunk list remains loaded ('Loaded ' text count > 0, and not 'Loaded 0 of 0 chunks' if min_chunks > 0,
       and chunk card count >= min_chunks).
    7. Paper B chunks contain Paper B's expected text scoped strictly to chunk cards/bodies (not dialog title).
    8. Paper B chunks DO NOT contain Paper A's text (no cross-contamination across cards and dialog).
    9. Paper B status is not 'Processing Failed' (if expected_status_not_failed is True).
    """
    b_title_intact = qc_dialog.get_by_text(expected_paper_title, exact=False).count() > 0
    b_btn_enabled = reprocess_btn.is_enabled() and (reprocess_btn.text_content() or "").strip() == "Reprocess"
    no_leaked_success_banner = qc_dialog.get_by_text("Reprocessing job enqueued successfully", exact=False).count() == 0
    no_leaked_error_banner = qc_dialog.get_by_text("Failed to trigger reprocess", exact=False).count() == 0
    no_stale_warning = qc_dialog.get_by_text("Reprocessing in Progress (Old Bundle Shown)", exact=False).count() == 0

    # Locate chunk cards / bodies scoped strictly to chunk elements (article, .chunk-card, [data-testid='chunk-card'])
    chunk_cards = qc_dialog.locator("article, .chunk-card, [data-testid='chunk-card']")
    card_count = chunk_cards.count()

    # Extract card texts if card_count > 0 and .all() is available
    card_texts: list[str] = []
    if card_count > 0:
        try:
            card_texts = [card.inner_text().strip() for card in chunk_cards.all()]
        except Exception:
            try:
                card_texts = [card.text_content().strip() for card in chunk_cards.all()]
            except Exception:
                card_texts = []

    # Chunks integrity: verify loaded text and that it is not 'Loaded 0 of 0 chunks' when min_chunks > 0
    b_chunks_intact = qc_dialog.get_by_text("Loaded ", exact=False).count() > 0
    if min_chunks > 0 and qc_dialog.get_by_text("Loaded 0 of 0 chunks", exact=False).count() > 0:
        b_chunks_intact = False
    if min_chunks > 0 and card_count < min_chunks:
        b_chunks_intact = False
    if exact_chunk_count is not None and card_count != exact_chunk_count:
        b_chunks_intact = False

    # Content verification: B's expected content must be present INSIDE chunk cards/bodies (NOT in title)
    b_chunk_content_verified = True
    if expected_chunk_text:
        if card_count > 0:
            b_chunk_content_verified = chunk_cards.get_by_text(expected_chunk_text, exact=False).count() > 0
        else:
            b_chunk_content_verified = False

    # Exact expected chunks verification if provided
    if expected_chunks is not None:
        if card_count != len(expected_chunks):
            b_chunk_content_verified = False
        elif card_texts:
            for exp, actual in zip(expected_chunks, card_texts):
                if exp not in actual and actual not in exp:
                    b_chunk_content_verified = False
                    break

    # Cross-contamination prevention: prohibited content must NOT be present in chunk cards or dialog
    no_cross_paper_chunks = True
    if prohibited_chunk_text:
        if isinstance(prohibited_chunk_text, str):
            prohibited_items = [prohibited_chunk_text]
        else:
            prohibited_items = list(prohibited_chunk_text)
        for item in prohibited_items:
            if not item:
                continue
            if card_count > 0 and chunk_cards.get_by_text(item, exact=False).count() > 0:
                no_cross_paper_chunks = False
                break
            # In dedicated page views, <select> dropdown legitimately lists other workspace papers;
            # verify that prohibited content is not rendered outside the selection dropdown.
            leaked_locator = qc_dialog.get_by_text(item, exact=False)
            if leaked_locator.count() > 0:
                try:
                    non_select = [
                        el
                        for el in leaked_locator.all()
                        if el.evaluate("node => !node.closest('select') && node.tagName !== 'OPTION'")
                    ]
                    if len(non_select) > 0:
                        no_cross_paper_chunks = False
                        break
                except Exception:
                    no_cross_paper_chunks = False
                    break

    # If expected_chunks is provided, verify no foreign chunks exist (all card texts belong to expected_chunks)
    if expected_chunks is not None and card_count > 0 and card_texts:
        for text in card_texts:
            if not any(exp in text or text in exp for exp in expected_chunks):
                no_cross_paper_chunks = False
                break

    # Status check: not processing failed
    b_status_healthy = True
    if expected_status_not_failed:
        b_status_healthy = qc_dialog.get_by_text("Processing Failed", exact=False).count() == 0

    checks = {
        "b_title_intact": b_title_intact,
        "b_btn_enabled": b_btn_enabled,
        "no_leaked_success_banner": no_leaked_success_banner,
        "no_leaked_error_banner": no_leaked_error_banner,
        "no_stale_warning": no_stale_warning,
        "b_chunks_intact": b_chunks_intact,
        "b_chunk_content_verified": b_chunk_content_verified,
        "no_cross_paper_chunks": no_cross_paper_chunks,
        "b_status_healthy": b_status_healthy,
    }
    all_passed = all(checks.values())
    return all_passed, checks


def check_workspace_delayed_retrieval_isolation(
    container: Any,
    expected_workspace_id: str,
    active_select: Any,
    submit_btn: Any,
    expected_passage_text: str | None = None,
    prohibited_passage_text: str | list[str] | None = None,
    error_alert_locator: Any | None = None,
) -> tuple[bool, dict[str, bool]]:
    """Validates that delayed in-flight retrieval requests from Workspace A do not leak

    into Workspace B after switching workspaces in the Evidence Retrieval UI.

    Verifies:
    1. Selected workspace matches expected_workspace_id.
    2. Submit button is enabled and not stuck in a disabled/searching state.
    3. Zero error alerts are rendered.
    4. Expected passage text from Workspace B is present in the container.
    5. Prohibited passage text from Workspace A is strictly absent from the container.
    """
    # 1. Selected workspace check
    selected_id_matched = False
    try:
        val = active_select.input_value()
        selected_id_matched = val == expected_workspace_id
    except Exception:
        try:
            val = active_select.text_content() or ""
            selected_id_matched = expected_workspace_id in val
        except Exception:
            selected_id_matched = False

    # 2. Submit button enabled check
    btn_enabled = False
    try:
        btn_enabled = submit_btn.is_enabled()
    except Exception:
        btn_enabled = False

    # 3. No error alert check
    no_error_alert = True
    if error_alert_locator is not None:
        try:
            no_error_alert = error_alert_locator.count() == 0
        except Exception:
            no_error_alert = False

    # 4. Expected passage content check
    expected_content_verified = True
    if expected_passage_text:
        try:
            expected_content_verified = container.get_by_text(expected_passage_text, exact=False).count() > 0
        except Exception:
            expected_content_verified = False

    # 5. Prohibited passage content check (no cross-workspace leakage)
    no_prohibited_content = True
    if prohibited_passage_text:
        prohibited_items = (
            [prohibited_passage_text] if isinstance(prohibited_passage_text, str) else list(prohibited_passage_text)
        )
        for item in prohibited_items:
            if not item:
                continue
            try:
                if container.get_by_text(item, exact=False).count() > 0:
                    no_prohibited_content = False
                    break
            except Exception:
                no_prohibited_content = False
                break

    checks = {
        "selected_workspace_matched": selected_id_matched,
        "submit_button_enabled": btn_enabled,
        "no_error_alert": no_error_alert,
        "expected_content_verified": expected_content_verified,
        "no_cross_workspace_passages": no_prohibited_content,
    }
    all_passed = all(checks.values())
    return all_passed, checks


REQUIRED_WEEK6_JOURNEYS: tuple[str, ...] = (
    "workspace_creation_and_switching",
    "upload_progress_to_ready",
    "pdf_source_navigation",
    "selected_paper_retrieval",
    "assistant_answer_citations_abstention",
    "explorer_summary_and_comparison",
    "report_generation_and_download",
    "model_lab_evaluations",
    "refresh_and_history_persistence",
)

REQUIRED_WEEK6_RECOVERIES: tuple[str, ...] = (
    "backend_offline_reconnection",
    "workspace_switch_during_delayed_request",
    "rapid_repeated_submissions",
    "stale_view_recovery",
    "worker_interruption_restart",
    "refresh_during_processing",
    "corrupt_missing_index_recovery",
)


def evaluate_acceptance(
    results: dict,
    require_phase2: bool = False,
    require_phase4: bool = False,
    require_phase5: bool = False,
    require_week6: bool = False,
) -> tuple[bool, list[str], dict[str, bool]]:
    """
    Evaluates runner results against explicit acceptance criteria.

    Returns:
        tuple[bool, list[str], dict[str, bool]]:
            - overall_passed: True if all criteria pass, False otherwise
            - failure_reasons: List of descriptive failure messages
            - criteria_status: Dictionary mapping each criterion name to its boolean status
    """
    failures: list[str] = []
    criteria: dict[str, bool] = {}

    # Check for unhandled runner exceptions
    if results.get("runner_exception"):
        failures.append(f"Runner encountered an unhandled exception: {results['runner_exception']}")

    # 1. Viewports & Overflow (Desktop, Tablet 768px, Mobile 375px)
    overflow = results.get("overflow_checks", {})
    tablet_overflow = overflow.get("tablet_768", {}).get("has_horizontal_overflow")
    mobile_overflow = overflow.get("mobile_375", {}).get("has_horizontal_overflow")

    c1_passed = tablet_overflow is False and mobile_overflow is False
    if tablet_overflow is not False:
        failures.append(f"Tablet (768px) horizontal overflow detected: {tablet_overflow}")
    if mobile_overflow is not False:
        failures.append(f"Mobile (375px) horizontal overflow detected: {mobile_overflow}")
    criteria["no_horizontal_overflow"] = c1_passed

    # 2. Semantic Routes and Navigation History
    routes = results.get("routes", {})
    nav = results.get("navigation_history", {})
    routes_present = all(route in routes for route in ["landing", "dashboard", "library", "not_found"])
    nav_history_valid = (
        nav.get("button_nav_to_dashboard") is True
        and nav.get("sidebar_nav_to_library") is True
        and nav.get("history_back_success") is True
        and nav.get("history_forward_success") is True
        and nav.get("refresh_state_preserved") is True
    )
    recovery_404_valid = routes.get("not_found", {}).get("recovery_action_navigates_to_dashboard") is True

    c2_passed = routes_present and nav_history_valid and recovery_404_valid
    if not routes_present:
        failures.append("Not all required routes were rendered and recorded")
    if not nav_history_valid:
        failures.append(f"Navigation/history check failed: {nav}")
    if not recovery_404_valid:
        failures.append("404 recovery action did not navigate back to dashboard")
    criteria["routes_and_navigation"] = c2_passed

    # 3. Mobile Navigation Drawer Accessibility & Dialog Semantics
    drawer = results.get("mobile_menu")
    if not isinstance(drawer, dict) or not drawer:
        failures.append("Mobile drawer accessibility verification results missing or empty")
        criteria["mobile_drawer_accessibility"] = False
    else:
        c3_checks = [
            (
                drawer.get("drawer_closed_on_escape") is True,
                "Mobile drawer did not close when Escape key was pressed",
            ),
            (
                drawer.get("dialog_role") == "dialog",
                f"Mobile drawer role is not 'dialog': got '{drawer.get('dialog_role')}'",
            ),
            (
                drawer.get("aria_modal") == "true",
                f"Mobile drawer aria-modal is not 'true': got '{drawer.get('aria_modal')}'",
            ),
            (
                drawer.get("initial_aria_expanded") == "false",
                f"Mobile drawer trigger initial aria-expanded is not 'false': got '{drawer.get('initial_aria_expanded')}'",
            ),
            (
                drawer.get("open_aria_expanded") == "true",
                f"Mobile drawer trigger open aria-expanded is not 'true': got '{drawer.get('open_aria_expanded')}'",
            ),
            (
                drawer.get("escape_aria_expanded") == "false",
                f"Mobile drawer trigger post-escape aria-expanded is not 'false': got '{drawer.get('escape_aria_expanded')}'",
            ),
            (
                drawer.get("aria_controls") == "mobile-nav-drawer",
                f"Mobile drawer trigger aria-controls is not 'mobile-nav-drawer': got '{drawer.get('aria_controls')}'",
            ),
            (
                drawer.get("initial_focus_correct") is True,
                f"Mobile drawer initial focus invalid: {drawer.get('initial_focus')}",
            ),
            (
                drawer.get("tab_containment") is True,
                "Mobile drawer Tab focus containment failed (focus escaped dialog)",
            ),
            (
                drawer.get("shift_tab_containment") is True,
                "Mobile drawer Shift+Tab focus containment failed (focus escaped dialog)",
            ),
            (
                drawer.get("escape_focus_restoration") is True,
                "Mobile drawer Escape key did not restore focus to hamburger trigger button",
            ),
            (
                drawer.get("backdrop_click_closes") is True,
                "Clicking mobile drawer backdrop did not close the drawer",
            ),
            (
                drawer.get("background_interaction_blocked") is True,
                "Mobile drawer did not block background interactions while open",
            ),
        ]
        c3_passed = True
        for passed, msg in c3_checks:
            if not passed:
                c3_passed = False
                failures.append(msg)
        criteria["mobile_drawer_accessibility"] = c3_passed

    # 4. Reduced Motion Suppression
    motion = results.get("reduced_motion", {})
    query_matches = motion.get("prefers_reduced_motion_query_matches") is True
    animations_suppressed = motion.get("animations_and_transitions_suppressed") is True

    c4_passed = query_matches and animations_suppressed
    if not query_matches:
        failures.append("prefers-reduced-motion media query was not matched by page")
    if not animations_suppressed:
        failures.append(
            f"Animations/transitions were not suppressed under reduced motion: {motion.get('reduced_sample_transition_duration_s')}s"
        )
    criteria["reduced_motion_suppressed"] = c4_passed

    # 5. Contrast Measurements
    contrast = results.get("contrast_checks", {})
    contrast_passed = len(contrast) > 0 and all(check.get("passes") is True for check in contrast.values())
    if len(contrast) == 0:
        failures.append("No contrast checks were recorded")
    else:
        for name, check in contrast.items():
            if not check.get("passes"):
                failures.append(
                    f"Contrast failure for '{name}': ratio {check.get('ratio')} below threshold {check.get('threshold')}"
                )
    criteria["contrast_ratios"] = contrast_passed

    # 6. API States & Offline Recovery
    api_states = results.get("api_states", {})
    status_text = api_states.get("connected_status_text", "")
    offline_visible = api_states.get("offline_banner_visible") is True
    recovered = api_states.get("recovered_successfully") is True

    c6_passed = "Connected" in status_text and offline_visible and recovered
    if "Connected" not in status_text:
        failures.append(f"Initial API status did not indicate connected: '{status_text}'")
    if not offline_visible:
        failures.append("Simulated network outage did not display offline alert banner")
    if not recovered:
        failures.append("Clicking retry did not successfully recover the operational status")
    criteria["api_states_and_recovery"] = c6_passed

    # 7. Clean Operation (Zero Unexpected Console Errors / Failed Requests / Cleanup Errors)
    unexpected_errors = results.get("unexpected_console_errors", [])
    unexpected_page_errors = results.get("unexpected_page_errors", [])
    unexpected_reqs = results.get("unexpected_failed_requests", [])
    cleanup_errors = results.get("cleanup_errors", [])

    c7_passed = (
        len(unexpected_errors) == 0
        and len(unexpected_page_errors) == 0
        and len(unexpected_reqs) == 0
        and len(cleanup_errors) == 0
    )
    if len(unexpected_errors) > 0:
        failures.append(f"Unexpected console errors detected ({len(unexpected_errors)}): {unexpected_errors}")
    if len(unexpected_page_errors) > 0:
        failures.append(f"Unexpected page errors detected ({len(unexpected_page_errors)}): {unexpected_page_errors}")
    if len(unexpected_reqs) > 0:
        failures.append(f"Unexpected failed network requests detected ({len(unexpected_reqs)}): {unexpected_reqs}")
    if len(cleanup_errors) > 0:
        failures.append(f"Cleanup errors recorded ({len(cleanup_errors)}): {cleanup_errors}")
    criteria["clean_operation"] = c7_passed

    # 8. Phase 2 Library Lifecycle
    if "phase2_lifecycle" in results:
        p2 = results["phase2_lifecycle"]
        p2_passed = (
            p2.get("workspace_created") is True
            and p2.get("pdf_uploaded") is True
            and p2.get("duplicate_identified") is True
            and p2.get("corrupt_rejected") is True
            and p2.get("search_success") is True
            and p2.get("viewer_opened") is True
            and p2.get("viewer_pdf_loaded") is True
            and p2.get("viewer_escape_closed") is True
            and p2.get("cancel_deletion_kept_paper") is True
            and p2.get("confirm_deletion_removed_paper") is True
            and p2.get("workspace_deleted") is True
        )
        if not p2_passed:
            failures.append(f"Phase 2 Library Lifecycle criteria failed: {p2}")
        criteria["phase2_library_lifecycle"] = p2_passed
    elif require_phase2:
        failures.append("Phase 2 Library Lifecycle verification is required but missing from results.")
        criteria["phase2_library_lifecycle"] = False

    # 9. Phase 4 Quality Center & Planned Routes
    if "phase4_quality_center" in results:
        p4 = results["phase4_quality_center"]
        p4_passed = (
            p4.get("planned_routes_available") is True
            and p4.get("quality_route_guidance") is True
            and p4.get("disposable_worker_lifecycle") is True
            and p4.get("real_processed_chunks") is True
            and p4.get("page_gt1_source_navigation") is True
            and p4.get("pagination_gt100_chunks") is True
            and p4.get("transient_recovery") is True
            and p4.get("late_response_isolation") is True
            and p4.get("quality_modal_opened") is True
            and p4.get("quality_tabs_present") is True
            and p4.get("quality_modal_escape_closed") is True
        )
        if not p4_passed:
            failures.append(f"Phase 4 Quality Center criteria failed: {p4}")
        criteria["phase4_quality_center"] = p4_passed
    elif require_phase4:
        failures.append("Phase 4 Quality Center verification is required but missing from results.")
        criteria["phase4_quality_center"] = False

    # 10. Phase 5 Vector Embedding & Index Lifecycle
    if "phase5_index_lifecycle" in results:
        p5 = results["phase5_index_lifecycle"]
        obs = p5.get("observed_index_details") or {}
        rec = p5.get("observed_indexing_recovery") or {}

        if require_phase5:
            obs_valid = (
                isinstance(obs, dict)
                and obs.get("artifact_integrity_verified") is True
                and obs.get("version", 0) > 0
                and bool(obs.get("model_name"))
                and obs.get("dimension", 0) > 0
                and obs.get("chunk_count", 0) > 0
                and obs.get("ui_model_verified") is True
                and obs.get("ui_dim_verified") is True
                and obs.get("ui_norm_verified") is True
                and obs.get("ui_faiss_verified") is True
                and obs.get("ui_bm25_verified") is True
            )
            if not obs_valid:
                failures.append(f"Phase 5 observed index details incomplete or unverified: {obs}")

            rec_valid = (
                isinstance(rec, dict)
                and bool(rec.get("paper_id"))
                and rec.get("initial_failure_observed") is True
                and rec.get("reprocess_triggered") is True
                and rec.get("final_status") == "ready"
                and rec.get("recovered_to_ready") is True
            )
            if not rec_valid:
                failures.append(f"Phase 5 observed indexing recovery incomplete or unverified: {rec}")

            p5_passed = (
                p5.get("real_worker_pipeline_to_ready") is True
                and p5.get("embedding_stage_verified") is True
                and p5.get("indexing_stage_verified") is True
                and p5.get("active_workspace_index_published") is True
                and p5.get("quality_center_index_details") is True
                and p5.get("transient_failure_recovery") is True
                and obs_valid
                and rec_valid
            )
        else:
            obs_passed = (
                (obs.get("artifact_integrity_verified") is True and obs.get("chunk_count", 0) > 0) if obs else True
            )
            p5_passed = (
                p5.get("real_worker_pipeline_to_ready") is True
                and p5.get("embedding_stage_verified") is True
                and p5.get("indexing_stage_verified") is True
                and p5.get("active_workspace_index_published") is True
                and p5.get("quality_center_index_details") is True
                and p5.get("transient_failure_recovery") is True
                and obs_passed
            )

        if not p5_passed:
            failures.append(f"Phase 5 Index Lifecycle criteria failed: {p5}")
        criteria["phase5_index_lifecycle"] = p5_passed
    elif require_phase5:
        failures.append("Phase 5 Index Lifecycle verification is required but missing from results.")
        criteria["phase5_index_lifecycle"] = False

    # 11. Viewports & Responsive Layout Integrity
    if "viewports" in results:
        vps = results["viewports"]
        required_vps = ["desktop_1440", "tablet_768", "mobile_375"]
        all_vps_present = all(vp in vps for vp in required_vps)
        if require_phase5 and not all_vps_present:
            failures.append(f"Missing required viewports in results: {[vp for vp in required_vps if vp not in vps]}")

        for vp_name in required_vps:
            if vp_name in vps:
                vp_data = vps[vp_name]
                if vp_data.get("has_horizontal_overflow") is True:
                    failures.append(f"Quality Center horizontal overflow in {vp_name}")
                if require_phase5:
                    shot_path_str = vp_data.get("screenshot_path")
                    if not shot_path_str or not Path(shot_path_str).exists() or Path(shot_path_str).stat().st_size == 0:
                        failures.append(f"Quality Center screenshot missing or empty for {vp_name}: {shot_path_str}")
                    if vp_data.get("h1_visible") is not True:
                        failures.append(f"Quality Center h1 not visible in {vp_name}")
                    if vp_data.get("workspace_select_usable") is not True:
                        failures.append(f"Quality Center workspace selector not usable in {vp_name}")
                    if vp_data.get("paper_selected") is not True:
                        failures.append(f"Quality Center paper not selected in {vp_name}")
                    if vp_data.get("pipeline_visible") is not True:
                        failures.append(f"Quality Center pipeline tab not visible in {vp_name}")
                    if vp_data.get("index_membership_visible") is not True:
                        failures.append(f"Quality Center index & membership tab not visible in {vp_name}")
    elif require_phase5:
        failures.append("Phase 5 requires responsive viewport verification results, but none were recorded.")

    # 12. Week 6 Real-User Journeys and Operational Recovery
    if "week6_acceptance" in results:
        w6 = results["week6_acceptance"]
        if not isinstance(w6, dict):
            w6 = {}
        journeys = w6.get("user_journeys", {})
        recoveries = w6.get("recoveries", {})
        if not isinstance(journeys, dict):
            journeys = {}
        if not isinstance(recoveries, dict):
            recoveries = {}

        missing_journeys = [k for k in REQUIRED_WEEK6_JOURNEYS if k not in journeys]
        failed_journeys = [k for k in REQUIRED_WEEK6_JOURNEYS if journeys.get(k) is not True]
        missing_recoveries = [k for k in REQUIRED_WEEK6_RECOVERIES if k not in recoveries]
        failed_recoveries = [k for k in REQUIRED_WEEK6_RECOVERIES if recoveries.get(k) is not True]

        j_passed = len(missing_journeys) == 0 and len(failed_journeys) == 0
        r_passed = len(missing_recoveries) == 0 and len(failed_recoveries) == 0

        if missing_journeys:
            failures.append(f"Week 6 missing required user journeys: {missing_journeys}")
        if failed_journeys:
            failures.append(
                f"Week 6 user journeys failed or incomplete: { {k: journeys.get(k) for k in failed_journeys} }"
            )
        if missing_recoveries:
            failures.append(f"Week 6 missing required recoveries: {missing_recoveries}")
        if failed_recoveries:
            failures.append(
                f"Week 6 operational recoveries failed or incomplete: { {k: recoveries.get(k) for k in failed_recoveries} }"
            )

        criteria["week6_user_journeys"] = j_passed
        criteria["week6_interruption_recovery"] = r_passed
    elif require_week6:
        failures.append("Week 6 acceptance verification is required but missing from results.")
        criteria["week6_user_journeys"] = False
        criteria["week6_interruption_recovery"] = False

    overall_passed = len(failures) == 0
    return overall_passed, failures, criteria


def make_search_predicate(expected_q: str, expected_ws_id: str | None = None):
    """
    Returns a response predicate for Playwright expect_response that matches
    a GET request to /api/papers with the expected workspace ID and decoded query string.
    """

    def _pred(res):
        if not getattr(res, "url", None):
            return False
        parsed = urlparse(res.url)
        if not parsed.path.endswith("/api/papers"):
            return False
        req = getattr(res, "request", None)
        method = getattr(req, "method", "GET")
        if method != "GET":
            return False
        qs = parse_qs(parsed.query)
        if expected_ws_id and qs.get("workspace_id", [None])[0] != expected_ws_id:
            return False
        actual_q = qs.get("q", [""])[0]
        return actual_q == expected_q and res.status == 200

    return _pred


def run_checks(
    chrome_path: str,
    base_url: str,
    output_dir: Path,
    summary_path: Path,
    headless: bool = True,
    require_phase2: bool = False,
    require_phase4: bool = False,
    require_phase5: bool = False,
    require_week6: bool = False,
    search_delay_ms: int = 0,
) -> tuple[dict, bool]:
    """
    Executes live browser acceptance checks and returns (results_dict, passed).
    """
    screenshots_dir = output_dir / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)

    from backend.app.core.config import settings as _settings
    results: dict = {
        "meta": {
            "chrome_path": chrome_path,
            "base_url": base_url,
            "output_dir": str(output_dir),
            "summary_path": str(summary_path),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "headless": headless,
            "search_delay_ms": search_delay_ms,
            "runtime_profile": {
                **runner_runtime_profile(),
                "EMBEDDING_MODEL_NAME": _settings.EMBEDDING_MODEL_NAME,
                "EMBEDDING_MODEL_REVISION": _settings.EMBEDDING_MODEL_REVISION,
            },
        },
        "viewports": {},
        "routes": {},
        "navigation_history": {},
        "mobile_menu": {},
        "focus_management": {},
        "overflow_checks": {},
        "reduced_motion": {},
        "contrast_checks": {},
        "api_states": {},
        "unexpected_console_errors": [],
        "unexpected_page_errors": [],
        "unexpected_failed_requests": [],
        "simulated_offline_requests": [],
        "cleanup_errors": [],
    }

    # Internal state flag to separate expected simulated offline requests from unexpected errors
    is_simulating_offline = False
    allowed_simulation_requests: set[tuple[str, str]] = set()
    expected_simulated_error_requests: set[tuple[str, str]] = set()
    planned_cancellations: set[tuple[str, str]] = set()
    try:
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError as e:
            raise RuntimeError(
                f"Playwright Python package is not installed in the active environment: {e}. "
                f"Please run using an environment with Playwright installed (e.g. F:\\dev\\apps\\scrapling\\Scripts\\python.exe) "
                f"or install with `pip install playwright`."
            ) from e

        with sync_playwright() as p:
            browser = p.chromium.launch(
                executable_path=chrome_path,
                headless=headless,
                args=["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
            )

            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                device_scale_factor=1,
            )

            page = context.new_page()

            # Console and network listeners
            def handle_console(msg):
                if msg.type == "error":
                    # Ignore external font CDN failures in offline / air-gapped test environments
                    if (
                        "fonts.googleapis.com" in msg.text
                        or "fonts.gstatic.com" in msg.text
                        or "net::ERR_NAME_NOT_RESOLVED" in msg.text
                    ):
                        return
                    # If we are simulating offline or transient errors, network failures are expected
                    if is_simulating_offline:
                        # Crucial: Unrelated JS runtime errors (TypeError, ReferenceError, etc.) MUST still fail acceptance
                        is_js_runtime_err = any(
                            e_pat in msg.text
                            for e_pat in ("TypeError", "ReferenceError", "SyntaxError", "Uncaught (in promise)")
                        )
                        msg_loc = getattr(msg, "location", None)
                        loc_url = msg_loc.get("url") if isinstance(msg_loc, dict) else None
                        if not is_js_runtime_err and is_expected_simulation_console_error(
                            msg.text,
                            allowed_simulation_requests,
                            location_url=loc_url,
                        ):
                            return
                    msg_loc = getattr(msg, "location", None)
                    loc_url = msg_loc.get("url") if isinstance(msg_loc, dict) else None
                    if is_expected_simulation_console_error(
                        msg.text,
                        expected_simulated_error_requests,
                        location_url=loc_url,
                    ):
                        return
                    # Ignore benign development Vite HMR WebSocket disconnection on system sleep/suspend
                    if "ERR_NETWORK_IO_SUSPENDED" in msg.text:
                        return
                    # Ignore only the explicitly exercised missing route, never arbitrary 404 responses.
                    candidate_urls = re.findall(r"https?://[^\s\"'<>]+", msg.text)
                    if loc_url:
                        candidate_urls.append(loc_url)
                    if "404" in msg.text and any(
                        is_expected_not_found_request("GET", match.rstrip(".,);]"))
                        for match in candidate_urls
                    ):
                        return
                    results["unexpected_console_errors"].append(
                        {"type": msg.type, "text": msg.text, "url": loc_url}
                    )

            def handle_request_failed(req):
                # Ignore external font CDN failures in offline / air-gapped test environments
                if (
                    "fonts.googleapis.com" in req.url
                    or "fonts.gstatic.com" in req.url
                    or req.failure == "net::ERR_NAME_NOT_RESOLVED"
                ):
                    return

                if is_simulating_offline:
                    scoped = is_expected_simulation_request(
                        req.method,
                        req.url,
                        allowed_simulation_requests,
                    )
                    if scoped:
                        results["simulated_offline_requests"].append(
                            {"method": req.method, "url": req.url, "failure": req.failure}
                        )
                        return
                if is_expected_simulation_request(
                    req.method,
                    req.url,
                    expected_simulated_error_requests,
                ):
                    return

                # ERR_ABORTED is exempt only for an explicitly planned cancellation.
                if req.failure == "net::ERR_ABORTED" and is_planned_request_cancellation(
                    req.method,
                    req.url,
                    planned_cancellations,
                ):
                    return

                # If the request received a successful response from the server, it was not an HTTP failure
                try:
                    resp = req.response()
                    if resp is not None and 200 <= resp.status < 300:
                        return
                except Exception:
                    pass

                results["unexpected_failed_requests"].append({"url": req.url, "failure": req.failure})

            page.on("console", handle_console)
            page.on("requestfailed", handle_request_failed)
            def handle_page_error(error):
                results.setdefault("unexpected_page_errors", []).append(
                    {"name": getattr(error, "name", type(error).__name__), "text": str(error)}
                )
            page.on("pageerror", handle_page_error)

            # ------------------------------------------------------------------
            # 1. Desktop 1440px Routes & Screenshots
            # ------------------------------------------------------------------
            print("[1] Verifying Desktop 1440px routes...")
            page.set_viewport_size({"width": 1440, "height": 900})

            # 1a. Landing Route
            page.goto(f"{base_url}/", wait_until="networkidle")
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "desktop_landing_1440.png"))
            results["routes"]["landing"] = {
                "title": page.title(),
                "status_pill": page.locator("[role='status']").inner_text()
                if page.locator("[role='status']").count() > 0
                else "N/A",
                "active_nav": page.locator(".nav-link-btn").first.inner_text()
                if page.locator(".nav-link-btn").count() > 0
                else "N/A",
            }

            # 1b. Dashboard Route
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "desktop_dashboard_1440.png"))
            results["routes"]["dashboard"] = {
                "heading": page.locator("h1").inner_text() if page.locator("h1").count() > 0 else "N/A",
                "cards_count": page.locator("[class*='card-']").count(),
            }

            # 1c. Library Route
            page.goto(f"{base_url}/library", wait_until="networkidle")
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "desktop_library_1440.png"))
            results["routes"]["library"] = {
                "heading": page.locator("h1").inner_text() if page.locator("h1").count() > 0 else "N/A",
                "empty_state_present": page.locator("text=No documents in this library yet").count() > 0,
            }

            # 1d. 404 Route & Recovery Action
            page.goto(f"{base_url}/non-existent-test-route", wait_until="networkidle")
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "desktop_404_1440.png"))
            h1_count = page.locator("h1").count()
            h1_text = page.locator("h1").inner_text() if h1_count > 0 else "N/A"
            back_btn = page.locator("button:has-text('Return to Dashboard')")
            back_btn_present = back_btn.count() > 0

            # Test 404 recovery action: clicking "Return to Dashboard"
            recovery_navigates = False
            if back_btn_present:
                back_btn.click()
                time.sleep(0.4)
                recovery_url = page.url
                recovery_heading = page.locator("h1").inner_text() if page.locator("h1").count() > 0 else ""
                recovery_navigates = "/dashboard" in recovery_url and "Workspace Dashboard" in recovery_heading

            results["routes"]["not_found"] = {
                "heading": h1_text,
                "h1_count": h1_count,
                "back_link_present": back_btn_present,
                "recovery_action_navigates_to_dashboard": recovery_navigates,
            }

            # 1e. Planned Feature Routes & Quality Center Guidance
            print("[1e] Verifying Planned Routes and Quality Center guidance...")
            page.goto(f"{base_url}/explorer", wait_until="networkidle")
            time.sleep(0.3)
            explorer_heading = page.locator("h1").inner_text() if page.locator("h1").count() > 0 else ""
            page.goto(f"{base_url}/assistant", wait_until="networkidle")
            time.sleep(0.3)
            assistant_heading = page.locator("h1").inner_text() if page.locator("h1").count() > 0 else ""
            page.goto(f"{base_url}/model-lab", wait_until="networkidle")
            time.sleep(0.3)
            model_lab_heading = page.locator("h1").inner_text() if page.locator("h1").count() > 0 else ""
            page.goto(f"{base_url}/quality", wait_until="networkidle")
            time.sleep(0.3)
            quality_banner = page.locator("text='Quality Center · Inspection Mode'").count() > 0 or (
                page.locator("h1:has-text('Quality Center')").count() > 0
                and page.locator("button:has-text('Select PDF Files')").count() == 0
            )

            planned_routes_ok = (
                "Explorer" in explorer_heading
                and "Assistant" in assistant_heading
                and "Model" in model_lab_heading
                and quality_banner
            )
            p4_dict = results.setdefault("phase4_quality_center", {})
            p4_dict["planned_routes_available"] = planned_routes_ok
            p4_dict["quality_route_guidance"] = quality_banner

            # ------------------------------------------------------------------
            # 2. Navigation, History & Refresh Behavior
            # ------------------------------------------------------------------
            print("[2] Testing Navigation, History & Refresh...")
            page.goto(f"{base_url}/", wait_until="networkidle")
            open_btn = page.locator("button:has-text('Open Workspace')")
            open_btn.click()
            time.sleep(0.4)
            nav_1 = page.url

            page.locator("button.nav-link-btn:has-text('Paper Library')").click()
            time.sleep(0.4)
            nav_2 = page.url

            page.go_back()
            time.sleep(0.4)
            back_url = page.url

            page.go_forward()
            time.sleep(0.4)
            fwd_url = page.url

            page.reload(wait_until="networkidle")
            time.sleep(0.4)
            refresh_url = page.url
            library_heading = page.locator("h1").inner_text() if page.locator("h1").count() > 0 else ""

            results["navigation_history"] = {
                "button_nav_to_dashboard": "/dashboard" in nav_1,
                "sidebar_nav_to_library": "/library" in nav_2,
                "history_back_success": "/dashboard" in back_url,
                "history_forward_success": "/library" in fwd_url,
                "refresh_state_preserved": "/library" in refresh_url and "Research Paper Library" in library_heading,
            }

            # ------------------------------------------------------------------
            # 3. Tablet 768px Viewport & Overflow
            # ------------------------------------------------------------------
            print("[3] Testing Tablet 768px viewport...")
            page.set_viewport_size({"width": 768, "height": 1024})
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "tablet_dashboard_768.png"))

            overflow_x_tablet = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
            results["overflow_checks"]["tablet_768"] = {
                "scroll_width": page.evaluate("() => document.documentElement.scrollWidth"),
                "inner_width": 768,
                "has_horizontal_overflow": overflow_x_tablet,
            }

            # ------------------------------------------------------------------
            # 4. Mobile 375px Viewport & Drawer Keyboard Accessibility
            # ------------------------------------------------------------------
            print("[4] Testing Mobile 375px viewport and menu interactions...")
            page.set_viewport_size({"width": 375, "height": 812})
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "mobile_dashboard_375.png"))

            overflow_x_mobile = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
            results["overflow_checks"]["mobile_375"] = {
                "scroll_width": page.evaluate("() => document.documentElement.scrollWidth"),
                "inner_width": 375,
                "has_horizontal_overflow": overflow_x_mobile,
            }

            trigger = page.locator("#mobile-nav-trigger")
            initial_expanded = trigger.get_attribute("aria-expanded")
            controls_attr = trigger.get_attribute("aria-controls")

            trigger.click()
            time.sleep(0.4)
            page.screenshot(path=str(screenshots_dir / "mobile_drawer_open_375.png"))

            open_expanded = trigger.get_attribute("aria-expanded")
            drawer = page.locator("#mobile-nav-drawer")
            drawer_role = drawer.get_attribute("role")
            drawer_modal = drawer.get_attribute("aria-modal")

            # Verify initial focus is on the close button inside drawer
            active_tag = page.evaluate("() => document.activeElement ? document.activeElement.tagName : null")
            active_label = page.evaluate(
                "() => document.activeElement ? (document.activeElement.getAttribute('aria-label') || document.activeElement.innerText) : null"
            )
            initial_focus_correct = active_tag == "BUTTON" and "Close" in (active_label or "")

            # Count focusables in drawer
            focusable_count = page.evaluate("""() => {
                const drawer = document.getElementById('mobile-nav-drawer');
                if (!drawer) return 0;
                return drawer.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])').length;
            }""")

            # Forward Tab containment
            for _ in range(focusable_count + 1):
                page.keyboard.press("Tab")
                time.sleep(0.04)

            tab_inside = page.evaluate("""() => {
                const drawer = document.getElementById('mobile-nav-drawer');
                return drawer && drawer.contains(document.activeElement);
            }""")

            # Backward Shift+Tab containment
            page.keyboard.press("Shift+Tab")
            time.sleep(0.04)
            shift_tab_inside = page.evaluate("""() => {
                const drawer = document.getElementById('mobile-nav-drawer');
                return drawer && drawer.contains(document.activeElement);
            }""")

            # Verify Background Interaction Blocking while drawer is open
            # Hit-test outside drawer panel (e.g. at x=340, y=100) must return the backdrop overlay, NOT an underlying element
            background_blocked = page.evaluate("""() => {
                const hit = document.elementFromPoint(340, 100);
                const drawer = document.getElementById('mobile-nav-drawer');
                // The hit element must be inside the mobile-nav-drawer container (the backdrop overlay)
                return Boolean(hit && drawer && drawer.contains(hit));
            }""")

            # Test Escape key: closes drawer and restores focus to trigger button
            page.keyboard.press("Escape")
            time.sleep(0.4)
            drawer_closed_on_escape = not drawer.is_visible()
            escape_expanded = trigger.get_attribute("aria-expanded")
            focus_restored_to_trigger = page.evaluate(
                """(btn) => document.activeElement === btn""",
                trigger.element_handle(),
            )

            # Test Backdrop Click to close
            trigger.click()
            time.sleep(0.4)
            page.mouse.click(340, 100)
            time.sleep(0.4)
            backdrop_closes = not drawer.is_visible()

            results["mobile_menu"] = {
                "initial_aria_expanded": initial_expanded,
                "open_aria_expanded": open_expanded,
                "escape_aria_expanded": escape_expanded,
                "aria_controls": controls_attr,
                "dialog_role": drawer_role,
                "aria_modal": drawer_modal,
                "initial_focus": {"tag": active_tag, "label": active_label},
                "initial_focus_correct": initial_focus_correct,
                "tab_containment": tab_inside,
                "shift_tab_containment": shift_tab_inside,
                "background_interaction_blocked": background_blocked,
                "drawer_closed_on_escape": drawer_closed_on_escape,
                "escape_focus_restoration": focus_restored_to_trigger,
                "backdrop_click_closes": backdrop_closes,
            }

            # ------------------------------------------------------------------
            # 5. Visible Focus Rings & Styling
            # ------------------------------------------------------------------
            print("[5] Checking visible focus rings...")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            page.keyboard.press("Tab")
            time.sleep(0.1)

            focused_style = page.evaluate("""() => {
                const el = document.activeElement;
                if (!el) return null;
                const s = window.getComputedStyle(el);
                return {
                    tag: el.tagName,
                    boxShadow: s.boxShadow,
                    outline: s.outline,
                };
            }""")
            results["focus_management"]["tab_focus_style"] = focused_style

            # ------------------------------------------------------------------
            # 6. Actual Reduced Motion Verification
            # ------------------------------------------------------------------
            print("[6] Checking reduced motion suppression...")
            # Sample normal motion transition duration first
            page.goto(f"{base_url}/", wait_until="networkidle")
            normal_sample_duration = page.evaluate("""() => {
                const link = document.querySelector('a') || document.querySelector('.skip-link');
                if (!link) return null;
                return parseFloat(window.getComputedStyle(link).transitionDuration) || 0;
            }""")

            # Emulate reduced motion
            page.emulate_media(reduced_motion="reduce")
            page.goto(f"{base_url}/", wait_until="networkidle")
            time.sleep(0.2)

            reduced_matches = page.evaluate("""() => {
                return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            }""")

            # Sample computed transition duration under reduced motion
            reduced_sample_duration = page.evaluate("""() => {
                const link = document.querySelector('a') || document.querySelector('.skip-link');
                if (!link) return null;
                return parseFloat(window.getComputedStyle(link).transitionDuration) || 0;
            }""")

            # tokens.css specifies transition-duration: 0.01ms !important (<= 0.001s)
            is_suppressed = reduced_sample_duration is not None and reduced_sample_duration <= 0.001

            results["reduced_motion"] = {
                "prefers_reduced_motion_query_matches": reduced_matches,
                "normal_sample_transition_duration_s": normal_sample_duration,
                "reduced_sample_transition_duration_s": reduced_sample_duration,
                "animations_and_transitions_suppressed": is_suppressed,
            }

            # Restore normal media emulation
            page.emulate_media(reduced_motion="no-preference")

            # ------------------------------------------------------------------
            # 7. Contrast Ratio Measurements
            # ------------------------------------------------------------------
            print("[7] Measuring text and control contrast ratios...")
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            contrast_data = page.evaluate(r"""() => {
                function parseRgb(colorStr) {
                    const match = colorStr.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
                    return match ? [parseInt(match[1]), parseInt(match[2]), parseInt(match[3])] : [0, 0, 0];
                }
                function srgbToLinear(c) {
                    const v = c / 255;
                    return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
                }
                function relativeLuminance(rgb) {
                    return 0.2126 * srgbToLinear(rgb[0]) + 0.7152 * srgbToLinear(rgb[1]) + 0.0722 * srgbToLinear(rgb[2]);
                }
                function contrastRatio(rgb1, rgb2) {
                    const l1 = relativeLuminance(rgb1);
                    const l2 = relativeLuminance(rgb2);
                    const lighter = Math.max(l1, l2);
                    const darker = Math.min(l1, l2);
                    return (lighter + 0.05) / (darker + 0.05);
                }

                function getEffectiveBackgroundRgb(el) {
                    let cur = el;
                    while (cur && cur !== document) {
                        const style = window.getComputedStyle(cur);
                        const bg = style.backgroundColor;
                        const match = bg.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
                        if (match) {
                            const alpha = match[4] !== undefined ? parseFloat(match[4]) : 1;
                            if (alpha > 0.1) {
                                return [parseInt(match[1]), parseInt(match[2]), parseInt(match[3])];
                            }
                        }
                        cur = cur.parentElement;
                    }
                    return [245, 245, 247]; // fallback canvas #f5f5f7
                }

                const checks = {};

                // 1. Heading on canvas
                const h1 = document.querySelector('h1');
                if (h1) {
                    const fg = parseRgb(window.getComputedStyle(h1).color);
                    const bg = getEffectiveBackgroundRgb(h1);
                    const ratio = Math.round(contrastRatio(fg, bg) * 100) / 100;
                    checks.heading_on_canvas = {
                        fg: window.getComputedStyle(h1).color,
                        bg: `rgb(${bg.join(', ')})`,
                        ratio,
                        threshold: 4.5,
                        passes: ratio >= 4.5
                    };
                }

                // 2. Body text on canvas
                const p = document.querySelector('#main-content p') || document.querySelector('p');
                if (p) {
                    const fg = parseRgb(window.getComputedStyle(p).color);
                    const bg = getEffectiveBackgroundRgb(p);
                    const ratio = Math.round(contrastRatio(fg, bg) * 100) / 100;
                    checks.body_text_on_canvas = {
                        fg: window.getComputedStyle(p).color,
                        bg: `rgb(${bg.join(', ')})`,
                        ratio,
                        threshold: 4.5,
                        passes: ratio >= 4.5
                    };
                }

                // 3. Status pill text on pill surface
                const pill = document.querySelector("[role='status']");
                if (pill) {
                    const fg = parseRgb(window.getComputedStyle(pill).color);
                    const bg = getEffectiveBackgroundRgb(pill);
                    const ratio = Math.round(contrastRatio(fg, bg) * 100) / 100;
                    checks.status_pill_text = {
                        fg: window.getComputedStyle(pill).color,
                        bg: `rgb(${bg.join(', ')})`,
                        ratio,
                        threshold: 4.5,
                        passes: ratio >= 4.5
                    };
                }

                // 4. Primary button text
                const btn = document.querySelector('button.btn-ink') || document.querySelector('button');
                if (btn) {
                    const fg = parseRgb(window.getComputedStyle(btn).color);
                    // Ink button has #1d1d1f background
                    const ratio = Math.round(contrastRatio(fg, [29, 29, 31]) * 100) / 100;
                    checks.primary_button_text = {
                        fg: window.getComputedStyle(btn).color,
                        bg: 'rgb(29, 29, 31)',
                        ratio,
                        threshold: 4.5,
                        passes: ratio >= 4.5
                    };
                }

                return checks;
            }""")
            results["contrast_checks"] = contrast_data

            # ------------------------------------------------------------------
            # 8. API States (Connected vs Offline Alert Banner & Recovery)
            # ------------------------------------------------------------------
            print("[8] Checking API states and offline banner recovery...")
            # 8a. Normal Connected State
            page.goto(f"{base_url}/dashboard", wait_until="networkidle")
            status_text = page.locator("[role='status']").inner_text()
            results["api_states"]["connected_status_text"] = status_text

            # 8b. Offline State Simulation
            is_simulating_offline = True
            allowed_simulation_requests.update({("GET", "/api/ready"), ("GET", "/api/config/public")})
            page.route("**/api/ready", lambda route: route.abort())
            page.route("**/api/config/public", lambda route: route.abort())

            refresh_btn = page.locator("button[aria-label='Refresh backend status']")
            if refresh_btn.count() > 0:
                refresh_btn.click()
            time.sleep(0.6)

            banner = page.locator(".offline-banner")
            has_banner = banner.count() > 0 and banner.is_visible()
            banner_text = banner.inner_text() if has_banner else ""
            page.screenshot(path=str(screenshots_dir / "desktop_api_offline_state.png"))

            results["api_states"]["offline_banner_visible"] = has_banner
            results["api_states"]["offline_banner_text"] = banner_text

            # 8c. Recovery State
            page.unroute("**/api/ready")
            page.unroute("**/api/config/public")
            retry_btn = page.locator("button:has-text('Retry connection')")
            recovered_success = False
            recovered_status = ""
            if retry_btn.count() > 0:
                retry_btn.click()
                time.sleep(0.6)
                recovered_status = page.locator("[role='status']").inner_text()
                recovered_success = "Connected" in recovered_status

            is_simulating_offline = False
            allowed_simulation_requests.difference_update({("GET", "/api/ready"), ("GET", "/api/config/public")})

            results["api_states"]["recovered_status_text"] = recovered_status
            results["api_states"]["recovered_successfully"] = recovered_success

            # ------------------------------------------------------------------
            # 9. Clean Navigation Console Check across all Routes
            # ------------------------------------------------------------------
            print("[9] Verifying zero console errors across all routes in normal operation...")
            # ------------------------------------------------------------------
            # 10. Phase 2 Workspace & PDF Library Acceptance Flow
            # ------------------------------------------------------------------
            print("[10] Executing Phase 2 workspace and PDF library acceptance flow...")
            p2_results = {}
            temp_fixtures_dir = output_dir / "temp_fixtures"
            temp_fixtures_dir.mkdir(parents=True, exist_ok=True)

            # Finding 2: Guard mutating workflow by verifying disposable test target
            try:
                public_cfg_res = page.request.get(f"{base_url}/api/config/public")
                if public_cfg_res.status != 200:
                    raise RuntimeError(
                        f"Failed to query public configuration from {base_url}/api/config/public: HTTP {public_cfg_res.status}"
                    )
                public_cfg = public_cfg_res.json()
                if not public_cfg.get("disposable_test_env"):
                    raise RuntimeError(
                        "Phase 2 lifecycle aborted: Target backend is not running in a disposable test environment (disposable_test_env is False)"
                    )
                p2_results["target_disposable_verified"] = True
            except Exception as exc:
                p2_results["target_disposable_verified"] = False
                p2_results["abort_reason"] = str(exc)
                results["phase2_lifecycle"] = p2_results
                raise

            # Generate synthetic test PDFs using standard minimal PDF structure
            # At least two distinct PDF fixtures whose filenames differ for search and whose bytes differ to avoid deduplication
            valid_pdf_a_name = "alpha_search_paper.pdf"
            valid_pdf_b_name = "beta_target_paper.pdf"
            corrupt_pdf_name = "corrupt_test_paper.pdf"

            valid_pdf_a_path = temp_fixtures_dir / valid_pdf_a_name
            valid_pdf_b_path = temp_fixtures_dir / valid_pdf_b_name
            corrupt_pdf_path = temp_fixtures_dir / corrupt_pdf_name

            create_academic_pdf(valid_pdf_a_path)
            create_academic_pdf_b(valid_pdf_b_path)

            corrupt_pdf_path.write_bytes(b"%PDF-corrupted-binary-header-test")

            created_workspace_id = None
            paper_a_id = None
            paper_b_id = None
            p4_results = results.setdefault("phase4_quality_center", {})
            results["phase2_lifecycle"] = p2_results
            try:
                page.set_viewport_size({"width": 1440, "height": 900})
                page.goto(f"{base_url}/library", wait_until="networkidle")
                time.sleep(0.5)

                # Generate unique workspace name for this run to isolate data and prevent name collisions
                run_id = uuid.uuid4().hex[:8]
                e2e_ws_name = f"E2E Workspace {run_id}"

                # 10a. Create workspace
                print("[10a] Creating workspace...")
                create_btn = page.locator("button:has-text('Create Workspace'), button#new-workspace-btn")
                if create_btn.count() == 0:
                    sel_btn = page.locator("#workspace-selector-btn")
                    if sel_btn.count() > 0:
                        sel_btn.click()
                        time.sleep(0.3)
                        create_btn = page.locator("#new-workspace-btn")

                if create_btn.count() > 0:
                    create_btn.first.click()
                    time.sleep(0.4)
                    page.locator("#workspace-name-input").fill(e2e_ws_name)
                    with page.expect_response(
                        lambda r: "/api/workspaces" in r.url and r.request.method == "POST", timeout=8000
                    ) as ws_post_info:
                        page.locator("button:has-text('Create Workspace')").last.click()
                    ws_res = ws_post_info.value
                    if ws_res.status not in (200, 201):
                        raise RuntimeError(
                            f"Workspace creation request failed with HTTP {ws_res.status}: {ws_res.text()}"
                        )
                    try:
                        res_json = ws_res.json()
                        created_workspace_id = res_json.get("id") if isinstance(res_json, dict) else None
                    except Exception as parse_err:
                        raise RuntimeError(f"Failed to parse workspace creation response: {parse_err}")

                    if not created_workspace_id or not isinstance(created_workspace_id, str):
                        raise RuntimeError(f"Workspace creation response missing valid top-level 'id': {ws_res.text()}")
                    time.sleep(0.8)

                ws_name_visible = page.locator(f"text='{e2e_ws_name}'").count() > 0
                p2_results["workspace_created"] = ws_name_visible

                # 10b. Upload valid PDF A
                print("[10b] Uploading valid PDF A...")
                file_input = page.locator("#pdf-upload-input")
                with page.expect_response(
                    lambda r: "/api/papers" in r.url and r.request.method == "POST" and r.status in (200, 201, 202),
                    timeout=10000,
                ) as upload_a_resp_info:
                    file_input.set_input_files(str(valid_pdf_a_path))
                time.sleep(0.5)
                accepted_badge = page.locator("text='1 Accepted'")
                p2_results["pdf_uploaded"] = accepted_badge.count() > 0
                try:
                    upload_a_res = upload_a_resp_info.value.json()
                    paper_list = upload_a_res.get("papers", []) or upload_a_res.get("accepted", [])
                    paper_a_id = paper_list[0].get("id") if paper_list else None
                except Exception:
                    paper_a_id = None

                # 10c. Upload duplicate PDF (identical bytes to PDF A)
                print("[10c] Uploading duplicate PDF...")
                with page.expect_response(
                    lambda r: "/api/papers" in r.url and r.request.method == "POST" and r.status in (200, 201, 202),
                    timeout=10000,
                ):
                    file_input.set_input_files(str(valid_pdf_a_path))
                time.sleep(0.5)
                dup_badge = page.locator("text='1 Duplicate'")
                p2_results["duplicate_identified"] = dup_badge.count() > 0

                # 10d. Upload corrupt PDF
                print("[10d] Uploading corrupt PDF...")
                with page.expect_response(
                    lambda r: "/api/papers" in r.url and r.request.method == "POST" and r.status in (200, 201, 202),
                    timeout=10000,
                ):
                    file_input.set_input_files(str(corrupt_pdf_path))
                time.sleep(0.5)
                rej_badge = page.locator("text='1 Rejected'")
                p2_results["corrupt_rejected"] = rej_badge.count() > 0

                # Upload distinct second valid PDF B for search filtering assertions
                print("[10d-2] Uploading valid PDF B...")
                with page.expect_response(
                    lambda r: "/api/papers" in r.url and r.request.method == "POST" and r.status in (200, 201, 202),
                    timeout=10000,
                ):
                    file_input.set_input_files(str(valid_pdf_b_path))
                page.wait_for_load_state("networkidle")
                time.sleep(0.5)

                # Scope locators strictly to .paper-row to ensure upload badges/banners cannot satisfy checks
                row_a = page.locator(".paper-row").filter(has_text=valid_pdf_a_name)
                row_b = page.locator(".paper-row").filter(has_text=valid_pdf_b_name)
                expect(page.locator(".paper-row")).to_have_count(2, timeout=5000)
                expect(row_a).to_be_visible(timeout=5000)
                expect(row_b).to_be_visible(timeout=5000)

                # 10d-3. Drain Disposable Worker and Seed Pagination Chunks
                print("[10d-3] Verifying database ownership and executing disposable worker lifecycle...")
                verified_db_id = verify_disposable_database_ownership(base_url)
                print(f"[10d-3] Verified owned disposable database: {verified_db_id[:12]}...")
                worker_cycles = drain_worker_engine(max_cycles=25, base_url=base_url)
                print(f"[10d-3] Worker finished {worker_cycles} cycles.")
                p4_results["disposable_worker_lifecycle"] = worker_cycles > 0

                # 10d-4. Phase 5 Index Lifecycle verification
                p5_results = results.setdefault("phase5_index_lifecycle", {})
                paper_a_ready = False
                paper_b_ready = False
                embedding_ok = False
                indexing_ok = False
                index_published_ok = False

                if created_workspace_id:
                    try:
                        p_list_res = page.request.get(
                            f"{base_url}/api/papers?workspace_id={created_workspace_id}"
                        ).json()
                        for it in p_list_res.get("items", []):
                            if it.get("original_filename") == valid_pdf_a_name and it.get("status") == "ready":
                                paper_a_ready = True
                            if it.get("original_filename") == valid_pdf_b_name and it.get("status") == "ready":
                                paper_b_ready = True

                        for it in p_list_res.get("items", []):
                            if it.get("original_filename") == valid_pdf_a_name:
                                paper_a_id = it.get("id")
                            if it.get("original_filename") == valid_pdf_b_name:
                                paper_b_id = it.get("id")

                        if paper_a_id:
                            status_details = page.request.get(f"{base_url}/api/papers/{paper_a_id}/status").json()
                            stages = status_details.get("stages", [])
                            stages_completed = {s.get("stage"): s.get("status") for s in stages}
                            embedding_ok = stages_completed.get("embedding") == "succeeded"
                            indexing_ok = stages_completed.get("indexing") == "succeeded"

                        index_published_ok = check_workspace_index_published(created_workspace_id)
                    except Exception as p5_err:
                        print(f"[Phase 5 check warning] {p5_err}", file=sys.stderr)

                p5_results["real_worker_pipeline_to_ready"] = paper_a_ready or paper_b_ready
                p5_results["embedding_stage_verified"] = embedding_ok
                p5_results["indexing_stage_verified"] = indexing_ok
                p5_results["active_workspace_index_published"] = index_published_ok

                # P5-F4: Real Index & Membership Tab Verification & DB Consistency
                qc_index_details_ok = False
                observed_idx_details = {}
                if paper_a_id and created_workspace_id:
                    try:
                        print("[10d-4] Navigating to Quality Center Index & Membership tab...")
                        page.goto(f"{base_url}/quality?paper={paper_a_id}", wait_until="networkidle")
                        time.sleep(0.5)

                        idx_tab = page.locator("button:has-text('Index & Membership')")
                        if idx_tab.count() > 0:
                            idx_tab.first.click()
                            time.sleep(0.3)

                            db_idx_info = get_workspace_index_details(created_workspace_id)
                            expected_model = db_idx_info.get("model_name", "")
                            expected_dim = str(db_idx_info.get("dimension", 0))

                            main_text = page.locator("main").inner_text()
                            has_model = bool(
                                expected_model
                                and (expected_model in main_text or expected_model.split("/")[-1] in main_text)
                            )
                            has_dim = bool(expected_dim != "0" and expected_dim in main_text)
                            has_norm = "Unit L2" in main_text
                            has_faiss = "FAISS FlatIP" in main_text
                            has_bm25 = "BM25" in main_text

                            observed_idx_details = {
                                "version": db_idx_info.get("version"),
                                "model_name": expected_model,
                                "dimension": db_idx_info.get("dimension", 0),
                                "chunk_count": db_idx_info.get("chunk_count", 0),
                                "ui_model_verified": has_model,
                                "ui_dim_verified": has_dim,
                                "ui_norm_verified": has_norm,
                                "ui_faiss_verified": has_faiss,
                                "ui_bm25_verified": has_bm25,
                                "artifact_integrity_verified": db_idx_info.get("verified") is True,
                            }
                            qc_index_details_ok = bool(
                                has_model
                                and has_dim
                                and has_norm
                                and has_faiss
                                and has_bm25
                                and db_idx_info.get("verified") is True
                                and db_idx_info.get("version", 0) >= 1
                                and db_idx_info.get("chunk_count", 0) > 0
                            )
                    except Exception as qc_idx_err:
                        print(f"[QC index details check error] {qc_idx_err}", file=sys.stderr)

                p5_results["quality_center_index_details"] = qc_index_details_ok
                p5_results["observed_index_details"] = observed_idx_details

                # P5-F5: Real Transient Indexing Failure & UI Reprocess Recovery
                print("[10d-4] Testing transient indexing failure and UI reprocess recovery...")
                transient_recovery_ok = False
                observed_recovery = {}
                rec_ws_id = None
                try:
                    # Create dedicated disposable workspace for transient recovery test to isolate from Phase 2 library assertions
                    rec_ws_resp = page.request.post(
                        f"{base_url}/api/workspaces",
                        data=json.dumps({"name": f"Transient Recovery Test WS {uuid.uuid4().hex[:6]}"}),
                        headers={"Content-Type": "application/json"},
                    ).json()
                    rec_ws_id = rec_ws_resp.get("id")
                    if not rec_ws_id:
                        raise RuntimeError(f"Failed to create recovery workspace: {rec_ws_resp}")

                    recovery_pdf_path = output_dir / "indexing_recovery_probe.pdf"
                    create_academic_pdf(recovery_pdf_path)

                    # Set failure injection flag file
                    flag_file = output_dir / "_disposable_fail_indexing_once.flag"
                    flag_file.write_text("fail_once", encoding="utf-8")
                    os.environ["DISPOSABLE_INJECT_INDEX_FAILURE_ONCE"] = str(flag_file)

                    with open(recovery_pdf_path, "rb") as rf:
                        up_resp = page.request.post(
                            f"{base_url}/api/papers",
                            multipart={
                                "workspace_id": rec_ws_id,
                                "files": {
                                    "name": "indexing_recovery_probe.pdf",
                                    "mimeType": "application/pdf",
                                    "buffer": rf.read(),
                                },
                            },
                        ).json()

                    rec_paper_id = None
                    if up_resp.get("papers"):
                        rec_paper_id = up_resp["papers"][0].get("id")

                    if not rec_paper_id:
                        raise RuntimeError(f"Failed to upload recovery probe paper: {up_resp}")

                    # Attempt 1: worker executes with flag, indexing fails, paper marked failed
                    drain_worker_engine(max_cycles=15, base_url=base_url)

                    # Bind localStorage to rec_ws_id so Quality Center loads rec_paper_id
                    page.evaluate(
                        """([ws_id]) => {
                            localStorage.setItem('researchmind_selected_workspace_id', ws_id);
                            localStorage.setItem('researchmind_workspace_id', ws_id);
                        }""",
                        [rec_ws_id],
                    )
                    page.goto(f"{base_url}/quality?paper={rec_paper_id}", wait_until="networkidle")
                    time.sleep(0.4)
                    status_after_fail = page.request.get(f"{base_url}/api/papers/{rec_paper_id}/status").json()
                    initial_failed = (
                        status_after_fail.get("status") == "failed" and status_after_fail.get("stage") == "indexing"
                    )

                    # Trigger Reprocess via UI
                    reprocess_btn = page.locator("button[aria-label='Reprocess document']").first
                    expect(reprocess_btn).to_be_visible(timeout=10000)
                    reprocess_btn.click()
                    time.sleep(0.4)

                    # Attempt 2: flag was consumed on attempt 1, worker succeeds
                    drain_worker_engine(max_cycles=20, base_url=base_url)

                    page.goto(f"{base_url}/quality?paper={rec_paper_id}", wait_until="networkidle")
                    time.sleep(0.4)
                    status_after_rec = page.request.get(f"{base_url}/api/papers/{rec_paper_id}/status").json()
                    final_ready = status_after_rec.get("status") == "ready"

                    observed_recovery = {
                        "paper_id": rec_paper_id,
                        "initial_failure_observed": initial_failed,
                        "reprocess_triggered": True,
                        "final_status": status_after_rec.get("status"),
                        "recovered_to_ready": final_ready,
                    }
                    transient_recovery_ok = initial_failed and final_ready
                except Exception as rec_err:
                    print(f"[Transient indexing recovery error] {rec_err}", file=sys.stderr)
                finally:
                    os.environ.pop("DISPOSABLE_INJECT_INDEX_FAILURE_ONCE", None)
                    if "recovery_pdf_path" in locals():
                        recovery_pdf_path.unlink(missing_ok=True)
                    if "flag_file" in locals():
                        flag_file.unlink(missing_ok=True)
                    if rec_ws_id:
                        try:
                            page.request.delete(f"{base_url}/api/workspaces/{rec_ws_id}")
                        except Exception:
                            pass

                p5_results["transient_failure_recovery"] = transient_recovery_ok
                p5_results["observed_indexing_recovery"] = observed_recovery

                if not paper_a_id and created_workspace_id:
                    try:
                        p_list_res = page.request.get(
                            f"{base_url}/api/papers?workspace_id={created_workspace_id}"
                        ).json()
                        for it in p_list_res.get("items", []):
                            if it.get("original_filename") == valid_pdf_a_name:
                                paper_a_id = it.get("id")
                                break
                    except Exception:
                        pass

                if paper_a_id:
                    seeded = seed_additional_chunks(paper_a_id, target_count=105, base_url=base_url)
                    print(f"[10d-3] Seeded {seeded} chunks for paper {paper_a_id} (total: 105).")

                # Restore navigation back to /library and active workspace for remaining Phase 2 assertions
                if created_workspace_id:
                    page.evaluate(
                        """([ws_id]) => {
                            localStorage.setItem('researchmind_selected_workspace_id', ws_id);
                            localStorage.setItem('researchmind_workspace_id', ws_id);
                        }""",
                        [created_workspace_id],
                    )
                page.goto(f"{base_url}/library", wait_until="networkidle")
                time.sleep(0.5)

                # 10e. Search
                print("[10e] Starting search verification...")
                # Set up deterministic route latency if search_delay_ms > 0
                if search_delay_ms > 0:

                    def delayed_search_handler(route):
                        if (
                            "/api/papers" in route.request.url
                            and route.request.method == "GET"
                            and "workspace_id=" in route.request.url
                        ):
                            time.sleep(search_delay_ms / 1000.0)
                        route.continue_()

                    page.route("**/api/papers*", delayed_search_handler)

                try:
                    search_input = page.locator("#paper-search-input")

                    # 1. Search for matching paper "alpha" (register wait before typing)
                    print("[10e-1] Searching for 'alpha'...")
                    with page.expect_response(
                        make_search_predicate("alpha", created_workspace_id), timeout=10000
                    ) as alpha_resp_info:
                        search_input.fill("alpha")
                    alpha_resp = alpha_resp_info.value
                    if alpha_resp.status != 200:
                        raise RuntimeError(f"Search 'alpha' failed with HTTP {alpha_resp.status}")

                    # Rendered state assertions: matching paper visible, nonmatching paper absent, row count == 1
                    expect(page.locator(".paper-row")).to_have_count(1, timeout=5000)
                    expect(row_a).to_be_visible(timeout=5000)
                    expect(row_b).to_have_count(0, timeout=5000)

                    # 2. Search for no-match query "nonexistent_query_xyz"
                    print("[10e-2] Searching for 'nonexistent_query_xyz'...")
                    with page.expect_response(
                        make_search_predicate("nonexistent_query_xyz", created_workspace_id), timeout=10000
                    ) as no_match_resp_info:
                        search_input.fill("nonexistent_query_xyz")
                    no_match_resp = no_match_resp_info.value
                    if no_match_resp.status != 200:
                        raise RuntimeError(f"Search 'nonexistent_query_xyz' failed with HTTP {no_match_resp.status}")

                    # Rendered state assertions: 0 paper rows, empty state text visible
                    expect(page.locator(".paper-row")).to_have_count(0, timeout=5000)
                    empty_heading = page.locator("text='No matching documents found'")
                    expect(empty_heading).to_be_visible(timeout=5000)
                    empty_detail = page.locator("text='No papers match the search term \"nonexistent_query_xyz\".'")
                    expect(empty_detail).to_be_visible(timeout=5000)

                    # 3. Clear search query ""
                    print("[10e-3] Clearing search...")
                    with page.expect_response(
                        make_search_predicate("", created_workspace_id), timeout=10000
                    ) as clear_resp_info:
                        search_input.fill("")
                    clear_resp = clear_resp_info.value
                    if clear_resp.status != 200:
                        raise RuntimeError(f"Search clear failed with HTTP {clear_resp.status}")

                    # Rendered state assertions: both papers restored, empty state gone
                    expect(page.locator(".paper-row")).to_have_count(2, timeout=5000)
                    expect(row_a).to_be_visible(timeout=5000)
                    expect(row_b).to_be_visible(timeout=5000)
                    expect(empty_heading).to_have_count(0, timeout=5000)

                    p2_results["search_success"] = True
                    print("[10e] Search verification successfully passed.")
                except Exception as search_err:
                    print(f"Phase 2 search verification failed: {search_err}")
                    p2_results["search_success"] = False
                    p2_results["search_error"] = str(search_err)
                finally:
                    if search_delay_ms > 0:
                        try:
                            page.unroute("**/api/papers*")
                        except Exception:
                            pass

                # 10f. View Original PDF (Strict Positive Evidence: HTTP 200/206 from /api/papers/{id}/file)
                print("[10f] Viewing PDF modal...")
                pdf_response_status = None
                view_btn = (
                    page.locator(".paper-row")
                    .filter(has_text=valid_pdf_a_name)
                    .locator("button:has-text('View')")
                    .first
                )
                with page.expect_response(
                    lambda r: "/api/papers/" in r.url and "/file" in r.url and r.status in (200, 206),
                    timeout=10000,
                ) as pdf_resp_info:
                    view_btn.click()
                pdf_resp = pdf_resp_info.value
                pdf_response_status = pdf_resp.status
                time.sleep(0.8)

                viewer_dialog = page.locator("[role='dialog']")
                viewer_opened = viewer_dialog.count() > 0 and viewer_dialog.is_visible()

                page.screenshot(path=str(screenshots_dir / "desktop_pdf_viewer_modal.png"))
                page.keyboard.press("Escape")
                time.sleep(0.4)
                viewer_closed = not viewer_dialog.is_visible()

                p2_results["viewer_opened"] = viewer_opened
                p2_results["viewer_pdf_loaded"] = pdf_response_status in (200, 206)
                p2_results["viewer_escape_closed"] = viewer_closed

                # 10f-2. Open Document Quality Center
                print("[10f-2] Inspecting Quality Center modal...")
                qc_btn = (
                    page.locator(".paper-row")
                    .filter(has_text=valid_pdf_a_name)
                    .locator("button:has-text('Quality')")
                    .first
                )
                qc_opened = False
                qc_tabs_present = False
                qc_closed = False
                if qc_btn.count() > 0:
                    qc_btn.click()
                    qc_dialog = page.locator("[role='dialog']")
                    qc_container = (
                        qc_dialog if (qc_dialog.count() > 0 and qc_dialog.is_visible()) else page.locator("main")
                    )
                    chunks_tab = page.locator("button[role='tab']:has-text('Chunks')").first
                    history_tab = page.locator("button[role='tab']:has-text('Stage History')").first
                    expect(chunks_tab).to_be_visible(timeout=10000)
                    expect(history_tab).to_be_visible(timeout=10000)
                    qc_opened = True
                    qc_tabs_present = True
                    chunks_tab.click()
                    expect(chunks_tab).to_have_attribute("aria-selected", "true", timeout=5000)
                    time.sleep(0.4)

                    p4_results["quality_modal_opened"] = qc_opened
                    p4_results["quality_page_opened"] = qc_opened
                    p4_results["quality_tabs_present"] = qc_tabs_present

                    # Real processed chunks verification
                    print("[10f-2a] Verifying real processed chunks...")
                    expect(page.locator("text='Loaded 100 of 105 chunks'")).to_be_visible(timeout=10000)
                    p4_results["real_processed_chunks"] = (
                        page.locator("text='tokens (MiniLM limit: 256)'").count() > 0
                        or page.locator("text=tokens (MiniLM limit: 256)").count() > 0
                    )

                    # Page >1 source navigation
                    print("[10f-2b] Testing page >1 source navigation...")
                    page2_btn = page.locator("button[title='Jump to page 2 in PDF viewer']").first
                    if page2_btn.count() > 0:
                        page2_btn.click()
                        time.sleep(0.8)
                        viewer_dialog = page.locator("[role='dialog']")
                        iframe = viewer_dialog.locator("iframe")
                        expect(iframe).to_be_visible(timeout=5000)
                        iframe_src = iframe.get_attribute("src") or ""
                        p4_results["page_gt1_source_navigation"] = "#page=2" in iframe_src
                        # Close PDF viewer modal
                        page.keyboard.press("Escape")
                        time.sleep(0.4)
                        # Ensure Chunks tab is visible
                        if qc_dialog.count() > 0 and not qc_dialog.is_visible():
                            qc_btn.click()
                            time.sleep(0.8)
                        if chunks_tab.count() > 0:
                            chunks_tab.click()
                            time.sleep(0.4)
                        expect(page.locator("button[role='tab']:has-text('Chunks')")).to_be_visible(timeout=5000)
                    else:
                        p4_results["page_gt1_source_navigation"] = False

                    # Pagination beyond 100 chunks
                    print("[10f-2c] Testing pagination beyond 100 chunks...")
                    expect(page.locator("text='Loaded 100 of 105 chunks'")).to_be_visible(timeout=10000)
                    load_more_btn = page.locator("button:has-text('Load More Chunks')")
                    if load_more_btn.count() > 0:
                        with page.expect_response(
                            lambda r: "/chunks" in r.url and "cursor=" in r.url and r.status == 200,
                            timeout=10000,
                        ):
                            load_more_btn.click()
                        expect(page.locator("text='Loaded 105 of 105 chunks'")).to_be_visible(timeout=5000)
                        p4_results["pagination_gt100_chunks"] = (
                            page.locator("text='Loaded 105 of 105 chunks'").count() > 0
                        )
                    else:
                        p4_results["pagination_gt100_chunks"] = False

                    # Transient error injection & automatic recovery (without changing filters)
                    print("[10f-2d] Testing transient error injection and automatic polling recovery...")
                    qc_paper_id = pdf_resp.url.split("/api/papers/")[1].split("/")[0]
                    qc_chunk_endpoint = ("GET", f"/api/papers/{qc_paper_id}/chunks")
                    is_simulating_offline = True
                    allowed_simulation_requests.add(qc_chunk_endpoint)

                    def abort_chunks_handler(route):
                        if "/chunks" in route.request.url:
                            route.abort("failed")
                        else:
                            route.continue_()

                    page.route("**/api/papers/*/chunks*", abort_chunks_handler)
                    sec_select = page.locator("select[aria-label='Filter by section']")
                    chosen_section = ""
                    if sec_select.locator("option[value='abstract']").count() > 0:
                        sec_select.select_option("abstract")
                        chosen_section = "abstract"
                    else:
                        opts = sec_select.locator("option")
                        for opt_idx in range(opts.count()):
                            val = opts.nth(opt_idx).get_attribute("value")
                            if val:
                                sec_select.select_option(val)
                                chosen_section = val or ""
                                break
                    err_banner = page.get_by_text("Unable to connect to the ResearchMind API server")
                    expect(err_banner.first).to_be_visible(timeout=5000)
                    has_err = err_banner.count() > 0

                    # Remove failure route without changing section filter, and wait for automatic background retry
                    page.unroute("**/api/papers/*/chunks*")
                    is_simulating_offline = False
                    allowed_simulation_requests.discard(qc_chunk_endpoint)

                    # Wait for automatic background polling retry to resolve successfully
                    with page.expect_response(
                        lambda r: "/chunks" in r.url
                        and r.status == 200
                        and (not chosen_section or f"section={chosen_section}" in r.url),
                        timeout=10000,
                    ) as recovery_response:
                        recovery_response = recovery_response.value

                    # Error banner must automatically disappear without changing filters
                    expect(err_banner).to_have_count(0, timeout=5000)
                    try:
                        recovery_body = recovery_response.json()
                        recovery_count = int(recovery_body.get("total", recovery_body.get("count", 0)))
                    except Exception:
                        recovery_count = 0
                    recovered_loaded = (
                        recovery_count > 0
                        and sec_select.input_value() == chosen_section
                        and page.locator(f"text='Loaded {recovery_count} of {recovery_count} chunks'").count() > 0
                    )
                    p4_results["transient_recovery"] = (
                        has_err and recovered_loaded
                    )

                    # Reset section filter to all chunks for subsequent tests
                    sec_select.select_option("")
                    expect(page.locator("text='Loaded 100 of 105 chunks'")).to_be_visible(timeout=5000)

                    # Late response isolation across paper switch
                    print("[10f-2e] Testing late response isolation across paper switch...")
                    held_routes = []

                    def hold_a_reprocess_handler(route):
                        if (
                            f"/api/papers/{paper_a_id}/reprocess" in route.request.url
                            and route.request.method == "POST"
                        ):
                            held_routes.append(route)
                        else:
                            route.continue_()

                    page.route(f"**/api/papers/{paper_a_id}/reprocess*", hold_a_reprocess_handler)
                    reprocess_btn = page.locator(
                        "button[aria-label='Reprocess document'], button:has-text('Reprocess')"
                    ).first
                    reprocess_btn.click()

                    # Wait until the request is in-flight and held
                    for _ in range(40):
                        if held_routes:
                            break
                        time.sleep(0.05)
                    if not held_routes:
                        raise RuntimeError("Failed to intercept Paper A reprocess request")

                    # Switch to Paper B while Paper A reprocess request is held
                    paper_select = page.locator("select[aria-label='Select Research Paper']")
                    if paper_select.count() > 0 and paper_b_id:
                        paper_select.select_option(paper_b_id)
                        time.sleep(0.5)
                    elif qc_dialog.count() > 0:
                        page.keyboard.press("Escape")
                        expect(qc_dialog).not_to_be_visible(timeout=5000)
                        qc_btn_b = (
                            page.locator(".paper-row")
                            .filter(has_text=valid_pdf_b_name)
                            .locator("button:has-text('Quality')")
                            .first
                        )
                        qc_btn_b.click()
                        time.sleep(0.5)

                    chunks_tab_b = page.locator("button[role='tab']:has-text('Chunks')")
                    if chunks_tab_b.count() > 0:
                        chunks_tab_b.click()
                        time.sleep(0.4)

                    qc_container = (
                        qc_dialog if (qc_dialog.count() > 0 and qc_dialog.is_visible()) else page.locator("main")
                    )

                    expected_b_title = "BERT: Pre-training of Deep Bidirectional Transformers"
                    # Verify Paper B title is visible and Paper B reprocess button is enabled
                    expect(qc_container.get_by_text(expected_b_title, exact=False).first).to_be_visible(timeout=5000)
                    reprocess_btn_b = qc_container.locator(
                        "button[aria-label='Reprocess document'], button:has-text('Reprocess')"
                    ).first
                    expect(reprocess_btn_b).to_be_enabled(timeout=5000)
                    expect(reprocess_btn_b).to_have_text("Reprocess")

                    # Verify Paper B chunks are fully loaded with Paper B's distinct body content before releasing Paper A
                    distinct_b_body_phrase = "Language representation models"
                    chunk_card_locator = qc_container.locator("article, .chunk-card, [data-testid='chunk-card']")
                    expect(chunk_card_locator.get_by_text(distinct_b_body_phrase, exact=False)).to_be_visible(
                        timeout=10000
                    )
                    expect(qc_container.get_by_text("Loaded ", exact=False)).to_be_visible(timeout=10000)

                    # Capture Paper B's baseline chunk texts before releasing Paper A
                    b_chunk_texts_before = [card.inner_text().strip() for card in chunk_card_locator.all()]

                    # Register response-completion gate before releasing Paper A's held request
                    with page.expect_response(
                        lambda r: f"/api/papers/{paper_a_id}/reprocess" in r.url and r.request.method == "POST",
                        timeout=10000,
                    ) as a_reprocess_resp_info:
                        held_routes[0].continue_()
                    page.unroute(f"**/api/papers/{paper_a_id}/reprocess*")
                    a_resp = a_reprocess_resp_info.value
                    if a_resp.status not in (200, 202):
                        raise RuntimeError(f"Paper A reprocess failed with HTTP {a_resp.status}")

                    # Explicitly consume the full response body to establish network transfer completion
                    _ = a_resp.body()

                    # Wait for UI to settle cleanly after response completion
                    page.wait_for_load_state("networkidle")
                    time.sleep(0.3)

                    # Verify Paper B's state remains completely uncorrupted by Paper A's late response
                    # Prohibit distinctive phrases from Paper A across both title and non-title body chunks:
                    prohibited_a_phrases = [
                        "Attention Is All You Need",
                        "Recurrent neural networks have been firmly established",
                        "Transformer architecture based entirely on self-attention",
                    ]
                    isolation_passed, isolation_checks = check_late_response_isolation(
                        qc_container,
                        expected_b_title,
                        reprocess_btn_b,
                        expected_chunk_text=distinct_b_body_phrase,
                        prohibited_chunk_text=prohibited_a_phrases,
                        min_chunks=1,
                        expected_status_not_failed=True,
                        expected_chunks=b_chunk_texts_before,
                    )
                    p4_results["late_response_isolation"] = isolation_passed

                    # Drain any background worker jobs created from Paper A's released reprocess
                    drain_worker_engine(max_cycles=10, base_url=base_url)

                    page.screenshot(path=str(screenshots_dir / "desktop_quality_center_page.png"))
                    page.screenshot(path=str(screenshots_dir / "desktop_quality_center_modal.png"))

                    # Return to library for subsequent Phase 2 steps
                    page.goto(f"{base_url}/library", wait_until="networkidle")
                    time.sleep(0.4)
                    qc_closed = True
                else:
                    p4_results["real_processed_chunks"] = False
                    p4_results["page_gt1_source_navigation"] = False
                    p4_results["pagination_gt100_chunks"] = False
                    p4_results["transient_recovery"] = False
                    p4_results["late_response_isolation"] = False

                p4_results["quality_modal_escape_closed"] = qc_closed

                # P5-F10: Dedicated 3-Viewport Responsive Screenshots & Metrics for Populated Quality Center
                print("[10d-5] Capturing dedicated 3-viewport responsive screenshots for populated Quality Center...")
                qc_target_url = f"{base_url}/quality?paper={paper_a_id}" if paper_a_id else f"{base_url}/quality"
                vp_configs = [
                    ("desktop_1440", 1440, 900, "desktop_quality_center_1440.png"),
                    ("tablet_768", 768, 1024, "tablet_quality_center_768.png"),
                    ("mobile_375", 375, 667, "mobile_quality_center_375.png"),
                ]
                vp_summary = {}
                for vp_key, w, h, fname in vp_configs:
                    page.set_viewport_size({"width": w, "height": h})
                    page.goto(qc_target_url, wait_until="networkidle")
                    time.sleep(0.5)

                    # Ensure top of page is visible for primary screenshot (heading, workspace selector, paper selector)
                    page.evaluate("() => window.scrollTo(0, 0)")
                    time.sleep(0.2)

                    overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                    h1_vis = page.locator("h1:has-text('Quality Center')").count() > 0
                    ws_select = page.locator("select[aria-label='Select Workspace']")
                    ws_usable = ws_select.count() > 0 and (
                        ws_select.input_value() == created_workspace_id if created_workspace_id else True
                    )
                    paper_select = page.locator("select[aria-label='Select Research Paper']")
                    paper_sel = paper_select.count() > 0 and (
                        paper_select.input_value() == paper_a_id if paper_a_id else True
                    )
                    pipe_vis = (
                        page.locator("text='6-Stage Processing Pipeline'").count() > 0
                        or page.locator("text='Pipeline & History'").count() > 0
                        or page.locator("text='Validating'").count() > 0
                    )

                    shot_path = screenshots_dir / fname
                    page.screenshot(path=str(shot_path))

                    # Secondary detail inspection & full-page screenshot of Index & Membership tab
                    idx_tab = page.locator("button:has-text('Index & Membership')")
                    idx_mem_vis = False
                    if idx_tab.count() > 0:
                        idx_tab.first.click()
                        time.sleep(0.3)
                        main_text = page.locator("main").inner_text() if page.locator("main").count() > 0 else ""
                        idx_mem_vis = (
                            "all-MiniLM-L6-v2" in main_text
                            and "384" in main_text
                            and "FAISS FlatIP" in main_text
                            and "BM25" in main_text
                        )
                        detail_shot_path = screenshots_dir / f"{vp_key}_index_membership_detail.png"
                        page.screenshot(path=str(detail_shot_path), full_page=True)

                        pipe_tab = page.locator("button:has-text('Pipeline & History')")
                        if pipe_tab.count() > 0:
                            pipe_tab.first.click()
                            time.sleep(0.2)
                        page.evaluate("() => window.scrollTo(0, 0)")
                        time.sleep(0.1)

                    vp_summary[vp_key] = {
                        "width": w,
                        "height": h,
                        "screenshot_path": str(shot_path),
                        "has_horizontal_overflow": overflow,
                        "h1_visible": h1_vis,
                        "workspace_select_usable": ws_usable,
                        "paper_selected": paper_sel,
                        "pipeline_visible": pipe_vis,
                        "index_membership_visible": idx_mem_vis,
                    }

                results["viewports"] = vp_summary

                # Reset viewport and return to /library for subsequent Phase 2 steps
                page.set_viewport_size({"width": 1280, "height": 720})
                page.goto(f"{base_url}/library", wait_until="networkidle")
                time.sleep(0.5)

                # 10g. Cancel Paper Deletion
                del_paper_btn = page.locator(f"button[aria-label^='Delete {valid_pdf_a_name}']").first
                del_paper_btn.click()
                time.sleep(0.4)
                cancel_btn = page.locator("button:has-text('Cancel')").first
                cancel_btn.click()
                time.sleep(0.4)
                paper_still_present = row_a.count() > 0
                p2_results["cancel_deletion_kept_paper"] = paper_still_present

                # 10h. Confirm Paper Deletion
                del_paper_btn.click()
                time.sleep(0.4)
                confirm_del_btn = page.locator("button:has-text('Delete Paper')").first
                with page.expect_response(
                    lambda r: "/api/papers/" in r.url and r.request.method == "DELETE", timeout=8000
                ):
                    confirm_del_btn.click()
                page.wait_for_load_state("networkidle")
                time.sleep(0.5)
                paper_removed = row_a.count() == 0
                p2_results["confirm_deletion_removed_paper"] = paper_removed

                # 10i. Delete Workspace (deleting only the workspace created in this run)
                del_ws_btn = page.locator("button[aria-label='Delete workspace']").first
                del_ws_btn.click()
                time.sleep(0.4)
                confirm_ws_btn = page.locator("button:has-text('Delete Workspace')").first
                with page.expect_response(
                    lambda r: "/api/workspaces/" in r.url and r.request.method == "DELETE", timeout=8000
                ) as ws_del_info:
                    confirm_ws_btn.click()
                ws_del_res = ws_del_info.value
                page.wait_for_load_state("networkidle")
                time.sleep(0.5)
                ws_removed = page.locator(f"text='{e2e_ws_name}'").count() == 0
                p2_results["workspace_deleted"] = ws_removed and ws_del_res.status in (200, 204)
                if ws_del_res.status in (200, 204):
                    created_workspace_id = None

                # Capture desktop Phase 2 library screenshot
                page.screenshot(path=str(screenshots_dir / "desktop_library_phase2.png"))

                # 10j. Planned Feature Routes & Quality Guidance Banner Verification
                print("[10j] Verifying planned routes and Quality guidance banner...")
                # 1. Explorer route
                page.goto(f"{base_url}/explorer", wait_until="networkidle")
                time.sleep(0.3)
                explorer_h1 = page.locator("h1:has-text('Research Explorer')")
                explorer_ok = explorer_h1.count() > 0
                page.screenshot(path=str(screenshots_dir / "desktop_explorer_page.png"))

                # 2. Assistant route
                page.goto(f"{base_url}/assistant", wait_until="networkidle")
                time.sleep(0.3)
                assistant_h1 = page.locator("h1:has-text('Research Assistant')")
                assistant_ok = assistant_h1.count() > 0
                page.screenshot(path=str(screenshots_dir / "desktop_assistant_page.png"))

                # 3. Model Lab route
                page.goto(f"{base_url}/model-lab", wait_until="networkidle")
                time.sleep(0.3)
                model_lab_h1 = page.locator("h1:has-text('Model Lab')")
                model_lab_ok = model_lab_h1.count() > 0
                page.screenshot(path=str(screenshots_dir / "desktop_model_lab_page.png"))

                p4_results["planned_routes_available"] = explorer_ok and assistant_ok and model_lab_ok

                # 4. Quality Guidance Banner & Dedicated Page Verification
                page.goto(f"{base_url}/quality", wait_until="networkidle")
                time.sleep(0.3)
                quality_guidance = page.locator("[role='region'][aria-label='Quality Center Inspection Guidance']")
                guidance_text = quality_guidance.inner_text() if quality_guidance.count() > 0 else ""
                quality_h1 = page.locator("h1:has-text('Quality Center')")
                no_dropzone = page.locator("button:has-text('Select PDF Files')").count() == 0
                p4_results["quality_route_guidance"] = (
                    quality_guidance.count() > 0 and "Quality Center · Inspection Mode" in guidance_text
                ) or (quality_h1.count() > 0 and no_dropzone)

                results["phase2_lifecycle"] = p2_results

                if require_week6:
                    from scripts.browser_acceptance_journeys import run_week6_user_journeys_and_recoveries

                    def _set_sim_offline(v: bool, allowed_requests: list[tuple[str, str]] | None = None):
                        nonlocal is_simulating_offline, allowed_simulation_requests
                        is_simulating_offline = v
                        allowed_simulation_requests = set(allowed_requests) if (v and allowed_requests) else set()

                    def _set_expected_http_error(v: bool, method: str = "", endpoint: str = ""):
                        if v and method and endpoint:
                            expected_simulated_error_requests.add((method.upper(), endpoint))
                        elif not v:
                            expected_simulated_error_requests.clear()

                    def _set_planned_cancellation(v: bool, method: str = "", endpoint: str = ""):
                        if v and method and endpoint:
                            planned_cancellations.add((method.upper(), endpoint))
                        elif not v:
                            planned_cancellations.clear()

                    w6_results = run_week6_user_journeys_and_recoveries(
                        page=page,
                        context=context,
                        base_url=base_url,
                        screenshots_dir=screenshots_dir,
                        drain_worker_fn=drain_worker_engine,
                        create_pdf_fn=create_academic_pdf,
                        create_pdf_b_fn=create_academic_pdf_b,
                        set_simulating_offline_fn=_set_sim_offline,
                        set_expected_http_error_fn=_set_expected_http_error,
                        set_planned_cancellation_fn=_set_planned_cancellation,
                    )
                    w6_cleanup_errors = w6_results.pop("cleanup_errors", [])
                    if w6_cleanup_errors:
                        results.setdefault("cleanup_errors", []).extend(w6_cleanup_errors)
                    results["week6_acceptance"] = w6_results
            finally:
                # Clean temporary test fixtures
                try:
                    valid_pdf_a_path.unlink(missing_ok=True)
                    valid_pdf_b_path.unlink(missing_ok=True)
                    corrupt_pdf_path.unlink(missing_ok=True)
                except Exception as cleanup_err:
                    err_msg = f"Exception cleaning up browser verification PDF fixtures: {cleanup_err}"
                    results.setdefault("cleanup_errors", []).append(err_msg)
                    print(f"\n[CLEANUP ERROR] {err_msg}", file=sys.stderr)

                # If workspace deletion failed or was aborted midway, clean up via API
                if created_workspace_id:
                    try:
                        del_resp = page.request.delete(f"{base_url}/api/workspaces/{created_workspace_id}")
                        if del_resp.status in (200, 204, 404):
                            created_workspace_id = None
                        else:
                            err_msg = f"Failed to clean up workspace {created_workspace_id}: HTTP {del_resp.status}"
                            results.setdefault("cleanup_errors", []).append(err_msg)
                            print(f"\n[CLEANUP ERROR] {err_msg}", file=sys.stderr)
                    except Exception as cleanup_err:
                        err_msg = f"Exception cleaning up workspace {created_workspace_id}: {cleanup_err}"
                        results.setdefault("cleanup_errors", []).append(err_msg)
                        print(f"\n[CLEANUP ERROR] {err_msg}", file=sys.stderr)

            browser.close()

    except Exception as exc:
        results["runner_exception"] = f"{type(exc).__name__}: {str(exc)}"
        print(f"\n[EXCEPTION] Browser runner encountered error: {exc}", file=sys.stderr)

    # Acceptance Evaluation
    passed, failure_reasons, criteria_status = evaluate_acceptance(
        results,
        require_phase2=require_phase2,
        require_phase4=require_phase4,
        require_phase5=require_phase5,
        require_week6=require_week6,
    )
    results["acceptance_evaluation"] = {
        "passed": passed,
        "failure_reasons": failure_reasons,
        "criteria": criteria_status,
    }

    # Write summary files to output_dir and summary_path
    summary_file = output_dir / "browser_verification_summary.json"
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print("\n============================================================")
    print("           BROWSER ACCEPTANCE VERIFICATION REPORT           ")
    print("============================================================")
    for criterion, status in criteria_status.items():
        label = "PASS" if status else "FAIL"
        print(f"  [{label}] {criterion}")
    print("------------------------------------------------------------")

    if passed:
        print("[PASS] All browser acceptance criteria satisfied.")
        print(f"Summary saved to: {summary_file} and {summary_path}")
    else:
        print("[FAIL] Browser acceptance failed with the following issues:")
        for reason in failure_reasons:
            print(f"  - {reason}")
        print(f"Diagnostic summary preserved at: {summary_file}")

    return results, passed


def main():
    parser = argparse.ArgumentParser(description="ResearchMind AI Browser Acceptance Runner")
    parser.add_argument(
        "--chrome-path",
        default=os.environ.get("CHROME_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        help="Path to Google Chrome executable",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("BASE_URL", "http://127.0.0.1:5173"),
        help="Base URL of running frontend application",
    )
    parser.add_argument(
        "--output-dir",
        default=os.environ.get("OUTPUT_DIR", "artifacts/browser_verification"),
        help="Directory to store verification screenshots and summary JSON",
    )
    parser.add_argument(
        "--summary-path",
        default=os.environ.get("SUMMARY_PATH", "docs/browser_verification_summary.json"),
        help="Path to write the portable repository summary JSON",
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Run browser with visible UI (not headless)",
    )
    parser.add_argument(
        "--require-phase2",
        action="store_true",
        default=False,
        help="Require Phase 2 Library Lifecycle acceptance criteria to pass",
    )
    parser.add_argument(
        "--require-phase4",
        action="store_true",
        default=False,
        help="Require Phase 4 Quality Center acceptance criteria to pass",
    )
    parser.add_argument(
        "--require-phase5",
        action="store_true",
        default=False,
        help="Require Phase 5 Index Lifecycle acceptance criteria to pass",
    )
    parser.add_argument(
        "--require-week6",
        "--require-acceptance",
        dest="require_week6",
        action="store_true",
        default=False,
        help="Require Week 6 real-user journeys and recovery acceptance criteria to pass",
    )
    parser.add_argument(
        "--search-delay-ms",
        type=int,
        default=int(os.environ.get("SEARCH_DELAY_MS", "0")),
        help="Simulate deterministic network latency (ms) for paper search requests",
    )

    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    summary_path = Path(args.summary_path)

    _, passed = run_checks(
        chrome_path=args.chrome_path,
        base_url=args.base_url,
        output_dir=output_dir,
        summary_path=summary_path,
        headless=not args.no_headless,
        require_phase2=args.require_phase2,
        require_phase4=args.require_phase4,
        require_phase5=args.require_phase5,
        require_week6=args.require_week6,
        search_delay_ms=args.search_delay_ms,
    )

    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
