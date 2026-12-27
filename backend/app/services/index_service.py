"""ResearchMind AI — Workspace Vector & Keyword Index Lifecycle Service (Phase 5).

Manages immutable versioned workspace indexes containing matching FAISS and BM25 artifacts.
Features:
- Staged atomic directory creation with SHA-256 artifact checksum verification
- Coherent FAISS FlatIP + BM25 paired generation from identical eligible chunk manifests
- Exclusion of reference chunks (is_excluded == 1) from default index membership
- Database transactional pointer updates with active/retired version management
- Fail-closed validation: reloads and verifies both FAISS and BM25 before pointer switch
- Deletion and reprocessing safety with instant tombstone filtering and rebuild capability
- Internal dense and sparse search probes for verifying index correctness and provenance
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Generator

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.exceptions import (
    CrashBoundaryException,
    PublicationConflictError,
    PublicationOwnershipLostError,
    WorkerFencingViolation,
)
from backend.app.db.models import Chunk, EmbeddingIndex, IndexChunk, Paper, Workspace, utcnow_iso
from backend.app.services.bm25_service import BM25Index
from backend.app.services.embedding_service import (
    EMBEDDING_DIMENSION,
    EMBEDDING_MODEL_NAME,
    EMBEDDING_MODEL_REVISION,
    EMBEDDING_NORMALIZATION,
    embed_texts,
    get_embedding_model,
    load_generation_embeddings,
    save_generation_embeddings,
)

logger = logging.getLogger(__name__)


def _get_faiss() -> Any:
    try:
        import faiss

        return faiss
    except ImportError as exc:
        raise RuntimeError(
            "faiss-cpu is required for index operations. Install with: uv pip install -r backend/requirements-ml.txt"
        ) from exc


_WORKSPACE_PUBLICATION_LOCKS: dict[str, threading.Lock] = {}
_GLOBAL_LOCK_DICT_LOCK = threading.Lock()


def _get_process_thread_lock(workspace_id: str) -> threading.Lock:
    with _GLOBAL_LOCK_DICT_LOCK:
        if workspace_id not in _WORKSPACE_PUBLICATION_LOCKS:
            _WORKSPACE_PUBLICATION_LOCKS[workspace_id] = threading.Lock()
        return _WORKSPACE_PUBLICATION_LOCKS[workspace_id]


def _is_pid_alive(pid: int) -> bool:
    """Check if process with given PID is currently alive."""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


def _process_started_at(pid: int) -> float | None:
    """Return the start time (Unix seconds) of a running Windows process, or None when it is not known."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return None
        # FILETIME counts 100 ns ticks since 1601-01-01; Unix time starts 11644473600 seconds later
        return ((created.dwHighDateTime << 32) + created.dwLowDateTime) / 1e7 - 11644473600
    finally:
        kernel32.CloseHandle(handle)


def _is_slot_owner_alive(pid: int, recorded_start: float | None) -> bool:
    """A live process with another start time than the recorded one only reuses the dead owner's PID."""
    if not _is_pid_alive(pid):
        return False
    started_at = _process_started_at(pid)
    return recorded_start is None or started_at is None or started_at == recorded_start


def verify_publication_slot_ownership(
    workspace_id: str,
    ws_dir: Path,
    owner_token: str,
) -> bool:
    """Verify that the current publication slot is still actively held by owner_token."""
    lock_dir = ws_dir / ".publication_slot"
    meta_path = lock_dir / "slot_meta.json"
    if not lock_dir.exists() or not meta_path.exists():
        return False
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("owner_token") == owner_token
    except Exception as exc:
        logger.warning(f"Publication slot of workspace {workspace_id} could not be read: {type(exc).__name__}: {exc}")
        return False


def release_workspace_publication_slot(
    workspace_id: str,
    ws_dir: Path,
    owner_token: str,
    _pause_before_delete: Callable[[], None] | None = None,
) -> bool:
    """Safely release the publication slot ONLY if owner_token matches the current lock.

    Guards against TOCTOU interleaving: verifies token matches before unlinking metadata.
    Never uses recursive directory deletion (shutil.rmtree on lock_dir); only removes lock_dir via
    non-recursive rmdir() so a replacement owner's files or metadata can never be destroyed.
    Returns True only when the owned directory was actually released.
    """
    lock_dir = ws_dir / ".publication_slot"
    meta_path = lock_dir / "slot_meta.json"
    if not lock_dir.exists() or not meta_path.exists():
        return False

    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        current_token = data.get("owner_token")
        if current_token != owner_token:
            logger.warning(
                f"Publication slot owner token mismatch for {workspace_id}. "
                f"Lock owned by {current_token}, release attempted by {owner_token}. Skipping release."
            )
            return False

        if _pause_before_delete:
            _pause_before_delete()

        # Re-verify token immediately before unlinking to eliminate TOCTOU race:
        # If ownership transitioned while paused, abort immediately without unlinking or deleting!
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("owner_token") != owner_token:
                logger.warning(
                    f"Publication slot lost ownership before unlink for {workspace_id}. "
                    f"Lock owned by {data.get('owner_token')}, release attempted by {owner_token}. Aborting release."
                )
                return False
        except Exception:
            return False

        meta_path.unlink(missing_ok=True)

        # Remove lock_dir using non-recursive rmdir with a short retry for Windows handle settlement.
        released = False
        for _ in range(5):
            try:
                lock_dir.rmdir()
                released = True
                break
            except OSError:
                time.sleep(0.02)
        return released
    except Exception as exc:
        logger.warning(f"Error during publication slot release for {workspace_id}: {exc}")
        return False


