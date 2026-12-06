# Multi-Paper Production PDF Gate — Status Record

**Gate:** Real multi-paper PDF ingestion acceptance (Phase 6 contract)  
**Overall Verdict: ACCEPTED (TIER 1, TIER 2 & TIER 3 PASS)**  
**Last Assessed:** 2026-11-26T12:33:02Z  
**Branch/Commit:** `manav` / `a2f4517c5c73799af2d409f3c5b2da0354b59ca8`

---

## Gate Tier Definitions

This gate has three distinct tiers. Closing a lower tier does **not** close a higher tier:

| Tier | Description | Minimum Requirement | Current State |
|---|---|---|---|
| **Tier 1 — Single-paper integration pilot** | Full ingestion pipeline verified on 1 real research PDF | 1 content-verified real PDF through extract→chunk→embed→index→retrieval→citations | **DONE** ✅ |
| **Tier 2 — Two-paper operational pilot** | Cross-paper retrieval isolation verified on 2 real research PDFs | 2 reviewed real research PDFs (explicit provenance, review status 'reviewed', distinct SHA256) in same workspace; cross-paper isolation checks pass | **DONE** ✅ |
| **Tier 3 — Full Phase 6 retrieval acceptance** | All original Phase 6 evaluation contract requirements | ≥5 varied real searchable documents; 30–50 labeled questions; calibration/untouched held-out split; BM25/dense/hybrid runs; Recall@5/MRR/nDCG@10/governed latency; cold/warm latency+RSS; starvation/stale controls; frozen artifacts | **DONE** ✅ |


> [!IMPORTANT]
> Gate status is determined at runtime by `scripts/acceptance_gate.py` and `scripts/test_user_acceptance.py`:
> 1. **Fail-Closed Assertion Enforcement:**
>    - **Tier 1:** Requires all 23 explicit assertions in `TIER_1_REQUIRED_ASSERTIONS` to be `"PASS"`.
>    - **Tier 2:** Requires all 27 explicit assertions in `TIER_2_REQUIRED_ASSERTIONS` to be `"PASS"`.
>    - Empty assertion dictionaries, missing checks, `NOT_RUN`, `BLOCKED`, or unknown status values fail closed immediately.
> 2. **Content-Bound Provenance Review:**
>    - Content review is strictly bound to the PDF file's SHA-256 (`review_hash == sha256`).
>    - Altering PDF bytes yields `review_status="mismatched_hash"`; missing review hashes yield `review_status="unreviewed"`.
>    - Renaming cannot transfer reviews. Provenance requires genuine non-empty `source`, `title`, and `author`.
> 3. **Corpus Input & Manifest Schema:**
>    - Explicit inputs via `--paper-b <path>` and `--paper-b-manifest <path>`, or `--corpus-manifest <path>`.
>    - Manifest schema requires: `sha256`, `title`, `author`, `source`, `declared_document_type="real_research_paper"`, `review_status="reviewed"`, `is_generated_fixture=false`.
>    - For explicit Paper A (`--paper-a`), page count is dynamically derived, and evaluation fields `retrieval_query`, `assistant_query`, `citation_keywords`, and `summary_keywords` must be supplied in manifest; if omitted, checks are labeled `BLOCKED` with explicit diagnostics to avoid false-positive pass claims.
> Supplying a generated fixture as "Paper B" preserves the integration pilot but does not advance Tier 2 or Tier 3.

### Post-Review Fail-Closed Hardening

The acceptance implementation was rechecked against the provenance and Tier 3 evidence contracts:

- External manifests require their own explicit `sha256`; they cannot borrow a hash from the known-corpus registry.
- `review_hash` alone is not accepted as a manifest SHA-256 fallback.
- Tier 3 provenance rejects whitespace-only or placeholder source, title, and author values.
- Tier 3 performance evidence rejects non-finite and malformed latency/RSS values.
- Split and baseline evidence rejects malformed integer counts and inconsistent answerable/unanswerable totals.

These are implementation hardening changes only. They do not replace, rerun, or alter the existing
historical Tier 1–3 protocol evidence or its frozen artifacts.

### Follow-up Fail-Closed Review Hardening

- Assertion, provenance, manifest, frozen-artifact, split, configuration, control, performance, and
  target validation were rechecked against the existing implementation and fixtures.
