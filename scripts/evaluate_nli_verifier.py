"""ResearchMind AI — Semantic NLI Claim-Support Verifier Evaluation.

Evaluates AssistantService._is_claim_supported (with cross-encoder/nli-deberta-v3-xsmall
+ numeric/unit/polarity checks) against a balanced labeled benchmark of scientific
claim-evidence pairs and persists the measured metrics to docs/nli_verifier_evaluation.json.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.core.config import settings
from backend.app.services import nli_verifier
from backend.app.services.assistant_service import AssistantService

EVALUATION_CASES = [
    # Direct entailment
    {"id": "dir_1", "category": "direct_entailment", "expected": True, "premise": "The Transformer achieves 28.4 BLEU on the WMT 2014 English-to-German translation task.", "claim": "The Transformer achieves 28.4 BLEU on WMT 2014 English-to-German translation."},
    {"id": "dir_2", "category": "direct_entailment", "expected": True, "premise": "BERT is pre-trained using masked language modeling and next sentence prediction.", "claim": "BERT is pre-trained using masked language modeling and next sentence prediction."},
    {"id": "dir_3", "category": "direct_entailment", "expected": True, "premise": "Dropout with probability 0.1 was applied during training to prevent overfitting.", "claim": "Dropout with probability 0.1 was applied during training."},
    {"id": "dir_4", "category": "direct_entailment", "expected": True, "premise": "All experiments were evaluated on a single NVIDIA V100 GPU with batch size 32.", "claim": "Experiments were evaluated on a single NVIDIA V100 GPU with batch size 32."},
    # Paraphrase entailment (lexical gap)
    {"id": "para_1", "category": "paraphrase_entailment", "expected": True, "premise": "Our method reduces inference latency by 50% compared to the baseline.", "claim": "The proposed technique cuts decoding delay by 50% relative to the baseline."},
    {"id": "para_2", "category": "paraphrase_entailment", "expected": True, "premise": "The encoder maps an input sequence of symbol representations to continuous representations.", "claim": "An input sequence of symbols is transformed into continuous representations by the encoder."},
    {"id": "para_3", "category": "paraphrase_entailment", "expected": True, "premise": "Training took 12 hours on eight P100 GPUs.", "claim": "Eight P100 GPUs required 12 hours to finish training."},
    {"id": "para_4", "category": "paraphrase_entailment", "expected": True, "premise": "Removing positional encodings degrades translation quality on long sentences.", "claim": "Translation quality on long sentences worsens when positional encodings are omitted."},
    # Semantic contradiction
    {"id": "con_1", "category": "semantic_contradiction", "expected": False, "premise": "The sparse attention model outperforms the dense baseline on ImageNet.", "claim": "The sparse attention model underperforms the dense baseline on ImageNet."},
    {"id": "con_2", "category": "semantic_contradiction", "expected": False, "premise": "Increasing the context window improved recall across every dataset.", "claim": "Increasing the context window hurt recall across all datasets."},
    {"id": "con_3", "category": "semantic_contradiction", "expected": False, "premise": "The Transformer relies entirely on self-attention without recurrence.", "claim": "The Transformer depends heavily on recurrent layers."},
    {"id": "con_4", "category": "semantic_contradiction", "expected": False, "premise": "Fine-tuning converged within 3 epochs.", "claim": "Fine-tuning failed to converge after 3 epochs."},
    # Numeric / unit mismatch
    {"id": "num_1", "category": "numeric_mismatch", "expected": False, "premise": "The Transformer achieves 28.4 BLEU on WMT 2014 English-to-German.", "claim": "The Transformer achieves 29.4 BLEU on WMT 2014 English-to-German."},
    {"id": "num_2", "category": "numeric_mismatch", "expected": False, "premise": "The model improved accuracy by 4 points over the baseline.", "claim": "The model improved accuracy by 4% over the baseline."},
    {"id": "num_3", "category": "numeric_mismatch", "expected": False, "premise": "Precision is 91.2% and recall is 84.5%.", "claim": "Precision is 84.5% and recall is 91.2%."},
    {"id": "num_4", "category": "numeric_mismatch", "expected": False, "premise": "The delta in F1 score was +2.5%.", "claim": "The delta in F1 score was -2.5%."},
    # Neutral / unrelated
    {"id": "neu_1", "category": "unrelated_neutral", "expected": False, "premise": "BERT uses bidirectional Transformer encoders for pre-training.", "claim": "BERT was trained exclusively on biomedical radiology images."},
    {"id": "neu_2", "category": "unrelated_neutral", "expected": False, "premise": "We evaluate retrieval quality using Recall@5 and MRR.", "claim": "The authors released the dataset under an Apache 2.0 license."},
    {"id": "neu_3", "category": "unrelated_neutral", "expected": False, "premise": "BM25 provides strong lexical matching for exact technical terms.", "claim": "BM25 requires GPU acceleration for sparse scoring."},
    {"id": "neu_4", "category": "unrelated_neutral", "expected": False, "premise": "Atlas is a protein folding model.", "claim": "Atlas was released in 2024."},
]


def main() -> int:
    nli_verifier.reset_nli_cache()
    if not nli_verifier.is_nli_verifier_available():
        print("ERROR: NLI verifier is not available.", file=sys.stderr)
        return 1

    records = []
    tp = fp = tn = fn = 0
    t_start = time.perf_counter()

    for case in EVALUATION_CASES:
        t0 = time.perf_counter()
        supported, quote = AssistantService._is_claim_supported(case["claim"], case["premise"])
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        expected = bool(case["expected"])

        if supported and expected:
            tp += 1
        elif supported and not expected:
            fp += 1
        elif not supported and not expected:
            tn += 1
        else:
            fn += 1

        records.append(
            {
                "id": case["id"],
                "category": case["category"],
                "expected": expected,
                "predicted": supported,
                "correct": supported == expected,
                "latency_ms": round(elapsed_ms, 2),
                "quote": quote,
            }
        )

    total_ms = (time.perf_counter() - t_start) * 1000.0
    total = len(EVALUATION_CASES)
    accuracy = (tp + tn) / total
    precision = tp / max(1, tp + fp)
    recall = tp / max(1, tp + fn)
    false_support_rate = fp / max(1, fp + tn)

    report = {
        "model_name": settings.NLI_MODEL_NAME,
        "model_revision": settings.NLI_MODEL_REVISION,
        "entailment_threshold": settings.NLI_ENTAILMENT_THRESHOLD,
        "contradiction_threshold": settings.NLI_CONTRADICTION_THRESHOLD,
        "total_cases": total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "false_support_rate": round(false_support_rate, 4),
        "total_ms": round(total_ms, 2),
        "mean_ms_per_case": round(total_ms / total, 2),
        "cases": records,
    }

    out_path = PROJECT_ROOT / "docs" / "nli_verifier_evaluation.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    return 0 if accuracy >= 0.90 and fp == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
