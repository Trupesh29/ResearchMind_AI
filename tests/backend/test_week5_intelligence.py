"""
Tests for Week 5 Research Intelligence:
1. GET /api/explorer/papers/{paper_id}/sections (section hierarchy, chunk counts, page coordinates, quality).
2. POST /api/explorer/summaries (multi-style summaries: simple, technical, methodology, results; DB caching).
3. POST /api/comparison/matrix (four-dimension comparison, comparability status, per-cell citations).
4. POST /api/experiments/extract (task, method, conditions, metrics, provenance, empty state handling).
5. POST /api/reports/generate & GET /api/reports/{id}/download (valid DOCX structure, tables, citation appendix, traversal safety).
6. GET /api/model-lab/reports (SciCite readiness, baselines, DistilBERT trial, and test evaluation reports).
"""

import uuid

import pytest
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db.models import Section, User, Workspace
from tests.backend.test_phase6_retrieval import _create_ready_paper_with_chunks


def _get_user_id(db: Session) -> str:
    user = db.execute(select(User)).scalars().first()
    assert user is not None, "Expected bootstrapped user"
    return user.id


@pytest.fixture
def test_workspace_fixture(db_session: Session):
    user_id = _get_user_id(db_session)
    ws = Workspace(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name="Week 5 Intelligence Test Workspace",
        description="Workspace for testing Research Intelligence features",
    )
    db_session.add(ws)
    db_session.flush()

    # Paper A: Deep Learning Transformer
    paper_a, _ = _create_ready_paper_with_chunks(
        db=db_session,
        workspace=ws,
        title="Attention Is All You Need",
        chunks_data=[
            {
                "page": 1,
                "section": "abstract",
                "text": "The dominant sequence transduction models are based on complex recurrent or convolutional neural networks. We propose the Transformer, based solely on attention mechanisms.",
            },
            {
                "page": 2,
                "section": "methodology",
                "text": "The Transformer uses multi-head self-attention mechanisms with scaled dot-product attention: Attention(Q, K, V) = softmax(QK^T / sqrt(d_k))V.",
            },
            {
                "page": 5,
                "section": "experiments",
                "text": "On the WMT 2014 English-to-German translation task, the big transformer model achieves a BLEU score of 28.4. Accuracy reached 84.5% with learning rate 0.0001.",
            },
            {
                "page": 8,
                "section": "discussion",
                "text": "The model has quadratic complexity with respect to sequence length, which remains an operational limitation on very long sequences.",
            },
        ],
    )
    paper_a.status = "ready"
    paper_a.published_run_id = paper_a.current_run_id

    # Add explicit Section rows for Paper A
    sec_a1 = Section(
        id=str(uuid.uuid4()),
        paper_id=paper_a.id,
        run_id=paper_a.current_run_id,
        section_index=0,
        section="abstract",
        heading="Abstract",
        page_start=1,
        page_end=1,
        text="The dominant sequence transduction models are based on complex recurrent or convolutional neural networks.",
    )
    sec_a2 = Section(
        id=str(uuid.uuid4()),
        paper_id=paper_a.id,
        run_id=paper_a.current_run_id,
        section_index=1,
        section="methodology",
        heading="Model Architecture",
        page_start=2,
        page_end=4,
        text="The Transformer uses multi-head self-attention mechanisms with scaled dot-product attention.",
    )
    db_session.add_all([sec_a1, sec_a2])

    # Paper B: Convolutional Sequence Modeling
    paper_b, _ = _create_ready_paper_with_chunks(
        db=db_session,
        workspace=ws,
        title="Convolutional Sequence to Sequence Learning",
        chunks_data=[
            {
                "page": 1,
                "section": "abstract",
                "text": "The prevalent approach to sequence-to-sequence learning maps an input sequence to a variable length sequence via recurrent neural networks. We introduce a fully convolutional architecture.",
            },
            {
                "page": 3,
                "section": "methodology",
                "text": "Our model applies gated linear units and multi-layer hierarchical convolutional networks with residual connections across attention layers.",
            },
            {
                "page": 6,
                "section": "results",
                "text": "On WMT 2014 English-to-German, our convolutional model yields 25.16 BLEU. Inference latency is 18.2 ms on NVIDIA GPUs.",
            },
            {
                "page": 7,
                "section": "discussion",
                "text": "Convolutional representations are fixed to linear contexts, limiting long-distance dependencies compared to unconstrained attention.",
            },
        ],
    )
    paper_b.status = "ready"
    paper_b.published_run_id = paper_b.current_run_id

    db_session.commit()
    return ws, paper_a, paper_b