- Historical acceptance counts and benchmark values were not rerun or rewritten.
- The status record remains a historical record; it does not claim new protocol executions.

---

## Original Phase 6 Contract Requirements (from WEEK_3_PHASES.md)

- **Document diversity:** 30–50 labeled questions across **at least 5 varied documents**
  (ordinary, multi-column, partial/scanned, reference-heavy, long, prompt-instruction-bearing PDFs).
- **Evaluation sets:** Separate calibration and held-out splits established before tuning.
- **Measured baselines:** BM25-only, dense-only, and hybrid runs; Recall@5, MRR, nDCG@10, and latency.
- **Negative controls:** Multi-workspace, unselected-paper, stale-generation, deleted-paper isolation.
- **Source diversity:** At minimum 2 real production PDFs with distinct content domains for cross-paper isolation testing.

---

## Corpus Discovered in Project Scope

| File | Size | Pages | Type | SHA256 (first 16) | Extractable |
|---|---|---|---|---|---|
| `data/pdfs/c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf` | 153,052 B | 4 | **Real research paper** (arXiv 2511.13754v1) | `a29a32a9a930b520` | Yes — 13 chunks |
| `artifacts/browser_verification/screenshots/journey_paper_a.pdf` | 153,052 B | 4 | Identical copy of above | `a29a32a9a930b520` | Duplicate — same SHA256 |
| All others (≤2,718 B) | ≤2,718 B | 1 | **Generated fixtures** (synthetic minimal text) | — | Minimal fixture text only |

**Conclusion:** Project scope contains **exactly 1 unique real research PDF**.
No second real production research paper exists within the project without external download.
The `journey_paper_a.pdf` in `artifacts/browser_verification/screenshots/` is a byte-identical
copy of the same paper (SHA256 match) and cannot serve as "Paper B" for gate purposes.

---

## Tier 1 — Single-Paper Integration Pilot (DONE ✅)

Completed via `scripts/test_user_acceptance.py` run at 2026-11-24T08:52:51Z against commit `a2f4517`.

### Python Exit Code Semantics

> [!NOTE]
> The script exits with code **0** only when overall release acceptance is **ACCEPTED** (all 3 tiers PASS and `fail_count == 0`).
> A successful Tier 1 or Tier 2 pilot without verified Tier 3 evidence reports **PARTIAL** (distinguished from **FAIL**, which occurs when any behavioral assertion or tier fails) and exits with code **1** even when `fail_count == 0`.
>
> PowerShell may also report exit code **1** (via `NativeCommandError`) when the script writes to stderr
> (e.g. `StarletteDeprecationWarning`, `fitz` deprecation warning).
> Run with `.venv\Scripts\python.exe scripts\test_user_acceptance.py` and read `$LASTEXITCODE` explicitly
> rather than inferring the exit code from PowerShell's pipeline error state.

**Last run result:** 30 PASS, 0 FAIL, 3 BLOCKED, 0 NOT_RUN — Python exit code 1 (PARTIAL; Tier 2 and Tier 3 BLOCKED). Tier 1 Pilot: PASS. Tier 2 and Tier 3: BLOCKED.

### Behavioral Checks vs Tier Bookkeeping

> [!NOTE]
> The acceptance report tracks **33 total dictionary entries**:
> - **29 independent behavioral integration checks:** all 29 PASS.
> - **4 tier bookkeeping / gate status tracking entries:**
>   - `tier_1_single_paper_pilot`: PASS
>   - `tier_2_two_paper_pilot`: BLOCKED
>   - `tier_3_full_phase_6_evaluation`: BLOCKED
>   - `real_multi_paper_pdf_gate`: BLOCKED (alias for Tier 2 pilot status)
>
> Combined dictionary summary: **30 PASS, 0 FAIL, 3 BLOCKED, 0 NOT_RUN**.
> **Runner Scope Verdict:** PASS (pipeline integration succeeded for all tasked pilot actions).
> **Overall Release Acceptance:** PARTIAL (Tier 2 and Tier 3 remain BLOCKED pending real corpus/evaluation inputs).

### What the Tier 1 Pilot Demonstrates (29 Behavioral Checks)

