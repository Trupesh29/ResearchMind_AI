# ResearchMind AI — Working & Requirements Audit

**Audit Date:** 2026-12-26 (pre-publication audit on `manav`, base `663ae16`; prior real-user acceptance audit 2026-12-20)
**Audited HEAD:** `663ae16` (`manav`, in sync with `origin/manav`) + real-user audit fixes (`evaluate_abstention_need` whole-word/coverage guard, Assistant `sessionStorage`/`localStorage` conversation reload persistence, Explorer ready-first paper ordering & Overview copy, `routes.test.tsx` heading assertion, and `R4` workspace alignment in `browser_acceptance_journeys.py`) + the 2026-12-26 fixes listed in section 4a
**Preserved Files:** `workflow.md` (`0f258edc364e0e096aedf4fcae34cab08a38a74b`), `test_pdf.pdf`, real `data/researchmind.db`, and frozen evaluation artifacts.

---

## 1. How the Application Actually Works

1. **Local Launch & Runtime Profile:**
   - [scripts/start_local.ps1](../scripts/start_local.ps1) applies single-thread CPU limits and `MODEL_ASSET_MODE` (`cache_first` default), validates `alembic` head (`0013_add_intelligence_reports_and_summaries`), starts the standalone worker (`python -m worker.main`), FastAPI backend (`uvicorn backend.app.main:app`), and Vite frontend (`npm run dev`), and tears down owned process trees on exit.
   - `backend/app/core/runtime_profile.py` and `backend/app/services/model_assets.py` enforce pinned model revisions and offline/cache-first loading.
2. **Workspace, Upload & Durable Ingestion Pipeline:**
   - Workspaces and PDF uploads (`POST /api/papers`) validate `%PDF-` magic bytes, size bounds, openability, and SHA-256 duplicates, storing source PDFs under `data/pdfs/` and queueing durable `ProcessingJob` rows.
   - `worker/engine.py` executes 6 decoupled stages (`validating` → `extracting` → `sectioning` → `chunking` → `embedding` → `indexing`) with short DB transactions, UUID `claim_token` fencing, heartbeat lease recovery, `.publication_slot` serialization, and atomic `v{version}` index promotion.
3. **Hybrid Retrieval & Index Integrity:**
   - `backend/app/services/index_service.py` pairs FAISS `IndexFlatIP` (384-d L2-normalized `all-MiniLM-L6-v2`) and BM25 with per-lookup SHA-256 checksum verification, single-flight loading, and DB membership matching.
   - `backend/app/services/retrieval_service.py` runs dense top-30 + sparse top-30 + Reciprocal-Rank Fusion (`k=60`), scoped strictly by `workspace_id` and `selected_paper_ids`, excluding references by default.
4. **Grounded Assistant, Semantic NLI Verification & Fallback:**
   - [backend/app/core/config.py](../backend/app/core/config.py) configures `GENERATOR_PROVIDER="mock"` (`GENERATOR_API_KEY=""`, no `.env` file). Answer synthesis in [assistant_service.py](../backend/app/services/assistant_service.py) (`AssistantService.generate_grounded_answer`) is **offline extractive**, not hosted LLM generation.
   - Claim verification in `AssistantService._is_claim_supported` now invokes [nli_verifier.py](../backend/app/services/nli_verifier.py) (`cross-encoder/nli-deberta-v3-xsmall` @ `a150876415327c80daeff35ca6f68f5ed8cf5c24`, thresholds `0.55`) **plus** deterministic numeric/unit (`_number_context`) and signed-polarity (`_is_term_negated`) checks. Comparison mode strips leading `paper_title:` prefixes before NLI scoring.
   - When `NLI_VERIFIER_ENABLED=False` or NLI weights are absent in `offline`/`cache_first` mode, `AssistantService` logs a warning, falls back safely to deterministic bigram/lexical heuristics, and exposes the executed path via `verification_mode` (`heuristic_fallback` / `mixed`) in the API and UI.
5. **Explorer, Comparison, Experiments, DOCX Reports & Model Lab:**
   - `backend/app/services/intelligence_service.py` and `backend/app/api/intelligence.py` generate multi-style cited summaries, two-paper comparison matrices, extracted experiment/metric records, and server-side `.docx` reports (`GET /api/reports/{id}/download`).
   - `frontend/src/pages/ModelLabPage.tsx` reads stored SciCite baseline and DistilBERT training runs from `data/models/scicite`.