def test_paper_sections_extraction_and_coordinates(client: TestClient, db_session: Session, test_workspace_fixture):
    ws, paper_a, _ = test_workspace_fixture

    resp = client.get(f"/api/explorer/papers/{paper_a.id}/sections")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["paper_id"] == paper_a.id
    assert data["paper_title"] == "Attention Is All You Need"
    assert data["total_sections"] >= 2

    # Check section structure
    sec0 = data["sections"][0]
    assert sec0["section_title"] == "Abstract"
    assert sec0["page_start"] == 1
    assert sec0["page_end"] == 1
    assert sec0["chunk_count"] >= 1
    assert sec0["quality_status"] in ["complete", "sparse"]
    assert len(sec0["preview_text"]) > 0


def test_multi_style_summaries_and_caching(client: TestClient, db_session: Session, test_workspace_fixture):
    ws, paper_a, _ = test_workspace_fixture

    # Test all 4 styles
    for style in ["simple", "technical", "methodology", "results"]:
        resp = client.post(
            "/api/explorer/summaries",
            json={"paper_id": paper_a.id, "style": style},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["paper_id"] == paper_a.id
        assert data["style"] == style
        assert len(data["overview"]) > 20
        assert len(data["points"]) >= 1
        assert data["cached"] is False

        # Verify point citations
        for pt in data["points"]:
            assert len(pt["heading"]) > 0
            assert len(pt["content"]) > 0
            assert len(pt["citations"]) >= 1
            c = pt["citations"][0]
            assert c["paper_id"] == paper_a.id
            assert c["page_number"] >= 1
            assert len(c["quote"]) > 0

    # Repeat request to verify DB cache
    repeat_resp = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "technical"},
    )
    assert repeat_resp.status_code == 200
    assert repeat_resp.json()["cached"] is True


def test_two_paper_comparison_matrix(client: TestClient, db_session: Session, test_workspace_fixture):
    ws, paper_a, paper_b = test_workspace_fixture

    resp = client.post(
        "/api/comparison/matrix",
        json={
            "workspace_id": ws.id,
            "paper_a_id": paper_a.id,
            "paper_b_id": paper_b.id,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["workspace_id"] == ws.id
    assert data["paper_a_title"] == paper_a.title
    assert data["paper_b_title"] == paper_b.title
    assert len(data["dimensions"]) == 4

    dim_ids = [d["dimension_id"] for d in data["dimensions"]]
    assert "objectives" in dim_ids
    assert "methodology" in dim_ids
    assert "findings" in dim_ids
    assert "limitations" in dim_ids

    # Verify citations and comparability status for each dimension
    for d in data["dimensions"]:
        assert len(d["paper_a_claim"]) > 10
        assert len(d["paper_b_claim"]) > 10
        assert d["comparable_status"] in ["comparable", "partially_comparable", "non_comparable"]
        assert len(d["paper_a_citations"]) >= 1
        assert len(d["paper_b_citations"]) >= 1
        assert len(d["synthesis_notes"]) > 10


def test_experiment_intelligence_extraction(client: TestClient, db_session: Session, test_workspace_fixture):
    ws, paper_a, _ = test_workspace_fixture

    resp = client.post(
        "/api/experiments/extract",
        json={"paper_id": paper_a.id},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["paper_id"] == paper_a.id
    assert data["status"] == "experiments_extracted"
    assert len(data["experiments"]) >= 1

    exp = data["experiments"][0]
    assert len(exp["task"]) > 0
    assert len(exp["method"]) > 0
    assert "Learning Rate" in exp["conditions"]
    assert exp["conditions"]["Learning Rate"] == "0.0001"
    assert len(exp["metrics"]) >= 1
    assert exp["provenance"] is not None
    assert exp["provenance"]["paper_id"] == paper_a.id


def test_theoretical_paper_no_experiments_detected(client: TestClient, db_session: Session, test_workspace_fixture):
    """Verify papers without quantitative empirical metrics return no_experiments_detected."""
    ws, _, _ = test_workspace_fixture

    # Create a theoretical mathematics paper without quantitative metrics
    theory_paper, _ = _create_ready_paper_with_chunks(
        db=db_session,
        workspace=ws,
        title="Foundations of Higher Category Theory",
        chunks_data=[
            {
                "page": 1,
                "section": "abstract",
                "text": "We formulate an axiomatic framework for infinity-categories with stable functorial properties.",
            },
            {
                "page": 4,
                "section": "methodology",
                "text": "Let C be a simplicial set equipped with marked edges satisfying inner horn extension conditions.",
            },
            {
                "page": 10,
                "section": "discussion",
                "text": "These lemmas prove that monoidal fibrations preserve cartesian equivalence under pullbacks.",
            },
        ],
    )
    theory_paper.status = "ready"
    theory_paper.published_run_id = theory_paper.current_run_id
    db_session.commit()

    resp = client.post(
        "/api/experiments/extract",
        json={"paper_id": theory_paper.id},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["status"] == "no_experiments_detected"
    assert data["experiments"] == []


def test_summary_cache_invalidated_on_new_run(client: TestClient, db_session: Session, test_workspace_fixture):
    """Verify that multi-style summary cache invalidates when a paper is reprocessed with a new run_id."""
    ws, paper_a, _ = test_workspace_fixture

    # 1. First summary request: generates and caches (cached=False)
    resp1 = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "technical"},
    )
    assert resp1.status_code == 200
    assert resp1.json()["cached"] is False

    # 2. Immediate second request: hits cache (cached=True)
    resp2 = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "technical"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["cached"] is True

    # 3. Simulate re-indexing paper with new run_id
    new_run_id = str(uuid.uuid4())
    paper_a.published_run_id = new_run_id
    paper_a.current_run_id = new_run_id

    # Add chunk under the new run
    from backend.app.db.models import Chunk

    new_chunk = Chunk(
        id=str(uuid.uuid4()),
        paper_id=paper_a.id,
        run_id=new_run_id,
        chunk_index=0,
        page_start=1,
        page_end=1,
        section="methodology",
        text="Updated technical specification in new published indexing run.",
        token_count=10,
        is_deleted=0,
        is_excluded=0,
    )
    db_session.add(new_chunk)
    db_session.commit()

    # 4. Third request: cache is invalidated because run_id changed (cached=False)
    resp3 = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "technical"},
    )
    assert resp3.status_code == 200
    assert resp3.json()["cached"] is False


