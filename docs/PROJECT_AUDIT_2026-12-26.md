# Project Audit — 2026-12-26

**Audited code:** branch `manav`, HEAD `6274b35`. Line numbers in the findings register refer to that commit.
**Status:** final. Sections 1–5 were written before any product code was changed; sections 6–8 record the fixes and checks.

## 1. Scope and method

- Followed each user path from page to API route, service, database, worker or model, and back to the evidence shown.
- Compared the code with `PRD.md`, `TRD.md`, `ARCHITECTURE.md`, `API_SPEC.md`, `DATABASE_SCHEMA.md`, `DESIGN.md` and `README.md`. Earlier review logs were treated as leads only.
- A finding is **confirmed** only if it was reproduced by running the current code, or if the outcome follows directly from a literal value in the source (marked *by inspection*).
- Reproductions used temporary databases and data folders. The real `data/` folder was fingerprinted first and not used.

**Pre-existing changes left alone:** `workflow.md` (line endings only) and the untracked `test_pdf.pdf`.

## 2. Baseline before changes

| Check | Result |
|---|---|
| Backend tests, 3 shards | 426 passed, 2 deselected, exit 0 |
| `ruff check --select F821,F811,F841,E9` | passed |
| Frontend `lint`, `typecheck` | passed |
| Models compared with a freshly migrated database | 0 differences, head `0013` |
| Secret patterns in tracked files | none found |
| `npm audit` | 13 advisories: 2 critical, 1 high, 10 moderate |
| Python packages against OSV | advisories for `certifi`, `transformers`, `filelock`, `setuptools` |

**Machine setting, not a repository defect:** `HF_HOME` on this machine points to an empty folder, while the pinned models are in `F:\dev\AppData\.cache\huggingface`. Model-dependent tests fail until `HF_HOME` points there.

## 3. Confirmed findings

### Critical

| ID | Finding and location | Evidence | Impact | Fix |
|---|---|---|---|---|
| A01 | Deleting one paper breaks search for its whole workspace. `backend/app/services/index_service.py:599-608`, `729-745` | Search returned 200; after `DELETE /api/papers/{other}` (204) the remaining paper returned 500 "Active index failed artifact integrity". | Search and assistant stay down until another paper is indexed. | Accept missing membership rows only when each one is explained by a deleted chunk. Any other mismatch still fails closed. |

### High

| ID | Finding and location | Evidence | Impact | Fix |
|---|---|---|---|---|
| A02 | Assistant and Model Lab routes skip authentication and ownership. `backend/app/api/assistant.py:27-75`, `api/intelligence.py:134`, `assistant_service.py:1131`, `1288-1388` | With `AUTH_ENABLED=true`, `/workspaces` returned 501 but these routes returned 200. Another user's conversation could be read, queried and deleted. | Bypasses the fail-closed guard and workspace isolation. | Require `get_current_user`; filter by owner; return 404 for foreign rows. |
| A03 | A crash after folder promotion blocks indexing for good. `index_service.py:910-916`, `1112-1118` | An orphan `v3` folder made 3 of 3 publishes raise `PublicationConflictError`. The existing crash test removes the folder itself, so it cannot see this. | The workspace can never index again without manual cleanup. | Pick the next version above both database and disk. Still never overwrite. |
| A04 | Valid questions return HTTP 500. `schemas/retrieval.py:20-26`, `assistant_service.py:1203` | A 1,500-character question returned 500 (the API allows 2,000), and so did a follow-up whose rewrite passed 1,000 characters. | Long questions and follow-ups fail with a generic error. | Use one set of limits; bound the rewrite; validate the paper count at the edge. |
| A05 | The database write lock is held while the answer is generated. `assistant_service.py:1188-1194` | A second connection got `database is locked` during generation. | A slow hosted model blocks uploads and the worker for up to 90 seconds. | Create the conversation only when saving the messages. |
| A06 | A citation can appear over the wrong paper. `frontend/src/pages/ResearchAssistantPage.tsx:668-684` | If the cited paper was deleted, page and quote change but the previous PDF stays open under "Supporting Citation Quote". | False evidence in an evidence-first product. | Clear the viewer and say the paper is unavailable. |
| A07 | Summaries, comparisons and experiments cite the wrong page. `intelligence_service.py:314-409`, `661`, `676`, `881` | A quote on page 2 was cited as page 1. A metric on page 4 was cited as page 3 with a quote that does not contain it. | Page-level provenance, the main promise, is wrong. | Locate the quote in the stored page text; quote the metric's own sentence. |

