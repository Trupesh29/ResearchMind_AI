# ResearchMind AI — Six-Week Local MVP Release & Sign-Off

**Document status:** Historical engineering snapshot; the 2026-11-26 acceptance evidence is associated with release revision `a2f4517c5c73799af2d409f3c5b2da0354b59ca8` (`docs/user_acceptance_report.json` → `code_baseline.head_sha`). It does not establish acceptance of later source changes without a rerun.
**Date:** 2026-11-21  
**Release Checkpoint:** Final Six-Week Local MVP  
**Branch:** `manav`  
**Status:** ACCEPTED LOCAL MVP RELEASE (Weeks 1 through 6 Core Capabilities Implemented; Tier 1, Tier 2, and Independent Tier 3 Real-Corpus Gates Passed)


---

## 1. Executive Summary

ResearchMind AI is a locally executable scientific paper intelligence and synthesis system. Over a six-week progressive engineering roadmap, the system was developed, hardened, benchmarked, and verified:

1. **Week 1 (Core Foundation):** SQLite relational schema, FastAPI backend, paper file storage, chunk models, and basic workspace management.
2. **Week 2 (Document Ingestion & Parsing):** PyMuPDF-based text and block extraction, bounding-box tracking, section boundary detection, quality evaluation, and Quality Center UI.
3. **Week 3 (Hybrid Retrieval & Scientific ML Baselines):** Paired versioned indexes (`all-MiniLM-L6-v2` dense vectors via FAISS `IndexFlatIP` + sparse BM25Okapi), Reciprocal-Rank Fusion ($k=60$), anti-starvation candidate filtering, and SciCite classification dataset verification with baseline models.
4. **Week 4 (Grounded Research Assistant & Classifier Acceptance):** Conversational assistant API with untrusted source filtering, claim-level citation verification, calibrated honest abstention on out-of-scope queries, side-by-side split workspace UI, and held-out test split evaluation (81.62% test accuracy, 0.7977 macro-F1).
5. **Week 5 (Research Intelligence & Model Lab):** Multi-style summaries (Simple, Technical, Methodology, Results) with DB caching, two-paper comparison matrix with comparability guards, basic experiment intelligence extraction, server-side DOCX report generation (`python-docx`), and Model Lab dashboard.
6. **Week 6 (Hardening, Packaging & Local Release):** Path traversal defenses, SQL injection prevention via ORM parameterization, accessibility labels on interactive elements, low-footprint local execution design, sub-100ms warm retrieval latency, 290+ automated regression tests (100% pass), and single-command local deployment.

---

## 2. Architecture & Functional Components

```
+-----------------------------------------------------------------------------------+
|                            ResearchMind AI Architecture                           |
+-----------------------------------------------------------------------------------+
|                                                                                   |
|  [ React 18 + Vite Frontend (Port 5173) ]                                         |
|  * Library & Multi-file Upload Dropzone                                           |
|  * Quality Center (6-stage Ingestion Pipeline & Chunk Coordinates)                |
|  * Grounded Research Assistant (Split Workspace: PDF Viewer + Grounded Chat)     |
|  * Research Explorer (Multi-Style Summaries & 2-Paper Comparison Matrix)          |
|  * Model Lab (SciCite Classification Telemetry & Confusion Matrix)                |
|                                                                                   |
|                                 | (HTTP / REST)                                   |
|                                 v                                                 |
|  [ FastAPI Backend (Port 8000) ]                                                  |
|  * Papers & Ingestion API (/api/papers)                                           |
|  * Hybrid Retrieval Engine (/api/retrieval/query - Dense + BM25 + RRF k=60)       |
|  * Research Assistant Service (/api/research/query - Grounding & Abstention)       |
|  * Research Intelligence Service (/api/explorer, /api/comparison, /api/reports)   |
|  * Model Lab Telemetry Service (/api/model-lab/reports)                           |
|                                                                                   |
|                                 |                                                 |
|                                 v                                                 |
|  [ Local Storage & Data Engines ]                                                 |
|  * SQLite with WAL Mode & Foreign Keys Enabled                                    |
|  * Paired Indexes (FAISS IndexFlatIP 384d + BM25 Okapi Snapshots)                 |
|  * Local Models (sentence-transformers/all-MiniLM-L6-v2, SciCite Baselines)       |
|  * DOCX Report Export Engine (python-docx)                                        |
+-----------------------------------------------------------------------------------+
```