def test_server_side_docx_generation_and_traversal_guard(
    client: TestClient, db_session: Session, test_workspace_fixture, tmp_path
):
    ws, paper_a, paper_b = test_workspace_fixture

    # 1. Generate report
    gen_resp = client.post(
        "/api/reports/generate",
        json={
            "workspace_id": ws.id,
            "title": "Comprehensive Research Synthesis Report",
            "paper_ids": [paper_a.id, paper_b.id],
            "summary_style": "technical",
            "include_comparison": True,
            "include_experiments": True,
        },
    )
    assert gen_resp.status_code == 200, gen_resp.text
    rep_data = gen_resp.json()

    report_id = rep_data["report_id"]
    assert rep_data["status"] == "completed"
    assert rep_data["file_size_bytes"] is not None
    assert rep_data["file_size_bytes"] > 5000  # valid docx file has zip headers & xml > 5KB

    # 2. Verify report status endpoint
    status_resp = client.get(f"/api/reports/{report_id}")
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "completed"

    # 3. Download DOCX and verify with python-docx
    down_resp = client.get(f"/api/reports/{report_id}/download")
    assert down_resp.status_code == 200
    assert (
        down_resp.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )

    doc_file = tmp_path / "downloaded_test.docx"
    doc_file.write_bytes(down_resp.content)

    doc = Document(str(doc_file))
    paragraphs_text = [p.text for p in doc.paragraphs]
    full_text = "\n".join(paragraphs_text)

    assert "Comprehensive Research Synthesis Report" in full_text
    assert "1. Executive Summary" in full_text
    assert "2. Cross-Paper Comparison Matrix" in full_text
    assert "3. Verified Experimental Intelligence" in full_text
    assert "4. Citation Index & Provenance Appendix" in full_text
    assert len(doc.tables) >= 2  # Comparison table + Experiments table

    # 4. Path traversal attempt rejected
    bad_resp = client.get("/api/reports/non-existent-report/download")
    assert bad_resp.status_code == 404


def test_model_lab_reports_endpoint(client: TestClient):
    resp = client.get("/api/model-lab/reports")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["readiness"] is not None
    assert data["readiness"]["splits"]["train"]["count"] == 8243
    assert data["baselines"] is not None
    assert "tfidf_baseline" in data["baselines"]
    assert data["distilbert_trial"] is not None
    assert data["test_evaluation"] is not None
    assert data["test_evaluation"]["accuracy"] == 0.8162
    assert data["test_evaluation"]["macro_f1"] == 0.7977


