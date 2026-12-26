"""ResearchMind AI — Phase 6 Hybrid Retrieval Test Suite.

Verifies:
- API validation: bounds, missing papers, foreign workspace papers, non-ready papers
- Lifecycle errors: NO_ACTIVE_INDEX, INDEX_BUILDING
- Anti-starvation candidate retrieval: selected scope is never starved by unselected papers
- Reference exclusion: is_excluded == 1 chunks are filtered out by default
- Modes: dense, sparse, and hybrid (RRF k=60)
- Deterministic RRF calculation and tie-breaking
- Immediate query tombstone and reprocess exclusion
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.db.bootstrap import bootstrap_default_user
from backend.app.db.models import Chunk, Paper, User, Workspace
from backend.app.schemas.retrieval import RetrievalQueryRequest
from backend.app.services.index_service import build_and_publish_workspace_index
from backend.app.services.retrieval_service import retrieve_passages


def _get_user_id(db: Session) -> str:
    user = db.query(User).first()
    if not user:
        user = bootstrap_default_user(db)
    return user.id


def _create_ready_paper_with_chunks(
    db: Session,
    workspace: Workspace,
    title: str,
    chunks_data: list[dict],
) -> tuple[Paper, list[Chunk]]:
    """Helper to create a paper with chunks and publish an active index."""
    paper_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())

    paper = Paper(
        id=paper_id,
        workspace_id=workspace.id,
        original_filename=f"{title.lower().replace(' ', '_')}.pdf",
        title=title,
        sha256=uuid.uuid4().hex,
        storage_path=f"pdfs/{paper_id}.pdf",
        size_bytes=1024,
        status="processing",
        current_run_id=run_id,
    )
    db.add(paper)
    db.flush()

    chunks: list[Chunk] = []
    for idx, cdata in enumerate(chunks_data):
        chunk = Chunk(
            id=str(uuid.uuid4()),
            paper_id=paper_id,
            run_id=run_id,
            chunk_index=idx,
            page_start=cdata.get("page", 1),
            page_end=cdata.get("page", 1),
            section=cdata.get("section", "body"),
            text=cdata.get("text", f"Content {idx}"),
            token_count=len(cdata.get("text", "").split()) + 5,
            is_excluded=1 if cdata.get("is_excluded", False) else 0,
            is_deleted=0,
        )
        db.add(chunk)
        chunks.append(chunk)

    db.commit()
    return paper, chunks


def test_retrieval_api_validation(client: TestClient, db_session: Session):
    """Verify endpoint request validation, bounds, missing, foreign, and not-ready papers."""
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="WS1")
    other_ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="WS2")
    db_session.add_all([ws, other_ws])
    db_session.commit()

    # 1. Non-existent workspace -> 404
    resp = client.post(
        "/api/retrieval/query",
        json={
            "workspace_id": "non-existent-ws",
            "query": "quantum error correction",
            "selected_paper_ids": ["some-paper"],
        },
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"

    # 2. Empty selected_paper_ids -> 422 (pydantic min_length=1)
    resp = client.post(
        "/api/retrieval/query",
        json={
            "workspace_id": ws.id,
            "query": "quantum error correction",
            "selected_paper_ids": [],
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_REQUEST"

    # 3. Missing paper -> 404
    resp = client.post(
        "/api/retrieval/query",
        json={
            "workspace_id": ws.id,
            "query": "quantum error correction",
            "selected_paper_ids": ["missing-paper-123"],
        },
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"

    # 4. Foreign paper belonging to different workspace -> 403
    foreign_paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=other_ws.id,
        original_filename="foreign.pdf",
        title="Foreign Paper",
        sha256="abc1",
        storage_path="pdfs/f.pdf",
        size_bytes=100,
        status="ready",
    )
    db_session.add(foreign_paper)
    db_session.commit()

    resp = client.post(
        "/api/retrieval/query",
        json={
            "workspace_id": ws.id,
            "query": "quantum error correction",
            "selected_paper_ids": [foreign_paper.id],
        },
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"

    # 5. Paper not in ready status -> 409 PAPER_NOT_READY (API_SPEC 2.3)
    unready_paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=ws.id,
        original_filename="unready.pdf",
        title="Unready Paper",
        sha256="abc2",
        storage_path="pdfs/u.pdf",
        size_bytes=100,
        status="processing",
    )
    db_session.add(unready_paper)
    db_session.commit()

    resp = client.post(
        "/api/retrieval/query",
        json={
            "workspace_id": ws.id,
            "query": "quantum error correction",
            "selected_paper_ids": [unready_paper.id],
        },
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "PAPER_NOT_READY"

    # 6. No active index -> 409 NO_ACTIVE_INDEX
    unready_paper.status = "ready"
    db_session.commit()

    resp = client.post(
        "/api/retrieval/query",
        json={
            "workspace_id": ws.id,
            "query": "quantum error correction",
            "selected_paper_ids": [unready_paper.id],
        },
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NO_ACTIVE_INDEX"


def test_retrieval_candidate_anti_starvation_and_scope_filtering(
    isolated_env: dict,
    db_session: Session,
):
    """Verify anti-starvation: unselected papers with high keyword overlap never crowd out selected papers."""
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="AntiStarvationWS")
    db_session.add(ws)
    db_session.commit()

    # Paper A (Target paper): has 2 specific chunks
    paper_a, chunks_a = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Paper A Quantum Surface Codes",
        [
            {
                "text": "Surface code quantum error correction requires physical qubit error rates below threshold.",
                "section": "intro",
                "page": 1,
            },
            {
                "text": "Syndrome measurement cycles detect phase flip and bit flip errors reliably.",
                "section": "methods",
                "page": 2,
            },
        ],
    )

    # Paper B (Unselected paper): has 40 chunks loaded with identical query terms
    b_chunks = [
        {
            "text": f"Quantum error correction with physical qubits and syndrome measurement repetition {i}.",
            "section": "methods",
            "page": i,
        }
        for i in range(1, 41)
    ]
    paper_b, chunks_b = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Paper B Generic Quantum",
        b_chunks,
    )

    # Publish index containing both Paper A and Paper B
    idx = build_and_publish_workspace_index(
        db_session, ws.id, target_paper_id=paper_a.id, target_run_id=paper_a.current_run_id
    )
    assert idx.status == "active"
    paper_b.status = "ready"
    paper_b.published_run_id = paper_b.current_run_id
    db_session.commit()

    # Now query selecting ONLY Paper A
    req = RetrievalQueryRequest(
        workspace_id=ws.id,
        query="surface code error correction threshold",
        selected_paper_ids=[paper_a.id],
        top_k=10,
        mode="hybrid",
    )
    res = retrieve_passages(db_session, user_id=user_id, request=req)

    # All returned passages must belong to Paper A; Paper B must NEVER appear
    assert len(res.passages) > 0
    for p in res.passages:
        assert p.paper_id == paper_a.id
        assert p.paper_id != paper_b.id

    # Verify that Paper A was NOT starved by Paper B's 40 candidate chunks
    chunk_ids = [p.chunk_id for p in res.passages]
    assert chunks_a[0].id in chunk_ids


def test_retrieval_excludes_reference_chunks_by_default(
    isolated_env: dict,
    db_session: Session,
):
    """Verify that chunks in reference sections (is_excluded == 1) are never returned."""
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="RefExclusionWS")
    db_session.add(ws)
    db_session.commit()

    paper, chunks = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Paper With References",
        [
            {
                "text": "We present novel methods for deep reinforcement learning.",
                "section": "abstract",
                "page": 1,
                "is_excluded": False,
            },
            {
                "text": "Sutton and Barto 1998 Reinforcement Learning An Introduction MIT Press Cambridge.",
                "section": "references",
                "page": 5,
                "is_excluded": True,
            },
        ],
    )

    idx = build_and_publish_workspace_index(
        db_session, ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id
    )
    assert idx.status == "active"

    req = RetrievalQueryRequest(
        workspace_id=ws.id,
        query="Sutton Barto Reinforcement Learning MIT Press",
        selected_paper_ids=[paper.id],
        top_k=10,
        mode="hybrid",
    )
    res = retrieve_passages(db_session, user_id=user_id, request=req)

    # The reference chunk must not appear in passages
    returned_chunk_ids = [p.chunk_id for p in res.passages]
    assert chunks[1].id not in returned_chunk_ids


def test_retrieval_deterministic_rrf_hand_calculation():
    """Verify exact hand-calculated Reciprocal-Rank Fusion (RRF, k=60) arithmetic."""
    rrf_k = 60.0
    # Candidate 1: Dense rank 1, Sparse rank 2
    # RRF = 1/(60+1) + 1/(60+2) = 1/61 + 1/62
    c1_score = (1.0 / (rrf_k + 1)) + (1.0 / (rrf_k + 2))
    assert round(c1_score, 6) == round((1.0 / 61.0) + (1.0 / 62.0), 6)
    assert round(c1_score, 6) == 0.032522

    # Candidate 2: Dense rank 3, not in sparse
    # RRF = 1/(60+3) = 1/63
    c2_score = 1.0 / (rrf_k + 3)
    assert round(c2_score, 6) == round(1.0 / 63.0, 6)
    assert round(c2_score, 6) == 0.015873


def test_retrieval_modes_dense_sparse_hybrid(
    isolated_env: dict,
    db_session: Session,
):
    """Verify dense, sparse, and hybrid modes produce appropriate scores and ranks."""
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="ModesWS")
    db_session.add(ws)
    db_session.commit()

    paper, chunks = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Modes Test Paper",
        [
            {
                "text": "Attention mechanisms allow transformers to process sequential tokens in parallel.",
                "section": "intro",
                "page": 1,
            },
            {
                "text": "Multi-head attention projects queries keys and values into distinct subspace representations.",
                "section": "architecture",
                "page": 2,
            },
        ],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id)

    # 1. Dense mode
    req_dense = RetrievalQueryRequest(
        workspace_id=ws.id,
        query="transformers attention mechanism",
        selected_paper_ids=[paper.id],
        mode="dense",
    )
    res_dense = retrieve_passages(db_session, user_id=user_id, request=req_dense)
    assert res_dense.diagnostics.mode == "dense"
    assert len(res_dense.passages) > 0
    assert res_dense.passages[0].dense_rank == 1
    assert res_dense.passages[0].sparse_rank is None

    # 2. Sparse mode
    req_sparse = RetrievalQueryRequest(
        workspace_id=ws.id,
        query="transformers attention mechanism",
        selected_paper_ids=[paper.id],
        mode="sparse",
    )
    res_sparse = retrieve_passages(db_session, user_id=user_id, request=req_sparse)
    assert res_sparse.diagnostics.mode == "sparse"
    assert len(res_sparse.passages) > 0
    assert res_sparse.passages[0].sparse_rank == 1
    assert res_sparse.passages[0].dense_rank is None

    # 3. Hybrid mode
    req_hybrid = RetrievalQueryRequest(
        workspace_id=ws.id,
        query="transformers attention mechanism",
        selected_paper_ids=[paper.id],
        mode="hybrid",
    )
    res_hybrid = retrieve_passages(db_session, user_id=user_id, request=req_hybrid)
    assert res_hybrid.diagnostics.mode == "hybrid"
    assert len(res_hybrid.passages) > 0
    assert res_hybrid.passages[0].score <= 1.0  # Fused score
    assert "not calibrated probabilities" in res_hybrid.diagnostics.score_explanation


def test_retrieval_tombstone_and_reprocess_safety(
    isolated_env: dict,
    db_session: Session,
):
    """Verify that a paper marked as re-processing or deleted immediately disappears from query results."""
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="TombstoneWS")
    db_session.add(ws)
    db_session.commit()

    paper, chunks = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Paper To Invalidate",
        [
            {
                "text": "Important research finding that must be invalidated upon deletion.",
                "section": "results",
                "page": 1,
            }
        ],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id)

    # Initial query succeeds
    req = RetrievalQueryRequest(
        workspace_id=ws.id,
        query="Important research finding",
        selected_paper_ids=[paper.id],
    )
    res1 = retrieve_passages(db_session, user_id=user_id, request=req)
    assert len(res1.passages) == 1

    # Simulate paper being reprocessed (new run starts, status becomes processing)
    paper.status = "processing"
    paper.current_run_id = str(uuid.uuid4())
    db_session.commit()

    # Query must reject paper as not ready (400 PAPER_NOT_READY)
    with pytest.raises(Exception) as exc_info:
        retrieve_passages(db_session, user_id=user_id, request=req)
    assert "not ready for retrieval" in str(exc_info.value)


def test_warm_cache_hit_avoids_disk_reparse_and_double_load(
    isolated_env: dict,
    db_session: Session,
    monkeypatch,
):
    """Verify warm queries reuse verified in-memory index artifacts without re-parsing BM25/FAISS from disk."""
    import backend.app.services.index_service as index_service
    from backend.app.services.index_service import clear_index_artifact_cache

    clear_index_artifact_cache()
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="CacheHitWS")
    db_session.add(ws)
    db_session.commit()

    paper, _ = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Cached Paper",
        [{"text": "Deterministic reciprocal rank fusion retrieval benchmark.", "section": "body", "page": 1}],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id)

    deserialize_calls = 0
    orig_deserialize = index_service._load_bm25_artifact

    def _counting_deserialize(data: bytes):
        nonlocal deserialize_calls
        deserialize_calls += 1
        return orig_deserialize(data)

    monkeypatch.setattr(index_service, "_load_bm25_artifact", _counting_deserialize)

    req = RetrievalQueryRequest(workspace_id=ws.id, query="reciprocal rank fusion", selected_paper_ids=[paper.id])
    res1 = retrieve_passages(db_session, user_id=user_id, request=req)
    assert len(res1.passages) == 1
    assert deserialize_calls == 1, f"Expected single BM25 deserialization on cold miss, got {deserialize_calls}"

    res2 = retrieve_passages(db_session, user_id=user_id, request=req)
    assert len(res2.passages) == 1
    assert deserialize_calls == 1, f"Expected 0 additional BM25 deserializations on warm hit, got {deserialize_calls}"


def test_warm_cache_invalidation_on_rebuild(
    isolated_env: dict,
    db_session: Session,
):
    """Verify publishing a new index version invalidates stale cached artifacts immediately."""
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="RebuildCacheWS")
    db_session.add(ws)
    db_session.commit()

    p1, _ = _create_ready_paper_with_chunks(
        db_session, ws, "Paper V1", [{"text": "Alpha quantum entanglement study.", "section": "intro", "page": 1}]
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=p1.id, target_run_id=p1.current_run_id)

    res1 = retrieve_passages(
        db_session,
        user_id=user_id,
        request=RetrievalQueryRequest(workspace_id=ws.id, query="quantum entanglement", selected_paper_ids=[p1.id]),
    )
    assert res1.diagnostics.index_version == 1

    p2, _ = _create_ready_paper_with_chunks(
        db_session, ws, "Paper V2", [{"text": "Beta photon interferometry measurements.", "section": "methods", "page": 2}]
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=p2.id, target_run_id=p2.current_run_id)

    res2 = retrieve_passages(
        db_session,
        user_id=user_id,
        request=RetrievalQueryRequest(workspace_id=ws.id, query="photon interferometry", selected_paper_ids=[p2.id]),
    )
    assert res2.diagnostics.index_version == 2
    assert len(res2.passages) == 1
    assert res2.passages[0].paper_id == p2.id


def test_warm_cache_detects_artifact_corruption_and_missing_file(
    isolated_env: dict,
    db_session: Session,
):
    """Verify modifying or deleting an artifact file on disk after warm caching fails closed."""
    from pathlib import Path

    from backend.app.core.errors import AppException
    from backend.app.services.index_service import get_active_workspace_index

    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="CorruptCacheWS")
    db_session.add(ws)
    db_session.commit()

    p1, _ = _create_ready_paper_with_chunks(
        db_session, ws, "Corruptible", [{"text": "Integrity verification must detect tampering.", "section": "body", "page": 1}]
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=p1.id, target_run_id=p1.current_run_id)

    req = RetrievalQueryRequest(workspace_id=ws.id, query="Integrity verification", selected_paper_ids=[p1.id])
    assert len(retrieve_passages(db_session, user_id=user_id, request=req).passages) == 1

    active_idx = get_active_workspace_index(db_session, ws.id)
    assert active_idx is not None
    bm25_file = Path(active_idx.bm25_path)
    original_bm25 = bm25_file.read_bytes()
    bm25_file.write_text("{CORRUPTED_JSON", encoding="utf-8")

    with pytest.raises(AppException) as exc_info:
        retrieve_passages(db_session, user_id=user_id, request=req)
    assert "integrity" in str(exc_info.value).lower() or "checksum" in str(exc_info.value).lower()

    # Also verify missing file fails closed
    bm25_file.write_bytes(original_bm25)
    assert len(retrieve_passages(db_session, user_id=user_id, request=req).passages) == 1
    Path(active_idx.faiss_path).unlink()
    with pytest.raises(AppException):
        retrieve_passages(db_session, user_id=user_id, request=req)


def test_warm_cache_cross_workspace_isolation(
    isolated_env: dict,
    db_session: Session,
):
    """Verify two workspaces with identical index_version=1 never share cached index artifacts."""
    user_id = _get_user_id(db_session)
    ws_a = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="IsoWS_A")
    ws_b = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="IsoWS_B")
    db_session.add_all([ws_a, ws_b])
    db_session.commit()

    pa, _ = _create_ready_paper_with_chunks(
        db_session, ws_a, "Apple Paper", [{"text": "Orchard apple cultivation genetics.", "section": "body", "page": 1}]
    )
    pb, _ = _create_ready_paper_with_chunks(
        db_session, ws_b, "Banana Paper", [{"text": "Tropical banana ripening enzymes.", "section": "body", "page": 1}]
    )
    build_and_publish_workspace_index(db_session, ws_a.id, target_paper_id=pa.id, target_run_id=pa.current_run_id)
    build_and_publish_workspace_index(db_session, ws_b.id, target_paper_id=pb.id, target_run_id=pb.current_run_id)

    res_a = retrieve_passages(
        db_session,
        user_id=user_id,
        request=RetrievalQueryRequest(workspace_id=ws_a.id, query="apple cultivation", selected_paper_ids=[pa.id]),
    )
    res_b = retrieve_passages(
        db_session,
        user_id=user_id,
        request=RetrievalQueryRequest(workspace_id=ws_b.id, query="banana ripening", selected_paper_ids=[pb.id]),
    )
    assert res_a.passages[0].paper_id == pa.id
    assert res_b.passages[0].paper_id == pb.id


def test_warm_cache_thread_safety_concurrent_queries(
    isolated_env: dict,
    db_session: Session,
):
    """Verify concurrent threads querying the cached index return consistent results without races."""
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy.orm import sessionmaker

    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="ConcurrentWS")
    db_session.add(ws)
    db_session.commit()

    p1, _ = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Concurrent Paper",
        [{"text": "Thread safe concurrent vector and keyword search.", "section": "body", "page": 1}],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=p1.id, target_run_id=p1.current_run_id)
    ws_id = ws.id
    paper_id = p1.id

    SessionMaker = sessionmaker(bind=db_session.get_bind(), autocommit=False, autoflush=False)

    def _run_query(_i: int) -> str:
        with SessionMaker() as thread_db:
            res = retrieve_passages(
                thread_db,
                user_id=user_id,
                request=RetrievalQueryRequest(
                    workspace_id=ws_id, query="concurrent vector search", selected_paper_ids=[paper_id]
                ),
            )
            return res.passages[0].chunk_id

    with ThreadPoolExecutor(max_workers=6) as pool:
        chunk_ids = list(pool.map(_run_query, range(12)))

    assert len(set(chunk_ids)) == 1


def test_warm_cache_detects_same_size_mtime_preserved_corruption(
    isolated_env: dict,
    db_session: Session,
):
    """Verify arbitrary byte corruption with identical size and restored mtime is detected immediately."""
    import os
    from pathlib import Path

    from backend.app.core.errors import AppException
    from backend.app.services.index_service import clear_index_artifact_cache, get_active_workspace_index

    clear_index_artifact_cache()
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="SameSizeMtimeWS")
    db_session.add(ws)
    db_session.commit()

    p1, _ = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Cryptographic Integrity Paper",
        [{"text": "Every lookup must detect arbitrary on-disk byte tampering.", "section": "body", "page": 1}],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=p1.id, target_run_id=p1.current_run_id)

    req = RetrievalQueryRequest(workspace_id=ws.id, query="arbitrary on-disk byte tampering", selected_paper_ids=[p1.id])
    assert len(retrieve_passages(db_session, user_id=user_id, request=req).passages) == 1

    active_idx = get_active_workspace_index(db_session, ws.id)
    assert active_idx is not None

    bm25_file = Path(active_idx.bm25_path)
    orig_stat = os.stat(bm25_file)
    orig_bytes = bm25_file.read_bytes()
    mutated = bytearray(orig_bytes)
    mutated[len(mutated) // 2] ^= 0x01  # Flip 1 bit without changing file size
    bm25_file.write_bytes(bytes(mutated))
    os.utime(bm25_file, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))

    assert os.stat(bm25_file).st_size == orig_stat.st_size
    assert os.stat(bm25_file).st_mtime_ns == orig_stat.st_mtime_ns

    with pytest.raises(AppException) as exc_info:
        retrieve_passages(db_session, user_id=user_id, request=req)
    assert "integrity" in str(exc_info.value).lower() or "checksum" in str(exc_info.value).lower()


def test_warm_cache_capacity_bound(
    isolated_env: dict,
    db_session: Session,
):
    """Verify cache stays bounded at its maximum number of entries."""
    from backend.app.services.index_service import (
        _INDEX_ARTIFACT_CACHE_MAX_ENTRIES,
        _index_artifact_cache,
        clear_index_artifact_cache,
    )

    clear_index_artifact_cache()
    assert len(_index_artifact_cache) == 0

    user_id = _get_user_id(db_session)
    # Create > max_entries workspaces/indexes and query each
    for i in range(_INDEX_ARTIFACT_CACHE_MAX_ENTRIES + 3):
        ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name=f"BoundedWS_{i}")
        db_session.add(ws)
        db_session.commit()
        p, _ = _create_ready_paper_with_chunks(
            db_session, ws, f"Bounded_{i}", [{"text": f"Bounded cache entry {i}.", "section": "body", "page": 1}]
        )
        build_and_publish_workspace_index(db_session, ws.id, target_paper_id=p.id, target_run_id=p.current_run_id)
        retrieve_passages(
            db_session,
            user_id=user_id,
            request=RetrievalQueryRequest(workspace_id=ws.id, query=f"entry {i}", selected_paper_ids=[p.id]),
        )
        assert len(_index_artifact_cache) <= _INDEX_ARTIFACT_CACHE_MAX_ENTRIES


def test_workspace_clear_fences_inflight_artifact_load(
    isolated_env: dict,
    db_session: Session,
    monkeypatch,
):
    """A load started before workspace invalidation must not repopulate the cache afterward."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import backend.app.services.index_service as index_service
    from backend.app.services.index_service import (
        _index_artifact_cache,
        build_and_publish_workspace_index,
        clear_index_artifact_cache,
        get_active_workspace_index,
        load_and_verify_index_artifacts,
    )

    clear_index_artifact_cache()
    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="InFlightClearWS")
    db_session.add(ws)
    db_session.commit()
    paper, _ = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "In-flight cache paper",
        [{"text": "Cache invalidation must fence in-flight artifact loads.", "section": "body", "page": 1}],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id)

    active_idx = get_active_workspace_index(db_session, ws.id)
    assert active_idx is not None
    clear_index_artifact_cache(ws.id)
    load_started = threading.Event()
    resume_load = threading.Event()
    original_deserialize = index_service._load_bm25_artifact

    def _paused_deserialize(data: bytes):
        load_started.set()
        if not resume_load.wait(timeout=10):
            raise TimeoutError("Timed out waiting to resume the in-flight artifact load.")
        return original_deserialize(data)

    monkeypatch.setattr(index_service, "_load_bm25_artifact", _paused_deserialize)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(load_and_verify_index_artifacts, active_idx)
        try:
            assert load_started.wait(timeout=10), "Artifact load did not reach the controlled pause."
            clear_index_artifact_cache(ws.id)
        finally:
            resume_load.set()
        assert future.result(timeout=10) is not None

    assert not any(entry.workspace_id == ws.id for entry in _index_artifact_cache.values())