6. **Frontend Routing, Selection Persistence & Concurrency Guards:**
   - [QualityCenterPage.tsx](../frontend/src/pages/QualityCenterPage.tsx) persists selected paper per workspace in `sessionStorage` (`researchmind_quality_paper:<wsId>`) and synchronizes polled `statusData.status` back into `papers` state.
   - [ResearchAssistantPage.tsx](../frontend/src/pages/ResearchAssistantPage.tsx) uses `AbortController` and `activeReqIdRef`/`workspaceGenerationRef` guards to cancel/ignore stale retrieval responses across workspace switches.
   - [Sidebar.tsx](../frontend/src/components/layout/Sidebar.tsx), [Topbar.tsx](../frontend/src/components/layout/Topbar.tsx), `QualityCenterPage.tsx`, and `ModelLabPage.tsx` removed obsolete development-phase badges.

---

## 2. Requirement-to-Evidence Table

| Requirement | Owning Implementation | Executable Check | Observed Result | Gap / Status |
|---|---|---|---|---|
| Local launcher (DB, worker, API, UI, teardown) | `scripts/start_local.ps1` | `pytest tests/backend/test_launcher_script.py -v` | **10/10 PASS** (91.80s, exit `0`) | Verified (`worker.main` now started) |
| Workspace, PDF upload, 6-stage worker, Quality Center persistence & status sync | `backend/app/api/papers.py`, `worker/engine.py`, `QualityCenterPage.tsx` | `run_browser_suite.ps1 -RequireWeek6` (`phase2`, `phase4`, `R5`, `R6`) + `routes.test.tsx` | **PASS** (`12/12` browser criteria; `19/19` `routes.test.tsx`) | Verified |
| Hybrid retrieval, workspace/paper isolation & SHA-256 index integrity | `index_service.py`, `retrieval_service.py` | `run_browser_suite.ps1 -RequireWeek6` (`J4`, `R2`, `R7`) + prior `pytest -q` (`392 passed`) | **PASS** (`12/12` browser criteria; `392` on `6ee7917`) | Verified |
| Grounded answers, citations, abstention & semantic NLI claim verification | `assistant_service.py`, `nli_verifier.py`, `ResearchAssistantPage.tsx` | `evaluate_nli_verifier.py` + `test_week4_assistant.py` + `assistant.test.tsx` + browser `J5` | `test_week4_assistant.py` **38/38 PASS** (atomic `_NliBundle` race, `[12]` & `[2]` pub-ref collision avoidance across renumbered & generator-assigned IDs, cross-page Page 2 resolution, multi-claim `[1]` marker renumbering, cross-boundary `page_end`, multi-page abstention); `assistant.test.tsx` **8/8 PASS**; 20-case NLI eval: **90% acc, 0% false-support**; browser `J5` (`is_abstention=False`, source-aware page/quote, true `(1, 2)` cross-page UI navigation to Page 2, abstention closest-evidence distinction) **PASS** | Fallback is exposed via `verification_mode` (`heuristic_fallback`/`mixed`); 20-case eval is targeted, not full corpus NLI |
| Hosted LLM generation (`ROADMAP.md` / `WEEKLY_BUILD_PLAN.md`) | `config.py`, `assistant_service.py` | `GET http://127.0.0.1:8000/api/ready` + `config.py` | `generator.provider="mock"`, no `.env`/API key | **Unmet for hosted LLM:** uses offline extractive synthesis |
| Explorer summaries, comparison, experiments, DOCX export & Model Lab | `intelligence_service.py`, `ResearchExplorerPage.tsx`, `ModelLabPage.tsx` | `run_browser_suite.ps1 -RequireWeek6` (`J6`, `J7`, `J8`, `J9`) + `intelligence.test.tsx` | **PASS** (`12/12` browser; `73/73` Vitest) | Verified |
| Accessibility, responsive layouts (`1440/768/375px`), clean console | `Sidebar.tsx`, `Topbar.tsx`, `MobileNav` | `run_browser_suite.ps1 -RequireWeek6` (`no_horizontal_overflow`, `contrast_ratios`, `clean_operation`) | **PASS** (`0` console/page errors) | Verified |
| Isolated clean-install packaging | `backend/requirements*.txt`, `test_clean_install_imports.py` | `pytest -m clean_install -q` (on `6ee7917`) | **2/2 PASS** (232.15s) | Verified on `6ee7917`; unchanged since |

---

## 3. Confirmed Bugs & Fix Status

