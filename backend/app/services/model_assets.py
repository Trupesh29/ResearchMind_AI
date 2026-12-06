"""ResearchMind AI — Pinned Model-Asset Mode & Verification Helpers."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from typing import Any

VALID_MODEL_ASSET_MODES: tuple[str, ...] = ("cache_first", "offline", "online")
DEFAULT_MODEL_ASSET_MODE: str = "cache_first"


def resolve_model_asset_mode(settings_obj: Any = None) -> str:
    """Resolve and validate MODEL_ASSET_MODE from env or settings.

    Modes:
    - 'cache_first' (default): Load pinned revision from local cache with
      local_files_only=True (zero remote checks). Fails with an actionable
      error if local assets are missing instead of downloading unexpectedly.
    - 'offline': Strictly local-only (local_files_only=True) and configures
      HF_HUB_OFFLINE/TRANSFORMERS_OFFLINE=1 for the process.
    - 'online': Permits downloading the pinned model/revision when absent
      from local cache, without falling back to any other model/revision.
    """
    raw = os.environ.get("MODEL_ASSET_MODE")
    if raw is None or not raw.strip():
        if settings_obj is not None:
            raw = getattr(settings_obj, "MODEL_ASSET_MODE", None)
    if raw is None or not raw.strip():
        if os.environ.get("HF_HUB_OFFLINE") == "1" or os.environ.get("TRANSFORMERS_OFFLINE") == "1":
            return "offline"
        return DEFAULT_MODEL_ASSET_MODE

    mode = raw.strip().lower()
    if mode not in VALID_MODEL_ASSET_MODES:
        raise ValueError(
            f"Unsupported MODEL_ASSET_MODE '{raw}'. Expected one of: {', '.join(VALID_MODEL_ASSET_MODES)}."
        )
    return mode


def configure_hf_offline_env(mode: str) -> None:
    """Configure HuggingFace offline env vars when running in offline mode."""
    if mode == "offline":
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"


def build_missing_assets_error(
    asset_kind: str,
    model_name: str,
    revision: str,
    mode: str,
    cause: Exception,
) -> RuntimeError:
    """Build a clear, actionable RuntimeError when pinned model assets are absent."""
    command = [sys.executable, "-m", "scripts.prepare_models"]
    rendered_command = (
        subprocess.list2cmdline(command)
        if os.name == "nt"
        else shlex.join(command)
    )
    return RuntimeError(
        f"Actionable Error: Could not load {asset_kind} '{model_name}' at pinned revision '{revision}' "
        f"under MODEL_ASSET_MODE='{mode}'. Local cached assets are missing or incomplete. "
        f"Run '{rendered_command}' with network access "
        f"(or start with MODEL_ASSET_MODE=online) to populate the pinned cache. Cause: {cause}"
    )
