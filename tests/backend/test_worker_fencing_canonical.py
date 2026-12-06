"""Regression tests for canonical WorkerFencingViolation identity and handling across worker and services."""

from unittest.mock import patch

import backend.app.services.index_service
import worker.engine
from backend.app.db.models import Paper, ProcessingJob, utcnow_iso
from tests.backend.test_phase5_indexing import p5_env  # noqa: F401


def test_worker_and_index_service_fencing_exception_identity():
    """Prove that worker and index_service reference the exact same canonical exception class."""
    assert worker.engine.WorkerFencingViolation is backend.app.services.index_service.WorkerFencingViolation, (
        "WorkerFencingViolation classes differ between worker.engine and index_service"
    )


def test_indexing_stage_catches_index_service_fencing_violation_and_drops(p5_env):  # noqa: F811
    """Prove that when index_service raises WorkerFencingViolation, _handle_indexing_stage takes

    the fencing drop path, leaves paper in processing, job running with error_message None,
    accepts no new index publication, and cleanly stops the heartbeat thread.
    """
    factory = p5_env["factory"]
    db = factory()
    now = utcnow_iso()

    paper = Paper(
        workspace_id=p5_env["workspace_id"],
        original_filename="fencing_test.pdf",
        storage_path="fencing_test.pdf",
        sha256="0123456789abcdef",
        size_bytes=1024,
        status="processing",
        created_at=now,
        updated_at=now,
    )
    db.add(paper)
    db.flush()

    job = ProcessingJob(
        paper_id=paper.id,
        stage="indexing",
        status="running",
        claim_token="valid-token-123",
        worker_id="test-worker",
        created_at=now,
        claimed_at=now,
        heartbeat_at=now,
    )
    db.add(job)
    db.commit()
    paper_id = paper.id
    job_id = job.id
    db.close()

    worker_inst = worker.engine.WorkerEngine(worker_id="test-worker", lease_timeout_seconds=5)
    info = {
        "job_id": job_id,
        "paper_id": paper_id,
        "claim_token": "valid-token-123",
        "run_id": None,
        "storage_path": "fencing_test.pdf",
    }

    # Instrumented heartbeat spy that executes the real start, stop, and thread join
    class SpyLeaseHeartbeat(worker.engine.LeaseHeartbeat):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.stop_called = False

        def stop(self) -> bool:
            self.stop_called = True
            return super().stop()

    spy_heartbeats: list[SpyLeaseHeartbeat] = []

    def make_spy(*args, **kwargs):
        spy = SpyLeaseHeartbeat(*args, **kwargs)
        spy_heartbeats.append(spy)
        return spy

    # Simulate index_service raising canonical WorkerFencingViolation
    with (
        patch(
            "backend.app.services.index_service.build_and_publish_workspace_index",
            side_effect=backend.app.services.index_service.WorkerFencingViolation(
                "Token superseded by concurrent worker"
            ),
        ),
        patch("worker.engine.LeaseHeartbeat", side_effect=make_spy),
    ):
        # Must not escape: the exception is caught and handled inside _handle_indexing_stage
        worker_inst._handle_indexing_stage(info)

    # 1. Heartbeat stop and thread lifecycle assertions
    assert len(spy_heartbeats) == 1, "Exactly one heartbeat instance should have been initialized"
    hb = spy_heartbeats[0]
    assert hb.stop_called is True, "heartbeat.stop() must be called in finally block"
    assert hb._thread is not None, "Heartbeat thread must have been created"
    assert not hb._thread.is_alive(), "Heartbeat background thread must no longer be alive after method returns"

    # 2. Database assertions
    db_check = factory()
    try:
        updated_paper = db_check.query(Paper).filter(Paper.id == paper_id).first()
        updated_job = db_check.query(ProcessingJob).filter(ProcessingJob.id == job_id).first()

        # Paper status remains 'processing' (not marked failed)
        assert updated_paper.status == "processing", (
            f"Paper status should remain 'processing', got: {updated_paper.status}"
        )
        assert updated_paper.status != "failed", "Paper was incorrectly marked as failed"

        # Job status remains 'running' (not marked failed or generic error)
        assert updated_job.status == "running", f"Job status should remain 'running', got: {updated_job.status}"
        assert updated_job.error_message is None, (
            f"Job error_message should remain None, got: {updated_job.error_message}"
        )
        assert updated_job.status != "failed", "Job was incorrectly marked as failed"

        # No new index publication is accepted
        active_idx = backend.app.services.index_service.get_active_workspace_index(db_check, p5_env["workspace_id"])
        assert active_idx is None, "No new index publication should be accepted on fencing violation"
    finally:
        db_check.close()
