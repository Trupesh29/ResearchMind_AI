"""Persistent thread-safe spend ledger enforcing GENERATOR_BUDGET_USD for hosted LLM calls."""

from __future__ import annotations

import json
import logging
import math
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend.app.core.errors import AppException, ErrorCode

logger = logging.getLogger("researchmind.budget")

_lock = threading.Lock()

# USD per 1,000 tokens (prompt, completion). Models not listed below are charged at GPT-4's rate, so the cap is
# reached early rather than late.
_DEFAULT_RATE_PER_1K = (0.03, 0.06)
_MODEL_RATES_PER_1K: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.00015, 0.0006),
    "gpt-4o": (0.0025, 0.01),
    "claude-3-5-sonnet": (0.003, 0.015),
    "claude-3-5-haiku": (0.0008, 0.004),
    "claude-opus-5": (0.005, 0.025),
    "claude-sonnet-5-6": (0.002, 0.01),
    "claude-haiku-5-5": (0.0005, 0.0025),
}


def _ledger_path(data_dir: Path) -> Path:
    return data_dir / "generator_spend.json"


def _load_ledger(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"total_usd": 0.0, "calls": 0, "updated_at": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        total_usd = float(data["total_usd"])
        if not math.isfinite(total_usd):
            raise ValueError("total_usd is not a number")
        return {
            "total_usd": total_usd,
            "calls": int(data.get("calls", 0)),
            "updated_at": data.get("updated_at"),
        }
    except Exception as exc:
        # Starting again from zero would silently switch the cap off.
        logger.error("Generator spend ledger %s is unreadable: %s", path, exc)
        raise AppException(
            code=ErrorCode.LLM_UNAVAILABLE,
            message=f"The hosted generator's spend record ({path.name}) is unreadable, so its budget cannot be checked.",
            status_code=503,
        ) from exc


def _save_ledger(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


def is_local_model(base_url: str) -> bool:
    """A model served from this computer costs nothing."""
    return urlsplit(base_url or "").hostname in {"127.0.0.1", "localhost", "::1"}


def estimate_cost_usd(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    model_l = (model or "").lower()
    rate_in, rate_out = _DEFAULT_RATE_PER_1K
    for prefix, rates in _MODEL_RATES_PER_1K.items():
        if prefix in model_l:
            rate_in, rate_out = rates
            break
    return round((prompt_tokens / 1000.0) * rate_in + (completion_tokens / 1000.0) * rate_out, 8)


def check_budget_available(data_dir: Path, budget_usd: float) -> float:
    """Raise AppException (HTTP 429) when persisted hosted spend meets or exceeds budget_usd."""
    if budget_usd <= 0:
        return 0.0
    path = _ledger_path(data_dir)
    with _lock:
        state = _load_ledger(path)
        spent = float(state.get("total_usd", 0.0))
        if spent >= budget_usd:
            raise AppException(
                code=ErrorCode.RATE_LIMITED,
                message=f"Hosted generator budget exhausted (${spent:.4f} spent of ${budget_usd:.2f} cap).",
                status_code=429,
                details={"spent_usd": round(spent, 6), "budget_usd": budget_usd},
            )
        return spent


def record_spend_usd(data_dir: Path, cost_usd: float) -> dict[str, Any]:
    """Atomically increment the persisted hosted spend ledger."""
    path = _ledger_path(data_dir)
    with _lock:
        state = _load_ledger(path)
        state["total_usd"] = round(float(state.get("total_usd", 0.0)) + max(0.0, cost_usd), 8)
        state["calls"] = int(state.get("calls", 0)) + 1
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        _save_ledger(path, state)
        return state
