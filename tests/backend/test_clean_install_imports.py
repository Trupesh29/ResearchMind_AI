"""Clean-install import sanity verification for ResearchMind AI core and optional modules."""

import importlib
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "backend.app.main",
        "backend.app.core.config",
        "backend.app.db.models",
        "backend.app.services.assistant_service",
        "backend.app.services.intelligence_service",
        "backend.app.services.retrieval_service",
        "backend.app.services.bm25_service",
        "docx",
        "fitz",
        "lxml",
        "sklearn",
    ],
)
def test_core_and_service_imports(module_name: str) -> None:
    """Verify that each core backend package and key third-party dependency is importable."""
    mod = importlib.import_module(module_name)
    assert mod is not None


def test_requirements_files_exist_and_contain_all_service_deps() -> None:
    """Verify that tracked requirement files declare all necessary third-party libraries."""
    project_root = Path(__file__).resolve().parents[2]
    req_file = project_root / "backend" / "requirements.txt"
    req_ml_file = project_root / "backend" / "requirements-ml.txt"
    pyproject_file = project_root / "backend" / "pyproject.toml"

    assert req_file.exists()
    assert req_ml_file.exists()
    assert pyproject_file.exists()

    req_text = req_file.read_text(encoding="utf-8")
    req_ml_text = req_ml_file.read_text(encoding="utf-8")
    pyproject_text = pyproject_file.read_text(encoding="utf-8")

    # Core dependencies
    for dep in ["fastapi", "uvicorn", "sqlalchemy", "alembic", "pymupdf", "python-docx", "lxml"]:
        assert dep in req_text.lower(), f"{dep} missing from backend/requirements.txt"
        assert dep in pyproject_text.lower(), f"{dep} missing from backend/pyproject.toml"

    # ML dependencies
    for dep in ["torch", "sentence-transformers", "faiss-cpu", "scikit-learn", "numpy", "transformers", "joblib"]:
        assert dep in req_ml_text.lower(), f"{dep} missing from backend/requirements-ml.txt"
        assert dep in pyproject_text.lower(), f"{dep} missing from backend/pyproject.toml"


def test_setup_dev_script_declares_core_and_ml_install() -> None:
    """Verify scripts/setup_dev.ps1 includes parameters for CoreOnly and installs ML deps."""
    project_root = Path(__file__).resolve().parents[2]
    setup_script = project_root / "scripts" / "setup_dev.ps1"
    assert setup_script.exists()

    content = setup_script.read_text(encoding="utf-8")
    assert "[switch]$CoreOnly" in content
    assert "backend/requirements-ml.txt" in content
    assert "backend/requirements.txt" in content


@pytest.mark.clean_install
def test_isolated_clean_install_core_only(tmp_path: Path) -> None:
    """Verify that an isolated virtualenv with ONLY backend/requirements.txt can import and load app."""
    import subprocess
    import sys

    project_root = Path(__file__).resolve().parents[2]
    venv_dir = tmp_path / "core_venv"
    subprocess.run(["uv", "venv", str(venv_dir)], check=True, capture_output=True)
    py_bin = (
        venv_dir
        / ("Scripts" if sys.platform == "win32" else "bin")
        / ("python.exe" if sys.platform == "win32" else "python")
    )
    subprocess.run(
        ["uv", "pip", "install", "-r", str(project_root / "backend" / "requirements.txt"), "--python", str(py_bin)],
        check=True,
        capture_output=True,
    )
    cmd = [
        str(py_bin),
        "-c",
        f"import sys; sys.path.insert(0, {str(project_root)!r}); from backend.app.main import app; assert app.title == 'ResearchMind AI'",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, f"Core-only app import failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"


@pytest.mark.clean_install
def test_isolated_clean_install_full_ml(tmp_path: Path) -> None:
    """Verify that an isolated virtualenv with full requirements (core + ML) installs and executes correctly.

    Verifies virtualenv prefix isolation, real Torch CPU tensor arithmetic, NumPy operations,
    an in-memory FAISS index, and SentenceTransformers/Transformers library imports.
    Note: Tokenizer and embedding service paths use controlled stubs and do not download or load
    real MiniLM model weights over the network.
    """
    import subprocess
    import sys

    project_root = Path(__file__).resolve().parents[2]
    venv_dir = tmp_path / "full_ml_venv"
    subprocess.run(["uv", "venv", str(venv_dir)], check=True, capture_output=True)
    py_bin = (
        venv_dir
        / ("Scripts" if sys.platform == "win32" else "bin")
        / ("python.exe" if sys.platform == "win32" else "python")
    )
    # Install core + ML dependencies using the isolated environment's interpreter
    res_install = subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "-r",
            str(project_root / "backend" / "requirements.txt"),
            "-r",
            str(project_root / "backend" / "requirements-ml.txt"),
            "--python",
            str(py_bin),
        ],
        capture_output=True,
        text=True,
    )
    assert res_install.returncode == 0, (
        f"Full ML install failed:\nSTDOUT: {res_install.stdout}\nSTDERR: {res_install.stderr}"
    )

    test_script = f"""
import sys
sys.path.insert(0, {str(project_root)!r})
assert sys.prefix.lower() != {str(project_root / ".venv").lower()!r}, 'Isolated test is not isolated from repo venv'
assert {str(venv_dir).lower()!r} in sys.prefix.lower() or {str(venv_dir).lower()!r} in sys.executable.lower()
import torch
t = torch.tensor([1.0, 2.0])
assert (t + t).tolist() == [2.0, 4.0]
import numpy as np
from backend.app.services.index_service import _get_faiss
faiss_mod = _get_faiss()
assert faiss_mod is not None
idx = faiss_mod.IndexFlatIP(4)
idx.add(np.eye(4, dtype=np.float32))
assert idx.ntotal == 4
import sentence_transformers
import transformers
assert sentence_transformers.__version__
assert transformers.__version__
from unittest.mock import MagicMock, patch
with patch("transformers.AutoTokenizer.from_pretrained") as mock_tok:
    tok_inst = MagicMock()
    tok_inst.model_max_length = 512
    mock_tok.return_value = tok_inst
    from backend.app.services.chunking_service import get_tokenizer
    assert get_tokenizer() is not None
with patch("sentence_transformers.SentenceTransformer") as mock_st:
    mock_st.return_value = MagicMock()
    from backend.app.services.embedding_service import get_embedding_model
    assert get_embedding_model() is not None
from backend.app.main import app
assert app.title == "ResearchMind AI"
print("FULL_ML_IMPORT_SUCCESS")
"""
    cmd = [str(py_bin), "-c", test_script]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, f"Full-ML app import failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}"
    assert "FULL_ML_IMPORT_SUCCESS" in res.stdout