### Medium

| ID | Finding and location | Evidence | Fix |
|---|---|---|---|
| A08 | Deletion leaves derived data on disk. `paper_service.py:406`, `workspace_service.py:195` | Embedding and index files remained after deleting a workspace. API_SPEC §5-6 promises file cleanup. | Remove derived files after the commit. |
| A09 | Paper text can break out of the prompt's source block. `assistant_service.py:825-829` | A title and a passage containing `</source>` reached the hosted prompt unescaped. | Escape text and attributes in one shared formatter. |
| A10 | Reports fail on control characters and drop papers silently. `intelligence_service.py:940`, `980`, `1057` | A title or passage with a control character returned 500. | Clean text for XML; name any section that failed. |
| A11 | Analysis requests are barely validated. `schemas/intelligence.py:69-121` | Empty or duplicate paper lists, a 5,000-character title, comparing a paper with itself, and unprocessed papers all returned 200. | Add limits, 422 for self-comparison and 409 for papers that are not ready. |
| A12 | Library search misses accented authors and treats `%` and `_` as wildcards. `paper_service.py:355-363` | "Müller" found 0 of 1; "%" matched every paper. | Escape wildcards; also match the JSON-escaped form. |
| A13 | The workspace endpoint always says there is no index. `workspace_service.py:154` | `active_index` was null with an active index. | Return the active index. |
| A14 | Status codes contradict API_SPEC §2.3. `retrieval_service.py:107-134`, `assistant_service.py:1163` | 400, 404 and 503 where the contract says 409. | Return 409. |
| A15 | Two simultaneous summary requests can return 500. `intelligence_service.py:436-446` | An interleaved second request returned 500 on the unique constraint. | Fall back to updating the row that won. |
| A16 | Model Lab data depends on the start folder. `intelligence_service.py:43` | Started from another folder, no reports were found. | Resolve from the project root. |
| A17 | The workspace dialog discards typed text. `WorkspaceModal.tsx:80` | On submit the name was reset to empty and the busy state cleared, allowing a second submit. | Reset only when the dialog opens. |
| A18 | Assistant failures are hidden. `ResearchAssistantPage.tsx:400`, `453`, `518`, `594`, `705` | A failed paper list reads "No ready papers found"; a failed question is lost. | Show the errors; give the question back. |
| A19 | One failing workspace disables the Explorer. `ResearchExplorerPage.tsx:69`, `129` | Papers loaded, but "Unable to discover papers" disabled every action. | Report total failure only when nothing loaded. |
| A20 | Library and Quality Center do not recover or refresh. `LibraryPage.tsx`, `QualityCenterPage.tsx` | Retry did nothing after a list failure, another workspace's papers stayed visible, and processing papers never updated. | Retry the failed load; clear stale rows; poll while processing. |
| A21 | Model Lab makes wrong claims. `ModelLabPage.tsx:331`, `424`, `652` | "+22.89%" subtracts the *dev* majority score from the *test* score; on the test split the gap is 28.05 points. The results are TF-IDF but unnamed. The DistilBERT trial scored exactly the majority baseline (macro-F1 0.2467). `ml.train` does not exist. | Name the model, compare within one split, show the trial result, give a real command. |
| A22 | Keyboard focus is invisible on most buttons. `Button.tsx`, `Sidebar.tsx:186`, `globals.css` | In a browser, a focused navigation button matched `:focus-visible` with `outline: none` and `box-shadow: none`; inline styles override the ring. | Make the focus ring win over inline styles. |
| A23 | Controls lack accessible names. `ResearchAssistantPage.tsx:1291-2021`, `ResearchExplorerPage.tsx`, `PdfViewerModal.tsx:155-187` | Label queries found no matching control; buttons are nested inside links. | Add names, pressed states, a chat log role and plain links. |
| A24 | The hosted Anthropic request is rejected by current models. `assistant_service.py:861` | *By inspection, plus Anthropic's documentation:* `temperature` returns HTTP 400 on current Claude models. | Omit it for that provider. |