1. **Stale Phase-Badge Assertion in Browser Runner (`Medium` — Fixed & Verified):**
   - **Location:** [scripts/run_browser_verification.py](../scripts/run_browser_verification.py#L2649-L2671).
   - **Cause:** Recent UI cleanup removed `"Planned · Phase 4/5/6"` badges from `ModelLabPage`, `ResearchExplorerPage`, and `ResearchAssistantPage`, causing `planned_routes_available` to fail (`10/12` on first run).
   - **Fix:** Updated `explorer_ok`, `assistant_ok`, and `model_lab_ok` checks to assert the real `h1` route headings without requiring obsolete development badges. Re-ran `run_browser_suite.ps1 -RequireWeek6` → **12/12 PASS**.
2. **Blank Assertion Message in `R5` Worker Recovery (`Low` — Fixed & Verified):**
   - **Location:** [scripts/browser_acceptance_journeys.py](../scripts/browser_acceptance_journeys.py#L1520-L1523).
   - **Cause:** `assert st_fin.status == 200 and st_fin.json().get("status") == "ready"` had no failure message when a contended run left `c8b84038` in `processing`.
   - **Fix:** Added explicit diagnostic message (`Expected ready after worker resume, got ...`). Subsequent isolated browser run passed `R5` cleanly (`12/12 PASS`).
3. **NLI Fallback & Verification Transparency (`Low` — Fixed & Verified):**
   - Added `verification_mode` (`nli+numeric`, `heuristic_fallback`, `mixed`, `not_applicable`) on `ResearchAssistantResponse` (`backend/app/schemas/assistant.py`), derived from actual executed checks in `AssistantService.verify_and_extract_citations_with_metadata`, and rendered explicit UI wording (`data-testid="verification-mode-badge"`) in `ResearchAssistantPage.tsx` without claiming heuristic fallback is semantically verified.
   - Wrapped `score_claim_pairs` inference in `try ... except` (`max_length=384`) in `nli_verifier.py` so post-load failures degrade safely to `"heuristic_fallback"` / `"mixed"`.
4. **Quality Center Same-Workspace Re-selection Bug (`Medium` — Fixed & Verified):**
   - **Location:** `frontend/src/pages/QualityCenterPage.tsx:140-142` (`handleSelectWorkspace`).
   - **Cause:** Selecting the already-active workspace cleared `papers` and aborted `loadPapers` without triggering a re-fetch because `selectedWorkspaceId` did not change.
   - **Fix:** Added `if (newWs === selectedWorkspaceIdRef.current) return;`, verified live on `http://127.0.0.1:5173/quality`.
5. **Hosted LLM Provider Gap (`Medium` — Implemented; Live Connectivity Unverified):**
   - `AssistantService.generate_grounded_answer` previously ignored `GENERATOR_PROVIDER` / `GENERATOR_API_KEY`. Added `_call_hosted_generator` in `assistant_service.py` supporting `openai`, `openai_compatible`, and `anthropic` via `httpx.Client` with retries, 502 `LLM_UNAVAILABLE` error mapping, and NLI+numeric verification of hosted outputs, tested with mocked HTTP responses (live API calls remain unverified without credentials).
6. **Mutable `data/pdfs/` Dependency in `test_acceptance_gate.py` (`Low` — Fixed & Verified):**
   - Updated `test_runner_explicit_paper_b_input_selection_path` to pass an explicit `tmp_path` Paper A fixture instead of relying on an unreferenced file in `data/pdfs/`.
7. **Live App Restarted via `start_local.ps1`:**
   - Replaced stale pre-audit processes on `8000`/`5173`/`worker.main` with a fresh `scripts/start_local.ps1` launch; verified upload → ready, Quality Center persistence, grounded citations + `nli+numeric` badge, and abstention + `not_applicable` badge on a disposable workspace (cleaned up afterward; `"Stream WS"` preserved).

---

## 4. CodeRabbit Review Coverage & Dispositions

- **Prior Historical Run (External Terminal Screenshot, pre-`8600cfb` follow-ups):**
  - `coderabbit review --committed --base-commit a2f4517` completed externally, reviewing **97 files** with **no findings** (binary PDFs excluded).
- **Current Uncommitted Review (`coderabbit review --agent --uncommitted --include-untracked`, 2026-12-16):**
  - **Result:** **Completed** (`7m28s`, exit code `0`, **35 files** reviewed, **9 findings + 3 unverified findings**).
  - **Dispositions:**
    - `nli_verifier.py` cache-key preservation & concurrent bundle race: **Fixed** via frozen `_NliBundle` captured atomically under `_lock` + `test_nli_concurrent_configurations_never_mix_tokenizer_model_or_label_map`.
    - `assistant_service.py` publication references (`[12]`) in hosted output: **Fixed** via sentinel citation prompt (`⟦1⟧`, `⟦2⟧`) + regression test.
    - `QualityCenterPage.tsx` session-restored selection vs URL/history: **Fixed** via `window.history.replaceState` when restoring from `sessionStorage`.
    - `ResearchAssistantPage.tsx` ordered-list starting ordinal: **Fixed** (`<ol start={orderedStart}>`).
    - `scripts/start_local.ps1` (`-BackendOnly` worker supervision, worker exit-code propagation, worker cleanup failure tracking): **Fixed** and verified with `test_launcher_script.py` (**10/10 PASS**).
    - `docs/PROJECT_WORKING_AUDIT.md` relative links & fallback visibility consistency: **Fixed**.
    - `3 unverified findings` (long-claim truncation, `prepare_models` env override, 1-arg `flaky_score`): Inspected; `scoped_nli_settings` preserves 1-arg `score_claim_pairs` compatibility (`flaky_score` passes), and `prepare_models` sets `MODEL_ASSET_MODE` in `os.environ` which `resolve_model_asset_mode` prioritizes over `settings.MODEL_ASSET_MODE`.

---

## 4a. Pre-Publication Audit Fixes (2026-12-26)

Each behavior fix has a regression test in `test_week4_assistant.py`, `test_week5_intelligence.py`, `assistant.test.tsx`, or `routes.test.tsx`.

| Area | Defect found in the uncommitted 2026-12-20 work | Fix |
|---|---|---|
| Assistant abstention | Whole-word matching abstained on singular/plural differences (`datasets` vs `dataset`) | Shared singular/plural term key for the abstention check and sentence selection |
| Assistant conversations | A workspace switch overwrote the target workspace's saved conversation; New Conversation kept old messages and was undone by a reload; a late conversation list could discard an in-flight question | Selection is saved per workspace on user action; restore is skipped while a question is in flight |
| Summaries | Prose after `.)` or opening with the paper title was dropped as metadata; papers with only short or unspaced sentences had no points; quotes were cut at 120 characters | Corrected sentence boundaries, narrower title filter, unfiltered fallback, full-sentence quotes |
| Comparison | `BM25`, `DPR`, and `T5` were ignored; `word2vec` was reduced to `word` | Acronyms and alphanumeric names count as topical terms |
| Quality Center | The previous paper's chunks stayed visible while the next paper loaded; `format:check` failed | Inspection data clears on paper change; file reformatted |
| Tests and tooling | The summary cache-invalidation test patched the version to its current value; bare `pytest` crawled `data/`; Explorer ready-first ordering had no test | Distinct patched version; `testpaths = ["tests"]` (same 426 tests collected); ordering test added |

Scope: the uncommitted changes were reviewed closely. The 137 earlier commits were scanned for secrets, databases, and large files and covered by the full gate, not reviewed line by line.

---

## 5. Verification Commands & Observed Results

The 2026-12-26 runs used `HF_HOME=C:\Users\<user>\.cache\huggingface`, where the pinned models are cached. With `HF_HOME` pointing at a folder without them, eight assistant tests fail; run `python -m scripts.prepare_models` to populate it.

| Check / Command | Scope | Result | Exit Code |
|---|---|---|---|
| `powershell -ExecutionPolicy Bypass -File scripts/run_browser_suite.ps1 -RequireWeek6 -BackendPort 18435 -FrontendPort 18436 -TimeoutSeconds 30` (2026-12-26, `663ae16` + audit fixes) | Full disposable live Chrome E2E (`J1-J9`, `R1-R7`, populated Assistant `1440/768/375px`, `is_abstention=False` gate, source-aware page/quote, true `(1, 2)` cross-page UI navigation with `[2]` pub-ref non-clickable & `[1]`/`[3]` evidence navigation, abstention closest-evidence banner) | **12/12 PASS** (`3m10s`) — [browser_verification_summary.json](../docs/browser_verification_summary.json) | `0` |
| Real-user acceptance audit (live Google Chrome + FastAPI `18435` + `worker.main` + Vite `18436`, disposable storage) | Real public PDFs (`cohan_2019_structural_scaffolds.pdf` 11p/504KB cold `37.58s`, `karpukhin_2020_dpr.pdf` 13p/404KB warm `24.9s`) + `scanned_unextractable_control.pdf` (`failed`) + duplicate upload; J1-J5 (`1440/768/375px`, first analysis `26.45s`, DOCX export `0.39s` / 39,103 bytes, `0` console/HTTP errors) | **PASS** (historical, 2026-12-20; its screenshots and report are not in the repository) | `0` |
| `.venv\Scripts\python.exe -m pytest -q` (2026-12-26, `663ae16` + audit fixes) | Full backend regression (opt-in `clean_install` deselected) | **426 passed, 2 deselected** (`282.47s`) | `0` |
| `.venv\Scripts\python.exe -m pytest -q` (historical 2026-12-20 pass) | Full backend regression (opt-in `clean_install` deselected) | **408 passed, 2 deselected** (`219.84s`) | `0` |
| `.venv\Scripts\python.exe -m pytest -q` (historical pre-`663ae16` pass on `d5b5c0a`) | Full backend regression (opt-in `clean_install` deselected) | **407 passed, 2 deselected** (`239.90s`) | `0` |
| `npm --prefix frontend test -- --run` (2026-12-26, `663ae16` + audit fixes) | Frontend Vitest | **8/8 files, 83/83 tests PASS** (`34.34s`) | `0` |
| `npm --prefix frontend run lint` & `typecheck` & `format:check` & `build` (2026-12-26, `663ae16` + audit fixes) | ESLint, `tsc --noEmit`, Prettier, `vite build` | **0 errors**, built cleanly (`4.90s`) | `0` |
| `git diff --check` (fresh run on `manav`) | Whitespace & conflict-marker check | **Clean** | `0` |
| `.gitattributes` (`frontend/src/**/*.{ts,tsx,css} text eol=lf`) + `git check-attr` + disposable `core.autocrlf=true` checkout | Reproducible LF checkout for `format:check` on Windows | `hasCRLF=False` on TS/TSX/CSS (`client.ts`, `ResearchAssistantPage.tsx`, `globals.css`); `format:check` **PASS** | `0` |
| `.venv\Scripts\python.exe -m scripts.prepare_models --verify-only` | Local pinned MiniLM + NLI model verification | **PASS** (MiniLM + `nli-deberta-v3-xsmall`) | `0` |
| `.venv\Scripts\python.exe scripts/evaluate_nli_verifier.py` | 20-case labeled NLI+numeric benchmark (2026-12-07) | **90% acc, 100% prec, 0% false-support, 73.43 ms/case** — [nli_verifier_evaluation.json](../docs/nli_verifier_evaluation.json) | `0` |
| `.venv\Scripts\python.exe -m pytest tests/backend/test_config.py tests/backend/test_week4_assistant.py -v` (prior focused run) | Config validation, NLI concurrency/settings, and hosted provider tests | **43 passed** | `0` |
| `.venv\Scripts\python.exe -m pytest tests/backend/test_runtime_profile_and_models.py -v` | Runtime CPU profile & `prepare_models` offline checks | **5 passed** (`88.67s`) | `0` |
| `.venv\Scripts\ruff.exe check --select F821,F811,F841,E9 backend tests scripts` | Targeted static checks | **All checks passed!** | `0` |
| `.venv\Scripts\python.exe -m pytest -m clean_install -q` (prior `6ee7917`) | Isolated `uv` core + ML installs | **2 passed, 392 deselected** (`232.15s`) | `0` |

---

## 6. Remaining Limitations & Unmet Original-Plan Criteria

1. **Hosted LLM Generation (`ROADMAP.md` §Recommended scope, `WEEKLY_BUILD_PLAN.md` Week 1/4):** `GENERATOR_PROVIDER` is `"mock"` with no API key configured, so answers are synthesized extractively rather than by a hosted LLM. Live hosted connectivity remains **unverified**; no authorized key was tested.
2. **NLI Verifier Scope & Offline Portability:** Evaluated on a 20-case labeled suite (`90%` accuracy, `0%` false-support), not a full multi-paper NLI benchmark. When `cross-encoder/nli-deberta-v3-xsmall` is disabled or absent in offline/cache_first mode, `AssistantService` falls back safely to deterministic heuristics and surfaces the executed path via `verification_mode` (`heuristic_fallback` / `mixed`) in both the API and UI.
3. **CodeRabbit Coverage vs. Subsequent Edits:** `coderabbit review --committed --base-commit a2f4517` (historical pre-`8600cfb` run) and `coderabbit review --agent --uncommitted --include-untracked` (2026-12-16, 35 files, 9 findings + 3 unverified) both completed; subsequent targeted edits made after that 2026-12-16 CodeRabbit run (the atomic `_NliBundle` race fix, Journey 5 source-aware citation checks, cross-page citation provenance resolution, responsive header/pane wrapping, and doc reconciliation) are verified by fresh pytest, Vitest, Ruff, `git diff --check`, and live Chrome browser runs rather than a follow-up CodeRabbit run.
4. **Deferred Post-MVP Features (In Scope as Deferred):** OCR for scanned PDFs, figure/chart understanding, automatic paper discovery, knowledge graphs (`graph_*`), research-gap synthesis, and multi-user authentication.
