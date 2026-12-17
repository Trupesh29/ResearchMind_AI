"""ResearchMind AI — Pinned Model & Tokenizer Asset Preparation / Verification CLI.

Usage:
    # Verify that pinned model and tokenizer assets are already cached locally (no network):
    .venv\\Scripts\\python.exe -m scripts.prepare_models --verify-only

    # Download (if needed) and verify pinned model and tokenizer assets:
    .venv\\Scripts\\python.exe -m scripts.prepare_models
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.core.runtime_profile import apply_cpu_thread_limits

apply_cpu_thread_limits()

from backend.app.core.config import settings
from backend.app.services import chunking_service as cs
from backend.app.services import embedding_service as es
from backend.app.services import nli_verifier


def prepare_or_verify(*, verify_only: bool, include_nli: bool = True) -> int:
    """Prepare or verify pinned tokenizer, embedding, and NLI verifier model assets."""
    model_name = settings.EMBEDDING_MODEL_NAME
    revision = settings.EMBEDDING_MODEL_REVISION

    if model_name != es.EMBEDDING_MODEL_NAME or revision != es.EMBEDDING_MODEL_REVISION:
        print(
            f"Actionable Error: Configured model/revision ({model_name} @ {revision}) does not match "
            f"supported baseline ({es.EMBEDDING_MODEL_NAME} @ {es.EMBEDDING_MODEL_REVISION}).",
            file=sys.stderr,
        )
        return 1

    prev_mode = os.environ.get("MODEL_ASSET_MODE")
    prev_hf_offline = os.environ.get("HF_HUB_OFFLINE")
    prev_tf_offline = os.environ.get("TRANSFORMERS_OFFLINE")
    os.environ["MODEL_ASSET_MODE"] = "offline" if verify_only else "online"
    if verify_only:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    else:
        os.environ.pop("HF_HUB_OFFLINE", None)
        os.environ.pop("TRANSFORMERS_OFFLINE", None)
    try:
        # Reset cached singletons so the check exercises the actual asset loader
        cs._tokenizer_instance = None
        es._embedding_model_instance = None

        tok = cs.get_tokenizer()
        model = es.get_embedding_model()
        assert tok is not None and model is not None

        if not verify_only:
            # Confirm offline/local-only verification succeeds after preparation
            os.environ["MODEL_ASSET_MODE"] = "offline"
            cs._tokenizer_instance = None
            es._embedding_model_instance = None
            cs.get_tokenizer()
            es.get_embedding_model()

        print(f"OK: Pinned embedding assets verified locally: {model_name} @ {revision}")

        if include_nli and getattr(settings, "NLI_VERIFIER_ENABLED", True):
            os.environ["MODEL_ASSET_MODE"] = "offline" if verify_only else "online"
            nli_verifier.reset_nli_cache()
            if not nli_verifier.is_nli_verifier_available(settings):
                raise RuntimeError(
                    f"Actionable Error: Could not load NLI verifier '{settings.NLI_MODEL_NAME}' "
                    f"at pinned revision '{settings.NLI_MODEL_REVISION}'. "
                    "Run '.venv\\Scripts\\python.exe -m scripts.prepare_models' with network access "
                    "(or pass --skip-nli if you intend to run with deterministic heuristic fallback)."
                )
            if not verify_only:
                os.environ["MODEL_ASSET_MODE"] = "offline"
                nli_verifier.reset_nli_cache()
                if not nli_verifier.is_nli_verifier_available(settings):
                    raise RuntimeError(
                        f"Offline verification failed for NLI verifier '{settings.NLI_MODEL_NAME}'."
                    )
            print(
                f"OK: Pinned NLI verifier assets verified locally: "
                f"{settings.NLI_MODEL_NAME} @ {settings.NLI_MODEL_REVISION}"
            )
        return 0
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        if prev_mode is None:
            os.environ.pop("MODEL_ASSET_MODE", None)
        else:
            os.environ["MODEL_ASSET_MODE"] = prev_mode
        if prev_hf_offline is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = prev_hf_offline
        if prev_tf_offline is None:
            os.environ.pop("TRANSFORMERS_OFFLINE", None)
        else:
            os.environ["TRANSFORMERS_OFFLINE"] = prev_tf_offline


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare or verify pinned ResearchMind AI model assets.")
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify pinned assets exist in local cache without network access.",
    )
    parser.add_argument(
        "--skip-nli",
        action="store_true",
        help="Skip verifying/preparing the optional semantic NLI verifier model.",
    )
    args = parser.parse_args()
    raise SystemExit(prepare_or_verify(verify_only=args.verify_only, include_nli=not args.skip_nli))


if __name__ == "__main__":
    main()