---

## 3. Comprehensive Verification Matrix

### Automated Test Coverage (429 Tests — 358 Current Backend + 71 Current Frontend)
- **Backend Unit & Integration Test Suite (`.venv\Scripts\python.exe -m pytest -q`):** **358 passed, 0 failed, 197 warnings in 338.19s (0:05:38), exit code 0** (verified 2026-11-26, including 5 new tests in `test_runtime_profile_and_models.py` for CPU thread limits, worker inheritance, and model-asset modes).
  - Acceptance gate tier & provenance contracts: 23 tests (`test_acceptance_gate.py`)
  - Core database & check constraints: 20 tests (`test_database.py`)
  - Workspace management & isolation: 10 tests (`test_workspaces_api.py`)
  - Paper ingestion & range requests: 8 tests (`test_papers_api.py`)
  - Processing & multi-run fencing: 21 tests (`test_phase3_processing.py`: 18, `test_phase4_processing.py`: 3)
  - Token-safe chunking & proxy concurrency: 15 tests (`test_chunking.py`)
  - Index publication, caching & crash recovery: 39 tests (`test_phase5_indexing.py`)
  - Canonical worker fencing exception identity & handling: 2 tests (`test_worker_fencing_canonical.py`)
  - Scoped hybrid retrieval & metrics: 13 tests (`test_phase6_retrieval.py`: 6, `test_retrieval_metrics.py`: 7)
  - SciCite intent classification & baseline artifacts: 4 tests (`test_scicite_classification.py`)
  - Sectioning & header/footer detection: 4 tests (`test_sectioning.py`)
  - System health, migration & error envelope: 12 tests (`test_system_api.py`)
  - Grounded Assistant, abstention & citations: 11 tests (`test_week4_assistant.py`)
  - Research Intelligence & DOCX Export: 12 tests (`test_week5_intelligence.py`)
  - Security & request size limits: 22 tests (`test_phase2_fixes.py`)
  - Dependency injection & bootstrap & config: 18 tests (`test_bootstrap.py`: 4, `test_config.py`: 7, `test_dependency_injection.py`: 7)
  - Browser verification runner assertions: 93 tests (`test_browser_runner.py`, including bounded outer timeout cleanup & diagnostics regression test)
  - Launcher startup & forced-teardown port release: 3 tests (`test_launcher_script.py`)
  - Clean-install core & full-ML contracts: 15 tests (`test_clean_install_imports.py`)
- **Frontend Test Suite (`npm --prefix frontend test -- --run`):** **71 tests passed across 8 test files, 0 failed** in `47.53s`, exit code `0` (verified 2026-11-26; historical baseline also 71/71 on 2026-11-21).
- **Frontend Production Build (`npm --prefix frontend run build`):** **1,956 modules transformed**, built in `5.64s`, exit code `0` (verified 2026-11-26).
  - `src/test/navigation.test.tsx` (3 tests)
  - `src/test/api-status.test.tsx` (3 tests)
  - `src/test/mobile-nav.test.tsx` (3 tests)
  - `src/test/routes.test.tsx` (18 tests)
  - `src/test/library.test.tsx` (16 tests)
  - `src/test/quality-center.test.tsx` (23 tests)
  - `src/test/assistant.test.tsx` (3 tests)
  - `src/test/intelligence.test.tsx` (2 tests)