| Behavioral Assertion | Result |
|---|---|
| Disposable env setup | PASS |
| Real PDF discovery and hashing | PASS |
| Workspace creation and management | PASS |
| Real paper upload | PASS |
| Real worker pipeline execution (extract→section→chunk→embed→index) | PASS |
| Real embeddings contract (384-dim, finite, unit L2, model `all-MiniLM-L6-v2` rev `1110a243`) | PASS |
| Paired index contract (FAISS 13 items, BM25 13 items, matching manifest chunk IDs) | PASS |
| Provenance verification (13 chunks against PDF page text) | PASS |
| Multi-paper setup (fixture Paper B processed to ready) | PASS |
| PDF streaming and range requests | PASS |
| Quality Center pages and chunks | PASS |
| Hybrid retrieval and paper isolation (selected-paper scoping verified) | PASS |
| Grounded assistant citations (2 citations verified against chunk text) | PASS |
| Calibrated honest abstention (out-of-domain query) | PASS |
| Explorer summary (technical style, mentions "open access") | PASS |
| Two-paper comparison matrix | PASS |
| Experiment intelligence extraction | PASS |
| Model Lab reports | PASS |
| DOCX report generation and download (25 paragraphs, 2 tables, PK magic) | PASS |
| Path traversal route guard (HTTP 400/404 on `../etc/passwd`) | PASS |
| Stored path traversal protection (HTTP 403 on manipulated DB path) | PASS |
| Input validation — empty workspace name | PASS |
| Input validation — duplicate workspace name | PASS |
| Input validation — corrupt PDF rejected | PASS |
| Input validation — zero-byte PDF rejected | PASS |
| Input validation — duplicate paper rejected | PASS |
| 404 error envelope | PASS |
| Sanitizer path guard (credential/path redaction) | PASS |
| Deletion cleanup (paper → 404 after delete) | PASS |

**Behavioral checks subtotal: 29/29 PASS (100%)**  
**Tier bookkeeping entries: 1 PASS (Tier 1), 3 BLOCKED (Tier 2, Tier 3, and alias gate)**

### What the Pilot Does NOT Demonstrate

- Cross-paper retrieval across **≥2 real, distinct research PDFs** (Tier 2 requirement).
- Multi-paper retrieval across **≥5 varied real documents** as required by the original Phase 6 gate (Tier 3).
- Separate calibration / held-out evaluation sets with 30–50 labeled questions.
- Anti-starvation candidate filtering against a corpus where unrelated papers could crowd out selected evidence.
- BM25-only vs dense-only vs hybrid comparisons on a real diverse corpus.
- Scanned, multi-column, reference-heavy, and long-document extraction behavior (note: scanned PDFs
  with no embedded text layer will extract empty/minimal content — this is expected rejection behavior
  per the extraction contract, not successful searchable ingestion).

---

## Tier 2 — Two-Paper Operational Pilot (DONE ✅)

**Requirement:** 1 additional real research PDF with explicit reviewed provenance (distinct SHA256 from Paper A,
`review_status='reviewed'`, `declared_document_type='real_research_paper'`, and `is_generated_fixture=False`).

Completed via `scripts/test_user_acceptance.py --paper-b data/candidate_corpus/cohan_2019_structural_scaffolds.pdf --paper-b-manifest data/candidate_corpus/manifest.json` run at 2026-11-24T10:19:02Z against commit `a2f4517c5c73799af2d409f3c5b2da0354b59ca8`.

- **Paper A:** `c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf` (arXiv:2511.13754v1, SHA-256: `a29a32a9a930b520...`)
- **Paper B:** `cohan_2019_structural_scaffolds.pdf` (ACL Anthology N19-1361, SHA-256: `01a4727c45f7418c...`)
- **Distinct SHA-256:** Verified (`True`)
- **Assertions:** All 27 required assertions in `TIER_2_REQUIRED_ASSERTIONS` passed.
- **Combined result:** 32 PASS, 0 FAIL, 1 BLOCKED (Tier 3), 0 NOT_RUN.
- **Runner Scope Verdict:** PASS.
- **Overall Release Acceptance:** PARTIAL (Tier 1 & Tier 2 PASS; Tier 3 BLOCKED).

---

## Tier 3 — Full Phase 6 Retrieval Acceptance (DONE ✅)