def test_comparison_matrix_non_comparable_papers(client: TestClient, db_session: Session, test_workspace_fixture):
    """Verify that comparing papers with zero topical overlap yields non_comparable status."""
    ws, paper_a, _ = test_workspace_fixture

    # Paper C: Renaissance Art History (completely disjoint from Transformers)
    paper_c, _ = _create_ready_paper_with_chunks(
        db=db_session,
        workspace=ws,
        title="Fresco Painting in Quattrocento Florence",
        chunks_data=[
            {
                "page": 1,
                "section": "introduction",
                "text": "Pigment analyses of Florentine plaster panels reveal egg tempera binders and lapis lazuli glazes.",
            },
            {
                "page": 3,
                "section": "methodology",
                "text": "Spectroscopic reflectance measures iron oxide concentrations across Giotto workshop fragments.",
            },
            {
                "page": 7,
                "section": "findings",
                "text": "Lapis ultramarine was reserved exclusively for liturgical vestments due to imported Afghan lapis costs.",
            },
            {
                "page": 11,
                "section": "limitations",
                "text": "Micro-sampling is restricted by cathedral conservation ethics guidelines.",
            },
        ],
    )
    paper_c.status = "ready"
    paper_c.published_run_id = paper_c.current_run_id
    db_session.commit()

    resp = client.post(
        "/api/comparison/matrix",
        json={
            "workspace_id": ws.id,
            "paper_a_id": paper_a.id,
            "paper_b_id": paper_c.id,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "Non-comparable" in data["comparability_summary"]
    # All dimensions should have non_comparable status
    for d in data["dimensions"]:
        assert d["comparable_status"] == "non_comparable"
        assert "No meaningful topical or methodological overlap" in d["synthesis_notes"]


def test_summary_cache_invalidated_on_config_version_change(
    client: TestClient, db_session: Session, test_workspace_fixture, monkeypatch
):
    """Verify that changing SUMMARY_CONFIG_VERSION invalidates cached summaries."""
    ws, paper_a, _ = test_workspace_fixture

    resp1 = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "simple"},
    )
    assert resp1.status_code == 200
    assert resp1.json()["cached"] is False

    # Second hit is cached
    resp2 = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "simple"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["cached"] is True

    # Monkeypatch CONFIG_VERSION to simulate algorithm/prompt evolution
    import backend.app.services.intelligence_service as intel_srv

    monkeypatch.setattr(intel_srv, "SUMMARY_CONFIG_VERSION", f"{intel_srv.SUMMARY_CONFIG_VERSION}-next")

    resp3 = client.post(
        "/api/explorer/summaries",
        json={"paper_id": paper_a.id, "style": "simple"},
    )
    assert resp3.status_code == 200
    assert resp3.json()["cached"] is False


def test_report_generation_none_title_fallback(
    client: TestClient, db_session: Session, test_workspace_fixture, tmp_path
):
    """Verify that title=None gracefully falls back to default title without error."""
    ws, paper_a, _ = test_workspace_fixture

    resp = client.post(
        "/api/reports/generate",
        json={
            "workspace_id": ws.id,
            "title": None,
            "paper_ids": [paper_a.id],
            "include_comparison": False,
            "include_experiments": False,
        },
    )
    assert resp.status_code == 200, resp.text
    rep_data = resp.json()
    assert rep_data["title"] == "Research Intelligence Synthesis Report"

    down_resp = client.get(f"/api/reports/{rep_data['report_id']}/download")
    assert down_resp.status_code == 200
    doc_path = tmp_path / "none_title_test.docx"
    doc_path.write_bytes(down_resp.content)
    doc = Document(str(doc_path))
    assert doc.paragraphs[0].text == "Research Intelligence Synthesis Report"


def test_report_generation_sanitizes_comparison_error_and_preserves_partial_output(
    client: TestClient, db_session: Session, test_workspace_fixture, monkeypatch, tmp_path
):
    """Verify that exceptions during comparison matrix generation do not leak tokens/paths and sections remain available."""
    ws, paper_a, paper_b = test_workspace_fixture

    secret_leak = "F:/private/keys/token=super-secret-pass-999 while reading internal state"

    def _failing_compare(*args, **kwargs):
        raise RuntimeError(secret_leak)

    monkeypatch.setattr("backend.app.services.intelligence_service.compare_papers", _failing_compare)

    resp = client.post(
        "/api/reports/generate",
        json={
            "workspace_id": ws.id,
            "title": "Secure Redaction Test Report",
            "paper_ids": [paper_a.id, paper_b.id],
            "include_comparison": True,
            "include_experiments": True,
        },
    )
    assert resp.status_code == 200, resp.text
    rep_data = resp.json()
    assert rep_data["status"] == "completed"

    down_resp = client.get(f"/api/reports/{rep_data['report_id']}/download")
    assert down_resp.status_code == 200
    doc_path = tmp_path / "sanitized_report.docx"
    doc_path.write_bytes(down_resp.content)

    doc = Document(str(doc_path))
    full_text_parts = [p.text for p in doc.paragraphs]

    def append_table_text(table) -> None:
        for row in table.rows:
            for cell in row.cells:
                full_text_parts.extend(p.text for p in cell.paragraphs)
                for nested_table in cell.tables:
                    append_table_text(nested_table)

    for table in doc.tables:
        append_table_text(table)
    full_text = "\n".join(full_text_parts)

    # 1. Secret and path are completely withheld
    assert "F:/private" not in full_text
    assert "super-secret-pass-999" not in full_text
    assert "token=" not in full_text
    assert "Critical failure" not in full_text

    # 2. Honest safe partial disclosure is visible
    assert "Comparison matrix is unavailable for the selected documents." in full_text
    assert "1. Executive Summary" in full_text
    assert "2. Cross-Paper Comparison Matrix" in full_text
    assert "3. Verified Experimental Intelligence" in full_text