- **Historical Live Browser Acceptance Suite (`scripts/run_browser_suite.ps1 -RequireWeek6 -BackendPort 51335 -FrontendPort 51336 -TimeoutSeconds 30` using built-in `-CpuProfile single-thread` and `-ModelAssetMode offline` defaults):** **12/12 criteria passing (100%)**, exit code `0`, in Google Chrome across Desktop 1440px, Tablet 768px, and Mobile 375px viewports (recorded `2026-11-26T17:39:47Z` for release revision `a2f4517c5c73799af2d409f3c5b2da0354b59ca8`; `runtime_profile` recorded in `docs/browser_verification_summary.json`; historical prior 12/12 run recorded `2026-11-23T06:00:23Z`; screenshots in `artifacts/browser_verification/screenshots/`). The browser summary itself does not record a source revision; the revision is identified by the aligned acceptance report baseline. This is not acceptance of current source absent a rerun.
  - All 9 real-user journeys verified: Workspace creation/switching (J1), visible upload to ready (J2), PDF viewer modal navigation (J3), selected-paper hybrid retrieval (J4), grounded assistant citations & honest abstention (J5), Explorer summaries & 2-paper comparison (J6), DOCX report generation & verified download (J7), Model Lab evaluation metrics (J8), and route history/refresh persistence (J9).
  - All 7 operational recoveries verified: Backend offline alert and reconnection recovery (R1), workspace switching during delayed in-flight requests (R2), rapid repeated submissions boundary guard (R3), stale view non-existent resource graceful error envelope (R4), worker interruption & restart recovery (R5), refresh during active ingestion processing (R6), and corrupt/missing index error alert and recovery (R7).
  - Summaries saved to `docs/browser_verification_summary.json` and `artifacts/browser_verification/browser_verification_summary.json`.

- **API & Pipeline Integration Verification (`scripts/test_user_acceptance.py`):** **33 PASS, 0 FAIL, 0 BLOCKED, 0 NOT_RUN (Runner Scope: PASS, Overall Release: ACCEPTED).** Verified 2026-11-26T12:33:02Z.
  - Tier 1 (Single-Paper Integration Pilot): PASS ✅
  - Tier 2 (Two-Paper Operational Pilot): PASS ✅
  - Tier 3 (Full Phase 6 Real Corpus Retrieval Acceptance): PASS ✅ (10/10 `validate_tier_3_evidence` criteria PASS via `docs/real_corpus_retrieval_benchmark_tier3_independent.json`, `evaluation_provenance='fresh_untouched_held_out'`, Hybrid Recall@5 `0.9062`, MRR@10 `0.8058`, nDCG@10 `0.8090`, governed `warm_query_ms.mean=87.25 ms <= 750.00 ms` under per-lookup SHA-256 cache verification)

  - Behavioral checks vs Tier Bookkeeping: The accepted report records 33 dictionary entries: **29 independent behavioral integration checks** and **4 tier bookkeeping/status entries**. All 33 are PASS.
  - Corpus: Paper A — real PDF "The current state of open access" (arXiv 2511.13754v1, 153 kB, 4 pages, SHA256 `a29a32a9…`, `real_research_paper`, `review_status="reviewed"`). Paper B — real PDF "Structural Scaffolds for Citation Intent Classification in Scientific Publications" (ACL Anthology N19-1361, SHA256 `01a4727c45…`, `real_research_paper`, `review_status="reviewed"`).
  - Contracts verified: 384-dimensional finite unit-norm MiniLM (`all-MiniLM-L6-v2`, revision `1110a243`) embeddings, paired FAISS FlatIP (13 items, 384-dim) and BM25 (13 items) artifact loading with matching SQLite chunk IDs, PyMuPDF provenance of 13 chunks against original PDF page text, assistant citations grounded against source chunks (2 citations verified), calibrated honest abstention on out-of-domain query, DOCX report (25 paragraphs, 2 tables) generated and downloaded, stored path traversal HTTP 403 guard, and 8 input validation / deletion / sanitizer contracts.
  - Fail-closed gate architecture: Enforces explicit required assertions per tier (23 for Tier 1, 27 for Tier 2). Missing, empty, NOT_RUN, BLOCKED, or unknown assertions cause tier evaluation to fail closed. Provenance reviews are strictly bound to file SHA-256 (`review_hash == sha256`); mismatched or missing hashes prevent qualification. Arbitrary `--paper-a` inputs dynamically derive page limits and require manifest evaluation questions to prevent false passes.
  - Corpus manifest and persistent reports saved to `docs/user_acceptance_report.json` and `artifacts/acceptance_report.json`.
  - Gate outcomes: No gate is blocked or unresolved in the accepted report. Tier 1, Tier 2, and Tier 3 all have status `PASS`; unresolved gates is `{}`.