### Low

| ID | Finding and location | Evidence | Fix |
|---|---|---|---|
| A25 | Section chunk counts are inflated. `intelligence_service.py:107-112` | Sections reported 5 chunks for a paper with 3. | Count by section only. |
| A26 | An invalid chunk cursor silently restarts at page 1. `processing_service.py:674-679` | Returned 200; the papers list returns 400 for the same input. | Return 400. |
| A27 | Internal exception text reaches the client. `paper_service.py:233`, `retrieval_service.py:268`, `291` | *By inspection.* | Log the detail; return a plain message. |
| A28 | Conversation details: "what about" and "why did" never trigger the follow-up rewrite, both messages of a turn share one timestamp, and an unknown workspace returns an empty list. `assistant_service.py:138`, `1231`, `1288` | Timestamps and the 200 were observed; the trigger is *by inspection*. | Match phrases; order the timestamps; return 404. |
| A29 | Loading spinners do not spin. `globals.css` | No `@keyframes` rule exists in the loaded styles. | Add the keyframes, respecting reduced motion. |
| A30 | Outdated or untrue interface text: "Week 1 Foundation", "in Week 2", "bounding boxes", "coordinate-level highlighting". `LandingPage.tsx:44`, `220`, `DashboardPage.tsx:264`, `305`, `ResearchAssistantPage.tsx:994` | *By inspection:* the viewer is an iframe opened at a page and highlights nothing. A failed dashboard request also shows 0 papers. | Describe what the product does; show failed counts as unavailable. |
| A31 | Hosted retries have no pause. `assistant_service.py:875-948` | *By inspection.* ARCHITECTURE promises backoff. | Add short backoff and honour `Retry-After`. |
| A32 | `README.md` and `API_SPEC.md` do not match the implementation. | Generated route list compared with the documents. | Correct the README; add an implementation-status table to the API spec. |

## 4. Risks and dependencies (not product defects)

| Item | Assessment |
|---|---|
| `vite` 6.4.4: critical advisory GHSA-p4f5-76q4-ffq7 | Applies when the development server is reachable from the network. The launcher binds to `127.0.0.1` by default; do not pass another `-HostAddress` until it is upgraded. |
| `cross-spawn`, `parse5`, `minimatch`, `semver` | Development tools only (`eslint`, `jsdom`). |
| `certifi` 2026.7.22: GHSA-6q48-6c7w-9gw2 | Trusts root certificates with compromised intermediates. Matters for hosted providers and model downloads. |
| `transformers` 5.19.0, `filelock` 4.2.0, `setuptools` 84.0.0 | The reported features (`transformers serve`, locks shared with other local users, legacy wheel installs) are not used here. |
| No `Host` header check | A request with a foreign host name was answered. With no login, DNS rebinding could reach the local API. |
| Old index versions are never removed | Disk use grows with every publish. |
| Fonts load from Google | Each page load contacts Google. `DESIGN.md` asks for self-hosted fonts, which needs font files added. |

## 5. Open product decisions

- Whether a paper whose *re*processing failed should stay searchable with its last good version. `API_SPEC.md` §2.3 currently says no, and the code agrees.
- Whether deleting a paper should also remove its quotes from past conversations and finished reports.
- Where the promised index rebuild after deletions should run. There is no job type without a paper, so deleted papers' search terms stay in the index files until the next publish.
- Whether comparison cells with no matching section should show a fallback excerpt or "Not reported".
- Whether the PDF viewer should highlight the cited block (TRD §340); it is not built.

## 6. Dispositions

All 32 confirmed findings are fixed. "Backend test" means [test_audit_regressions.py](../tests/backend/test_audit_regressions.py), where test names carry the finding ID. "Frontend test" means [audit-regressions.test.tsx](../frontend/src/test/audit-regressions.test.tsx).

