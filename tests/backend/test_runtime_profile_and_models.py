"""Tests for CPU runtime thread profile, worker inheritance, and model-asset modes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_cpu_thread_limits_default_and_override(monkeypatch):
    """apply_cpu_thread_limits sets 1 when unset and preserves explicit user overrides."""
    from backend.app.core.runtime_profile import apply_cpu_thread_limits

    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    effective = apply_cpu_thread_limits()
    assert effective["OPENBLAS_NUM_THREADS"] == "1"
    assert effective["OMP_NUM_THREADS"] == "1"
    assert os.environ["OPENBLAS_NUM_THREADS"] == "1"
    assert os.environ["OMP_NUM_THREADS"] == "1"

    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "4")
    monkeypatch.setenv("OMP_NUM_THREADS", "2")
    effective_override = apply_cpu_thread_limits()
    assert effective_override["OPENBLAS_NUM_THREADS"] == "4"
    assert effective_override["OMP_NUM_THREADS"] == "2"


def test_owned_worker_subprocess_inherits_cpu_thread_limits(monkeypatch):
    """Subprocesses spawned after apply_cpu_thread_limits inherit thread settings."""
    from backend.app.core.runtime_profile import apply_cpu_thread_limits

    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    apply_cpu_thread_limits()

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import os; print(os.environ.get('OPENBLAS_NUM_THREADS'), os.environ.get('OMP_NUM_THREADS'))",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "1 1"


def test_model_asset_mode_validation_and_offline_missing_assets_error(monkeypatch, tmp_path):
    """Offline and cache_first modes fail with an actionable error when pinned assets are missing."""
    from backend.app.services import chunking_service as cs
    from backend.app.services import embedding_service as es
    from backend.app.services.model_assets import resolve_model_asset_mode

    monkeypatch.setenv("MODEL_ASSET_MODE", "invalid_mode")
    with pytest.raises(ValueError, match="MODEL_ASSET_MODE"):
        resolve_model_asset_mode()

    monkeypatch.setenv("MODEL_ASSET_MODE", "offline")
    assert resolve_model_asset_mode() == "offline"

    # Reset singletons in a controlled mock test
    monkeypatch.setattr(cs, "_tokenizer_instance", None)
    monkeypatch.setattr(es, "_embedding_model_instance", None)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "empty_hf"))

    with patch.object(cs.AutoTokenizer, "from_pretrained", side_effect=OSError("not in cache")) as mock_tok:
        with pytest.raises(RuntimeError, match="scripts.prepare_models"):
            cs.get_tokenizer()
        mock_tok.assert_called_once()
        assert mock_tok.call_args.kwargs.get("local_files_only") is True

    with patch("sentence_transformers.SentenceTransformer", side_effect=OSError("not in cache")) as mock_st:
        with pytest.raises(RuntimeError, match="scripts.prepare_models"):
            es.get_embedding_model()
        mock_st.assert_called_once()
        assert mock_st.call_args.kwargs.get("local_files_only") is True
        assert mock_st.call_args.kwargs.get("revision") == es.EMBEDDING_MODEL_REVISION


def test_cache_first_uses_local_without_remote_and_online_permits_download(monkeypatch):
    """cache_first never calls local_files_only=False; online falls back to local_files_only=False."""
    from backend.app.services import chunking_service as cs
    from backend.app.services import embedding_service as es

    class FakeModel:
        pass

    class FakeTok:
        model_max_length = 512

    monkeypatch.setattr(cs, "_tokenizer_instance", None)
    monkeypatch.setattr(es, "_embedding_model_instance", None)
    monkeypatch.setenv("MODEL_ASSET_MODE", "cache_first")

    with patch.object(cs.AutoTokenizer, "from_pretrained", return_value=FakeTok()) as mock_tok:
        assert cs.get_tokenizer() is not None
        assert mock_tok.call_count == 1
        assert mock_tok.call_args.kwargs.get("local_files_only") is True

    with patch("sentence_transformers.SentenceTransformer", return_value=FakeModel()) as mock_st:
        assert es.get_embedding_model() is not None
        assert mock_st.call_count == 1
        assert mock_st.call_args.kwargs.get("local_files_only") is True
        assert mock_st.call_args.kwargs.get("revision") == es.EMBEDDING_MODEL_REVISION

    # Now test online mode when local cache misses first
    monkeypatch.setattr(cs, "_tokenizer_instance", None)
    monkeypatch.setattr(es, "_embedding_model_instance", None)
    monkeypatch.setenv("MODEL_ASSET_MODE", "online")

    with patch.object(
        cs.AutoTokenizer,
        "from_pretrained",
        side_effect=[OSError("miss"), FakeTok()],
    ) as mock_tok:
        assert cs.get_tokenizer() is not None
        assert mock_tok.call_count == 2
        assert mock_tok.call_args_list[0].kwargs.get("local_files_only") is True
        assert mock_tok.call_args_list[1].kwargs.get("local_files_only") is False

    with patch(
        "sentence_transformers.SentenceTransformer",
        side_effect=[OSError("miss"), FakeModel()],
    ) as mock_st:
        assert es.get_embedding_model() is not None
        assert mock_st.call_count == 2
        assert mock_st.call_args_list[0].kwargs.get("local_files_only") is True
        assert mock_st.call_args_list[1].kwargs.get("local_files_only") is False


def test_prepare_models_cli_verify_only_missing_assets_fails_cleanly(tmp_path):
    """prepare_models --verify-only fails closed with actionable output when cache is empty."""
    env = os.environ.copy()
    env["HF_HOME"] = str(tmp_path / "empty_hf_cache")
    env["HF_HUB_CACHE"] = str(tmp_path / "empty_hf_cache" / "hub")
    env["TRANSFORMERS_CACHE"] = str(tmp_path / "empty_hf_cache" / "hub")
    env["MODEL_ASSET_MODE"] = "offline"

    proc = subprocess.run(
        [sys.executable, "-m", "scripts.prepare_models", "--verify-only"],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode != 0
    combined = proc.stdout + proc.stderr
    assert "scripts.prepare_models" in combined or "Actionable Error" in combined