> [!NOTE]
> **Verification Contracts & Separate Follow-Up Work:**
> 1. **Accepted gate requirements:**
>    - **Tier 1 (Single-Real-Paper Integration Pilot — PASS):** Verified against reviewed real paper `c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf`.
>    - **Tier 2 (Two-Real-Paper Operational Pilot — PASS):** Verified against two distinct reviewed real papers, including Cohan et al. as Paper B.
>    - **Tier 3 (Full Phase 6 Retrieval Acceptance — PASS):** Verified the accepted independent evidence for five reviewed real documents and the frozen fresh held-out set.
>    - **Overall Sign-Off:** `ACCEPTED`; the 33 report assertions are all PASS and 0 are BLOCKED or NOT_RUN.
> 2. **Unresolved work, not an unresolved gate:** Future corpus expansion and additional benchmark revisions are separate release-work items and must not retroactively alter the accepted snapshot.
> 2. **Clean-Install Contracts:** Both isolated core-only (`backend/requirements.txt`) and full-ML (`backend/requirements-ml.txt`) environments are verified via `test_clean_install_imports.py` and aligned with `backend/pyproject.toml` and `scripts/setup_dev.ps1`. Tokenizer and embedding loader paths execute controlled stubs without remote weight downloads.
> 3. **Launcher Process Contract:** `scripts/start_local.ps1` provides dual-process launching. In `test_launcher_script.py`, the external `taskkill /T /F` teardown test verifies that forced process-tree termination frees ports within 5s; this timing guarantee does not cover the launcher's internal cleanup, graceful window close, or Ctrl+C path, which the test harness does not exercise.

---

## 4. Benchmark Results & Frozen Evaluation Metrics

### 1. Hybrid Retrieval Engine Benchmark (35 Fixtures across 5 Domains)
- **Calibration Split (20 Questions):**
  - Recall@5: **0.9333**
  - MRR@10: **0.9333**
  - nDCG@10: **0.9144**
  - Mean Latency: **33.73 ms** (< 100ms budget)
- **Held-Out Split (15 Questions):**
  - Recall@5: **1.0000**
  - MRR@10: **1.0000**
  - nDCG@10: **0.9817**

### 2. SciCite Citation Intent Classification (1,861 Held-Out Test Samples)
- **Official Dataset:** 8,243 train, 916 dev, 1,861 held-out test. 0 text leakage across splits.
- **Model:** Frozen TF-IDF (15,000 features, 1-2 ngrams) + Logistic Regression.
- **Test Accuracy:** **0.8162** (81.62%)
- **Macro-F1:** **0.7977** (79.77%)
- **Weighted-F1:** **0.8190**
- **Per-Class Breakdown:**
  - `background`: Precision 0.8782 | Recall 0.8024 | F1 **0.8386** (Support: 997)
  - `method`: Precision 0.8319 | Recall 0.8182 | F1 **0.8250** (Support: 605)
  - `result`: Precision 0.6310 | Recall 0.8649 | F1 **0.7296** (Support: 259)
- **DistilBERT Trial:** Step 15 checkpoint verified, simulated interrupt and resume verified.

---

## 5. Security Hardening & Defenses

1. **Filesystem & Path Traversal Guards:**
   - All file streaming (`GET /api/papers/{id}/file`) and DOCX downloads (`GET /api/reports/{id}/download`) enforce canonical path resolution (`.resolve()`) and strict `.relative_to(BASE_DIR)` checks, preventing path escape (`../`).