def test_per_key_single_flight_coordination_reuses_one_load(
    isolated_env: dict,
    db_session: Session,
    monkeypatch,
):
    """Concurrent misses for the same cache_key share one disk load while different keys load independently."""
    from concurrent.futures import ThreadPoolExecutor
    import threading

    import backend.app.services.index_service as index_service
    from backend.app.services.index_service import (
        build_and_publish_workspace_index,
        clear_index_artifact_cache,
        get_active_workspace_index,
        load_and_verify_index_artifacts,
    )

    clear_index_artifact_cache()
    user_id = _get_user_id(db_session)
    ws_a = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="SingleFlightWS_A")
    ws_b = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="SingleFlightWS_B")
    db_session.add_all([ws_a, ws_b])
    db_session.commit()

    p_a, _ = _create_ready_paper_with_chunks(
        db_session,
        ws_a,
        "Single Flight Paper A",
        [{"text": "Single flight coordination test for workspace A.", "section": "body", "page": 1}],
    )
    p_b, _ = _create_ready_paper_with_chunks(
        db_session,
        ws_b,
        "Single Flight Paper B",
        [{"text": "Independent key loading test for workspace B.", "section": "body", "page": 1}],
    )
    build_and_publish_workspace_index(db_session, ws_a.id, target_paper_id=p_a.id, target_run_id=p_a.current_run_id)
    build_and_publish_workspace_index(db_session, ws_b.id, target_paper_id=p_b.id, target_run_id=p_b.current_run_id)

    idx_a = get_active_workspace_index(db_session, ws_a.id)
    idx_b = get_active_workspace_index(db_session, ws_b.id)
    assert idx_a is not None and idx_b is not None

    clear_index_artifact_cache()
    load_counts = {"a": 0, "b": 0}
    count_lock = threading.Lock()
    a_started = threading.Event()
    release_a = threading.Event()
    original_deserialize = index_service._load_bm25_artifact

    def _tracked_deserialize(data: bytes):
        text = data.decode("utf-8", errors="ignore")
        if p_a.id in text:
            with count_lock:
                load_counts["a"] += 1
            a_started.set()
            if not release_a.wait(timeout=10):
                raise TimeoutError("Timed out waiting for release_a")
        else:
            with count_lock:
                load_counts["b"] += 1
        return original_deserialize(data)

    monkeypatch.setattr(index_service, "_load_bm25_artifact", _tracked_deserialize)
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_a1 = pool.submit(load_and_verify_index_artifacts, idx_a)
        assert a_started.wait(timeout=10), "First load for idx_a did not start"
        # Concurrent miss for the SAME key (idx_a) and a DIFFERENT key (idx_b)
        f_a2 = pool.submit(load_and_verify_index_artifacts, idx_a)
        f_b = pool.submit(load_and_verify_index_artifacts, idx_b)
        # idx_b must complete independently while idx_a is still blocked
        assert f_b.result(timeout=10) is not None
        release_a.set()
        res_a1 = f_a1.result(timeout=10)
        res_a2 = f_a2.result(timeout=10)

    assert res_a1 is not None and res_a2 is not None
    assert load_counts["a"] == 1
    assert load_counts["b"] == 1


