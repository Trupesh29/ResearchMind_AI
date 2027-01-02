import base64
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.errors import AppException, ErrorCode
from backend.app.db.models import EmbeddingIndex, Paper, Report, Workspace
from backend.app.schemas.workspace import WorkspaceCreate, WorkspaceUpdate
from backend.app.services import quarantine_service

logger = logging.getLogger("researchmind.workspace_service")


def encode_cursor(created_at: str, item_id: str) -> str:
    token = f"{created_at}|{item_id}"
    return base64.urlsafe_b64encode(token.encode("utf-8")).decode("utf-8")


def decode_cursor(cursor_str: str) -> tuple[str, str]:
    try:
        decoded = base64.urlsafe_b64decode(cursor_str.encode("utf-8")).decode("utf-8")
        created_at, item_id = decoded.split("|", 1)
        return created_at, item_id
    except Exception as exc:
        raise AppException(
            code=ErrorCode.INVALID_REQUEST,
            message="Invalid pagination cursor format.",
            status_code=400,
        ) from exc


def get_workspace_or_404(db: Session, user_id: str, workspace_id: str) -> Workspace:
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id, Workspace.user_id == user_id).first()
    if not workspace:
        raise AppException(
            code=ErrorCode.NOT_FOUND,
            message="Workspace not found or access denied.",
            status_code=404,
            details={"workspace_id": workspace_id},
        )
    return workspace


def create_workspace(db: Session, user_id: str, data: WorkspaceCreate) -> Workspace:
    # Check duplicate name
    existing = db.query(Workspace).filter(Workspace.user_id == user_id, Workspace.name == data.name).first()
    if existing:
        raise AppException(
            code=ErrorCode.NAME_CONFLICT,
            message=f"A workspace named '{data.name}' already exists.",
            status_code=409,
            details={"name": data.name},
        )

    workspace = Workspace(
        user_id=user_id,
        name=data.name,
        description=data.description,
    )
    try:
        db.add(workspace)
        db.commit()
        db.refresh(workspace)
        return workspace
    except IntegrityError as exc:
        db.rollback()
        raise AppException(
            code=ErrorCode.NAME_CONFLICT,
            message=f"A workspace named '{data.name}' already exists.",
            status_code=409,
            details={"name": data.name},
        ) from exc


def list_workspaces(
    db: Session,
    user_id: str,
    limit: int = 25,
    cursor: str | None = None,
) -> tuple[list[dict[str, Any]], str | None, int]:
    limit = min(max(1, limit), 100)

    total_count = db.query(func.count(Workspace.id)).filter(Workspace.user_id == user_id).scalar() or 0

    # Aggregated counts query
    query = (
        db.query(
            Workspace,
            func.count(Paper.id).label("paper_count"),
            func.count(case((Paper.status == "ready", Paper.id))).label("ready_count"),
            func.count(case((Paper.status == "failed", Paper.id))).label("failed_count"),
        )
        .outerjoin(Paper, Paper.workspace_id == Workspace.id)
        .filter(Workspace.user_id == user_id)
        .group_by(Workspace.id)
        .order_by(Workspace.created_at.desc(), Workspace.id.desc())
    )

    if cursor:
        cur_created_at, cur_id = decode_cursor(cursor)
        query = query.filter(
            (Workspace.created_at < cur_created_at)
            | ((Workspace.created_at == cur_created_at) & (Workspace.id < cur_id))
        )

    rows = query.limit(limit + 1).all()

    items = []
    has_next = len(rows) > limit
    selected_rows = rows[:limit]

    for ws, paper_count, ready_count, failed_count in selected_rows:
        items.append(
            {
                "id": ws.id,
                "name": ws.name,
                "description": ws.description,
                "created_at": ws.created_at,
                "paper_count": paper_count,
                "ready_count": ready_count,
                "failed_count": failed_count,
            }
        )

    next_cursor = None
    if has_next and selected_rows:
        last_ws = selected_rows[-1][0]
        next_cursor = encode_cursor(last_ws.created_at, last_ws.id)

    return items, next_cursor, total_count


def get_workspace_detail(db: Session, user_id: str, workspace_id: str) -> dict[str, Any]:
    ws = get_workspace_or_404(db, user_id, workspace_id)

    counts = (
        db.query(
            func.count(Paper.id).label("paper_count"),
            func.count(case((Paper.status == "ready", Paper.id))).label("ready_count"),
            func.count(case((Paper.status == "failed", Paper.id))).label("failed_count"),
        )
        .filter(Paper.workspace_id == ws.id)
        .one()
    )
    active_index = (
        db.query(EmbeddingIndex)
        .filter(EmbeddingIndex.workspace_id == ws.id, EmbeddingIndex.status == "active")
        .first()
    )

    return {
        "id": ws.id,
        "name": ws.name,
        "description": ws.description,
        "created_at": ws.created_at,
        "paper_count": counts.paper_count,
        "ready_count": counts.ready_count,
        "failed_count": counts.failed_count,
        "active_index": (
            {"model_name": active_index.model_name, "version": active_index.version} if active_index else None
        ),
    }