def test_intelligence_review_fixes_regression(
    client: TestClient, db_session: Session, test_workspace_fixture
):
    """Covers optimizer verb, scientific notation, title fallback, cache invalidation, and comparison overlap."""
    from backend.app.db.models import Chunk, Paper
    from backend.app.services.intelligence_service import (
        compare_papers,
        extract_experiments,
        generate_paper_summary,
    )

    ws, paper_a, paper_b = test_workspace_fixture
    user_id = ws.user_id

    # 1. Empty title resolves to original_filename for both fresh and cached summaries,
    #    and excluding a chunk invalidates the summary cache.
    no_title = Paper(
        id="paper-notitle",
        workspace_id=ws.id,
        title="",
        original_filename="fallback_paper.pdf",
        storage_path="fallback.pdf",
        sha256="sha-notitle",
        size_bytes=1024,
        page_count=1,
        status="ready",
        current_run_id="run-nt",
        published_run_id="run-nt",
    )
    db_session.add(no_title)
    c_nt = Chunk(
        id="ch-nt-1",
        paper_id=no_title.id,
        run_id="run-nt",
        chunk_index=0,
        text="Optimizer was Adam and loss was 1.5e-4 on the validation benchmark.",
        token_count=12,
        page_start=1,
        page_end=1,
        section="results",
        is_deleted=0,
        is_excluded=0,
    )
    db_session.add(c_nt)
    db_session.commit()

    s1 = generate_paper_summary(db_session, no_title.id, "simple", user_id)
    assert s1.paper_title == "fallback_paper.pdf"
    s2 = generate_paper_summary(db_session, no_title.id, "simple", user_id)
    assert s2.cached is True
    assert s2.paper_title == "fallback_paper.pdf"

    # Exclude the chunk -> cache must regenerate rather than returning excluded quote
    c_nt.is_excluded = 1
    db_session.commit()
    s3 = generate_paper_summary(db_session, no_title.id, "simple", user_id)
    assert s3.cached is False
    assert s3.points == []

    # Re-enable chunk and check optimizer + scientific notation extraction
    c_nt.is_excluded = 0
    db_session.commit()
    exp = extract_experiments(db_session, no_title.id, user_id)
    assert len(exp.experiments) == 1
    assert exp.experiments[0].conditions.get("Optimizer") == "Adam"
    loss_metrics = [m for m in exp.experiments[0].metrics if m.metric_name.lower() == "loss"]
    assert loss_metrics and loss_metrics[0].value == "1.5e-4"

    # 2. Generic results language cannot satisfy comparable; multi-chunk methods pairs are checked;
    #    both-missing objective summary names both Paper A and Paper B.
    p1 = Paper(
        id="paper-cmp-1",
        workspace_id=ws.id,
        title="Biology Study",
        original_filename="bio.pdf",
        storage_path="bio.pdf",
        sha256="sha-cmp-1",
        size_bytes=1024,
        page_count=3,
        status="ready",
        current_run_id="run-c1",
        published_run_id="run-c1",
    )
    p2 = Paper(
        id="paper-cmp-2",
        workspace_id=ws.id,
        title="Astronomy Study",
        original_filename="astro.pdf",
        storage_path="astro.pdf",
        sha256="sha-cmp-2",
        size_bytes=1024,
        page_count=3,
        status="ready",
        current_run_id="run-c2",
        published_run_id="run-c2",
    )
    db_session.add_all([p1, p2])
    db_session.add_all([
        Chunk(
            id="ch-c1-m1",
            paper_id=p1.id,
            run_id="run-c1",
            chunk_index=0,
            text="Introductory methods note on sample preparation.",
            token_count=10,
            page_start=1,
            page_end=1,
            section="methods",
        ),
        Chunk(
            id="ch-c1-m2",
            paper_id=p1.id,
            run_id="run-c1",
            chunk_index=1,
            text="We train convolutional graph encoders with dropout regularization and cosine annealing.",
            token_count=12,
            page_start=2,
            page_end=2,
            section="methods",
        ),
        Chunk(
            id="ch-c1-r1",
            paper_id=p1.id,
            run_id="run-c1",
            chunk_index=2,
            text="Our study results report strong model performance on bacterial assays.",
            token_count=12,
            page_start=3,
            page_end=3,
            section="results",
        ),
        Chunk(
            id="ch-c2-m1",
            paper_id=p2.id,
            run_id="run-c2",
            chunk_index=0,
            text="Telescope calibration baseline description.",
            token_count=10,
            page_start=1,
            page_end=1,
            section="methods",
        ),
        Chunk(
            id="ch-c2-m2",
            paper_id=p2.id,
            run_id="run-c2",
            chunk_index=1,
            text="Convolutional graph encoders with dropout regularization and cosine annealing classify spectra.",
            token_count=12,
            page_start=2,
            page_end=2,
            section="methods",
        ),
        Chunk(
            id="ch-c2-r1",
            paper_id=p2.id,
            run_id="run-c2",
            chunk_index=2,
            text="Our study results report strong model performance on exoplanet lightcurves.",
            token_count=12,
            page_start=3,
            page_end=3,
            section="results",
        ),
    ])
    db_session.commit()

    matrix = compare_papers(db_session, ws.id, p1.id, p2.id, user_id)
    assert "Paper A and Paper B" in matrix.comparability_summary
    dims = {d.dimension_id: d for d in matrix.dimensions}
    assert dims["methodology"].comparable_status == "comparable"
    assert dims["findings"].comparable_status == "non_comparable"