@contextlib.contextmanager
def acquire_workspace_publication_slot(
    workspace_id: str,
    ws_dir: Path,
    owner_id: str,
    timeout: float = 30.0,
    poll_interval: float = 0.05,
    heartbeat_interval: float = 1.0,
    heartbeat_ttl: float = 10.0,
    _before_slot_rename_hook: Callable[[], None] | None = None,
    _bypass_thread_lock: bool = False,
) -> Generator[dict[str, Any], None, None]:
    """Acquire serialized publication slot for a workspace across threads and processes.

    Uses thread-level lock + candidate directory atomic promotion (.publication_slot_candidate_{token}
    -> .publication_slot) with owner metadata, continuous background heartbeat thread, and lease
    takeover fencing. Never exposes .publication_slot without complete owner metadata.
    """
    t_lock = _get_process_thread_lock(workspace_id)
    acquired_thread = True
    if not _bypass_thread_lock:
        acquired_thread = t_lock.acquire(timeout=timeout)
        if not acquired_thread:
            raise TimeoutError(f"Timed out waiting for publication thread lock for workspace {workspace_id}")

    ws_dir.mkdir(parents=True, exist_ok=True)
    lock_dir = ws_dir / ".publication_slot"
    meta_path = lock_dir / "slot_meta.json"
    start_time = time.time()
    acquired_fs = False
    owner_token = f"{os.getpid()}_{uuid.uuid4().hex}"
    candidate_dir = ws_dir / f".publication_slot_candidate_{owner_token}"
    candidate_meta = candidate_dir / "slot_meta.json"
    slot_info = {
        "owner_id": owner_id,
        "owner_token": owner_token,
        "workspace_id": workspace_id,
        "acquired_at": time.time(),
    }

    stop_heartbeat = threading.Event()
    hb_thread: threading.Thread | None = None

    def _heartbeat_loop():
        while not stop_heartbeat.wait(timeout=heartbeat_interval):
            try:
                if not meta_path.exists():
                    break
                with open(meta_path, "r", encoding="utf-8") as f:
                    cur = json.load(f)
                if cur.get("owner_token") != owner_token:
                    break
                cur["heartbeat_at"] = time.time()
                tmp_meta = meta_path.with_suffix(f".tmp_{uuid.uuid4().hex[:6]}")
                with open(tmp_meta, "w", encoding="utf-8") as f:
                    json.dump(cur, f)
                tmp_meta.replace(meta_path)
            except Exception:
                pass

    try:
        while time.time() - start_time < timeout:
            # 1. Candidate preparation: Never expose .publication_slot without complete metadata
            try:
                candidate_dir.mkdir(parents=True, exist_ok=True)
                meta_content = {
                    "owner_id": owner_id,
                    "owner_token": owner_token,
                    "pid": os.getpid(),
                    "pid_started_at": _process_started_at(os.getpid()),
                    "acquired_at": time.time(),
                    "heartbeat_at": time.time(),
                    "heartbeat_ttl": heartbeat_ttl,
                    "timeout": timeout,
                }
                with open(candidate_meta, "w", encoding="utf-8") as f:
                    json.dump(meta_content, f)
                    f.flush()
                    os.fsync(f.fileno())

                if _before_slot_rename_hook:
                    _before_slot_rename_hook()

                # Atomic directory rename attempt to claim the slot
                candidate_dir.rename(lock_dir)
                acquired_fs = True

                hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
                hb_thread.start()
                break
            except (FileExistsError, OSError):
                # lock_dir already exists or rename failed: clean up own candidate safely
                if candidate_meta.exists():
                    candidate_meta.unlink(missing_ok=True)
                try:
                    candidate_dir.rmdir()
                except Exception:
                    pass

                # Inspect existing lock_dir for staleness
                is_stale = False
                existing_token = None
                if meta_path.exists():
                    try:
                        with open(meta_path, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        existing_token = data.get("owner_token")
                        pid = data.get("pid")
                        hb = data.get("heartbeat_at", data.get("acquired_at", 0))
                        ttl = data.get("heartbeat_ttl", heartbeat_ttl)

                        # P5-F8 / P5-F11 Takeover Failsafe:
                        # 1. If PID is present and definitely alive, NEVER take over, even if heartbeat paused.
                        # 2. Defensible dead owner evidence: PID confirmed dead, or now used by a process
                        #    with a different start time, AND heartbeat exceeded TTL.
                        if pid and _is_slot_owner_alive(pid, data.get("pid_started_at")):
                            is_stale = False
                        elif pid and (time.time() - hb) > ttl:
                            is_stale = True
                        else:
                            is_stale = False
                    except (json.JSONDecodeError, PermissionError):
                        # Transient write or sharing conflict; fail closed
                        is_stale = False
                    except Exception:
                        is_stale = False
                else:
                    # Missing metadata file inside lock_dir.
                    # P5-F11: Do not immediately remove visible slot.
                    # Missing or corrupt ownership metadata must fail closed unless orphan status is defensibly established.
                    try:
                        dir_age = time.time() - lock_dir.stat().st_mtime
                        if dir_age > heartbeat_ttl:
                            is_stale = True
                    except Exception:
                        is_stale = False

                if is_stale:
                    stale_takeover_dir = ws_dir / f".publication_slot_stale_{uuid.uuid4().hex[:8]}"
                    try:
                        lock_dir.rename(stale_takeover_dir)
                        # Clean files inside stale_takeover_dir without recursive rmtree on live path
                        for item in stale_takeover_dir.iterdir():
                            item.unlink(missing_ok=True)
                        stale_takeover_dir.rmdir()
                        logger.info(
                            f"Recovered stale publication slot for workspace {workspace_id} "
                            f"(previous owner token: {existing_token})."
                        )
                        continue
                    except Exception:
                        pass

                time.sleep(poll_interval)

        if not acquired_fs:
            raise TimeoutError(f"Timed out acquiring publication filesystem slot for workspace {workspace_id}")

        yield slot_info

    finally:
        stop_heartbeat.set()
        if hb_thread and hb_thread.is_alive():
            hb_thread.join(timeout=1.0)
        # Safely clean candidate dir if still present
        if candidate_meta.exists():
            candidate_meta.unlink(missing_ok=True)
        if candidate_dir.exists():
            try:
                candidate_dir.rmdir()
            except Exception:
                pass
        if acquired_fs:
            release_workspace_publication_slot(workspace_id, ws_dir, owner_token)
        if not _bypass_thread_lock and acquired_thread:
            t_lock.release()


def _rename_when_released(source: Path, target: Path, timeout: float = 5.0) -> None:
    """Rename a folder, waiting while another program has one of its files open.

    Windows refuses the rename during that time. Virus scanners open new files for a moment.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            source.rename(target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def compute_file_sha256(file_path: Path | str) -> str:
    """Compute hex SHA-256 checksum of a file on disk."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _resolve_data_dir(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit
    try:
        from backend.app.main import app

        app_settings = getattr(app.state, "settings", None)
        if app_settings and hasattr(app_settings, "DATA_DIR"):
            return Path(app_settings.DATA_DIR)
    except Exception:
        pass
    return Path(get_settings().DATA_DIR)


def get_workspace_index_base_dir(workspace_id: str, data_dir: Path | None = None) -> Path:
    """Return filesystem path to the workspace index directory."""
    effective_data_dir = _resolve_data_dir(data_dir)
    path = Path(effective_data_dir) / "indexes" / workspace_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def cleanup_stale_staging_directories(
    workspace_id: str,
    data_dir: Path | None = None,
    max_age_seconds: float = 60.0,
) -> int:
    """Prune any orphaned staging directories (.tmp) left by crashes or aborted attempts.

    Ownership-aware: Reads staging_meta.json inside each directory. Never deletes an active
    unexpired staging directory owned by a competing worker.
    Strictly validates that all target paths resolve within ws_dir (prevents directory traversal).
    """
    ws_dir = get_workspace_index_base_dir(workspace_id, data_dir=data_dir).resolve()
    if not ws_dir.exists():
        return 0
    removed = 0
    now = time.time()
    for item in ws_dir.iterdir():
        # Validate path traversal: must be strictly inside ws_dir
        try:
            resolved_item = item.resolve()
            if not resolved_item.is_relative_to(ws_dir):
                raise ValueError(f"Attempted directory traversal in staging cleanup: {item}")
        except AttributeError:
            if not str(item.resolve()).startswith(str(ws_dir)):
                raise ValueError(f"Attempted directory traversal in staging cleanup: {item}")

        if item.is_dir() and item.name.endswith(".tmp"):
            # Never clean up active publication lock directory
            if item.name == ".publication_slot":
                continue

            meta_file = item / "staging_meta.json"
            should_remove = False
            if meta_file.exists():
                try:
                    with open(meta_file, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                    hb = meta.get("heartbeat_at", meta.get("created_at", 0))
                    ttl = meta.get("ttl_seconds", max_age_seconds)
                    if (now - hb) > ttl:
                        should_remove = True
                    else:
                        logger.debug(f"Preserving active staging attempt {item.name} for owner {meta.get('build_id')}")
                except Exception:
                    try:
                        if (now - item.stat().st_mtime) > max_age_seconds:
                            should_remove = True
                    except Exception:
                        pass
            else:
                try:
                    if (now - item.stat().st_mtime) > max_age_seconds:
                        should_remove = True
                except Exception:
                    pass

            if should_remove:
                try:
                    shutil.rmtree(item, ignore_errors=True)
                    removed += 1
                except Exception as exc:
                    logger.warning(f"Could not remove stale staging directory {item}: {exc}")
    return removed


@dataclass(frozen=True)
class _VerifiedIndexEntry:
    """Immutable verified in-memory index artifacts with cryptographic SHA-256 digests."""

    workspace_id: str
    faiss_index: Any
    all_vectors: Any
    bm25_index: BM25Index
    faiss_sha256: str
    bm25_sha256: str
    manifest_sha256: str
    ntotal: int
    corpus_size: int
    manifest_chunk_count: int | None
    manifest_chunk_ids: tuple[str, ...] | None = None


_INDEX_ARTIFACT_CACHE_MAX_ENTRIES = 16
_index_artifact_cache: OrderedDict[tuple[str, str, int, str, str, str, str], _VerifiedIndexEntry] = OrderedDict()
_workspace_cache_generation: dict[str, int] = {}
_global_index_cache_generation = 0
_index_artifact_cache_lock = threading.RLock()
_index_artifact_inflight_locks: dict[tuple[str, str, int, str, str, str, str], list[Any]] = {}


def clear_index_artifact_cache(workspace_id: str | None = None) -> None:
    """Clear verified index artifact cache globally or for a single workspace, advancing generation fence."""
    global _global_index_cache_generation
    with _index_artifact_cache_lock:
        if workspace_id is None:
            _index_artifact_cache.clear()
            _workspace_cache_generation.clear()
            _global_index_cache_generation += 1
        else:
            _workspace_cache_generation[workspace_id] = _workspace_cache_generation.get(workspace_id, 0) + 1
            stale_keys = [k for k, v in _index_artifact_cache.items() if v.workspace_id == workspace_id]
            for k in stale_keys:
                del _index_artifact_cache[k]


def _load_bm25_artifact(data: bytes) -> BM25Index:
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("BM25 artifact payload must be a JSON object.")

    corpus_size = payload.get("corpus_size", 0)
    doc_ids = payload.get("doc_ids", [])
    paper_ids = payload.get("paper_ids", [])
    doc_lengths = payload.get("doc_lengths", [])
    idf = payload.get("idf", {})
    inverted_index = payload.get("inverted_index", {})

    if not isinstance(corpus_size, int) or isinstance(corpus_size, bool) or corpus_size < 0:
        raise ValueError("BM25 artifact corpus_size must be a non-negative integer.")
    if not (isinstance(doc_ids, list) and isinstance(paper_ids, list) and isinstance(doc_lengths, list)):
        raise ValueError("BM25 artifact doc_ids, paper_ids, and doc_lengths must be lists.")
    if len(doc_ids) != corpus_size or len(paper_ids) != corpus_size or len(doc_lengths) != corpus_size:
        raise ValueError("BM25 artifact list lengths must match corpus_size.")
    if not isinstance(idf, dict) or not isinstance(inverted_index, dict):
        raise ValueError("BM25 artifact idf and inverted_index must be JSON objects.")

    index = BM25Index(k1=payload.get("k1", 1.5), b=payload.get("b", 0.75))
    index.corpus_size = corpus_size
    index.avgdl = float(payload.get("avgdl", 0.0))
    index.doc_ids = doc_ids
    index.paper_ids = paper_ids
    index.doc_lengths = doc_lengths
    index.idf = idf
    index.inverted_index = inverted_index
    return index


def _membership_matches_published_index(
    db: Session,
    index_id: str,
    published_count: int,
    manifest_chunk_ids: tuple[str, ...] | None,
) -> bool:
    """Check DB index membership against the immutable published artifacts.

    Deleting a paper cascades its chunks and membership rows while the published artifacts keep
    their vectors until the next build. Missing rows are therefore accepted only when every one of
    them belongs to a chunk that no longer exists; any other difference fails closed.
    """
    db_count = db.query(IndexChunk).filter(IndexChunk.index_id == index_id).count()
    if db_count == published_count:
        return True
    if db_count > published_count or manifest_chunk_ids is None or len(manifest_chunk_ids) != published_count:
        return False
    surviving = sum(
        db.query(Chunk.id).filter(Chunk.id.in_(manifest_chunk_ids[i : i + 500])).count()
        for i in range(0, published_count, 500)
    )
    return surviving == db_count


def load_and_verify_index_artifacts(
    index_record: EmbeddingIndex,
    db: Session | None = None,
) -> _VerifiedIndexEntry | None:
    """Validate index artifacts and return verified immutable FAISS + BM25 objects.

    Supported Integrity Model:
    - Verified immutable snapshot reuse: FAISS + BM25 objects are parsed once per
      (workspace_id, index_id, version, paths, checksums) and reused from a bounded
      thread-safe LRU cache (max 16 entries).
    - Immediate cryptographic verification on every lookup: every call recomputes
      SHA-256 digests of the on-disk FAISS, BM25, and manifest files and checks DB
      IndexChunk count (when db is supplied) so arbitrary on-disk byte corruption,
      file replacement, or deletion fails closed immediately even when size and mtime
      are unchanged.
    - Publication/rebuild race fencing: clear_index_artifact_cache(workspace_id)
      advances a per-workspace generation counter so in-flight loads from an older
      generation cannot populate the cache after a new index version is committed.
    """
    with _index_artifact_cache_lock:
        _workspace_cache_generation.setdefault(index_record.workspace_id, 0)
        load_gen = (
            _global_index_cache_generation,
            _workspace_cache_generation[index_record.workspace_id],
        )
        cache_key = (
            index_record.workspace_id,
            index_record.id,
            int(index_record.version),
            index_record.faiss_path or "",
            index_record.bm25_path or "",
            index_record.manifest_path or "",
            index_record.index_checksums_json or "",
        )
        cached = _index_artifact_cache.get(cache_key)

    if not index_record.faiss_path or not os.path.exists(index_record.faiss_path):
        logger.error(f"Active index {index_record.id} FAISS artifact missing on disk: {index_record.faiss_path}")
        return None
    if not index_record.bm25_path or not os.path.exists(index_record.bm25_path):
        logger.error(f"Active index {index_record.id} BM25 artifact missing on disk: {index_record.bm25_path}")
        return None
    if not index_record.manifest_path or not os.path.exists(index_record.manifest_path):
        logger.error(f"Active index {index_record.id} manifest missing on disk: {index_record.manifest_path}")
        return None

    def _verify_cached_entry(
        entry: _VerifiedIndexEntry,
        load_gen: tuple[int, int],
    ) -> _VerifiedIndexEntry | None:
        try:
            cur_faiss_sha = compute_file_sha256(index_record.faiss_path)
            cur_bm25_sha = compute_file_sha256(index_record.bm25_path)
            cur_manifest_sha = compute_file_sha256(index_record.manifest_path)
        except OSError as exc:
            logger.error(f"Failed to hash cached artifacts for index {index_record.id}: {exc}")
            with _index_artifact_cache_lock:
                _index_artifact_cache.pop(cache_key, None)
            return None

        if (
            cur_faiss_sha == entry.faiss_sha256
            and cur_bm25_sha == entry.bm25_sha256
            and cur_manifest_sha == entry.manifest_sha256
        ):
            if db is not None:
                if not _membership_matches_published_index(
                    db, index_record.id, entry.ntotal, entry.manifest_chunk_ids
                ):
                    logger.error(f"Active index {index_record.id} membership does not match its published artifacts")
                    with _index_artifact_cache_lock:
                        _index_artifact_cache.pop(cache_key, None)
                    return None
            with _index_artifact_cache_lock:
                current_gen = (
                    _global_index_cache_generation,
                    _workspace_cache_generation.get(index_record.workspace_id, 0),
                )
                if current_gen == load_gen and cache_key in _index_artifact_cache:
                    _index_artifact_cache.move_to_end(cache_key)
            return entry

        logger.error(f"Active index {index_record.id} on-disk SHA-256 mismatch against verified snapshot!")
        with _index_artifact_cache_lock:
            _index_artifact_cache.pop(cache_key, None)
        return None

    if cached is not None:
        return _verify_cached_entry(cached, load_gen)

    # Per-key single-flight coordination: concurrent misses for the same cache_key
    # share one disk load while different cache_keys load independently.
    with _index_artifact_cache_lock:
        inflight_entry = _index_artifact_inflight_locks.get(cache_key)
        if inflight_entry is None:
            inflight_entry = [threading.Lock(), 0]
            _index_artifact_inflight_locks[cache_key] = inflight_entry
        inflight_entry[1] += 1
        key_lock: threading.Lock = inflight_entry[0]

    try:
        with key_lock:
            with _index_artifact_cache_lock:
                _workspace_cache_generation.setdefault(index_record.workspace_id, 0)
                load_gen = (
                    _global_index_cache_generation,
                    _workspace_cache_generation[index_record.workspace_id],
                )
                cached = _index_artifact_cache.get(cache_key)
            if cached is not None:
                return _verify_cached_entry(cached, load_gen)
            return _load_and_verify_uncached_index_artifacts(index_record, cache_key, load_gen, db=db)
    finally:
        with _index_artifact_cache_lock:
            inflight_entry[1] -= 1
            if inflight_entry[1] <= 0 and _index_artifact_inflight_locks.get(cache_key) is inflight_entry:
                _index_artifact_inflight_locks.pop(cache_key, None)


def _load_and_verify_uncached_index_artifacts(
    index_record: EmbeddingIndex,
    cache_key: tuple[str, str, int, str, str, str, str],
    load_gen: tuple[int, int],
    db: Session | None = None,
) -> _VerifiedIndexEntry | None:

    manifest_data: dict[str, Any] = {}
    try:
        manifest_bytes = Path(index_record.manifest_path).read_bytes()
        actual_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
        manifest_data = json.loads(manifest_bytes.decode("utf-8"))
        if manifest_data.get("workspace_id") != index_record.workspace_id:
            logger.error(
                f"Active index {index_record.id} manifest workspace_id mismatch: "
                f"{manifest_data.get('workspace_id')} != {index_record.workspace_id}"
            )
            return None
        if manifest_data.get("version") != index_record.version:
            logger.error(
                f"Active index {index_record.id} manifest version mismatch: "
                f"{manifest_data.get('version')} != {index_record.version}"
            )
            return None
        if manifest_data.get("model_name") != EMBEDDING_MODEL_NAME:
            logger.error(
                f"Active index {index_record.id} manifest model_name mismatch: "
                f"{manifest_data.get('model_name')} != {EMBEDDING_MODEL_NAME}"
            )
            return None
        if manifest_data.get("dimension") != EMBEDDING_DIMENSION:
            logger.error(
                f"Active index {index_record.id} manifest dimension mismatch: "
                f"{manifest_data.get('dimension')} != {EMBEDDING_DIMENSION}"
            )
            return None
    except Exception as exc:
        logger.error(f"Failed to read/verify manifest for index {index_record.id}: {exc}")
        return None

    try:
        faiss_bytes = Path(index_record.faiss_path).read_bytes()
        bm25_bytes = Path(index_record.bm25_path).read_bytes()
        actual_faiss_sha = hashlib.sha256(faiss_bytes).hexdigest()
        actual_bm25_sha = hashlib.sha256(bm25_bytes).hexdigest()
    except OSError as exc:
        logger.error(f"Failed to hash index artifacts for index {index_record.id}: {exc}")
        return None

    if index_record.index_checksums_json:
        try:
            checksums = json.loads(index_record.index_checksums_json)
            exp_faiss = checksums.get("faiss_sha256")
            exp_bm25 = checksums.get("bm25_sha256")
            exp_manifest = checksums.get("manifest_sha256")

            if exp_faiss and actual_faiss_sha != exp_faiss:
                logger.error(f"Active index {index_record.id} FAISS checksum mismatch!")
                return None
            if exp_bm25 and actual_bm25_sha != exp_bm25:
                logger.error(f"Active index {index_record.id} BM25 checksum mismatch!")
                return None
            if exp_manifest and actual_manifest_sha != exp_manifest:
                logger.error(f"Active index {index_record.id} manifest checksum mismatch!")
                return None
        except Exception as exc:
            logger.error(f"Failed to verify checksums for index {index_record.id}: {exc}")
            return None

    try:
        if np is None:
            raise RuntimeError("numpy is required to deserialize verified FAISS artifacts.")
        faiss_idx = _get_faiss().deserialize_index(np.frombuffer(faiss_bytes, dtype=np.uint8))
        bm25 = _load_bm25_artifact(bm25_bytes)
        manifest_count = manifest_data.get("chunk_count")
        if bm25.corpus_size != faiss_idx.ntotal or (manifest_count is not None and manifest_count != faiss_idx.ntotal):
            logger.error(
                f"Active index {index_record.id} artifact counts differ: FAISS {faiss_idx.ntotal}, "
                f"BM25 {bm25.corpus_size}, manifest {manifest_count}"
            )
            return None
        manifest_chunks = manifest_data.get("chunks")
        manifest_chunk_ids = (
            tuple(str(item["chunk_id"]) for item in manifest_chunks) if isinstance(manifest_chunks, list) else None
        )
        if db is not None and not _membership_matches_published_index(
            db, index_record.id, int(faiss_idx.ntotal), manifest_chunk_ids
        ):
            logger.error(f"Active index {index_record.id} membership does not match its published artifacts")
            return None
        all_vectors = faiss_idx.reconstruct_n(0, faiss_idx.ntotal) if faiss_idx.ntotal > 0 else None
    except Exception as exc:
        logger.error(f"Active index {index_record.id} structure check failed: {exc}")
        return None

    entry = _VerifiedIndexEntry(
        workspace_id=index_record.workspace_id,
        faiss_index=faiss_idx,
        all_vectors=all_vectors,
        bm25_index=bm25,
        faiss_sha256=actual_faiss_sha,
        bm25_sha256=actual_bm25_sha,
        manifest_sha256=actual_manifest_sha,
        ntotal=int(faiss_idx.ntotal),
        corpus_size=int(bm25.corpus_size),
        manifest_chunk_count=manifest_count,
        manifest_chunk_ids=manifest_chunk_ids,
    )
    with _index_artifact_cache_lock:
        current_gen = (
            _global_index_cache_generation,
            _workspace_cache_generation.get(index_record.workspace_id, 0),
        )
        if current_gen == load_gen:
            _index_artifact_cache[cache_key] = entry
            _index_artifact_cache.move_to_end(cache_key)
            while len(_index_artifact_cache) > _INDEX_ARTIFACT_CACHE_MAX_ENTRIES:
                _index_artifact_cache.popitem(last=False)
    return entry


def verify_index_artifacts_integrity(index_record: EmbeddingIndex, db: Session | None = None) -> bool:
    """Validate that index artifacts exist on disk, match SHA-256 checksums, and match DB count.

    Fails closed on any corruption, missing artifact, or mismatch.
    """
    return load_and_verify_index_artifacts(index_record, db=db) is not None


def get_active_workspace_index(db: Session, workspace_id: str) -> EmbeddingIndex | None:
    """Return the currently active EmbeddingIndex record for a workspace."""
    return (
        db.query(EmbeddingIndex)
        .filter(
            EmbeddingIndex.workspace_id == workspace_id,
            EmbeddingIndex.status == "active",
        )
        .first()
    )


def collect_eligible_workspace_chunks(
    db: Session,
    workspace_id: str,
    target_paper_id: str | None = None,
    target_run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Collect all eligible chunk definitions for a workspace index.

    Includes:
    - Ready papers whose published_run_id is set (and status is 'ready')
    - The target paper currently undergoing indexing (if provided with target_run_id)
    Excludes:
    - Deleted papers (not in database or status == 'failed')
    - Reprocessing papers (status == 'processing') unless it is the target_paper_id
    - Reference chunks (is_excluded == 1)
    - Tombstoned chunks (is_deleted == 1)
    """
    papers = (
        db.query(Paper)
        .filter(
            Paper.workspace_id == workspace_id,
        )
        .all()
    )

    eligible_chunks: list[dict[str, Any]] = []

    for paper in papers:
        effective_run_id: str | None = None
        if target_paper_id:
            if paper.id == target_paper_id:
                effective_run_id = target_run_id or paper.current_run_id or paper.published_run_id
            elif paper.status == "ready" and paper.published_run_id:
                effective_run_id = paper.published_run_id
            else:
                # Other paper is processing (reprocessing), failed, etc.
                continue
        else:
            # Workspace-level build (e.g. index rebuild or testing)
            if paper.status != "failed":
                effective_run_id = paper.published_run_id or paper.current_run_id
            else:
                continue

        if not effective_run_id:
            continue

        chunk_rows = (
            db.query(Chunk)
            .filter(
                Chunk.paper_id == paper.id,
                Chunk.run_id == effective_run_id,
                Chunk.is_excluded == 0,
                Chunk.is_deleted == 0,
            )
            .order_by(Chunk.chunk_index.asc())
            .all()
        )

        for cr in chunk_rows:
            eligible_chunks.append(
                {
                    "chunk_id": cr.id,
                    "paper_id": paper.id,
                    "run_id": effective_run_id,
                    "chunk_index": cr.chunk_index,
                    "text": cr.text,
                    "token_count": cr.token_count,
                    "section": cr.section,
                    "page_start": cr.page_start,
                    "page_end": cr.page_end,
                }
            )

    return eligible_chunks


def build_and_publish_workspace_index(
    db: Session,
    workspace_id: str,
    target_paper_id: str | None = None,
    target_run_id: str | None = None,
    data_dir: Path | None = None,
    job_id: str | None = None,
    claim_token: str | None = None,
    max_retries: int = 3,
    _crash_boundary: str | None = None,
    _pause_hook: Any | None = None,
) -> EmbeddingIndex | None:
    """Build paired FAISS and BM25 index artifacts, validate them, and atomically publish a new index version.

    Follows a crash-safe filesystem and database protocol:
    1. Collects exact eligible chunk manifest across the workspace.
    2. Builds FAISS FlatIP and BM25 in an isolated, unique staging folder (v{version}_prep_{build_id}.tmp).
    3. Validates reloadability, count matching, and calculates SHA-256 checksums.
    4. Serializes publication slot per-workspace before touching final filesystem paths.
    5. Enforces fencing token and lease validation atomically before final path promotion.
    6. Promotes staging directory to immutable final path without overwriting pre-existing targets.
    7. Atomically commits database pointers and updates ONLY the target paper ready status.
    8. Discards only own staging artifacts on CAS conflict; cleans up filesystem changes on rollback.
    """
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not workspace:
        raise ValueError(f"Workspace {workspace_id} not found.")

    ws_dir = get_workspace_index_base_dir(workspace_id, data_dir=data_dir)
    cleanup_stale_staging_directories(workspace_id, data_dir=data_dir)

    for attempt in range(max_retries):
        # 1. Determine next version number
        max_v = (
            db.query(EmbeddingIndex.version)
            .filter(EmbeddingIndex.workspace_id == workspace_id)
            .order_by(EmbeddingIndex.version.desc())
            .first()
        )
        base_version = max_v[0] if max_v else 0
        # A crash between directory promotion and the DB commit leaves v{N} on disk without a row.
        # Skip past it: published directories are never overwritten or removed here.
        disk_versions = [
            int(item.name[1:]) for item in ws_dir.glob("v*") if item.name[1:].isdigit() and item.is_dir()
        ]
        next_version = max([base_version, *disk_versions]) + 1

        # 2. Collect eligible chunks
        eligible_manifest = collect_eligible_workspace_chunks(
            db,
            workspace_id=workspace_id,
            target_paper_id=target_paper_id,
            target_run_id=target_run_id,
        )

        if not eligible_manifest:
            logger.warning(f"No eligible chunks found for workspace {workspace_id}. Cannot publish empty index.")
            return None

        # 3. Setup staging filesystem directory with unique attempt suffix
        build_id = uuid.uuid4().hex[:8]
        staging_dir = ws_dir / f"v{next_version}_prep_{build_id}.tmp"
        final_dir = ws_dir / f"v{next_version}"

        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        staging_dir.mkdir(parents=True, exist_ok=True)

        # Write staging_meta.json for ownership-aware staging preservation & cleanup
        staging_meta = {
            "build_id": build_id,
            "workspace_id": workspace_id,
            "target_version": next_version,
            "created_at": time.time(),
            "heartbeat_at": time.time(),
            "ttl_seconds": 120.0,
        }
        with open(staging_dir / "staging_meta.json", "w", encoding="utf-8") as f:
            json.dump(staging_meta, f)

        try:
            if _crash_boundary == "before_artifacts":
                raise CrashBoundaryException("Simulated crash before artifacts finish")

            # 4. Generate / collect embeddings for each chunk in manifest
            manifest_chunks_with_vecs: list[tuple[dict[str, Any], np.ndarray]] = []
            grouped_runs: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for item in eligible_manifest:
                key = (item["paper_id"], item["run_id"])
                grouped_runs.setdefault(key, []).append(item)

            for (p_id, r_id), run_items in grouped_runs.items():
                expected_ids = [item["chunk_id"] for item in run_items]
                expected_texts = [item["text"] for item in run_items]
                cached = load_generation_embeddings(
                    p_id,
                    r_id,
                    data_dir=data_dir,
                    expected_chunk_ids=expected_ids,
                    expected_chunk_texts=expected_texts,
                )
                if cached is not None:
                    cached_chunk_ids, cached_vecs = cached
                    id_to_vec = {cid: cached_vecs[i] for i, cid in enumerate(cached_chunk_ids)}
                    if all(item["chunk_id"] in id_to_vec for item in run_items):
                        for item in run_items:
                            manifest_chunks_with_vecs.append((item, id_to_vec[item["chunk_id"]]))
                        continue

                # Compute embeddings if not cached or cache invalid
                texts = [item["text"] for item in run_items]
                chunk_ids = [item["chunk_id"] for item in run_items]
                computed_vecs = embed_texts(texts)
                save_generation_embeddings(
                    p_id,
                    r_id,
                    chunk_ids,
                    computed_vecs,
                    chunk_texts=texts,
                    data_dir=data_dir,
                )
                for i, item in enumerate(run_items):
                    manifest_chunks_with_vecs.append((item, computed_vecs[i]))

            all_vectors = np.vstack([vec for _, vec in manifest_chunks_with_vecs]).astype(np.float32)

            # 5. Build FAISS FlatIP index
            faiss = _get_faiss()
            faiss_index = faiss.IndexFlatIP(EMBEDDING_DIMENSION)
            faiss_index.add(all_vectors)
            faiss_file = staging_dir / "index.faiss"
            faiss.write_index(faiss_index, str(faiss_file))

            # 6. Build BM25 index
            bm25 = BM25Index()
            bm25.fit(eligible_manifest)
            bm25_file = staging_dir / "bm25.json"
            bm25.save(bm25_file)

            # 7. Compute artifact checksums
            faiss_sha256 = compute_file_sha256(faiss_file)
            bm25_sha256 = compute_file_sha256(bm25_file)

            # 8. Write manifest.json
            manifest_data = {
                "workspace_id": workspace_id,
                "version": next_version,
                "model_name": EMBEDDING_MODEL_NAME,
                "model_revision": EMBEDDING_MODEL_REVISION,
                "dimension": EMBEDDING_DIMENSION,
                "normalization": EMBEDDING_NORMALIZATION,
                "count": len(eligible_manifest),
                "chunk_count": len(eligible_manifest),
                "faiss_sha256": faiss_sha256,
                "bm25_sha256": bm25_sha256,
                "chunks": [
                    {
                        "faiss_id": i,
                        "chunk_id": item["chunk_id"],
                        "paper_id": item["paper_id"],
                        "run_id": item["run_id"],
                        "token_count": item["token_count"],
                        "page_start": item["page_start"],
                        "page_end": item["page_end"],
                        "section": item["section"],
                    }
                    for i, item in enumerate(eligible_manifest)
                ],
            }
            manifest_file = staging_dir / "manifest.json"
            with open(manifest_file, "w", encoding="utf-8") as f:
                json.dump(manifest_data, f, indent=2)

            manifest_sha256 = compute_file_sha256(manifest_file)

            # 9. Reload and validate artifacts before commit (Fail-Closed Barrier)
            reloaded_faiss = _get_faiss().read_index(str(faiss_file))
            if reloaded_faiss.ntotal != len(eligible_manifest):
                raise RuntimeError(
                    f"FAISS artifact validation failed: reloaded ntotal {reloaded_faiss.ntotal} != {len(eligible_manifest)}"
                )

            reloaded_bm25 = BM25Index.load(bm25_file)
            if reloaded_bm25.corpus_size != len(eligible_manifest):
                raise RuntimeError(
                    f"BM25 artifact validation failed: reloaded corpus_size {reloaded_bm25.corpus_size} != {len(eligible_manifest)}"
                )

            checksums = {
                "faiss_sha256": faiss_sha256,
                "bm25_sha256": bm25_sha256,
                "manifest_sha256": manifest_sha256,
            }

            # Optional synchronization hook for deterministic concurrency testing
            if _pause_hook is not None:
                _pause_hook(staging_dir, next_version)

            if _crash_boundary == "lease_loss_during_prep":
                if staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
                raise WorkerFencingViolation("Simulated worker lease loss during preparation")

            if _crash_boundary == "before_slot_acquire":
                raise CrashBoundaryException("Simulated crash before publication slot acquisition")

            # 10. Serialized publication slot reservation before mutating final paths
            with acquire_workspace_publication_slot(workspace_id, ws_dir, owner_id=build_id, timeout=30.0) as slot_info:
                # A2: Revalidate processing-job claim token and lease before final-path mutation
                if job_id and claim_token:
                    from backend.app.db.models import ProcessingJob

                    job = (
                        db.query(ProcessingJob)
                        .filter(
                            ProcessingJob.id == job_id,
                            ProcessingJob.claim_token == claim_token,
                            ProcessingJob.status == "running",
                        )
                        .first()
                    )
                    if not job:
                        if staging_dir.exists():
                            shutil.rmtree(staging_dir, ignore_errors=True)
                        raise WorkerFencingViolation(
                            f"Lost claim token or job {job_id} is no longer running before final path mutation"
                        )

                # Pre-publication CAS check within publication slot
                latest_v_check = (
                    db.query(EmbeddingIndex.version)
                    .filter(EmbeddingIndex.workspace_id == workspace_id)
                    .order_by(EmbeddingIndex.version.desc())
                    .first()
                )
                current_max_v = latest_v_check[0] if latest_v_check else 0
                # Compare with the version this build started from, not next_version: next_version may
                # have skipped a directory another worker had promoted but not yet committed.
                if current_max_v != base_version:
                    logger.info(
                        f"Workspace {workspace_id} version advanced from {base_version} to {current_max_v} "
                        f"during preparation; discarding own staging and retrying build (attempt {attempt + 1}/{max_retries})."
                    )
                    if staging_dir.exists():
                        shutil.rmtree(staging_dir, ignore_errors=True)
                    continue

                # A2: Check that final directory does NOT exist (never overwrite or delete existing final directory)
                if final_dir.exists():
                    if staging_dir.exists():
                        shutil.rmtree(staging_dir, ignore_errors=True)
                    raise PublicationConflictError(
                        f"Final directory {final_dir} already exists on disk; refusing to overwrite as conflict resolution"
                    )

                if _crash_boundary == "lost_ownership_before_promotion":
                    meta_file = ws_dir / ".publication_slot" / "slot_meta.json"
                    with open(meta_file, "w", encoding="utf-8") as f:
                        json.dump({"owner_token": "stolen_before_promotion", "pid": os.getpid()}, f)

                # P5-F8: Verify publication slot ownership before final path promotion
                if not verify_publication_slot_ownership(workspace_id, ws_dir, slot_info["owner_token"]):
                    if staging_dir.exists():
                        shutil.rmtree(staging_dir, ignore_errors=True)
                    raise PublicationOwnershipLostError(
                        f"Worker {build_id} lost publication slot ownership before final directory promotion"
                    )

                if _crash_boundary == "before_promotion":
                    raise CrashBoundaryException("Simulated crash before promotion")

                # 11. Atomic directory promotion to final path
                _rename_when_released(staging_dir, final_dir)

                if _crash_boundary == "after_promotion":
                    if final_dir.exists():
                        shutil.rmtree(final_dir, ignore_errors=True)
                    raise CrashBoundaryException("Simulated crash after promotion before database activation")

                committed = False
                try:
                    now = utcnow_iso()
                    final_faiss_path = str(final_dir / "index.faiss")
                    final_bm25_path = str(final_dir / "bm25.json")
                    final_manifest_path = str(final_dir / "manifest.json")

                    # Retire existing active index for this workspace
                    db.query(EmbeddingIndex).filter(
                        EmbeddingIndex.workspace_id == workspace_id,
                        EmbeddingIndex.status == "active",
                    ).update({"status": "retired", "updated_at": now})

                    # Create new active index record
                    chunk_params = {
                        "model_name": EMBEDDING_MODEL_NAME,
                        "model_revision": EMBEDDING_MODEL_REVISION,
                        "dimension": EMBEDDING_DIMENSION,
                        "normalization": EMBEDDING_NORMALIZATION,
                        "chunk_count": len(eligible_manifest),
                    }

                    new_index = EmbeddingIndex(
                        id=str(uuid.uuid4()),
                        workspace_id=workspace_id,
                        version=next_version,
                        model_name=EMBEDDING_MODEL_NAME,
                        model_revision=EMBEDDING_MODEL_REVISION,
                        dimension=EMBEDDING_DIMENSION,
                        normalization=EMBEDDING_NORMALIZATION,
                        chunk_params_json=json.dumps(chunk_params),
                        faiss_path=final_faiss_path,
                        bm25_path=final_bm25_path,
                        manifest_path=final_manifest_path,
                        index_checksums_json=json.dumps(checksums),
                        status="active",
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(new_index)

                    # Insert explicit IndexChunk membership rows
                    for i, item in enumerate(eligible_manifest):
                        ic_row = IndexChunk(
                            id=str(uuid.uuid4()),
                            index_id=new_index.id,
                            paper_id=item["paper_id"],
                            run_id=item["run_id"],
                            chunk_id=item["chunk_id"],
                            faiss_id=i,
                            created_at=now,
                        )
                        db.add(ic_row)

                    # P5-R1: If job_id and claim_token provided, atomically validate fencing and complete job
                    if job_id and claim_token:
                        from backend.app.db.models import ProcessingJob

                        job = (
                            db.query(ProcessingJob)
                            .filter(
                                ProcessingJob.id == job_id,
                                ProcessingJob.claim_token == claim_token,
                                ProcessingJob.status == "running",
                            )
                            .first()
                        )
                        if not job:
                            raise WorkerFencingViolation(
                                f"Lost claim token or job {job_id} is no longer running at index publication boundary"
                            )
                        job.status = "succeeded"
                        job.finished_at = now
                        job.versions_json = json.dumps(
                            {
                                "index_id": new_index.id,
                                "index_version": new_index.version,
                                "model_name": EMBEDDING_MODEL_NAME,
                            }
                        )

                    # P5-R3: ONLY mark the target paper ready if its current run matches target_run_id
                    if target_paper_id:
                        target_paper = db.query(Paper).filter(Paper.id == target_paper_id).first()
                        if target_paper and (target_paper.current_run_id == target_run_id or not target_run_id):
                            target_paper.status = "ready"
                            if target_run_id:
                                target_paper.published_run_id = target_run_id
                            target_paper.updated_at = now
                    else:
                        # Workspace-level build without explicit target paper
                        distinct_paper_ids = list({item["paper_id"] for item in eligible_manifest})
                        for p_id in distinct_paper_ids:
                            p = db.query(Paper).filter(Paper.id == p_id).first()
                            if p and (
                                p.current_run_id == p.published_run_id
                                or not p.current_run_id
                                or p.status == "processing"
                            ):
                                p.status = "ready"
                                if p.current_run_id and not p.published_run_id:
                                    p.published_run_id = p.current_run_id
                                p.updated_at = now

                    if _crash_boundary == "lost_ownership_before_commit":
                        meta_file = ws_dir / ".publication_slot" / "slot_meta.json"
                        with open(meta_file, "w", encoding="utf-8") as f:
                            json.dump({"owner_token": "stolen_before_commit", "pid": os.getpid()}, f)

                    # P5-F8: Verify publication slot ownership before database commit
                    if not verify_publication_slot_ownership(workspace_id, ws_dir, slot_info["owner_token"]):
                        db.rollback()
                        if final_dir.exists():
                            shutil.rmtree(final_dir, ignore_errors=True)
                        raise PublicationOwnershipLostError(
                            f"Worker {build_id} lost publication slot ownership before database commit"
                        )

                    committed = False
                    if _crash_boundary == "during_commit":
                        raise CrashBoundaryException("Simulated crash during database commit")

                    db.commit()
                    committed = True
                    db.refresh(new_index)
                    clear_index_artifact_cache(workspace_id)

                    if _crash_boundary == "after_commit":
                        raise CrashBoundaryException("Simulated crash after database commit")

                    logger.info(
                        f"Successfully published active EmbeddingIndex v{next_version} for workspace {workspace_id} "
                        f"with {len(eligible_manifest)} chunks."
                    )
                    return new_index

                except Exception as inner_exc:
                    # P5-F1: Verify if the database transaction committed
                    actual_committed = committed
                    if not actual_committed:
                        try:
                            from backend.app.db.session import get_session_factory

                            s_factory = get_session_factory()
                            if s_factory:
                                with s_factory() as check_db:
                                    rec = (
                                        check_db.query(EmbeddingIndex)
                                        .filter(
                                            EmbeddingIndex.workspace_id == workspace_id,
                                            EmbeddingIndex.version == next_version,
                                            EmbeddingIndex.status == "active",
                                        )
                                        .first()
                                    )
                                    if rec:
                                        actual_committed = True
                        except Exception:
                            pass

                    if actual_committed:
                        logger.warning(
                            f"Post-commit exception for workspace {workspace_id} v{next_version}: {inner_exc}. "
                            f"Committed index verified in DB; preserving active artifacts in {final_dir}."
                        )
                        # Reconcile target paper to ready if needed
                        try:
                            from backend.app.db.session import get_session_factory

                            s_factory = get_session_factory()
                            if s_factory and target_paper_id:
                                with s_factory() as rec_db:
                                    tp = rec_db.query(Paper).filter(Paper.id == target_paper_id).first()
                                    if tp and tp.status != "ready":
                                        tp.status = "ready"
                                        if target_run_id:
                                            tp.published_run_id = target_run_id
                                        rec_db.commit()
                        except Exception as rec_err:
                            logger.error(f"Post-commit target paper reconciliation error: {rec_err}")

                        raise
                    else:
                        db.rollback()
                        if final_dir.exists():
                            shutil.rmtree(final_dir, ignore_errors=True)
                        raise

        except Exception:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            raise

    raise RuntimeError(f"Failed to publish workspace index for {workspace_id} after {max_retries} attempts.")


def search_dense(
    db: Session,
    workspace_id: str,
    query: str,
    top_k: int = 30,
    selected_paper_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Internal dense search probe for index verification and retrieval correctness."""
    active_idx = get_active_workspace_index(db, workspace_id)
    if not active_idx or not active_idx.faiss_path or not os.path.exists(active_idx.faiss_path):
        return []

    # P5-R6: Artifact integrity & checksum verification (Fail-closed)
    verified = load_and_verify_index_artifacts(active_idx, db=db)
    if verified is None:
        logger.error(f"Integrity check failed for active index {active_idx.id}; returning empty results.")
        return []

    # 1. Reuse verified active FAISS index
    index = verified.faiss_index
    if index.ntotal == 0:
        return []

    # 2. Encode query with normalization
    model = get_embedding_model()
    query_vec = model.encode([query], convert_to_numpy=True, normalize_embeddings=True).astype(np.float32)

    # 3. Retrieve top candidates
    k = min(top_k * 3, index.ntotal)  # Over-fetch for eligibility filtering
    distances, indices = index.search(query_vec, k)

    # 4. Map and filter by liveness, membership, and selected papers
    results: list[dict[str, Any]] = []
    for rank, (faiss_id, score) in enumerate(zip(indices[0], distances[0])):
        if faiss_id < 0:
            continue

        ic = (
            db.query(IndexChunk)
            .filter(
                IndexChunk.index_id == active_idx.id,
                IndexChunk.faiss_id == int(faiss_id),
            )
            .first()
        )
        if not ic:
            continue

        # Check paper selection scope
        if selected_paper_ids is not None and ic.paper_id not in selected_paper_ids:
            continue

        # Recheck liveness at query boundary (Tombstone & generation filter)
        paper = db.query(Paper).filter(Paper.id == ic.paper_id).first()
        if not paper or paper.status != "ready" or paper.published_run_id != ic.run_id:
            continue

        chunk = db.query(Chunk).filter(Chunk.id == ic.chunk_id, Chunk.is_deleted == 0).first()
        if not chunk:
            continue

        results.append(
            {
                "chunk_id": chunk.id,
                "paper_id": chunk.paper_id,
                "section": chunk.section,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "text": chunk.text,
                "score": float(score),
                "rank": len(results) + 1,
                "faiss_id": int(faiss_id),
                "index_version": active_idx.version,
            }
        )

        if len(results) >= top_k:
            break

    return results


def search_sparse(
    db: Session,
    workspace_id: str,
    query: str,
    top_k: int = 30,
    selected_paper_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Internal sparse BM25 search probe for index verification and retrieval correctness."""
    active_idx = get_active_workspace_index(db, workspace_id)
    if not active_idx or not active_idx.bm25_path or not os.path.exists(active_idx.bm25_path):
        return []

    # P5-R6: Artifact integrity & checksum verification (Fail-closed)
    verified = load_and_verify_index_artifacts(active_idx, db=db)
    if verified is None:
        logger.error(f"Integrity check failed for active index {active_idx.id}; returning empty results.")
        return []

    # 1. Reuse verified BM25 index
    bm25 = verified.bm25_index
    if bm25.corpus_size == 0:
        return []

    # 2. Search BM25
    hits = bm25.search(query, top_k=top_k * 3)

    # 3. Filter by liveness and scope
    results: list[dict[str, Any]] = []
    for doc_idx, score in hits:
        ic = (
            db.query(IndexChunk)
            .filter(
                IndexChunk.index_id == active_idx.id,
                IndexChunk.faiss_id == doc_idx,
            )
            .first()
        )
        if not ic:
            continue

        if selected_paper_ids is not None and ic.paper_id not in selected_paper_ids:
            continue

        paper = db.query(Paper).filter(Paper.id == ic.paper_id).first()
        if not paper or paper.status != "ready" or paper.published_run_id != ic.run_id:
            continue

        chunk = db.query(Chunk).filter(Chunk.id == ic.chunk_id, Chunk.is_deleted == 0).first()
        if not chunk:
            continue

        results.append(
            {
                "chunk_id": chunk.id,
                "paper_id": chunk.paper_id,
                "section": chunk.section,
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
                "text": chunk.text,
                "score": float(score),
                "rank": len(results) + 1,
                "doc_idx": doc_idx,
                "index_version": active_idx.version,
            }
        )

        if len(results) >= top_k:
            break

    return results