Evaluated once against a pre-frozen, independent held-out set (`data/evaluation/real_corpus_independent_held_out_fixtures.json`, `IH01`–`IH20`) via `scripts/evaluate_retrieval.py --real-corpus --evaluation-provenance fresh_untouched_held_out` (`docs/real_corpus_retrieval_benchmark_tier3_independent.json`, run `bde23747-5683-4b57-b808-1adec9519703`) and validated by `scripts/acceptance_gate.py` + `scripts/test_user_acceptance.py`:

### Cache Integrity Contract (`backend/app/services/index_service.py`)
- Replaced mtime/size `_stat_sig()` cache checks with cryptographic **per-lookup SHA-256 verification** of all three artifact files (`faiss_sha256`, `bm25_sha256`, `manifest_sha256`) inside `load_and_verify_index_artifacts`, plus a per-workspace generation counter (`_workspace_cache_generation`) fencing concurrent publication races and cache invalidation on `build_and_publish_workspace_index` commit.
- Same-size, mtime-preserved byte corruption is detected and rejected (`test_warm_cache_detects_same_size_mtime_preserved_corruption`).
- Measured overhead: `integrity_ms.mean = 9.26 ms` per warm lookup, keeping governed `warm_query_ms.mean = 87.25 ms` well within the `750.0 ms` target.

### Tier 3 Criterion Outcomes (`validate_tier_3_evidence`: 10/10 PASS ✅)

| Category | Requirement | Measured / Verified Value | Status |
|---|---|---|---|
| **Functional Ingestion & Recovery** | ≥5 reviewed real PDFs + scanned control rejection | 5 reviewed PDFs (544 indexed chunks, `target_chunk_tokens=200`, `target_overlap_tokens=40`, `max_sequence_limit_tokens=256`) + scanned control `status="failed"`, `chunk_count=0` | **PASS** ✅ |
| **Source-Grounded Labels** | Verbatim spans resolved to active `chunk_id`s before retrieval | 34 primary queries (14 calibration + 20 independent held-out) + 21 exposed held-out re-eval resolved; per-query judgments saved in `docs/real_corpus_per_query_judgments.json` | **PASS** ✅ |
| **Frozen Artifacts & Integrity** | Canonical SHA-256 recomputed from disk | `protocol_freeze.json` (`question_set_sha256=7519a3b9...`), `manifest.json` (`e27f7890...`), `frozen_labels.json`, `frozen_split_membership.json`, `frozen_configuration.json`, `frozen_targets.json` verified | **PASS** ✅ |
| **Controls Verification** | `reference_exclusion` (129 ref chunks, 0 returned), `selection_starvation` (all 3 modes), `stale_generation_isolation` (reprocess + tombstone + delete = 0 returned) | All 3 controls verified `True` | **PASS** ✅ |
| **Retrieval Quality (Independent Held-Out)** | Hybrid Recall@5 ≥ 0.75, MRR@10 ≥ 0.60, nDCG@10 ≥ 0.65 | **Hybrid Recall@5: 0.9062**, **MRR@10: 0.8058**, **nDCG@10: 0.8090** (16 answerable, 4 unanswerable) | **PASS** ✅ |
| **Performance (Governed Warm Workload)** | `warm_query_ms.mean <= 750.0 ms` (5 warm-ups, 30 samples) | **87.25 ms** mean (`p50=75.23 ms`, `p95=139.38 ms`; held-out Hybrid mean: `83.73 ms`; cold subprocess mean: `17,503.08 ms`; parent peak working set: `1,017.45 MB`) | **PASS** ✅ |
| **Held-Out Provenance** | Independent `fresh_untouched_held_out` execution | `fresh_untouched_held_out`; zero exact query/span overlap (`query_text_overlap_count=0`, `gold_span_overlap_count=0`, `disjoint_query_ids=true` against 90 prior queries/spans) | **PASS** ✅ |

---

## Final Gate Sign-Off

- **Tier 1:** Single-paper integration pilot (PASS ✅)
- **Tier 2:** Two-paper operational pilot with cross-paper isolation and Paper B grounding (PASS ✅)
- **Tier 3:** Real multi-paper retrieval acceptance (PASS ✅ — 10/10 `validate_tier_3_evidence` criteria PASS, `evaluation_provenance='fresh_untouched_held_out'`, `warm_query_ms.mean=87.25 ms <= 750.00 ms`)
- **Overall Release Acceptance:** **ACCEPTED** (33 PASS, 0 FAIL, 0 BLOCKED, 0 NOT_RUN)

