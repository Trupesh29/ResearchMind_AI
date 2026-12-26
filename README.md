# ResearchMind AI

> Evidence-first universal research document analyzer with traceable page-level verification, hybrid semantic retrieval, and structured insights.

---

## Overview

ResearchMind AI is designed to analyze academic research papers and technical documents locally with zero loss of provenance. Cited claims link to a source page and a supporting quote shown next to the PDF, and the assistant abstains when the selected papers do not support an answer. The viewer opens the cited page; it does not highlight the cited text inside the PDF.

This repository implements the **Six-Week Local MVP** of ResearchMind AI for evidence-first analysis of text-based PDFs.

### Implemented MVP Capabilities (Weeks 1–6)
- **FastAPI Backend & SQLite + Alembic:** Local single-user bootstrap (`local@researchmind.ai`), workspace CRUD, standardized error envelopes (`API_SPEC.md §2.2`), request correlation IDs, path-traversal guards, and 13 Alembic migrations.
- **PDF Ingestion & Quality Center:** Multi-file upload (`%PDF-` magic-byte & PyMuPDF checks, SHA-256 deduplication, range streaming), database-backed worker with fencing tokens, section detection, token-bounded chunking (`all-MiniLM-L6-v2` tokenizer), and page-level quality flags.
- **Paired Indexing & Hybrid Retrieval:** Versioned FAISS `IndexFlatIP` (384-dim L2-normalized `all-MiniLM-L6-v2`) + `BM25Okapi` snapshots with per-lookup SHA-256 verification, Reciprocal-Rank Fusion ($k=60$), and anti-starvation paper filtering.
- **Grounded Research Assistant:** Split PDF/chat workspace (`ResearchAssistantPage.tsx`), untrusted source boundary formatting, extractive grounded answer synthesis by default (hosted providers are optional), claim verification with a local NLI cross-encoder plus numeric and polarity checks, a labelled heuristic fallback when that model is unavailable, and calibrated honest abstention.
- **Research Intelligence, Report Studio & Model Lab:** Multi-style summaries with DB caching, two-paper comparison matrix with comparability warnings, basic experiment extraction, server-side DOCX export (`python-docx`), and Model Lab reports for SciCite: the TF-IDF + logistic regression baseline reaches `81.62%` test accuracy and `0.7977` macro-F1. The short DistilBERT trial (300 training samples, 1 epoch) did not beat the majority class (`0.2467` validation macro-F1).
- **Local Packaging & Offline Assets:** Single-command launcher (`scripts/start_local.ps1`) with `CpuProfile=single-thread` and `ModelAssetMode=cache_first` / `offline` / `online`, plus `scripts/prepare_models.py` for pinned asset verification.

---

## Directory Structure

```
ResearchMind AI/
├── backend/               # FastAPI application & Alembic migrations
│   ├── app/
│   │   ├── api/           # Endpoints, routers, and dependencies
│   │   ├── core/          # Configuration, logging, and error envelope handlers
│   │   ├── db/            # Base, models, session factory, and bootstrap
│   │   ├── schemas/       # Pydantic request and response models
│   │   └── services/      # Ingestion, indexing, retrieval, assistant, and reports
│   ├── migrations/        # Executable Alembic migration scripts
│   ├── requirements.txt   # Core API dependencies
│   ├── requirements-ml.txt# Heavyweight ML & vector search packages
│   └── schema_p0.sql      # Clean SQL snapshot of foundational tables
├── frontend/              # React 19 + TypeScript + Vite application
│   ├── src/
│   │   ├── api/           # Typed API client and error handling
│   │   ├── app/           # App root and client router
│   │   ├── components/    # Reusable Apple Modern UI & layout components
│   │   ├── pages/         # Dashboard, Library, Quality Center, Explorer, Assistant, Model Lab
│   │   └── styles/        # DESIGN.md design tokens and global styles
│   └── package.json
├── worker/                # Background processing: extraction, chunking, embedding, indexing
├── data/                  # Private file storage (excluded from git)
│   ├── pdfs/              # Raw uploaded PDFs
│   ├── indexes/           # FAISS & BM25 indices
│   ├── models/            # Cached model weights
│   └── reports/           # Generated DOCX exports
├── scripts/               # Setup, startup, model training, evaluation, and acceptance scripts
│   ├── start_local.ps1    # Single-command launcher (backend, worker, and frontend)
│   ├── setup_dev.ps1      # Automated setup script
│   ├── start_backend.ps1  # FastAPI launcher (port 8000)
│   ├── start_frontend.ps1 # Vite dev launcher (port 5173)
│   └── ml_smoke_check.py  # Standalone PyTorch/MiniLM/FAISS smoke test
├── tests/                 # Automated test suites
│   └── backend/           # Pytest suite (config, models, bootstrap, APIs)
└── docs/                  # Plans, specifications, and verification evidence
    ├── RELEASE_WEEK_6.md  # Release notes and acceptance evidence
    └── PROJECT_AUDIT_2026-12-26.md # Latest audit: findings, fixes, and open decisions
```

