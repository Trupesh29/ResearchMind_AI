# ResearchMind AI — Week 4 Integrated Acceptance & Week 5 Handoff

**Date:** 2026-11-21  
**Checkpoint:** Milestone M3 Complete  
**Branch:** `manav`  
**Status:** ACCEPTED (Grounded Research Assistant, Citation Verification, Split Workspace, and SciCite Test Split Acceptance)

---

## 1. Executive Summary

Week 4 completes the Grounded Research Assistant and final SciCite model evaluation:
1. **Grounded Research Assistant API (`POST /api/research/query`):**
   - Untrusted source sanitization and citation-grounded answering.
   - Conversational thread context management with scoped standalone query rewriting.
   - Persistent `conversations` and `messages` tables via Alembic migration `0012_add_assistant_conversations_and_messages.py`.
2. **Citation Verification & Calibrated Abstention:**
   - Strict claim-level citation markers (`[1]`, `[2]`).
   - Claim verification checking lexical overlap, phrase bigrams, signed numeric/unit context, and term-level polarity against retrieved evidence text; sentences without valid citation markers or failing these checks are removed rather than guaranteeing removal of every possible unsupported claim.
   - Calibrated honest abstention when evidence is insufficient or completely absent (tested with unanswerable queries such as Martian conditions), providing clear reasoning rather than fabricating facts.
3. **Split Workspace UI (`ResearchAssistantPage.tsx`):**
   - Left pane: Synchronized PDF document viewer with page navigation, zoom, and cited quote highlight cards.
   - Right pane: Grounded conversational chat with thread switcher, honest abstention banner, and interactive citation pills jumping the PDF viewer to the exact cited page.
4. **Final SciCite Evaluation on Held-Out Test Split:**
   - 1,861 unseen test samples evaluated using frozen TF-IDF + Logistic Regression model.
   - **Test Accuracy:** **0.8162** (81.62%)
   - **Macro-F1:** **0.7977** (79.77%)
   - **Weighted F1:** **0.8190**
   - Zero test data leakage verified across train, dev, and test sets.

---

## 2. API Contract & Implementation

### Endpoint: `POST /api/research/query`
- **Request:**
  ```json
  {
    "workspace_id": "...",
    "query": "What is the primary contribution?",
    "conversation_id": "optional-uuid",
    "selected_paper_ids": ["..."],
    "citation_style": "inline",
    "abstention_threshold": 0.015
  }
  ```
- **Response:**
  ```json
  {
    "answer": "...",
    "conversation_id": "...",
    "citations": [
      {
        "citation_id": 1,
        "paper_id": "...",
        "paper_title": "...",
        "page_number": 1,
        "section_title": "...",
        "chunk_id": "...",
        "quote": "..."
      }
    ],
    "abstained": false,
    "abstention_reason": null,
    "evidence_count": 5
  }
  ```

### Conversations Lifecycle:
- `GET /api/research/conversations?workspace_id=...` — list active threads.
- `GET /api/research/conversations/{id}` — load full conversation with message history.
- `DELETE /api/research/conversations/{id}` — delete conversation thread.

---

## 3. SciCite Final Test Split Evaluation

Evaluated with `scripts/evaluate_scicite.py --baseline tfidf --split test`:
- **Sample Count:** 1,861
- **Overall Accuracy:** 0.8162 (81.62%)
- **Macro-F1:** 0.7977
- **Micro-F1:** 0.8162
- **Weighted-F1:** 0.8190

### Per-Class Performance
| Class | Precision | Recall | F1-Score | Support |
|---|---|---|---|---|
| `background` | 0.8782 | 0.8024 | **0.8386** | 997 |
| `method` | 0.8319 | 0.8182 | **0.8250** | 605 |
| `result` | 0.6310 | 0.8649 | **0.7296** | 259 |

### Test Confusion Matrix
```
                 | Predicted: background | Predicted: method | Predicted: result
-----------------+-----------------------+-------------------+------------------
True: background |                   800 |                92 |               105
True: method     |                    84 |               495 |                26
True: result     |                    27 |                 8 |               224
```

---

## 4. Verification & Test Evidence

- **Backend Assistant Suite:** `pytest tests/backend/test_week4_assistant.py` → **24/24 passed (55.07s)**.
  - `test_research_query_grounded_response_with_citations`: verified citations, conversation creation, and response schema.
  - `test_research_query_calibrated_abstention`: verified honest abstention without hallucinated citations on out-of-scope query.
  - `test_query_rewriter_and_conversation_persistence`: verified conversational query rewriting with historical context.
  - `test_untrusted_prompt_boundary_formatting`: verified prompt injection boundary defense.
  - `test_research_query_validation_errors`: verified invalid inputs and 422 schema validation.
  - `test_unsupported_citation_marker_rejection`: verified rejection of unsourced claims.
  - `test_negation_contradiction_rejection`: verified rejection of sentences with opposite polarity.
  - `test_prompt_injection_in_passage_sanitized`: verified instruction stripping from passages.
  - `test_numeric_contradiction_rejection`: verified rejection of mutated factual numbers.
  - `test_double_negation_polarity_handling`: verified support for double negations without false contradiction.
  - `test_repeated_citation_marker_deduplication`: verified deduplication of identical citation markers.
- **Frontend Vitest Suite:** `npm test -- --run` → **8 test files, 71/71 passed (27.63s)**.
- **TypeScript & Lint:** Clean compile, 0 diagnostics.