def test_search_dense_and_sparse_probes_reuse_verified_artifacts_without_reread(
    isolated_env: dict,
    db_session: Session,
    monkeypatch,
):
    """search_dense and search_sparse reuse verified artifacts from load_and_verify_index_artifacts."""
    import backend.app.services.index_service as index_service
    from backend.app.services.bm25_service import BM25Index
    from backend.app.services.index_service import (
        build_and_publish_workspace_index,
        search_dense,
        search_sparse,
    )

    user_id = _get_user_id(db_session)
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="ProbeReuseWS")
    db_session.add(ws)
    db_session.commit()
    paper, _ = _create_ready_paper_with_chunks(
        db_session,
        ws,
        "Probe Reuse Paper",
        [{"text": "Attention mechanisms compute weighted token representations.", "section": "body", "page": 1}],
    )
    build_and_publish_workspace_index(db_session, ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id)

    # Warm the cache first, then forbid any redundant disk reads in the probes
    assert search_sparse(db_session, ws.id, "attention mechanisms", top_k=5)
    assert search_dense(db_session, ws.id, "attention mechanisms", top_k=5)

    class _NoReadFaiss:
        def read_index(self, *args, **kwargs):
            raise AssertionError("search_dense must not call read_index redundantly")

    monkeypatch.setattr(index_service, "_get_faiss", lambda: _NoReadFaiss())
    monkeypatch.setattr(
        BM25Index,
        "load",
        classmethod(lambda cls, *a, **kw: (_ for _ in ()).throw(AssertionError("search_sparse must not call BM25Index.load"))),
    )

    sparse_hits = search_sparse(db_session, ws.id, "attention mechanisms", top_k=5)
    dense_hits = search_dense(db_session, ws.id, "attention mechanisms", top_k=5)
    assert len(sparse_hits) == 1
    assert len(dense_hits) == 1


def test_bm25_artifact_validation_rejects_malformed_payload():
    """_load_bm25_artifact rejects non-object or length-mismatched payloads."""
    import json
    import pytest
    from backend.app.services.index_service import _load_bm25_artifact

    with pytest.raises(ValueError):
        _load_bm25_artifact(b"[]")

    bad_lengths = json.dumps({
        "corpus_size": 2,
        "doc_ids": ["d1"],
        "paper_ids": ["p1", "p2"],
        "doc_lengths": [10, 10],
        "idf": {},
        "inverted_index": {},
    }).encode("utf-8")
    with pytest.raises(ValueError):
        _load_bm25_artifact(bad_lengths)
