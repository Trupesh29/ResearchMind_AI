"""Regression tests for the whole-project review (docs/PROJECT_AUDIT_2026-12-26.md, section 10)."""

import asyncio
import json
import logging
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import fitz
import httpx
import pytest

from backend.app.core.config import Settings
from backend.app.db.models import Message, ProcessingJob
from backend.app.main import app
from backend.app.schemas.retrieval import RetrievalPassage
from backend.app.services import nli_verifier
from backend.app.services.assistant_service import AssistantService
from backend.app.services.extraction_service import extract_pdf
from backend.app.services.index_service import (
    _rename_when_released,
    acquire_workspace_publication_slot,
    build_and_publish_workspace_index,
    verify_index_artifacts_integrity,
    verify_publication_slot_ownership,
)
from backend.app.services.sectioning_service import identify_heading, section_pages
from tests.backend.test_audit_regressions import _ask, _seed, soft_client  # noqa: F401
from worker.engine import WorkerEngine

# --- R01: follow-up questions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    ["Who won Eurovision?", "What is photosynthesis?", "And who won Eurovision?", "What about photosynthesis?"],
)
def test_r01_unrelated_question_abstains_inside_a_conversation(soft_client, db_session, question):  # noqa: F811
    ws_id, paper_ids = _seed(db_session, count=1)
    first = _ask(soft_client, ws_id, paper_ids, "What accuracy do attention mechanisms reach?").json()
    assert first["is_abstention"] is False

    reply = _ask(soft_client, ws_id, paper_ids, question, conversation_id=first["conversation_id"]).json()

    assert reply["is_abstention"] is True
    assert f'"{question}"' in reply["answer"]


@pytest.mark.parametrize(
    "question",
    [
        "How fast is it?",
        "Why?",
        "Can you explain that in more detail?",
        "and the learning rate?",
        "What about the second dataset?",
    ],
)
def test_r01_real_follow_ups_keep_the_previous_topic(question):
    history = [Message(role="user", content="How does dropout affect translation quality?")]
    assert "dropout" in AssistantService.rewrite_query(question, history)


@pytest.mark.parametrize(
    "question",
    ["Which optimizer was used?", "What does this paper conclude about cost?", "Precision and recall of BERT models?"],
)
def test_r01_standalone_questions_are_not_rewritten(question):
    history = [Message(role="user", content="How does dropout affect translation quality?")]
    assert AssistantService.rewrite_query(question, history) == question


# --- R02 / R03: section headings -------------------------------------------------------------------


def _page(*texts):
    blocks = [{"id": f"b{i}", "bbox": [50, 200, 500, 240], "text": text} for i, text in enumerate(texts)]
    return [{"page_number": 1, "height": 792.0, "blocks": blocks}]


@pytest.mark.parametrize(
    "text, section",
    [
        ("1\nIntroduction", "introduction"),
        ("7\nRelated Work", "related_work"),
        ("5\nExperiments: Passage Retrieval", "results"),
        ("3\nDense Passage Retriever (DPR)", "unknown"),
        ("3.1\nOverview", "unknown"),
    ],
)
def test_r02_number_and_title_on_separate_lines_is_a_heading(text, section):
    assert identify_heading(text)[:2] == (True, section)


@pytest.mark.parametrize("text", ["64\n44", "1.0\nTraining loss", "186\n1,941", "1\nWe use the public release."])
def test_r02_table_cells_axis_labels_and_footnotes_are_not_headings(text):
    assert identify_heading(text)[0] is False


def test_r02_subsections_belong_to_their_parent_section():
    sections = section_pages(
        _page("4\nExperiments", "Setup text.", "4.1\nBaselines", "Baseline text.", "4.1.1\nTuning", "Tuning text.",
              "5\nData", "Data text.", "5.1\nSources", "Source text.")
    )
    assert [s.section for s in sections] == ["results", "results", "results", "unknown", "unknown"]


@pytest.mark.parametrize("entry", ["1975. Some results on the function and quality of", "12. A model of attention"])
def test_r03_numbered_or_dated_entries_stay_in_the_references(entry):
    sections = section_pages(_page("References", "Smith, J. 2019. Title.", entry, "Jones, K. 2020. Title."))
    assert [s.section for s in sections] == ["references"]
    assert "Jones" in sections[0].text


def test_r03_a_year_is_not_a_section_number():
    assert identify_heading("1975. Some results on the function and quality of")[0] is False


# --- R04: publication slot -------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Process start times are only read on Windows")
def test_r04_slot_of_a_dead_owner_is_recovered_after_its_pid_is_reused(tmp_path):
    slot = tmp_path / ".publication_slot"
    with acquire_workspace_publication_slot("r04", tmp_path, owner_id="crashed"):
        meta = json.loads((slot / "slot_meta.json").read_text())
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        # What a crash leaves behind, once Windows has given the owner's PID to another program
        slot.mkdir()
        meta.update(pid=unrelated.pid, heartbeat_at=time.time() - 3600)
        (slot / "slot_meta.json").write_text(json.dumps(meta))
        with acquire_workspace_publication_slot("r04", tmp_path, owner_id="new", timeout=3.0) as info:
            assert info["owner_id"] == "new"
    finally:
        unrelated.kill()
        unrelated.wait()


