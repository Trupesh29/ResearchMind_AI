# ResearchMind AI — Execution Checklist (Weeks 3–6)

Status: All Six-Week Local MVP modules implemented and hardened; Tier 1, Tier 2, and independent Tier 3 real-corpus gates ACCEPTED (33 PASS, 0 FAIL, 0 BLOCKED; governed warm latency 87.25 ms <= 750.00 ms under per-lookup SHA-256 cache verification).

---

## Week 3: Phase 5 & Phase 6 (Indexes, Retrieval, and Evaluation)

| Done | Task | Depends on | Verification / acceptance |
|---|---|---|---|
| [x] | 5.1 Ingestion handoff & runtime prerequisites | Phase 4 | Embedding model and FAISS environment verified |
| [x] | 5.2 Index manifest & membership schema | 5.1 | `EmbeddingIndex` and `IndexChunk` models and migrations |
| [x] | 5.3 Batch MiniLM embeddings | 5.2 | Pinned model, finite normalized vectors, sequence bounds |
| [x] | 5.4 Paired FAISS + BM25 snapshot | 5.3 | Coherent snapshot build from identical eligible chunk manifest |
| [x] | 5.5 Atomic publication & crash recovery | 5.4 | Atomic slot rename, fencing token validation, recoverability |
| [x] | 5.6 Delete/reprocess invalidation | 5.5 | Immediate query tombstone filtering, rebuild threshold |
| [x] | 5.7 Stage/status/retry integration | 5.5 | Real worker, Quality Center UI progress, race guards |
| [x] | Checkpoint: Phase 5 acceptance | 5.6, 5.7 | Recorded in `PHASE_5_VERIFICATION.md` (Commit `10dba89`) |
| [x] | 6.1 Define retrieval-only API contract | 5.2 | `POST /api/retrieval/query` route, schemas, workspace ownership |
| [x] | 6.2 Filtered candidate retrieval (Dense + Sparse) | 6.1 | Anti-starvation candidate filtering on selected papers, reference exclusion |
| [x] | 6.3 Reciprocal-Rank Fusion (RRF k=60) & diagnostics | 6.2 | Stable deduplication, raw & fused scores, timings, provenance |
| [x] | 6.4 Minimal evidence inspection UI | 6.3 | Source navigation, selection race protection, keyboard/narrow screen |
| [x] | 6.5 Evaluation fixtures (30–50 labeled queries) | 5.1 | Varied docs, unanswerable questions, split calibration / held-out |
| [x] | 6.6 Metric evaluation CLI (Recall@5, MRR, nDCG@10) | 6.3, 6.5 | Hand-verified metric calculations, latency measurement |
| [x] | 6.7 Baseline comparison & configuration freeze | 6.6 | Dense vs BM25 vs Hybrid evaluation reports |
| [x] | S1 Verify SciCite readiness | Independent | Data splits, labels (`method`, `background`, `result`), leakage checks |
| [x] | S2 Train majority & TF-IDF baselines | S1 | Training-only fit, validation metrics & confusion matrix |
| [x] | S3 Initial DistilBERT trial & resume check | S1 | Checkpoint, validation curves, interrupt/resume verified |
| [x] | Checkpoint: Week 3 acceptance | 6.4, 6.7, S3 | Real-worker demo evidence, metrics saved, Week 4 handoff |

---

## Week 4: Grounded Research Assistant & Classifier Acceptance

| Done | Task | Depends on | Verification / acceptance |
|---|---|---|---|
| [x] | 7.1 Assistant API & query rewriting | Week 3 | `POST /api/research/query`, conversation persistence, untrusted context framing |
| [x] | 8.1 Citation verification engine | 7.1 | Grounding check against source chunks, extraction of numerical/factual claims |
| [x] | 8.2 Calibrated abstention | 8.1 | Honest abstention on unanswerable queries with closest evidence |
| [x] | 9.1 Assistant UI & split workspace | 7.1, 8.2 | Side-by-side PDF/chat view, citation click jumps to PDF page |
| [x] | S4 Final SciCite evaluation on held-out test split | S3 | Final accuracy, macro-F1, confusion matrix persisted |
| [x] | Checkpoint: Week 4 acceptance | 9.1, S4 | Verified citations, working abstention, recorded model run |

