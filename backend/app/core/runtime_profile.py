"""ResearchMind AI — CPU Runtime Thread Profile Utilities.

Applies bounded BLAS/OpenMP thread limits before numerical libraries
(numpy, torch, faiss, sentence-transformers) are imported so that both
server processes and owned worker subprocesses avoid excessive thread-pool
allocations on local CPU hosts, while respecting explicit user overrides.
"""

from __future__ import annotations

import os

DEFAULT_CPU_THREAD_LIMIT: str = "1"
CPU_THREAD_ENV_VARS: tuple[str, ...] = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS")


def apply_cpu_thread_limits(*, force: bool = False) -> dict[str, str]:
    """Set default CPU thread limits if unset (or overwrite if force=True).

    Explicit user-provided environment variables are preserved unless force=True.
    Returns the effective thread configuration for diagnostics.
    """
    for var_name in CPU_THREAD_ENV_VARS:
        if force or not os.environ.get(var_name):
            os.environ[var_name] = DEFAULT_CPU_THREAD_LIMIT
    return get_effective_cpu_runtime_profile()


def get_effective_cpu_runtime_profile() -> dict[str, str]:
    """Return effective CPU thread and HuggingFace offline environment values."""
    return {
        "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS", ""),
        "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS", ""),
        "MODEL_ASSET_MODE": os.environ.get("MODEL_ASSET_MODE", ""),
        "HF_HUB_OFFLINE": os.environ.get("HF_HUB_OFFLINE", ""),
        "TRANSFORMERS_OFFLINE": os.environ.get("TRANSFORMERS_OFFLINE", ""),
    }