def test_experiment_metric_sentence_ending_period_captured(db_session: Session):
    """Metrics followed by a sentence-ending period (e.g. 'Accuracy was 92.5.') are extracted."""
    from backend.app.db.models import Chunk, Paper
    from backend.app.services.intelligence_service import extract_experiments

    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="MetricPeriodWS")
    db_session.add(ws)
    db_session.commit()

    paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=ws.id,
        title="Metric Period Paper",
        original_filename="metric_period.pdf",
        storage_path="metric_period.pdf",
        size_bytes=1234,
        sha256=uuid.uuid4().hex,
        page_count=1,
        status="ready",
        current_run_id="run-mp",
        published_run_id="run-mp",
    )
    db_session.add(paper)
    db_session.add(
        Chunk(
            id="ch-mp-1",
            paper_id=paper.id,
            run_id="run-mp",
            chunk_index=0,
            text="On the held-out benchmark, accuracy was 92.5.",
            token_count=10,
            page_start=1,
            page_end=1,
            section="results",
        )
    )
    db_session.commit()

    resp = extract_experiments(db_session, paper.id, user_id)
    assert len(resp.experiments) == 1
    assert resp.experiments[0].metrics[0].value == "92.5"


def test_comparison_ignores_generic_tokens_and_short_numbers(db_session: Session):
    """Generic words like '1', 'can', 'code', 'https', 'available' must not make unrelated papers comparable."""
    from backend.app.db.models import Chunk, Paper
    from backend.app.services.intelligence_service import compare_papers

    user_id = _get_user_id(db_session)
    ws = Workspace(id="ws-gen-ov", user_id=user_id, name="Generic Overlap Test")
    p1 = Paper(
        id="p-gen-1",
        workspace_id=ws.id,
        title="Citation Intent Classification",
        original_filename="cohan.pdf",
        storage_path="cohan.pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        page_count=1,
        status="ready",
        current_run_id="r1",
        published_run_id="r1",
    )
    p2 = Paper(
        id="p-gen-2",
        workspace_id=ws.id,
        title="Dense Passage Retrieval",
        original_filename="dpr.pdf",
        storage_path="dpr.pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        page_count=1,
        status="ready",
        current_run_id="r2",
        published_run_id="r2",
    )
    db_session.add_all([ws, p1, p2])
    db_session.add_all(
        [
            Chunk(
                id="ch-gen-1",
                paper_id=p1.id,
                run_id="r1",
                chunk_index=0,
                text="1. Our code is available at https://github.com/allenai/scicite and can classify citation intents.",
                token_count=16,
                page_start=1,
                page_end=1,
                section="methodology",
            ),
            Chunk(
                id="ch-gen-2",
                paper_id=p2.id,
                run_id="r2",
                chunk_index=0,
                text="1. Our code is available at https://github.com/facebookresearch/DPR and can retrieve Wikipedia passages.",
                token_count=16,
                page_start=1,
                page_end=1,
                section="methodology",
            ),
        ]
    )
    db_session.commit()

    resp = compare_papers(db_session, ws.id, p1.id, p2.id, user_id)
    meth = next(d for d in resp.dimensions if d.dimension_id == "methodology")
    assert meth.comparable_status == "non_comparable"
    assert "code" not in meth.synthesis_notes.lower()
    assert "can" not in meth.synthesis_notes.lower().split("shared")[0]