---

## Week 5: Research Intelligence & Model Lab

| Done | Task | Depends on | Verification / acceptance |
|---|---|---|---|
| [x] | 10.1 Research Explorer & multi-style summaries | Week 4 | Simple, technical, methodology, results summaries with citations |
| [x] | 11.1 Two-paper comparison matrix | 10.1 | Comparative table with per-cell citations and non-comparable states |
| [x] | 12.1 Experiment intelligence extraction | 10.1 | Extracted conditions, measures, units, and source provenance |
| [x] | 13.1 Report Studio (DOCX generation) | 10.1, 11.1, 12.1 | Server-side docx export, status polling, authenticated download |
| [x] | 14.1 Model Lab UI | S4 | Real confusion matrix, learning curves, and baseline comparison |
| [x] | Checkpoint: Week 5 acceptance | 13.1, 14.1 | Exported DOCX verified, comparison verified, experiment records verified |

---

## Week 6: Hardening, Packaging & Release

| Done | Task | Depends on | Verification / acceptance |
|---|---|---|---|
| [x] | 15.1 Security audit & path isolation | Week 5 | Path traversal guards, prompt injection defense, CORS verification |
| [x] | 16.1 Comprehensive E2E regression suite | 15.1 | 429 automated tests (358 backend passed, 0 failed, 197 warnings, 338.19s, exit code 0; 71 frontend passed, exit code 0; live Chrome 12/12 PASS `2026-11-26T17:39:47Z`, exit code 0; historical 2026-11-21 / 2026-11-23 runs preserved) |
| [x] | 17.1 Accessibility & visual polish | 16.1 | Accessibility labels & aria attributes, responsive viewport verification (1440/768/375px) |
| [x] | 18.1 Performance profiling | 16.1 | Real-corpus cold-start (26.2s), v3.1.0 baseline warm-query (753.05 ms mean), governed Tier 3 sign-off warm-query (87.25 ms mean), and peak RSS (995.93 MB) recorded |
| [x] | 19.1 Local deployment packaging & final demo | 18.1 | Single-command launch, user guide, final release report in `docs/RELEASE_WEEK_6.md` |
| [x] | Checkpoint: Final Six-Week Local MVP Release Candidate | 19.1 | Tier 1, Tier 2, and independent Tier 3 gates PASS (33 PASS, 0 FAIL, 0 BLOCKED; `warm_query_ms.mean=87.25 ms <= 750.00 ms`; `evaluation_provenance='fresh_untouched_held_out'`); Overall Release Acceptance: ACCEPTED |

---

## Current Verification (2026-12-26 on `manav`, `663ae16` + audit fixes)

- **Pre-publication audit:** Fixed the defects listed in [PROJECT_WORKING_AUDIT.md](../docs/PROJECT_WORKING_AUDIT.md) section 4a, with regression tests.
- **Backend:** `.venv\Scripts\python.exe -m pytest -q` -> **426 passed, 2 deselected** (`282.47s`, exit code `0`).
- **Frontend:** Vitest **8/8 files, 83/83 tests**; `lint`, `typecheck`, `format:check`, and `build` all exit code `0`.
- **Browser:** `run_browser_suite.ps1 -RequireWeek6` on ports `18435`/`18436` -> **12/12 criteria PASS** (`3m10s`, exit code `0`).
- **Static:** targeted Ruff check and `git diff --check` clean, exit code `0`.
- **Unverified:** live hosted LLM connectivity (no authorized key tested).

## Historical Verification (2026-12-20 on `manav` @ `663ae16` + real-user audit fixes)

