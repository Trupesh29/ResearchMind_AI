"""ResearchMind AI — Semantic NLI Claim-Support Verifier.

Evaluates whether a candidate source passage sentence semantically entails
a generated claim sentence using a pinned DeBERTa-v3 NLI cross-encoder.
Respects MODEL_ASSET_MODE (offline/cache_first/online) and degrades safely
to None when disabled or when local model assets are not cached.
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

from backend.app.core.config import settings
from backend.app.services.model_assets import configure_hf_offline_env, resolve_model_asset_mode

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class _NliBundle:
    key: Tuple[str, str, str]
    tokenizer: Any
    model: Any
    label_map: Dict[str, int]


_lock = threading.Lock()
_nli_bundle: Optional[_NliBundle] = None
_nli_tokenizer = None
_nli_model = None
_nli_label_map: Dict[str, int] = {}
_nli_cache_key: Optional[Tuple[str, str, str]] = None
_nli_failed_keys: set[Tuple[str, str, str]] = set()
_nli_load_failed = False
_settings_ctx: contextvars.ContextVar[Any] = contextvars.ContextVar("nli_settings", default=None)


@contextlib.contextmanager
def scoped_nli_settings(settings_obj: Any):
    """Temporarily bind app-specific settings for NLI availability and scoring."""
    token = _settings_ctx.set(settings_obj)
    try:
        yield
    finally:
        _settings_ctx.reset(token)


def reset_nli_cache() -> None:
    """Reset cached NLI model state (primarily for tests)."""
    global _nli_bundle, _nli_tokenizer, _nli_model, _nli_label_map, _nli_cache_key, _nli_load_failed
    with _lock:
        _nli_bundle = None
        _nli_tokenizer = None
        _nli_model = None
        _nli_label_map = {}
        _nli_cache_key = None
        _nli_failed_keys.clear()
        _nli_load_failed = False


def _resolve_nli_config(settings_obj: Any = None) -> Tuple[bool, str, str, str]:
    active_settings = settings_obj if settings_obj is not None else (_settings_ctx.get() or settings)
    enabled = bool(getattr(active_settings, "NLI_VERIFIER_ENABLED", True))
    model_name = str(getattr(active_settings, "NLI_MODEL_NAME", settings.NLI_MODEL_NAME))
    revision = str(getattr(active_settings, "NLI_MODEL_REVISION", settings.NLI_MODEL_REVISION))
    mode = resolve_model_asset_mode(active_settings)
    return enabled, model_name, revision, mode


def _load_nli_bundle(settings_obj: Any = None) -> Optional[_NliBundle]:
    """Lazy-load and return an immutable NLI bundle matching the requested config."""
    global _nli_bundle, _nli_tokenizer, _nli_model, _nli_label_map, _nli_cache_key, _nli_load_failed

    enabled, model_name, revision, mode = _resolve_nli_config(settings_obj)
    if not enabled:
        return None

    desired_key = (model_name, revision, mode)
    with _lock:
        if _nli_bundle is not None and _nli_bundle.key == desired_key:
            return _nli_bundle
        if desired_key in _nli_failed_keys or (_nli_load_failed and _nli_cache_key == desired_key):
            return None

        try:
            configure_hf_offline_env(mode)
            local_only = mode != "online"

            from transformers import AutoModelForSequenceClassification, AutoTokenizer

            tok = AutoTokenizer.from_pretrained(
                model_name,
                revision=revision,
                local_files_only=local_only,
            )
            mod = AutoModelForSequenceClassification.from_pretrained(
                model_name,
                revision=revision,
                local_files_only=local_only,
            )
            mod.eval()

            id2label = getattr(mod.config, "id2label", None) or {
                0: "contradiction",
                1: "entailment",
                2: "neutral",
            }
            label_map: Dict[str, int] = {}
            for idx, name in id2label.items():
                norm = str(name).strip().lower()
                if "contradict" in norm:
                    label_map["contradiction"] = int(idx)
                elif "entail" in norm:
                    label_map["entailment"] = int(idx)
                elif "neutral" in norm:
                    label_map["neutral"] = int(idx)

            if "entailment" not in label_map or "contradiction" not in label_map:
                raise ValueError(f"Unexpected NLI label mapping in {model_name}: {id2label}")

            bundle = _NliBundle(key=desired_key, tokenizer=tok, model=mod, label_map=label_map)
            _nli_bundle = bundle
            _nli_tokenizer = tok
            _nli_model = mod
            _nli_label_map = label_map
            _nli_cache_key = desired_key
            _nli_load_failed = False
            logger.info("Loaded NLI claim verifier: %s @ %s (mode=%s)", model_name, revision, mode)
            return bundle
        except Exception as exc:
            _nli_failed_keys.add(desired_key)
            if _nli_cache_key is None:
                _nli_load_failed = True
            logger.warning(
                "NLI claim verifier unavailable (%s); falling back to deterministic heuristic checks.",
                exc,
            )
            return None


def _load_nli_model(settings_obj: Any = None) -> bool:
    """Backward-compatible boolean wrapper around _load_nli_bundle."""
    return _load_nli_bundle(settings_obj=settings_obj) is not None


def is_nli_verifier_available(settings_obj: Any = None) -> bool:
    """Return True when the NLI verifier is enabled and loaded successfully."""
    return _load_nli_bundle(settings_obj=settings_obj) is not None


def score_claim_pairs(
    pairs: List[Tuple[str, str]],
    settings_obj: Any = None,
) -> Optional[List[Dict[str, float]]]:
    """Score (premise, hypothesis) pairs and return entailment/contradiction/neutral probabilities.

    Returns None if the NLI verifier is disabled or unavailable.
    """
    if not pairs:
        return []
    bundle = _load_nli_bundle(settings_obj=settings_obj)
    if bundle is None:
        return None

    try:
        import torch

        premises = [p for p, _ in pairs]
        hypotheses = [h for _, h in pairs]

        # Capture a coherent bundle atomically; allow single-thread test monkeypatches on _nli_tokenizer
        # only when the global cache still holds this exact bundle key.
        with _lock:
            tok = (
                _nli_tokenizer
                if (_nli_bundle is bundle and _nli_tokenizer is not bundle.tokenizer)
                else bundle.tokenizer
            )
            mod = (
                _nli_model
                if (_nli_bundle is bundle and _nli_model is not bundle.model)
                else bundle.model
            )
            label_map = bundle.label_map

        with torch.no_grad():
            encoded = tok(
                premises,
                hypotheses,
                padding=True,
                truncation=True,
                max_length=384,
                return_tensors="pt",
            )
            logits = mod(**encoded).logits
            probs = torch.softmax(logits, dim=-1).tolist()

        ent_idx = label_map["entailment"]
        con_idx = label_map["contradiction"]
        neu_idx = label_map.get("neutral")

        results: List[Dict[str, float]] = []
        for row in probs:
            results.append(
                {
                    "entailment": float(row[ent_idx]),
                    "contradiction": float(row[con_idx]),
                    "neutral": float(row[neu_idx]) if neu_idx is not None else 0.0,
                }
            )
        return results
    except Exception as exc:
        logger.warning(
            "NLI claim verifier inference failed (%s); falling back to deterministic heuristic checks.",
            exc,
        )
        return None