2. **SQL Injection Defenses:**
   - 100% of database interactions utilize SQLAlchemy 2.0 ORM expressions and parametrized `select()` constructs; zero raw concatenated string queries.
3. **Untrusted Content Sanitization & Grounding:**
   - Document chunks are filtered for prompt injection payloads before processing. Grounded answer generation strictly verifies claim sentences against source chunks, requiring lexical support, numeric consistency, and polarity agreement to prevent unsourced claims.
4. **CORS & Network Isolation:**
   - CORS explicitly locked to configurable origins (`http://localhost:5173`, `http://127.0.0.1:5173`); unverified external origins rejected.
5. **Memory & Hardware Constraints:**
   - Designed for local CPU execution with lazy module loading to minimize cold startup overhead and memory footprint.

---

## 6. Local Quick-Start Guide

### Prerequisites & Model Asset Preparation
- Python 3.12+ (virtual environment at `.venv`)
- Node.js 18+ and npm (inside `frontend/`)
- **Verify or prepare pinned model assets (`sentence-transformers/all-MiniLM-L6-v2` @ `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`):**
```powershell
# Verify pinned model and tokenizer exist in local cache (no network):
.venv\Scripts\python.exe -m scripts.prepare_models --verify-only

# Download and verify pinned assets when network access is allowed:
.venv\Scripts\python.exe -m scripts.prepare_models
```

### Single-Command Launch (Default Local CPU Profile)
```powershell
# Applies CpuProfile=single-thread (OPENBLAS_NUM_THREADS=1, OMP_NUM_THREADS=1)
# and ModelAssetMode=cache_first (local cache first, zero remote checks when cached):
powershell -ExecutionPolicy Bypass -File scripts/start_local.ps1

# Strictly offline mode (fails with actionable error if pinned cache is missing):
powershell -ExecutionPolicy Bypass -File scripts/start_local.ps1 -ModelAssetMode offline

# Explicit online preparation mode (allows downloading pinned revision if missing):
powershell -ExecutionPolicy Bypass -File scripts/start_local.ps1 -ModelAssetMode online

# Custom CPU thread override (or set $env:OPENBLAS_NUM_THREADS / $env:OMP_NUM_THREADS before launch):
powershell -ExecutionPolicy Bypass -File scripts/start_local.ps1 -CpuProfile custom
```