# --- R05: uploads ----------------------------------------------------------------------------------


def test_r05_upload_waiting_for_the_database_does_not_freeze_the_server(db_session, isolated_env):
    ws_id, _ = _seed(db_session, count=1, publish=False)
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "upload test")
        pdf = doc.tobytes()

    writer = sqlite3.connect(
        isolated_env["data_dir"] / "test.db", isolation_level=None, check_same_thread=False
    )
    writer.execute("BEGIN IMMEDIATE")
    release = threading.Timer(2.0, writer.execute, args=("ROLLBACK",))

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            upload = asyncio.create_task(
                client.post(
                    "/api/papers",
                    data={"workspace_id": ws_id},
                    files=[("files", ("paper.pdf", pdf, "application/pdf"))],
                )
            )
            slowest = 0.0
            while not upload.done():
                started = time.perf_counter()
                await client.get("/health")
                await asyncio.sleep(0.02)
                slowest = max(slowest, time.perf_counter() - started)
            return (await upload), slowest

    release.start()
    try:
        response, slowest = asyncio.run(scenario())
    finally:
        release.join()
        writer.close()

    assert response.status_code == 202
    assert len(response.json()["papers"]) == 1
    assert slowest < 1.0


# --- R06: claim-check label ------------------------------------------------------------------------


def test_r06_saved_conversation_keeps_the_claim_check_label(soft_client, db_session):  # noqa: F811
    ws_id, paper_ids = _seed(db_session, count=1)
    reply = _ask(soft_client, ws_id, paper_ids).json()

    detail = soft_client.get(f"/api/research/conversations/{reply['conversation_id']}").json()

    question, answer = detail["messages"]
    assert question["verification_mode"] is None
    assert answer["verification_mode"] == reply["verification_mode"]


# --- R07: exact copies -----------------------------------------------------------------------------

SENTENCES = "Sparse attention reduces memory usage by 40%. Training takes 12 hours on one device."


def _claim_check(monkeypatch, answer, title="Sparse Study"):
    """Return (citations, mode, sentence pairs sent to the model) for an answer about SENTENCES."""
    pairs_seen = []

    def score(pairs, settings_obj=None):
        pairs_seen.extend(pairs)
        return [{"entailment": 0.99, "contradiction": 0.0, "neutral": 0.01} for _ in pairs]

    monkeypatch.setattr(nli_verifier, "is_nli_verifier_available", lambda settings_obj=None: True)
    monkeypatch.setattr(nli_verifier, "score_claim_pairs", score)
    passage = RetrievalPassage(
        chunk_id="c1", paper_id="p1", paper_title=title, page_number=1, section_title="Results",
        text=SENTENCES, score=0.9,
    )
    _, citations, mode = AssistantService.verify_and_extract_citations_with_metadata(
        answer, [passage], settings=Settings(_env_file=None)
    )
    return citations, mode, pairs_seen


@pytest.mark.parametrize("prefix", ["", "Sparse Study: "])
def test_r07_word_for_word_sentence_skips_the_model(monkeypatch, prefix):
    citations, mode, pairs = _claim_check(monkeypatch, f"{prefix}Sparse attention reduces memory usage by 40% [1].")
    assert citations[0].exact_quote == "Sparse attention reduces memory usage by 40%."
    assert mode == "verbatim"
    assert pairs == []


def test_r07_reworded_sentence_is_still_checked_by_the_model(monkeypatch):
    citations, mode, pairs = _claim_check(monkeypatch, "Memory usage falls by 40% with sparse attention [1].")
    assert pairs
    assert mode == "nli+numeric"


def test_r07_changed_number_is_still_rejected(monkeypatch):
    citations, _, pairs = _claim_check(monkeypatch, "Sparse attention reduces memory usage by 90% [1].")
    assert pairs
    assert citations == []


# --- R09: the title is the largest text at the top of page 1, not whatever comes first ---


def _first_page_metadata(tmp_path, *lines):
    """Extract a one-page PDF drawn from (y, font size, text) lines, in that order."""
    path = tmp_path / "paper.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        for y, size, text in lines:
            page.insert_text((72, y), text, fontsize=size)
        # arXiv prints its identifier sideways in the margin, larger than most titles
        page.insert_text((30, 600), "arXiv:1706.03762v7 [cs.CL] 2 Aug 2023", fontsize=20, rotate=90)
        for i in range(12):
            page.insert_text((72, 320 + 14 * i), "Body text of the paper that says nothing about a title.", fontsize=10)
        doc.save(path)
    return extract_pdf(path).metadata


def test_r09_notice_above_the_title_is_not_the_title(tmp_path):
    meta = _first_page_metadata(
        tmp_path,
        (60, 12, "Permission is granted to reproduce the tables in this paper."),
        (140, 17, "Attention Is All You Need"),
        (200, 10, "Ashish Vaswani"),
    )
    assert meta.title == "Attention Is All You Need"
    assert meta.sources["title"]["page_number"] == 1
    assert "Attention" in meta.sources["title"]["evidence"]


