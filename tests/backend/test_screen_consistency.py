"""What the server reports must be enough for the screens to tell the truth."""

from backend.app.db.models import Paper


def _add_papers(db_session, workspace_id: str, statuses: list[str]) -> None:
    for index, status in enumerate(statuses):
        db_session.add(
            Paper(
                workspace_id=workspace_id,
                original_filename=f"paper{index}.pdf",
                storage_path=f"paper{index}.pdf",
                sha256=f"{index:064x}",
                size_bytes=1000,
                status=status,
            )
        )
    db_session.commit()


def test_workspace_counts_include_failed_papers(client, db_session):
    workspace_id = client.post("/api/workspaces", json={"name": "Counts"}).json()["id"]
    _add_papers(db_session, workspace_id, ["ready", "failed", "failed", "processing", "uploaded"])

    listed = next(w for w in client.get("/api/workspaces").json()["items"] if w["id"] == workspace_id)
    detail = client.get(f"/api/workspaces/{workspace_id}").json()
    for counts in (listed, detail):
        assert (counts["paper_count"], counts["ready_count"], counts["failed_count"]) == (5, 1, 2)


def test_offline_answer_mode_names_no_model(client):
    generator = client.get("/api/ready").json()["checks"]["generator"]
    assert generator["provider"] == "mock"
    assert generator["model"] is None
    assert generator["connectivity"] == "offline"
    assert "no AI model" in generator["message"]