| ID | Changed files | Evidence |
|---|---|---|
| A01 | `index_service.py` | Backend tests, warm and cold cache, plus a control showing that unexplained membership loss still fails closed |
| A02 | `api/assistant.py`, `api/intelligence.py`, `assistant_service.py` | Backend tests: 501 with authentication enabled, 404 for another user's workspace, conversation not deleted |
| A03 | `index_service.py` | Backend test; the existing collision test now creates its folder mid-build, so "never overwrite" is still covered |
| A04 | `schemas/retrieval.py`, `schemas/assistant.py`, `assistant_service.py` | Backend tests at and above each limit |
| A05 | `assistant_service.py` | Backend test takes the write lock from a second connection during generation |
| A06 | `ResearchAssistantPage.tsx` | Frontend tests: deleted paper, and a paper outside the first 50 |
| A07 | `intelligence_service.py` | Backend tests. Metrics on different pages become separate records. The summary cache version is now 4.0, so old cached summaries are rebuilt when next opened |
| A08 | `quarantine_service.py`, `paper_service.py`, `workspace_service.py`, `worker/engine.py` | Backend test, including that another workspace's files stay. The worker's cleanup after a late write is tested directly |
| A09 | `assistant_service.py` | Backend test with hostile title, section and text |
| A10, A11 | `intelligence_service.py`, `schemas/intelligence.py`, `ResearchExplorerPage.tsx` | Backend tests |
| A12 | `paper_service.py` | Backend test. SQLite still compares accented letters case-sensitively ("müller" finds "Müller", "MÜLLER" does not) |
| A13 | `workspace_service.py` | Backend test |
| A14 | `retrieval_service.py`, `assistant_service.py` | Two assertions in `test_phase6_retrieval.py` changed from 400 and 404 to 409, as API_SPEC §2.3 requires |
| A15, A16 | `intelligence_service.py` | Backend tests |
| A17 | `WorkspaceModal.tsx`, `ConfirmDialog.tsx`, `PdfViewerModal.tsx` | Frontend tests |
| A18 | `ResearchAssistantPage.tsx` | Frontend tests |
| A19 | `ResearchExplorerPage.tsx` | Frontend tests |
| A20 | `LibraryPage.tsx`, `PaperList.tsx`, `QualityCenterPage.tsx`, `App.tsx` | Frontend tests |
| A21 | `ModelLabPage.tsx` | Frontend tests; one old assertion that required "Step 15 Resumed" was replaced |
| A22, A29 | `globals.css` | Checked in a browser with the real Tab key: the settled ring is 2px canvas plus 2px blue on a sidebar button, where it was previously invisible |
| A23 | `ResearchAssistantPage.tsx`, `ResearchExplorerPage.tsx`, `PdfViewerModal.tsx` | Frontend tests |
| A24, A31 | `assistant_service.py` | Backend tests with a fake HTTP client. No live provider was called |
| A25 | `intelligence_service.py` | Backend test |
| A26 | `processing_service.py` | Backend test, valid and invalid cursor |
| A27 | `paper_service.py`, `retrieval_service.py` | Existing suites; no dedicated test |
| A28 | `assistant_service.py` | Backend tests |
| A30 | `LandingPage.tsx`, `DashboardPage.tsx`, `ResearchAssistantPage.tsx`, `ResearchExplorerPage.tsx` | Frontend tests for the dashboard; the rest is text |
| A32 | `README.md`, `API_SPEC.md` §19, `ARCHITECTURE.md` | Route table generated from the running application's OpenAPI document |

**Found while reviewing the changes, and fixed:** the new shared source formatter had dropped the paper title from hosted prompts; metrics on a chunk's second page were being skipped; and a failed upload to an empty library would have been described as a failed list. The last two have tests of their own, and the prompt test now checks the title.

## 7. Verification

These results are from the audited fixes, before the dependency upgrade. Section 9 has the results after it.