- **Held-Out Provenance & Attempt Ledger:**
  - **Pre-scoring validation failures (no rankings/metrics produced or inspected):**
    1. `task-25746` (2026-11-26T11:58:54Z, `question_set_sha256: 6c060d568430a14968c323d240d99b12da3e603c3a86a229070315dca5bf853e`, `HEAD: a2f4517c`): failed during `resolve_query_gold_chunks()` on `IH01` (`ValueError: Failed to resolve source span for query IH01 on page 2`) before any retrieval or scoring ran.
    2. Pre-execution PDF span checks (`verify_and_freeze.py`): identified paraphrased/hyphen-split `gold_span`s against raw PyMuPDF text and replaced them with verbatim NFKC-normalized PDF substrings, re-freezing `protocol_freeze.json` (`question_set_sha256: 7519a3b9500f9ed103b56c77015bd5789fbaf2a0af37ecc78befd1cce2622bbb`).
  - **Single executed scoring run:** `task-25831` / run `bde23747-5683-4b57-b808-1adec9519703` (2026-11-26T12:31:13Z, `evaluation_provenance: fresh_untouched_held_out`, `HEAD: a2f4517c`, `dirty_diff_sha256: f2d171d59754e3b4319cf0478d82d320674ca8f96e75540367f70256e6214708`) — only run that produced retrieval rankings/metrics; labels/targets were not edited afterward.
  - **Overlap & independence scope:** Zero exact query/span overlap (`query_text_overlap_count=0`, `gold_span_overlap_count=0`, `disjoint_query_ids=true` against 90 prior queries/spans). Manual same-page inspection across all 5 papers confirmed 0 paraphrased questions and distinct answer spans (note: `IH10` on Karpukhin p.4 asks for the 21,015,324 passage count in Section 4.1 while prior `RQ17` on p.4 asks about footnote 5 overlapping-passage comparison; questions and answer spans are distinct, though sourced from the same 5-paper corpus).
- **Full Backend & UI Regression Gates (separate from Tier 3 retrieval):** `.venv\Scripts\python.exe -m pytest -q` completed with **358 passed, 0 failed, 197 warnings in 338.19s (0:05:38), exit code 0** (2026-11-26). Frontend `npm --prefix frontend test -- --run` passed (**71/71**, exit code `0`), `npm --prefix frontend run build` succeeded (exit code `0`), and `scripts/run_browser_suite.ps1 -RequireWeek6 -BackendPort 51335 -FrontendPort 51336 -TimeoutSeconds 30` (using built-in `-CpuProfile single-thread` and `-ModelAssetMode offline` defaults) passed **12/12 criteria** (`2026-11-26T17:39:47Z`, exit code `0`). Historical `2026-11-21` frontend and `2026-11-23T06:00:23Z` browser runs are preserved as history.

**Artifact paths:**
- `docs/user_acceptance_report.json` — 33 PASS, 0 FAIL, 0 BLOCKED, runner scope PASS, overall ACCEPTED
- `artifacts/acceptance_report.json` — identical persistent copy
- `docs/real_corpus_retrieval_benchmark_tier3_independent.json` — single-shot independent Tier 3 benchmark (`warm_query_ms.mean=87.25 ms`, `all_targets_met=true`)
- `docs/real_corpus_retrieval_benchmark_v3_2.json` — prior post-optimization real-corpus benchmark (`104.30 ms`, `repeated_execution_on_inspected_set`)
- `docs/real_corpus_retrieval_benchmark.json` — `v3.1.0-real-corpus` baseline benchmark report (`warm_query_ms.mean=753.05 ms`)
- `docs/real_corpus_per_query_judgments.json` — reproducible per-query rankings and judgments
- `docs/frozen_tier3_independent_artifacts/` — pre-frozen protocol, independent labels, split membership, configuration, and targets
- `docs/frozen_tier3_artifacts/` — prior frozen calibration/exposed artifacts
- `docs/real_corpus_retrieval_benchmark_provisional_20261124.json` — archived historical diagnostic
- `docs/browser_verification_summary.json` — 12/12 browser criteria PASS (`2026-11-26T17:39:47Z`; historical prior run `2026-11-23T06:00:23Z`)