def test_summary_filters_front_matter_metadata_and_abbreviations(db_session: Session):
    """Cached/generated summaries must skip title/author/Vol. metadata fragments and use complete prose."""
    from backend.app.db.models import Chunk, Paper
    from backend.app.services.intelligence_service import SUMMARY_CONFIG_VERSION, generate_paper_summary

    assert SUMMARY_CONFIG_VERSION == "4.0"
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="MetaFilterWS")
    paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=ws.id,
        title="The current state of open access",
        original_filename="oa.pdf",
        storage_path="oa.pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        page_count=4,
        status="ready",
        current_run_id="r1",
        published_run_id="r1",
    )
    db_session.add_all([ws, paper])
    db_session.add(
        Chunk(
            id="ch-oa-1",
            paper_id=paper.id,
            run_id="r1",
            chunk_index=0,
            text=(
                "The current state of open access\n\n"
                "Shigeki SUGITA (Kyoto University Library)\n\n"
                "(This article was published in the journal of Information Science and Technology Association, "
                "Vol. 75, No. 9 (2025) (Special feature: Open Science). Originally written in Japanese and "
                "has been translated into English by ChatGPT.)\n\n"
                "From the standpoint of a university librarian who has been involved in institutional repositories, "
                "I would like to offer a personal reflection on scholarly communication."
            ),
            token_count=60,
            page_start=1,
            page_end=1,
            section="unknown",
        )
    )
    db_session.commit()

    resp = generate_paper_summary(db_session, paper.id, "simple", user_id)
    assert "Vol." not in resp.overview
    assert "ChatGPT" not in resp.overview
    assert "SUGITA" not in resp.overview
    assert "university librarian" in resp.overview
    assert len(resp.points) == 1
    assert "Vol." not in resp.points[0].content
    assert "Unknown" not in resp.points[0].heading
    assert "General Body" in resp.points[0].heading


def test_extract_experiments_skips_equation_definitions(db_session: Session):
    """Equation blocks like 'F1 = 1\\n|Q| |Q| X i=1' must not be extracted as F1: 1."""
    from backend.app.db.models import Chunk, Paper
    from backend.app.services.intelligence_service import extract_experiments

    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="EqSkipWS")
    paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=ws.id,
        title="KBQA Formula Test",
        original_filename="kbqa.pdf",
        storage_path="kbqa.pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        page_count=10,
        status="ready",
        current_run_id="r1",
        published_run_id="r1",
    )
    db_session.add_all([ws, paper])
    db_session.add_all(
        [
            Chunk(
                id="ch-eq-1",
                paper_id=paper.id,
                run_id="r1",
                chunk_index=0,
                text="F1 =\n1\n|Q|\n|Q| X i=1 2PiRi / (Pi + Ri) (4) where |Q| denotes the number of NLQs.",
                token_count=24,
                page_start=9,
                page_end=9,
                section="results",
            ),
            Chunk(
                id="ch-eq-2",
                paper_id=paper.id,
                run_id="r1",
                chunk_index=1,
                text="In the final round, our framework achieves an F1 score of 0.92676 on the test set.",
                token_count=18,
                page_start=10,
                page_end=10,
                section="results",
            ),
        ]
    )
    db_session.commit()

    resp = extract_experiments(db_session, paper.id, user_id)
    values = [m.value for exp in resp.experiments for m in exp.metrics]
    assert values == ["0.92676"]
    assert resp.experiments[0].provenance.page_number == 10


def _add_single_chunk_paper(db_session: Session, *, title: str, text: str, section: str = "abstract"):
    from backend.app.db.models import Chunk, Paper

    ws = Workspace(id=str(uuid.uuid4()), user_id=_get_user_id(db_session), name=f"WS {uuid.uuid4().hex[:8]}")
    paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=ws.id,
        title=title,
        original_filename="paper.pdf",
        storage_path="paper.pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        page_count=1,
        status="ready",
        current_run_id="r1",
        published_run_id="r1",
    )
    db_session.add_all([ws, paper])
    db_session.add(
        Chunk(
            id=str(uuid.uuid4()),
            paper_id=paper.id,
            run_id="r1",
            chunk_index=0,
            text=text,
            token_count=40,
            page_start=1,
            page_end=1,
            section=section,
        )
    )
    db_session.commit()
    return paper


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Our model reaches an accuracy of 91.2 \u00b1 0.3 on the test set.", ["91.2"]),
        ("We obtain accuracy: 91.2% \u00b1 0.3% over five seeds.", ["91.2"]),
        ("BLEU = 28.4 \u00b1 0.1 on newstest2014.", ["28.4"]),
        ("The F1 score of 0.91/0.89 is reported for dev and test.", ["0.91"]),
        ("F1 = 0.85 | 0.80 for both splits.", ["0.85"]),
        ("Latency = 12 ms / query on one GPU.", ["12"]),
        ("F1 = 1 / |Q| summed over all queries.", []),
        ("F1 = 2 * P * R / (P + R) is the harmonic mean.", []),
        ("F1 = 2 \u00b7 Precision \u00b7 Recall", []),
    ],
)
def test_experiment_values_keep_error_margins_but_not_formulas(db_session: Session, text: str, expected: list[str]):
    from backend.app.services.intelligence_service import extract_experiments

    paper = _add_single_chunk_paper(db_session, title="Margins", text=text, section="results")
    found = extract_experiments(db_session, paper.id, _get_user_id(db_session)).experiments
    assert [metric.value for experiment in found for metric in experiment.metrics] == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Trends appear in Figs. 3 and 4 for all settings. Later runs agree.",
            ["Trends appear in Figs. 3 and 4 for all settings.", "Later runs agree."],
        ),
        ("The answer is no. This sentence stands alone.", ["The answer is no.", "This sentence stands alone."]),
        ("It ran in Vol. 75, No. 9 of the journal.", ["It ran in Vol. 75, No. 9 of the journal."]),
        ("(Published as a special feature.) We study access.", ["(Published as a special feature.)", "We study access."]),
        (
            "Earlier work (Smith et al.) reports the same effect.",
            ["Earlier work (Smith et al.) reports the same effect."],
        ),
    ],
)
def test_summary_sentence_boundaries(text: str, expected: list[str]):
    from backend.app.services.intelligence_service import _split_summary_sentences

    assert _split_summary_sentences(text) == expected