| Check | Result |
|---|---|
| Backend tests, 3 shards | 454 passed (173 + 131 + 150), 2 deselected by the project's own `clean_install` marker, exit 0 |
| New backend tests run against commit `6274b35` | 25 of the first 26 fail there. The one that passes is a control that must hold in both versions. Two tests added later were not run against the old commit |
| Frontend tests | 104 passed, exit 0 |
| Frontend `typecheck`, `lint` | exit 0 |
| Frontend production build | exit 0, written to a temporary folder |
| `ruff check --select F821,F811,F841,E9` | passed |
| Browser suite, `run_browser_suite.ps1 -RequireWeek6` | exit 0; no unexpected console errors, page errors or failed requests. Only tests changed after this run |
| `git diff --check` | exit 0 |
| `data/`, `workflow.md`, `test_pdf.pdf` compared with fingerprints from before the work | 164 of 164 unchanged |

The browser suite always overwrites its tracked summary in `docs/` and its screenshots in `artifacts/`. Both were backed up during the run and restored byte for byte, so the committed summary still describes the earlier run.

To repeat the backend checks on this machine, set `HF_HOME` as described in section 2, then run the commands in `README.md`.

## 8. Remaining risks and untested conditions

- The open decisions in section 5 are unchanged, as are the missing `Host` check, the growing index folders and the Google-hosted fonts.
- `data/` may still hold files of papers deleted before this change. They were not touched.
- If a workspace is deleted at the moment its index is being published, an index folder can still be left behind.
- Hosted providers, the network-exposed development server, other browsers, and a real screen reader were not tested.
- `scripts/test_user_acceptance.py` was not run, because it rewrites tracked evidence in `docs/` and `artifacts/`.

## 9. Dependency upgrade

Done after the audit, with the owner's approval. `npm audit` and an OSV check of all 73 installed Python packages now report no advisories.

| Package | Before | After | Note |
|---|---|---|---|
| `vite` | 6.4.4 | 6.4.6 | Both critical advisories fixed |
| `cross-spawn`, `parse5`, `minimatch`, `semver` | 7.0.6, 8.0.1, 10.2.6, 6.3.1 and 7.8.5 | 7.1.2, 8.1.1, 11.0.27, 6.3.2 and 7.8.6 | `eslint` and `typescript-eslint` moved to 10.17.0 and 8.77.0 with them. Only the lockfile changed |
| `certifi` | 2026.7.22 | 2026.11.20 | |
| `filelock`, `setuptools` | 4.2.0, 84.0.0 | 4.7.0, 84.2.1 | |
| `opentelemetry-api` | 1.45.1 | 1.46.2 | Required by FastAPI. Missing from section 2: found when scanning again |
| `transformers` | 5.19.0 | 5.25.1 | Needs `huggingface-hub` 2.x (now 2.8.0) |
| `sentence-transformers` | 6.1.0 | 6.2.0 | No advisory. 6.1.0 does not allow `huggingface-hub` 2.x |

`requirements.txt`, `requirements-ml.txt` and `backend/pyproject.toml` now carry these minimum versions.

### Effect on results

- **Search:** token IDs and embeddings of 51 texts were bit-identical before and after, so existing indexes stay valid.
- **A33 (medium, fixed by the upgrade):** the claim verifier misread ligatures, which are common in PDF text. "classiﬁcation" became `class i [UNK] cation`, because `transformers` 5.19.0 ignored the model's own text normalizer. On 240 sentence pairs from the sample papers, the old tokenizer matched the model's reference `tokenizer.json` on 149 and the new one on all 240.
- **Claim checks can change:** scores moved on 96 of those 240 pairs and 5 crossed a 0.55 threshold. The project's 20-case labelled benchmark gives the same result in both versions: precision 1.0, recall 0.75. New answers use the new scores; saved answers keep their old labels.
- `test_claim_verifier_tokenizer_reads_pdf_ligatures` fails with the old versions and passes with the new ones.

### Checks after the upgrade

| Check | Result |
|---|---|
| Backend tests, 3 shards | 455 passed (173 + 131 + 151), exit 0 |
| Clean-install tests, normally skipped | 2 passed. The fresh environment, with `transformers` 5.27.1, gave identical embeddings |
| Frontend tests, `typecheck`, `lint`, production build | 104 passed; all exit 0 |
| `ruff`, `prepare_models --verify-only`, `ml_smoke_check.py` | exit 0 |
| Browser suite, `-RequireWeek6` | exit 0, no unexpected errors; the evidence files it overwrites were restored |