---

## Quickstart & Local Development

### Prerequisites
- **Python:** 3.11 or 3.12 (with `uv` recommended)
- **Node.js:** v18+ or v20+ with `npm`

### 1. Automated Setup
Run the setup script in PowerShell:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/setup_dev.ps1
```

Or manually:
```bash
# Backend virtualenv & dependencies
uv venv --python 3.12 .venv
uv pip install -r backend/requirements.txt
uv pip install -r backend/requirements-ml.txt

# Run migrations
.venv/Scripts/alembic -c backend/alembic.ini upgrade head

# Frontend dependencies
cd frontend
npm install
cd ..
```

### 2. Prepare / Verify Pinned Model Assets & Launch Locally
```powershell
# Verify pinned all-MiniLM-L6-v2 assets in local cache (no network):
.venv\Scripts\python.exe -m scripts.prepare_models --verify-only

# Single-command local launch (Frontend :5173 + Backend :8000):
powershell -ExecutionPolicy Bypass -File scripts/start_local.ps1
```

The launcher applies pending database migrations. It writes the backend and worker output to `logs/` (change it with `-LogDir`), and each start replaces the logs of the previous one.

---

## Verification Commands

### 1. Run Automated Backend Tests
```bash
.venv/Scripts/python.exe -m pytest -q
```

### 2. Run Python Linter
```bash
.venv/Scripts/ruff.exe check --select F821,F811,F841,E9 backend tests scripts
```

### 3. Run Frontend Automated Tests, Linter, Typecheck & Build
```bash
npm --prefix frontend test -- --run
npm --prefix frontend run lint
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

### 4. Run Live Browser & Acceptance Verification
```powershell
powershell -ExecutionPolicy Bypass -File scripts/run_browser_suite.ps1 -RequireWeek6 -BackendPort 51435 -FrontendPort 51436 -TimeoutSeconds 30
.venv\Scripts\python.exe scripts\test_user_acceptance.py --paper-b data\candidate_corpus\cohan_2019_structural_scaffolds.pdf --paper-b-manifest data\candidate_corpus\manifest.json --tier3-evidence docs\real_corpus_retrieval_benchmark_tier3_independent.json
```

---

## Scope Boundaries & Known Limitations

- **Text-based PDFs only:** OCR for scanned PDFs, figure/chart understanding, automatic paper discovery, knowledge graphs, multi-user auth, and PDF/CSV report exports are post-MVP future work (`ROADMAP.md`).
- **Claim verification (local offline MVP):** The default generator is extractive. Claims are checked by a pinned local NLI cross-encoder together with numeric and polarity checks. If that model is not cached, the assistant falls back to deterministic heuristics and labels the answer "Heuristic fallback (not semantically verified)". See `docs/WEEK_4_ACCEPTANCE.md` and `docs/RELEASE_WEEK_6.md`.