def test_r09_title_in_two_blocks_below_a_journal_header_is_joined(tmp_path):
    meta = _first_page_metadata(
        tmp_path,
        (40, 8, "Journal of Machine Learning Research 21 (2020) 1-67"),
        (100, 14, "Exploring the Limits of Transfer Learning with a"),
        (135, 14, "Text-to-Text Transformer"),
        (180, 11, "Colin Raffel"),
    )
    assert meta.title == "Exploring the Limits of Transfer Learning with a Text-to-Text Transformer"


def test_r09_title_below_a_header_is_not_read_as_an_author(tmp_path):
    meta = _first_page_metadata(
        tmp_path, (40, 8, "Proceedings of a conference, pages 1-9"), (120, 16, "Deep Residual Learning")
    )
    assert meta.title == "Deep Residual Learning"
    assert meta.authors == []


def test_r09_single_large_letter_is_not_the_title(tmp_path):
    meta = _first_page_metadata(
        tmp_path, (80, 16, "A Study of Drop Capitals"), (120, 10, "Jane Doe"), (260, 40, "T")
    )
    assert meta.title == "A Study of Drop Capitals"
    assert meta.authors == ["Jane Doe"]


def test_r09_first_block_is_used_when_no_text_stands_out(tmp_path):
    meta = _first_page_metadata(tmp_path, (80, 10, "A Plain Manuscript Title"), (120, 10, "Jane Doe"))
    assert meta.title == "A Plain Manuscript Title"
    assert meta.authors == ["Jane Doe"]


# --- R10: the worker log holds the real reason for a failure, the user sees a safe message ----------


@pytest.fixture
def enabled_loggers(monkeypatch):
    # Running the migrations inside the test process makes Alembic disable every existing logger
    for name in ("worker.engine", "backend.app.services.index_service"):
        monkeypatch.setattr(logging.getLogger(name), "disabled", False)


@pytest.mark.parametrize(
    "stage, broken",
    [
        ("validating", "hashlib.sha256"),
        ("extracting", "backend.app.services.extraction_service.extract_pdf"),
        ("sectioning", "backend.app.services.sectioning_service.section_pages"),
        ("chunking", "backend.app.services.chunking_service.chunk_document_sections"),
        ("indexing", "backend.app.services.index_service.build_and_publish_workspace_index"),
    ],
)
def test_r10_failed_stage_logs_the_real_error(
    soft_client, db_session, isolated_env, enabled_loggers, monkeypatch, caplog, stage, broken  # noqa: F811
):
    ws_id, _ = _seed(db_session, count=1, publish=False)
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "Attention mechanisms in transformer models.")
        pdf = doc.tobytes()
    upload = soft_client.post(
        "/api/papers", data={"workspace_id": ws_id}, files={"files": ("r10.pdf", pdf, "application/pdf")}
    )
    paper_id = upload.json()["papers"][0]["id"]

    def refuse(*args, **kwargs):
        raise OSError("[WinError 5] Access is denied: 'C:/private/index.faiss'")

    monkeypatch.setattr(broken, refuse)
    worker = WorkerEngine(settings=isolated_env["settings"])
    while worker.run_once():
        pass

    job = db_session.query(ProcessingJob).filter_by(paper_id=paper_id, stage=stage).one()
    assert job.status == "failed"
    assert job.error_message == "An error occurred during document processing."
    logged = [r for r in caplog.records if r.name == "worker.engine" and r.exc_info]
    assert any(job.id in r.getMessage() and "Access is denied" in str(r.exc_info[1]) for r in logged)


def test_r10_unreadable_publication_slot_is_logged(tmp_path, enabled_loggers, caplog):
    slot = tmp_path / ".publication_slot"
    slot.mkdir()
    (slot / "slot_meta.json").write_text("{not json")
    assert verify_publication_slot_ownership("r10", tmp_path, "token") is False
    assert "JSONDecodeError" in caplog.text


# --- R11: another program reading a new index file, such as a virus scan, must not fail the paper ----


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows refuses to rename a folder with an open file")
def test_r11_index_is_published_after_another_program_lets_go_of_its_file(db_session, isolated_env):
    ws_id, _ = _seed(db_session, count=1, publish=False)

    def scan_index_file(staging_dir, version):
        scanned = open(staging_dir / "index.faiss", "rb")
        threading.Timer(0.3, scanned.close).start()

    index = build_and_publish_workspace_index(db_session, ws_id, _pause_hook=scan_index_file)

    assert index.status == "active"
    assert verify_index_artifacts_integrity(index, db=db_session)


def test_r11_rename_gives_up_when_the_file_stays_open(tmp_path, monkeypatch):
    attempts = []

    def refuse(self, target):
        attempts.append(target)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(Path, "rename", refuse)
    with pytest.raises(PermissionError):
        _rename_when_released(tmp_path / "a", tmp_path / "b", timeout=0.2)
    assert len(attempts) > 1