## 10. Whole-project review, 2026-12-27

A second review found defects that sections 2–9 had missed. The high and medium ones are fixed. Tests are in [test_review_regressions.py](../tests/backend/test_review_regressions.py) unless another file is named, and each was seen failing before its fix.

| ID | Severity | Problem | Fix |
|---|---|---|---|
| R01 | High | Any question of four words or fewer borrowed the previous topic. "Who won Eurovision?" after a question about accuracy returned a cited answer. | Only questions that refer back borrow the topic. If a follow-up names its own subject, that subject must also appear in the evidence. |
| R02 | High | A heading with its number and title on separate lines was missed: 69% of the DPR paper was labelled "abstract". | Both lines are read as one heading. A subsection with a neutral title takes its parent's section. |
| R03 | Medium | "1975. Some results on…" in a bibliography became a "results" section, so references became searchable. | Years are not section numbers, and numbered entries no longer end the references. |
| R04 | Medium | A dead worker's publication slot was never recovered if Windows gave its process ID to another program. | The slot also records the owner's start time. Slots written by older versions keep the old rule. |
| R05 | Medium | An upload waiting for the database froze every request. | The upload route runs in a worker thread. |
| R06 | Medium | The claim-check label vanished when the page reloaded a new conversation. | The label is saved with the message (migration `0014`). Test also in `assistant.test.tsx`. |
| R07 | Medium | Sentences copied word for word were each checked by the model: 13 s for one answer, now 0.1 s. | Exact copies skip the model and are labelled "Quoted word for word from the paper". Anything reworded is still checked. |
| R08 | Medium | The launcher discarded all backend and worker output. | Output goes to `logs/`. Test in `test_launcher_script.py`. |
| R09 | Medium | Found later, while testing with a new paper. Without a title in the PDF's own metadata, the first text on page 1 became the title: a permission notice for "Attention Is All You Need", the journal header for T5. | The largest text in the top half of page 1 is used. If nothing stands out, the first text is still used. |
| R10 | Medium | Found while tracing R11. When validating, extracting, sectioning, chunking or indexing failed, the real error was logged nowhere. The user only saw "An error occurred during document processing." | The worker logs the full error. The user still sees the safe message. |
| R11 | Medium | One test upload failed at the indexing step. Windows refuses to rename a new index folder while another program, such as a virus scanner, has one of its files open. One refusal failed the whole paper. | The rename is retried for up to 5 seconds. |

**After updating:**

- Run migration `0014`. `start_local.ps1` does this by itself; `start_backend.ps1` does not.
- Reprocess existing papers to give them the corrected sections and titles.
- Answers saved before this change show no claim-check label.

**Existing tests changed:** the expected migration head is `0014`. In `test_week4_assistant.py`, one passage was lengthened so its claims are no longer exact copies, and one exact copy now expects `verbatim`.

**Limits:** process start times are read only on Windows. Lettered appendices ("A Proofs") after the references are still treated as references. A journal name printed larger than the title would be taken as the title.

**R11 is the likely cause, not a proven one.** The failed upload left no log. Holding an index file open for 50 ms gives the same message, at the same step, with no saved index. It never failed by itself again: not in 412 repeats of the indexing step, 1,366 folder renames or 8 fresh uploads made before the retry was added.

### Checks

| Check | Result |
|---|---|
| Backend tests, 3 shards | 487 passed (173 + 131 + 183), exit 0 |
| Frontend tests, `typecheck`, `lint`, production build | 105 passed; all exit 0 |
| `ruff check --select F821,F811,F841,E9` | passed |
| Migration `0014` up, down and up again; models compared with the result | exit 0, 0 differences |
| Browser suite, `-RequireWeek6` | exit 0; the evidence files it overwrites were restored |
| After R09: backend tests; titles of the 7 papers on this machine | 492 passed, exit 0; all 7 correct. Browser suite: exit 0 when run alone |
| After R10 and R11: backend tests; browser suite run alone | 500 passed, one of them on a rerun after a stress test had overwritten the evidence file it reads; exit 0 |