### Access Endpoints
- **Web User Interface:** [http://127.0.0.1:5173](http://127.0.0.1:5173)
- **FastAPI Backend API:** [http://127.0.0.1:8000](http://127.0.0.1:8000)
- **Interactive Swagger Docs:** [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- **Readiness Healthcheck:** [http://127.0.0.1:8000/api/ready](http://127.0.0.1:8000/api/ready)

---

## 7. Final Acceptance Sign-Off

All planned deliverables across all six weekly build phases have their core architecture implemented and unit/integration verified:
- [x] Week 1: Core Foundation & Data Layer (Unit & integration verified)
- [x] Week 2: Ingestion Engine & Quality Center (Unit & integration verified)
- [x] Week 3: Paired Indexing, Hybrid Retrieval & SciCite Baselines (Unit and real-corpus Tier 1/Tier 2/Tier 3 gates verified; independent Tier 3 `fresh_untouched_held_out` passed all 10 criteria with `warm_query_ms.mean=87.25 ms <= 750.00 ms`)
- [x] Week 4: Grounded Research Assistant & Test Split Acceptance (Unit & integration verified; held-out test split accepted)
- [x] Week 5: Research Explorer, Comparison Matrix, DOCX Reports & Model Lab (Unit & integration verified)
- [x] Week 6: Production Hardening, Launcher & Full Regression (Unit & integration verified; clean-install decoupled)

**Historical sign-off:** The six-week local MVP acceptance snapshot is associated with release revision `a2f4517c5c73799af2d409f3c5b2da0354b59ca8`. Its recorded evidence includes the backend regression suite (`358 passed, 0 failed, 197 warnings in 338.19s`), frontend Vitest (`71/71`), production build (`5.64s`), live Chrome browser acceptance (`12/12` at `2026-11-26T17:39:47Z`), Tier 1, Tier 2, and independent Tier 3 real-paper gates (`33 PASS, 0 FAIL, 0 BLOCKED`), and governed warm-query latency (`87.25 ms` mean, `<= 750.00 ms`) under per-lookup SHA-256 index verification. These historical results do not assert that the current source tree has passed; acceptance of later changes requires rerunning the applicable checks. Historical `2026-11-21` frontend and `2026-11-23T06:00:23Z` browser records remain preserved.

### Current Working Tree Verification (2026-12-07)
- **Backend pytest suite:** `.venv\Scripts\python.exe -m pytest -q` -> **396 passed, 2 deselected** (opt-in `clean_install` tests excluded by default `addopts`), `203 warnings`, `206.89s`, exit code `0`.
- **Isolated clean-install tests (`6ee7917`):** `.venv\Scripts\python.exe -m pytest -m clean_install -q` -> **2 passed, 392 deselected**, `1 warning`, exit code `0` (`232.15s`, verifying both `test_isolated_clean_install_core_only` and `test_isolated_clean_install_full_ml`).
- **Frontend Vitest suite:** `npm --prefix frontend test -- --run` -> **8/8 files, 74/74 tests passed**, exit code `0`.
- **Frontend static checks & build:** `npm --prefix frontend run lint` (`0` errors), `npm --prefix frontend run typecheck` (`tsc --noEmit`, `0` errors), `npm --prefix frontend run build` (`vite build`, `5.36s`), exit code `0`.
- **Live Chrome browser acceptance (`-RequireWeek6`):** `powershell -ExecutionPolicy Bypass -File scripts/run_browser_suite.ps1 -RequireWeek6 -BackendPort 51435 -FrontendPort 51436 -TimeoutSeconds 30` -> **12/12 criteria PASS** (`3m48s`), exit code `0` (`docs/browser_verification_summary.json`).
- **Live local app verification (`scripts/start_local.ps1` on `127.0.0.1:8000` / `5173` + `worker.main`):** Verified `upload -> ready`, Quality Center selection restoration across navigation and reload, grounded citations with `verification_mode="nli+numeric"`, and abstention with `verification_mode="not_applicable"` on a disposable workspace (cleaned up afterward; user's `Stream WS` preserved).
- **Ruff targeted check:** `.venv\Scripts\ruff.exe check --select F821,F841,E9 backend tests scripts` -> `All checks passed!`, exit code `0`.
- **CodeRabbit CLI review:**
  - Prior sandboxed CLI runs failed with `con_err: webSocket connection failed`.
  - User-provided external terminal screenshot: `coderabbit review --committed --base-commit a2f4517` completed, reviewing **97 files** with **no findings** (binary PDFs excluded).
  - Subsequent uncommitted edits (`backend/app/services/nli_verifier.py`, `assistant_service.py`, `QualityCenterPage.tsx`, `ResearchAssistantPage.tsx`, `start_local.ps1`, docs) were blocked in the sandboxed CLI (`con_err: webSocket connection failed`) and still require `coderabbit review --uncommitted --include-untracked` outside the sandbox.
- **Grounded Assistant & Hosted Provider Scope:** `GENERATOR_PROVIDER` defaults to `"mock"` (offline extractive synthesis); hosted `openai`, `openai_compatible`, and `anthropic` HTTP paths are implemented and verified with mocked responses (`tests/backend/test_week4_assistant.py`), while live hosted generation remains unverified without credentials. Claim verification runs `cross-encoder/nli-deberta-v3-xsmall` (`a150876415327c80daeff35ca6f68f5ed8cf5c24`) + numeric/unit/polarity checks (`docs/nli_verifier_evaluation.json`: 20 labeled cases, `90.0%` accuracy, `0.0%` false-support rate) and exposes per-response `verification_mode` (`nli+numeric`, `heuristic_fallback`, `mixed`, `not_applicable`) in API and UI.