def update_workspace(
    db: Session,
    user_id: str,
    workspace_id: str,
    data: WorkspaceUpdate,
) -> dict[str, Any]:
    ws = get_workspace_or_404(db, user_id, workspace_id)

    if data.name is not None and data.name != ws.name:
        conflict = (
            db.query(Workspace)
            .filter(
                Workspace.user_id == user_id,
                Workspace.name == data.name,
                Workspace.id != ws.id,
            )
            .first()
        )
        if conflict:
            raise AppException(
                code=ErrorCode.NAME_CONFLICT,
                message=f"A workspace named '{data.name}' already exists.",
                status_code=409,
                details={"name": data.name},
            )
        ws.name = data.name

    if data.description is not None:
        ws.description = data.description

    try:
        db.commit()
        db.refresh(ws)
    except IntegrityError as exc:
        db.rollback()
        raise AppException(
            code=ErrorCode.NAME_CONFLICT,
            message=f"A workspace named '{data.name}' already exists.",
            status_code=409,
            details={"name": data.name},
        ) from exc

    return get_workspace_detail(db, user_id, ws.id)


def delete_workspace(
    db: Session,
    user_id: str,
    workspace_id: str,
    data_dir: Path,
) -> None:
    ws = db.query(Workspace).filter(Workspace.id == workspace_id, Workspace.user_id == user_id).first()
    trash_dir = data_dir / "pdfs" / ".trash"
    if not ws:
        pending = quarantine_service.find_pending_purges_by_workspace(trash_dir, workspace_id, user_id=user_id)
        if pending:
            all_purged = all(quarantine_service.purge_quarantined_file(stg, meta) for stg, meta in pending)
            if all_purged:
                return
            raise AppException(
                code=ErrorCode.DATABASE_ERROR,
                message="Quarantined files purge failed during workspace deletion. Cleanup remains pending.",
                status_code=500,
                details={"workspace_id": workspace_id, "status": "pending_purge"},
            )
        raise AppException(
            code=ErrorCode.NOT_FOUND,
            message="Workspace not found.",
            status_code=404,
            details={"workspace_id": workspace_id},
        )

    # Collect backing files
    papers = db.query(Paper).filter(Paper.workspace_id == ws.id).all()
    paper_ids = [p.id for p in papers]
    report_ids = [row.id for row in db.query(Report.id).filter(Report.workspace_id == ws.id)]

    staged_entries: list[tuple[Path, Path, Path]] = []  # (original_path, staged_path, meta_path)
    handled_storage_paths: set[str] = set()
    handled_meta_paths: set[Path] = set()

    for p in papers:
        if not p.storage_path:
            continue

        # Check if another workspace references this storage_path
        other_ref = db.query(Paper).filter(Paper.workspace_id != ws.id, Paper.storage_path == p.storage_path).first()
        if other_ref:
            continue

        p_file = Path(p.storage_path)
        if p_file.exists():
            if p.storage_path in handled_storage_paths:
                continue
            handled_storage_paths.add(p.storage_path)
            try:
                staged_p, meta_p = quarantine_service.stage_file_for_deletion(
                    original_path=p_file,
                    entity_type="workspace",
                    paper_id=p.id,
                    workspace_id=ws.id,
                    user_id=user_id,
                )
                staged_entries.append((p_file, staged_p, meta_p))
            except OSError as exc:
                logger.error(f"Error staging file {p.storage_path} during workspace deletion: {exc}")
                for orig_p, stg_p, meta_p in staged_entries:
                    quarantine_service.restore_quarantined_file(stg_p, orig_p, meta_p)
                raise AppException(
                    code=ErrorCode.DATABASE_ERROR,
                    message="Failed to delete one or more backing files during workspace deletion. Workspace and papers preserved for retry.",
                    status_code=500,
                    details={"workspace_id": ws.id, "failed_paper_ids": [p.id]},
                ) from exc
        else:
            # File is not at storage_path; check if already in quarantine (e.g. prior rollback restoration failure)
            adopted = quarantine_service.find_adoptable_quarantine(
                trash_dir=trash_dir,
                paper_id=p.id,
                user_id=user_id,
            )
            if adopted:
                orig_p, stg_p, meta_p = adopted
                if meta_p not in handled_meta_paths:
                    handled_meta_paths.add(meta_p)
                    quarantine_service.update_ledger_ownership(
                        meta_path=meta_p,
                        user_id=user_id,
                        workspace_id=ws.id,
                    )
                    staged_entries.append((orig_p, stg_p, meta_p))

    # Delete workspace from DB (FK cascade removes paper records)
    try:
        db.delete(ws)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error(f"Database error committing deletion for workspace {ws.id}: {exc}")
        all_restored = True
        for orig_p, stg_p, meta_p in staged_entries:
            if not quarantine_service.restore_quarantined_file(stg_p, orig_p, meta_p):
                all_restored = False
        if all_restored:
            raise AppException(
                code=ErrorCode.DATABASE_ERROR,
                message="Database error during workspace deletion. Workspace and backing files preserved for retry.",
                status_code=500,
                details={"workspace_id": ws.id},
            ) from exc
        else:
            raise AppException(
                code=ErrorCode.DATABASE_ERROR,
                message="Database error during workspace deletion and failed to restore one or more backing files. Files quarantined for recovery.",
                status_code=500,
                details={"workspace_id": ws.id, "status": "quarantined_for_recovery"},
            ) from exc

    quarantine_service.remove_derived_files(
        data_dir, paper_ids=paper_ids, workspace_id=workspace_id, report_ids=report_ids
    )

    # Database commit succeeded: permanently unlink all quarantined files
    all_purged = True
    for _, stg_p, meta_p in staged_entries:
        quarantine_service.mark_committed_deletion(meta_p)
        if not quarantine_service.purge_quarantined_file(stg_p, meta_p, max_retries=3):
            all_purged = False

    if not all_purged:
        raise AppException(
            code=ErrorCode.DATABASE_ERROR,
            message="Workspace deleted from database, but one or more quarantined files failed to purge. Cleanup remains pending.",
            status_code=500,
            details={"workspace_id": ws.id, "status": "pending_purge"},
        )