- **Real-user acceptance audit (live Chrome, ports `18435`/`18436`, disposable storage):** Verified end-to-end journeys with real public PDFs (`cohan_2019_structural_scaffolds.pdf` 11p/504KB cold `37.58s`, `karpukhin_2020_dpr.pdf` 13p/404KB warm `24.9s`), `scanned_unextractable_control.pdf` (`failed`), duplicate upload feedback, conversation reload persistence, grounded answers + citation navigation, out-of-domain abstention, comparison, DOCX export (`0.39s`, 39,103 bytes), Model Lab metrics, and `1440px`/`768px`/`375px` responsive layouts (`0` console/HTTP errors, `0` horizontal overflow). Fixed `evaluate_abstention_need` incidental single-term overlap in `assistant_service.py`, Assistant conversation reload persistence in `ResearchAssistantPage.tsx`, and Explorer ready-paper ordering + stale Overview copy in `ResearchExplorerPage.tsx`.
- **Backend pytest (fresh run on `663ae16` + fixes):** `.venv\Scripts\python.exe -m pytest -q` -> **408 passed, 2 deselected** (opt-in `clean_install`, `219.84s`, exit code `0`). Historical prior full-suite run: **407 passed, 2 deselected** (`239.90s`, exit code `0`).
- **Ruff & whitespace check:** `.venv\Scripts\ruff.exe check --select F821,F811,F841,E9 backend tests scripts` -> `All checks passed!`, exit code `0`; `git diff --check` -> clean, exit code `0`.
- **Model Asset Preparation & Verification:** `.venv\Scripts\python.exe -m scripts.prepare_models --verify-only` -> **PASS** (exit code `0`), verifying both `sentence-transformers/all-MiniLM-L6-v2` (`1110a243fdf4706b3f48f1d95db1a4f5529b4d41`) and `cross-encoder/nli-deberta-v3-xsmall` (`a150876415327c80daeff35ca6f68f5ed8cf5c24`).
- **Frontend Vitest / Lint / Typecheck / Format / Build (fresh run on `663ae16` + fixes):** **8/8 files (77/77 tests)** passed (`35.45s`), `eslint src` (`0` errors), `tsc --noEmit` (`0` errors), `prettier --check` (`All matched files use Prettier code style!`), `vite build` (`0` errors, `6.90s`), exit code `0`.
- **Frontend formatting reproducibility on Windows (`manav`):** Scoped [.gitattributes](../.gitattributes) (`frontend/src/**/*.{ts,tsx,css} text eol=lf`) verified via `git check-attr -a` (`text: set`, `eol: lf`), `npm --prefix frontend run format:check`, and `git diff --check`.
- **Fresh browser acceptance run (ports `18435`/`18436`):** Fixed `R4` workspace alignment in [browser_acceptance_journeys.py](../scripts/browser_acceptance_journeys.py) (ensure `researchmind_selected_workspace_id` matches `target_ws` before deep-linking to `/quality?paper=...`). `powershell -ExecutionPolicy Bypass -File scripts/run_browser_suite.ps1 -RequireWeek6 -BackendPort 18435 -FrontendPort 18436 -TimeoutSeconds 30` -> **12/12 criteria PASS** (`3m21s`, exit code `0`, [browser_verification_summary.json](../docs/browser_verification_summary.json)).
- **CodeRabbit Uncommitted Review:** `coderabbit review --agent --uncommitted --include-untracked` completed (`7m28s`, 35 files, 9 findings + 3 unverified); all actionable findings addressed and recorded in [PROJECT_WORKING_AUDIT.md](../docs/PROJECT_WORKING_AUDIT.md).
- **Historical & External Items:** `.venv\Scripts\python.exe -m pytest -m clean_install -q` (historical `6ee7917`: 2 passed, 392 deselected); `docs/nli_verifier_evaluation.json` (20-case NLI benchmark, 2026-12-07: `90.0%` acc, `0.0%` false-support); live hosted LLM connectivity remains unverified without external API keys.