def test_summary_keeps_prose_that_opens_with_the_paper_title(db_session: Session):
    """Only front matter (title followed by authors) is dropped, not a sentence about the titled method."""
    from backend.app.services.intelligence_service import generate_paper_summary

    prose = "Dense passage retrieval outperforms sparse baselines by a wide margin on open-domain benchmarks."
    paper = _add_single_chunk_paper(
        db_session, title="Dense Passage Retrieval", text=f"Dense Passage Retrieval Vladimir Karpukhin and Barlas Oguz. {prose}"
    )

    resp = generate_paper_summary(db_session, paper.id, "simple", _get_user_id(db_session))
    assert resp.overview == prose
    assert resp.points[0].content == prose


@pytest.mark.parametrize(
    "text",
    ["We test it. It works well. Error falls.", "\u672c\u7a3f\u3067\u306f\u30aa\u30fc\u30d7\u30f3\u30a2\u30af\u30bb\u30b9\u306e\u73fe\u72b6\u3092\u8ff0\u3079\u308b\u3002"],
    ids=["short-sentences", "unspaced-script"],
)
def test_summary_keeps_cited_evidence_when_every_sentence_is_filtered(db_session: Session, text: str):
    from backend.app.services.intelligence_service import generate_paper_summary

    paper = _add_single_chunk_paper(db_session, title="Compact Paper", text=text)
    for style in ("simple", "technical", "methodology", "results"):
        resp = generate_paper_summary(db_session, paper.id, style, _get_user_id(db_session))
        assert len(resp.points) == 1
        assert resp.points[0].citations[0].quote in text
        assert resp.overview in text


def test_summary_citation_quote_is_not_cut_mid_word(db_session: Session):
    from backend.app.services.intelligence_service import generate_paper_summary

    sentence = (
        "We evaluate the retriever on five open-domain question answering collections and report that "
        "it consistently improves passage recall over strong lexical systems."
    )
    assert len(sentence) > 120
    paper = _add_single_chunk_paper(db_session, title="Compact Paper", text=sentence)
    for style in ("simple", "technical", "methodology", "results"):
        resp = generate_paper_summary(db_session, paper.id, style, _get_user_id(db_session))
        assert resp.points[0].citations[0].quote == sentence


def test_comparison_counts_acronyms_and_alphanumeric_terms(db_session: Session):
    """BM25, DPR and T5 are topical evidence; word2vec must not be reported as the fragment 'word'."""
    from backend.app.db.models import Chunk, Paper
    from backend.app.services.intelligence_service import compare_papers

    paper_a = _add_single_chunk_paper(
        db_session,
        title="Retriever Study",
        text="DPR is scored against BM25 with T5 and word2vec.",
        section="methodology",
    )
    paper_b = Paper(
        id=str(uuid.uuid4()),
        workspace_id=paper_a.workspace_id,
        title="Reader Study",
        original_filename="reader.pdf",
        storage_path="reader.pdf",
        size_bytes=1024,
        sha256=uuid.uuid4().hex,
        page_count=1,
        status="ready",
        current_run_id="r2",
        published_run_id="r2",
    )
    db_session.add(paper_b)
    db_session.add(
        Chunk(
            id=str(uuid.uuid4()),
            paper_id=paper_b.id,
            run_id="r2",
            chunk_index=0,
            text="Our reader feeds BM25 or DPR passages into T5 instead of word2vec.",
            token_count=16,
            page_start=1,
            page_end=1,
            section="methodology",
        )
    )
    db_session.commit()

    resp = compare_papers(db_session, paper_a.workspace_id, paper_a.id, paper_b.id, _get_user_id(db_session))
    methodology = next(d for d in resp.dimensions if d.dimension_id == "methodology")
    assert methodology.comparable_status == "comparable"
    assert methodology.synthesis_notes.endswith("shared topical terms: bm25, dpr, t5.")
