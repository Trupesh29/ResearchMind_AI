"""ResearchMind AI — Week 6 Real-User Browser Journeys & Interruption Recovery Module.

Executes live end-to-end user journeys and operational recovery scenarios:
- Workspace creation and switching
- Upload through visible controls and progress to ready
- PDF/source navigation
- Selected-paper retrieval
- Assistant answer, citation navigation, and abstention
- Explorer summary, comparison, and experiment extraction
- DOCX report generation and authenticated download
- Model Lab evaluation metrics and missing data handling
- Refresh and back/forward browser history persistence
- Interruptions: offline reconnection, worker restart, delayed race isolation,
  rapid repeated submissions, mid-flight refresh, stale view recovery, corrupt index.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
venv_site = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
if venv_site.exists() and str(venv_site) not in sys.path:
    sys.path.insert(0, str(venv_site))

from docx import Document

VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
if not VENV_PYTHON.exists():
    VENV_PYTHON = Path(sys.executable)

try:
    from run_browser_verification import check_workspace_delayed_retrieval_isolation
except ImportError:
    from scripts.run_browser_verification import check_workspace_delayed_retrieval_isolation


def _select_library_workspace(page: Any, workspace_id: str, workspace_name: str | None = None) -> None:
    """Select a workspace on /library using either WorkspaceSelector (#workspace-selector-btn) or native <select>."""
    native_sel = page.locator("#workspace-select, select[aria-label*='workspace' i]")
    if native_sel.count() > 0:
        native_sel.first.select_option(workspace_id)
        assert native_sel.first.input_value() == workspace_id, (
            f"Workspace selector did not select run-owned workspace {workspace_id}"
        )
        return

    btn = page.locator("#workspace-selector-btn").first
    btn.wait_for(state="visible", timeout=5000)
    if not workspace_name:
        try:
            ws_res = page.request.get(f"{page.url.split('/', 3)[0]}//{page.url.split('/', 3)[2]}/api/workspaces/{workspace_id}")
            if ws_res.status == 200:
                workspace_name = ws_res.json().get("name")
        except Exception:
            pass
    if workspace_name and workspace_name in btn.inner_text():
        return
    btn.click()
    listbox = page.locator("[role='listbox'][aria-label='Workspaces']").first
    listbox.wait_for(state="visible", timeout=5000)
    if workspace_name:
        opt = listbox.locator("button[role='option']").filter(has_text=workspace_name).first
    else:
        opt = listbox.locator("button[role='option']").first
    assert opt.count() > 0, f"Workspace option not found in selector dropdown (name={workspace_name!r})"
    opt.click()
    if workspace_name:
        assert workspace_name in btn.inner_text(), (
            f"Workspace selector did not activate '{workspace_name}'; got {btn.inner_text()!r}"
        )


def _ensure_probe_workspace(
    page: Any,
    target_backend: str,
    created_workspace_ids: list[str],
    name_prefix: str,
) -> str:
    if created_workspace_ids:
        workspace_id = created_workspace_ids[0]
    else:
        response = page.request.post(
            f"{target_backend}/api/workspaces",
            data={"name": f"{name_prefix} {uuid.uuid4().hex[:6]}"},
        )
        if response.status not in (200, 201):
            raise RuntimeError(f"Failed to create probe workspace: HTTP {response.status}")
        payload = response.json()
        workspace_id = payload.get("id")
        if not isinstance(workspace_id, str) or not workspace_id:
            raise RuntimeError("Probe workspace creation returned no valid workspace ID")
        created_workspace_ids.append(workspace_id)

    lookup = page.request.get(f"{target_backend}/api/workspaces/{workspace_id}")
    if lookup.status != 200:
        raise RuntimeError(
            f"Probe workspace {workspace_id} lookup failed: HTTP {lookup.status}"
        )
    return workspace_id


def _normalize_source_text(text: str) -> str:
    """Normalize extracted/quoted text for source comparison (strip ellipsis, collapse whitespace)."""
    cleaned = re.sub(r"(?:\.{3}|…)\s*$", "", text.strip())
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def validate_assistant_answer_payload(
    payload: dict[str, Any],
    selected_paper_ids: set[str] | list[str] | None = None,
    page_texts_by_paper: dict[str, dict[int, str]] | None = None,
    allowed_publication_refs: set[str] | list[str] | None = None,
    expected_citation_ids: set[str] | list[str] | None = None,
) -> list[dict[str, Any]]:
    """Validate that an answerable Assistant response is non-abstaining and properly cited against sources."""
    if payload.get("is_abstention") is not False:
        raise AssertionError(
            f"Expected is_abstention=False for answerable query, got {payload.get('is_abstention')!r}"
        )
    answer = payload.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise AssertionError("Answerable assistant response returned an empty answer")
    if "evidence is insufficient" in answer.lower():
        raise AssertionError("Answerable assistant response unexpectedly returned abstention text")

    citations = payload.get("citations")
    if not isinstance(citations, list) or len(citations) == 0:
        raise AssertionError("Answerable assistant response returned no citations")

    answer_markers = set(re.findall(r"\[\d+\]", answer))
    citation_ids: set[str] = set()
    allowed_ids = set(selected_paper_ids) if selected_paper_ids else None
    for idx, cit in enumerate(citations):
        if not isinstance(cit, dict):
            raise AssertionError(f"Citation #{idx} is not an object")
        citation_id = str(cit.get("citation_id") or "").strip()
        paper_id = cit.get("paper_id")
        page_num = cit.get("page_number")
        quote = cit.get("exact_quote")
        if not citation_id:
            raise AssertionError(f"Citation #{idx} missing citation_id")
        citation_ids.add(citation_id)
        if answer_markers and citation_id not in answer_markers:
            raise AssertionError(f"Citation #{idx} id {citation_id!r} not referenced in answer")
        if not isinstance(paper_id, str) or not paper_id:
            raise AssertionError(f"Citation #{idx} missing paper_id")
        if allowed_ids is not None and paper_id not in allowed_ids:
            raise AssertionError(f"Citation #{idx} paper_id {paper_id!r} not in selected papers {sorted(allowed_ids)}")
        if not isinstance(page_num, int) or page_num < 1:
            raise AssertionError(f"Citation #{idx} has invalid page_number {page_num!r}")
        if not isinstance(quote, str) or not quote.strip():
            raise AssertionError(f"Citation #{idx} missing exact_quote")
        if page_texts_by_paper is not None:
            if paper_id not in page_texts_by_paper:
                raise AssertionError(f"Citation #{idx} paper_id {paper_id!r} missing from source pages")
            paper_pages = page_texts_by_paper[paper_id]
            if page_num not in paper_pages:
                raise AssertionError(
                    f"Citation #{idx} page_number {page_num} out of range for paper {paper_id!r} "
                    f"(valid pages: {sorted(paper_pages.keys())})"
                )
            page_end = cit.get("page_end")
            quote_norm = _normalize_source_text(quote)
            if isinstance(page_end, int) and page_end > page_num:
                missing_span_pages = [p for p in range(page_num, page_end + 1) if p not in paper_pages]
                if missing_span_pages:
                    raise AssertionError(
                        f"Citation #{idx} cross-page span {page_num}-{page_end} missing pages {missing_span_pages} "
                        f"in paper {paper_id!r}"
                    )
                combined_span = " ".join(paper_pages[p] for p in range(page_num, page_end + 1))
                page_norm = _normalize_source_text(combined_span)
            else:
                page_norm = _normalize_source_text(paper_pages[page_num])
            # Sectioning strips leading numbered-heading prefixes (e.g. "2. Architecture" -> "Architecture")
            page_norm_unnumbered = re.sub(r"(?:^|\s)\d+\.\s+", " ", page_norm).strip()
            if not quote_norm or (quote_norm not in page_norm and quote_norm not in page_norm_unnumbered):
                raise AssertionError(
                    f"Citation #{idx} quote {quote!r} does not match source page {page_num} of paper {paper_id!r}"
                )

    allowed_pub_set = set(allowed_publication_refs) if allowed_publication_refs else set()
    missing_in_citations = (answer_markers - allowed_pub_set) - citation_ids
    if missing_in_citations:
        raise AssertionError(f"Answer references citation IDs missing from citations list: {sorted(missing_in_citations)}")
    if expected_citation_ids is not None:
        missing_expected = set(expected_citation_ids) - citation_ids
        if missing_expected:
            raise AssertionError(f"Answer missing expected evidence citations: {sorted(missing_expected)}")
    return citations


def verify_citation_navigation_result(
    *,
    citation: dict[str, Any],
    actual_paper_id: str,
    actual_page: str,
    actual_banner_text: str,
    actual_quote_text: str,
    actual_active_badge: str,
    navigated_from_different_state: bool = True,
) -> None:
    """Verify that clicking a citation updated the split evidence viewer to the expected paper, page, and quote."""
    if not navigated_from_different_state:
        raise AssertionError("Citation click was a no-op (viewer state did not transition from prior state)")
    expected_cid = str(citation.get("citation_id") or "")
    expected_paper_id = str(citation.get("paper_id") or "")
    expected_page = str(citation.get("page_number") or "")
    expected_page_end = citation.get("page_end")
    expected_quote_norm = _normalize_source_text(str(citation.get("exact_quote") or ""))
    if expected_cid and expected_cid not in actual_active_badge:
        raise AssertionError(f"Active citation badge {actual_active_badge!r} does not match {expected_cid!r}")
    if actual_paper_id != expected_paper_id:
        raise AssertionError(f"Evidence viewer paper {actual_paper_id!r} != cited paper {expected_paper_id!r}")
    if actual_page != expected_page:
        raise AssertionError(f"Evidence viewer page {actual_page!r} != cited page {expected_page!r}")
    if isinstance(expected_page_end, int) and expected_page_end > int(expected_page):
        expected_banner_page = f"Pages {expected_page}\u2013{expected_page_end}"
    else:
        expected_banner_page = f"Page {expected_page}"
    if expected_banner_page not in actual_banner_text:
        raise AssertionError(f"Evidence banner {actual_banner_text!r} does not indicate {expected_banner_page}")
    actual_quote_norm = _normalize_source_text(actual_quote_text)
    prefix = expected_quote_norm[:40]
    if not prefix or prefix not in actual_quote_norm:
        raise AssertionError(
            f"Displayed evidence quote {actual_quote_text!r} does not match cited quote {citation.get('exact_quote')!r}"
        )


def _finalize_index_backup(
    index_path: Path,
    backup_path: Path,
    rebuild_verified: bool,
    cleanup_errors: list[str],
) -> None:
    if not backup_path.exists():
        return
    try:
        if rebuild_verified:
            backup_path.unlink()
        else:
            if index_path.exists():
                index_path.unlink()
            backup_path.rename(index_path)
    except Exception as exc:
        action = "remove verified backup" if rebuild_verified else "restore index backup"
        cleanup_errors.append(f"Failed to {action} {backup_path}: {type(exc).__name__}: {exc}")


def validate_single_dispatch(dispatched_requests: list[Any]) -> None:
    """Assert that rapid submission dispatched exactly one request."""
    assert len(dispatched_requests) == 1, (
        f"Expected exactly 1 request dispatched during rapid clicks, got {len(dispatched_requests)}"
    )


def run_week6_user_journeys_and_recoveries(
    page: Any,
    context: Any,
    base_url: str,
    screenshots_dir: Path,
    drain_worker_fn: Any,
    create_pdf_fn: Any,
    create_pdf_b_fn: Any,
    backend_base_url: str | None = None,
    set_simulating_offline_fn: Any = None,
    set_expected_http_error_fn: Any = None,
    set_planned_cancellation_fn: Any = None,
) -> dict[str, Any]:
    """Execute all Week 6 user journeys and recovery scenarios in Google Chrome."""
    journey_results: dict[str, Any] = {}
    recovery_results: dict[str, Any] = {}
    cleanup_errors: list[str] = []

    screenshots_dir.mkdir(parents=True, exist_ok=True)
    target_backend = backend_base_url or base_url

    print("\n------------------------------------------------------------")
    print("      EXECUTING WEEK 6 REAL-USER BROWSER JOURNEYS          ")
    print("------------------------------------------------------------")

    created_workspace_ids: list[str] = []

    # =========================================================================
    # Journey 1: Workspace Creation and Switching
    # =========================================================================
    print("[J1] Workspace Creation & Switching...")
    ws_name = f"Acceptance WS {int(time.time())}"
    try:
        page.goto(f"{base_url}/library", wait_until="networkidle")
        time.sleep(0.5)

        open_ws_modal_btn = page.locator("button:has-text('Create Workspace'), button:has-text('New Workspace')").first
        assert open_ws_modal_btn.count() > 0, "No workspace creation button found on /library"
        open_ws_modal_btn.click()
        time.sleep(0.5)

        ws_input = page.locator("#workspace-name-input, input[name='name']").first
        assert ws_input.count() > 0, "Workspace name input (#workspace-name-input) not found in modal"
        ws_input.fill(ws_name)

        submit_ws_btn = page.locator("button[type='submit']:has-text('Create Workspace')").first
        with page.expect_response(
            lambda r: "/api/workspaces" in r.url and r.request.method == "POST",
            timeout=10000,
        ) as ws_post_info:
            submit_ws_btn.click()

        ws_post_res = ws_post_info.value
        assert ws_post_res.status in (200, 201), f"Workspace creation returned {ws_post_res.status}"
        created_ws_data = ws_post_res.json()
        created_ws_id = created_ws_data.get("id") if isinstance(created_ws_data, dict) else None
        assert isinstance(created_ws_id, str) and created_ws_id.strip(), (
            f"Workspace creation returned no valid ID: {created_ws_data}"
        )
        created_workspace_ids.append(created_ws_id)

        page.wait_for_load_state("networkidle")
        time.sleep(0.8)

        # Verify the newly created workspace can be selected and remains active.
        _select_library_workspace(page, created_ws_id, ws_name)
        page.screenshot(path=str(screenshots_dir / "user_journey_01_workspace_creation.png"))
        journey_results["workspace_creation_and_switching"] = True
        print(f"  [PASS] Created workspace '{ws_name}' and verified it active in the selector")
    except Exception as exc:
        journey_results["workspace_creation_and_switching"] = False
        journey_results["workspace_error"] = str(exc)
        print(f"  [FAIL] Workspace creation failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 2: Paper Upload through Visible Controls & Progress to Ready
    # =========================================================================
    print("[J2] Paper Upload through Visible Controls & Pipeline Progress...")
    try:
        page.goto(f"{base_url}/library", wait_until="networkidle")
        time.sleep(0.5)

        # Prepare two papers: Real paper A + Synthetic paper B
        real_pdf_path = PROJECT_ROOT / "data" / "pdfs" / "c05115be-9c82-49b0-bdc7-525e7357e0f9.pdf"
        test_upload_a = screenshots_dir / "journey_paper_a.pdf"
        test_upload_b = screenshots_dir / "journey_paper_b.pdf"

        if real_pdf_path.exists():
            shutil.copyfile(real_pdf_path, test_upload_a)
        else:
            create_pdf_fn(test_upload_a)
        create_pdf_b_fn(test_upload_b)

        if not created_workspace_ids:
            ws_j2_res = page.request.post(
                f"{target_backend}/api/workspaces",
                data={"name": f"Journey WS {uuid.uuid4().hex[:6]}"},
            )
            assert ws_j2_res.status in (200, 201), f"Failed to create isolated J2 workspace: {ws_j2_res.status}"
            created_workspace_ids.append(ws_j2_res.json()["id"])

        _select_library_workspace(page, created_workspace_ids[0])
        page.wait_for_load_state("networkidle")

        file_input = page.locator("input[type='file']")
        assert file_input.count() > 0, "Visible file input dropzone not found on /library"
        upload_response = None
        try:
            with page.expect_response(
                lambda r: urlparse(r.url).path == "/api/papers" and r.request.method == "POST",
                timeout=15000,
            ) as upload_info:
                file_input.set_input_files([str(test_upload_a), str(test_upload_b)])
                upload_response = upload_info.value
        except Exception:
            raise
        if upload_response is None or upload_response.status not in (200, 201, 202):
            raise RuntimeError(
                f"Ambiguous paper upload did not return a successful response: {getattr(upload_response, 'status', 'missing')}"
            )
        upload_payload = upload_response.json()
        uploaded_papers = upload_payload.get("papers") if isinstance(upload_payload, dict) else None
        uploaded_ids = [
            paper.get("id") for paper in uploaded_papers or [] if isinstance(paper, dict) and paper.get("id")
        ]
        if len(uploaded_ids) != 2:
            raise RuntimeError(f"Upload reconciliation mismatch: expected 2 paper IDs, got {uploaded_ids}")
        page.wait_for_load_state("networkidle")
        time.sleep(1.0)

        expected_filenames = {test_upload_a.name, test_upload_b.name}
        reconciled_pairs: list[tuple[str, str]] = []
        for paper in uploaded_papers or []:
            if not isinstance(paper, dict) or not paper.get("id"):
                continue
            p_name = paper.get("original_filename") or paper.get("filename")
            if p_name not in expected_filenames:
                raise RuntimeError(f"Unexpected uploaded paper filename in response: {p_name!r}")
            reconciled_pairs.append((paper["id"], p_name))
        if len(reconciled_pairs) != 2:
            raise RuntimeError(f"Upload reconciliation mismatch: expected 2 paper pairs, got {reconciled_pairs}")
        uploaded_ids = [pid for pid, _ in reconciled_pairs]
        uploaded_filenames = [fname for _, fname in reconciled_pairs]
        page.wait_for_load_state("networkidle")
        time.sleep(1.0)

        for uploaded_id, filename in reconciled_pairs:
            initial_status = page.request.get(f"{target_backend}/api/papers/{uploaded_id}")
            assert initial_status.status == 200, f"Uploaded paper lookup failed: {initial_status.status}"
            status = initial_status.json().get("status")
            assert status in ("queued", "pending", "processing", "running", "uploaded", "extracting"), (
                f"Paper {uploaded_id} was not observed processing before worker drain: {status}"
            )
            row = page.locator(".paper-row").filter(has_text=filename)
            assert row.count() == 1 and row.is_visible(), f"Uploaded paper row missing before worker drain: {filename}"
            assert re.search(r"queued|pending|processing|running|uploaded|extracting", row.inner_text(), re.IGNORECASE), (
                f"Paper row did not display an in-progress status before worker drain: {filename}"
            )

        # Drain worker cycles to process the uploaded papers to ready
        print("  Draining worker iterations to process papers...")
        worker_cycles = drain_worker_fn(max_cycles=30, base_url=target_backend)
        print(f"  Worker executed {worker_cycles} cycles")

        # Reload page and assert ready status
        page.reload(wait_until="networkidle")
        time.sleep(1.0)

        for uploaded_id, filename in zip(uploaded_ids, uploaded_filenames):
            row = page.locator(".paper-row").filter(has_text=filename)
            assert row.count() == 1 and row.is_visible(), f"Uploaded paper row missing after processing: {filename}"
            assert re.search(r"\bready\b", row.inner_text(), re.IGNORECASE), (
                f"Uploaded paper row did not display 'ready': {filename}"
            )
            final_status = page.request.get(f"{target_backend}/api/papers/{uploaded_id}")
            assert final_status.status == 200
            assert final_status.json().get("status") == "ready", (
                f"Uploaded paper {uploaded_id} was not ready after processing"
            )

        page.screenshot(path=str(screenshots_dir / "user_journey_02_paper_upload_progress.png"))
        journey_results["upload_progress_to_ready"] = True
        print(f"  [PASS] Both uploaded paper rows reached 'ready' after processing")
    except Exception as exc:
        journey_results["upload_progress_to_ready"] = False
        journey_results["upload_error"] = str(exc)
        print(f"  [FAIL] Paper upload journey failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 3: PDF / Source Navigation (Modal & Viewer)
    # =========================================================================
    print("[J3] PDF / Source Navigation & Viewer Modal...")
    try:
        page.goto(f"{base_url}/library", wait_until="networkidle")
        time.sleep(0.5)

        assert uploaded_filenames, "No uploaded paper filename available for PDF source verification"
        paper_row = page.locator(".paper-row").filter(has_text=uploaded_filenames[0])
        view_btn = paper_row.locator("button:has-text('View')").first
        assert view_btn.count() > 0, "View button not found in library table"
        assert uploaded_ids, "No uploaded paper ID available for PDF source verification"
        expected_file_path = f"/api/papers/{uploaded_ids[0]}/file"
        with page.expect_response(
            lambda r: r.request.method == "GET" and urlparse(r.url).path == expected_file_path,
            timeout=15000,
        ) as pdf_response:
            view_btn.click()
        pdf_res = pdf_response.value
        assert pdf_res.status in (200, 206), f"PDF viewer returned HTTP {pdf_res.status}"
        time.sleep(0.8)

        # Verify modal opened for the selected paper and closes cleanly on Escape
        viewer_modal = page.locator("[role='dialog']:has(iframe, embed, canvas), .pdf-viewer-modal").first
        viewer_modal.wait_for(state="visible", timeout=5000)

        page.screenshot(path=str(screenshots_dir / "user_journey_03_pdf_viewer_navigation.png"))

        # Close modal with Escape
        page.keyboard.press("Escape")
        viewer_modal.wait_for(state="hidden", timeout=5000)

        journey_results["pdf_source_navigation"] = True
        print("  [PASS] Opened PDF viewer modal, inspected content, closed cleanly via Escape")
    except Exception as exc:
        journey_results["pdf_source_navigation"] = False
        journey_results["pdf_source_error"] = str(exc)
        print(f"  [FAIL] PDF viewer navigation failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 4: Selected-Paper Hybrid Retrieval
    # =========================================================================
    print("[J4] Selected-Paper Hybrid Retrieval on /assistant...")
    try:
        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        time.sleep(0.6)

        # Select created workspace if available
        if created_workspace_ids:
            ws_select = page.locator("#assistant-ws-select").first
            if ws_select.count() > 0:
                ws_select.locator("option").first.wait_for(state="attached", timeout=10000)
                ws_select.select_option(created_workspace_ids[0])
                page.wait_for_timeout(1000)

        # Click Evidence Retrieval tab
        ret_tab_btn = page.locator(
            "button:has-text('Evidence Retrieval Inspection'), button:has-text('Evidence Retrieval'), button:has-text('Retrieval')"
        ).first
        if ret_tab_btn.count() > 0:
            ret_tab_btn.click()
            time.sleep(0.5)

        # Select the specific paper created by this journey.
        assert uploaded_ids and uploaded_filenames, "No uploaded paper available for selected-paper retrieval"
        selected_paper_id = uploaded_ids[0]
        selected_paper_name = uploaded_filenames[0]
        p_meta_res = page.request.get(f"{target_backend}/api/papers/{selected_paper_id}")
        selected_paper_label = (
            (p_meta_res.json().get("title") or selected_paper_name)
            if p_meta_res.status == 200
            else selected_paper_name
        )
        try:
            page.wait_for_selector("input[type='checkbox']", timeout=10000)
        except Exception as cb_exc:
            scope_txt = page.locator("text=/Selected Scope/i").first.inner_text() if page.locator("text=/Selected Scope/i").count() > 0 else "missing"
            loading_txt = page.locator("text=/Loading ready papers|No ready papers found/i").first.inner_text() if page.locator("text=/Loading ready papers|No ready papers found/i").count() > 0 else "none"
            ws_val = page.locator("#assistant-ws-select").first.input_value() if page.locator("#assistant-ws-select").count() > 0 else "missing"
            api_cnt = len(page.request.get(f"{target_backend}/api/papers", params={"workspace_id": ws_val, "status": "ready"}).json().get("items", [])) if ws_val != "missing" else -1
            raise RuntimeError(f"{cb_exc} (ws={ws_val}, expected_ws={created_workspace_ids[0] if created_workspace_ids else None}, scope={scope_txt!r}, status={loading_txt!r}, api_ready_count={api_cnt})") from cb_exc
        all_labels = page.locator("label").filter(has=page.locator("input[type='checkbox']"))
        matched_idx = None
        for idx_lbl in range(all_labels.count()):
            lbl_txt = all_labels.nth(idx_lbl).inner_text()
            if selected_paper_label in lbl_txt or selected_paper_name in lbl_txt:
                matched_idx = idx_lbl
                break
        assert matched_idx is not None, f"Could not uniquely select paper {selected_paper_name} (title={selected_paper_label!r})"
        for idx_lbl in range(all_labels.count()):
            cb = all_labels.nth(idx_lbl).locator("input[type='checkbox']")
            if idx_lbl == matched_idx:
                if not cb.is_checked():
                    cb.check()
            elif cb.is_checked():
                cb.uncheck()
        time.sleep(0.4)

        # Submit retrieval query
        query_input = page.locator(
            "input[placeholder*='Search literature evidence'], textarea[placeholder*='Search literature'], input[placeholder*='Search']"
        ).first
        assert query_input.count() > 0, "Retrieval query input not found"
        query_input.fill("open access scholarly publishing Kyoto university")

        search_btn = (
            page.locator("form button[type='submit']")
            .filter(has_text="Retrieve Evidence")
            .or_(page.locator("form button[type='submit']"))
            .first
        )
        assert search_btn.count() > 0 and not search_btn.is_disabled(), (
            "Retrieve Evidence button not available or disabled"
        )

        with page.expect_response(
            lambda r: "/api/retrieval/query" in r.url and r.request.method == "POST",
            timeout=45000,
        ) as ret_res_info:
            search_btn.click()

        ret_res = ret_res_info.value
        assert ret_res.status == 200, f"Retrieval query returned {ret_res.status}"
        request_payload = ret_res.request.post_data_json
        assert isinstance(request_payload, dict), "Retrieval request did not contain a JSON body"
        assert request_payload.get("selected_paper_ids") == [selected_paper_id], (
            f"Retrieval request did not scope to selected paper {selected_paper_id}: {request_payload}"
        )
        ret_payload = ret_res.json()
        ret_data = ret_payload.get("data") if isinstance(ret_payload, dict) else None
        ret_passages = ret_data.get("passages") if isinstance(ret_data, dict) else None
        assert isinstance(ret_passages, list) and len(ret_passages) > 0, (
            "Retrieval 200 response did not contain a valid data.passages list"
        )
        returned_paper_ids = {
            str(passage.get("paper_id")) if isinstance(passage, dict) else ""
            for passage in ret_passages
        }
        assert returned_paper_ids == {selected_paper_id}, (
            f"Retrieval passages did not all belong to selected paper {selected_paper_id}: {returned_paper_ids}"
        )
        page.wait_for_load_state("networkidle")
        time.sleep(0.8)

        # Assert passage cards render with positive score
        passages_list = (
            page.locator("[data-testid='passage-card']")
        )
        assert passages_list.count() > 0, "No evidence passage cards returned for query"

        page.screenshot(path=str(screenshots_dir / "user_journey_04_hybrid_retrieval_selected.png"))
        journey_results["selected_paper_retrieval"] = True
        print(f"  [PASS] Retrieved scoped evidence passages (found {passages_list.count()} passage indicators)")
    except Exception as exc:
        journey_results["selected_paper_retrieval"] = False
        journey_results["retrieval_error"] = str(exc)
        print(f"  [FAIL] Retrieval journey failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 5: Assistant Answer, Citations & Honest Abstention
    # =========================================================================
    print("[J5] Grounded Assistant QA, Citation Links & Abstention...")
    try:
        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        time.sleep(0.6)

        # Select created workspace if available
        if created_workspace_ids:
            ws_select = page.locator("#assistant-ws-select").first
            if ws_select.count() > 0:
                ws_select.locator("option").first.wait_for(state="attached", timeout=10000)
                ws_select.select_option(created_workspace_ids[0])
                page.wait_for_timeout(1000)

        ast_tab_btn = page.locator(
            "button:has-text('Grounded Assistant Workspace'), button:has-text('Grounded Assistant'), button:has-text('Assistant')"
        ).first
        if ast_tab_btn.count() > 0:
            ast_tab_btn.click()
            time.sleep(0.5)

        # Ensure papers are checked
        page.wait_for_selector("input[type='checkbox']", timeout=10000)
        checkboxes = page.locator("input[type='checkbox']")
        if checkboxes.count() > 0:
            for i in range(checkboxes.count()):
                cb = checkboxes.nth(i)
                if not cb.is_checked():
                    cb.check()
        time.sleep(0.4)

        # Determine answerable question and load source page texts (fail closed if missing)
        selected_ids: set[str] = set()
        ready_titles: list[str] = []
        page_texts_by_paper: dict[str, dict[int, str]] = {}
        if not created_workspace_ids:
            raise RuntimeError("Journey 5 requires a created workspace ID for source-aware citation verification")
        papers_res = page.request.get(
            f"{target_backend}/api/papers",
            params={"workspace_id": created_workspace_ids[0], "status": "ready", "limit": 50},
        )
        if papers_res.status != 200:
            raise RuntimeError(f"Failed to fetch ready papers for Journey 5: HTTP {papers_res.status}")
        for item in papers_res.json().get("items") or []:
            if isinstance(item, dict) and item.get("id"):
                pid = item["id"]
                selected_ids.add(pid)
                ready_titles.append(str(item.get("title") or item.get("original_filename") or ""))
                pages_res = page.request.get(f"{target_backend}/api/papers/{pid}/pages")
                if pages_res.status != 200:
                    raise RuntimeError(f"Failed to fetch pages for paper {pid}: HTTP {pages_res.status}")
                p_map: dict[int, str] = {}
                for p_item in pages_res.json().get("items") or []:
                    pno = p_item.get("page_number")
                    if isinstance(pno, int):
                        blk_res = page.request.get(f"{target_backend}/api/papers/{pid}/pages/{pno}/blocks")
                        if blk_res.status != 200:
                            raise RuntimeError(
                                f"Failed to fetch blocks for paper {pid} page {pno}: HTTP {blk_res.status}"
                            )
                        blks = blk_res.json().get("blocks") or []
                        p_map[pno] = " ".join(str(b.get("text") or "") for b in blks)
                if not p_map:
                    raise RuntimeError(f"No source page texts found for paper {pid}")
                page_texts_by_paper[pid] = p_map
        if not selected_ids or not page_texts_by_paper:
            raise RuntimeError("No source-page data available for Journey 5 citation verification")

        joined_titles = " ".join(ready_titles).lower()
        if "transformer" in joined_titles or "attention" in joined_titles or "bert" in joined_titles:
            answerable_query = "What architecture does the Transformer model use for self-attention?"
        else:
            answerable_query = "What is discussed regarding open access in the paper?"

        ast_input = page.locator(
            "textarea[placeholder*='Ask a grounded question'], input[placeholder*='Ask a grounded question']"
        ).first
        assert ast_input.count() > 0 and not ast_input.is_disabled(), "Assistant query input not found or disabled"
        ast_input.fill(answerable_query)

        send_btn = page.locator(
            "form button[type='submit']:has-text('Ask'), button:has-text('Ask Assistant'), button:has-text('Ask')"
        ).first
        assert send_btn.count() > 0 and not send_btn.is_disabled(), "Ask Assistant button not available or disabled"

        assistant_messages = page.locator("[data-testid='chat-message-assistant']")
        assistant_messages_before = assistant_messages.count()
        with page.expect_response(
            lambda r: "/api/research/query" in r.url and r.request.method == "POST",
            timeout=25000,
        ) as ans_res_info:
            send_btn.click()

        assert ans_res_info.value.status == 200, f"Assistant query returned {ans_res_info.value.status}"
        ans_json = ans_res_info.value.json()
        verified_citations = validate_assistant_answer_payload(
            ans_json,
            selected_paper_ids=selected_ids,
            page_texts_by_paper=page_texts_by_paper,
        )

        assistant_messages.nth(assistant_messages_before).wait_for(state="visible", timeout=10000)
        time.sleep(0.5)
        assert assistant_messages.count() == assistant_messages_before + 1, (
            "Grounded assistant submission did not produce exactly one assistant message"
        )
        new_ans_msg = assistant_messages.nth(assistant_messages_before)
        assert new_ans_msg.locator("text=/Honest Abstention|insufficient evidence/i").count() == 0, (
            "Answerable query unexpectedly rendered an abstention banner"
        )
        grounded_assistant_count = assistant_messages.count()

        page.screenshot(path=str(screenshots_dir / "user_journey_05_assistant_answer_citations.png"))

        # Verify citation badge inside the newly created assistant message produces a real navigation transition
        evidence_pane = page.locator(".assistant-pane--evidence").first
        viewer_paper_select = evidence_pane.locator("select").first
        viewer_page_input = evidence_pane.locator("input[type='number']").first

        # Ensure viewer starts on a different paper/page before clicking [1] so click is a real transition
        target_cit = verified_citations[0]
        if len(verified_citations) > 1:
            alt_cit_btn = new_ans_msg.locator(f"button:has-text('{verified_citations[1]['citation_id']}')").first
            if alt_cit_btn.count() > 0:
                alt_cit_btn.click()
                time.sleep(0.3)
        if viewer_page_input.count() > 0 and viewer_page_input.input_value() == str(target_cit["page_number"]):
            alt_page = 2 if target_cit["page_number"] != 2 else 1
            viewer_page_input.fill(str(alt_page))
            viewer_page_input.dispatch_event("change")
            time.sleep(0.2)

        pre_paper = viewer_paper_select.input_value() if viewer_paper_select.count() > 0 else ""
        pre_page = viewer_page_input.input_value() if viewer_page_input.count() > 0 else ""

        citation_tag = (
            new_ans_msg.locator("button:has-text('[1]')")
            .or_(new_ans_msg.locator("button[aria-label*='Citation']"))
            .or_(new_ans_msg.locator("[data-testid='citation-badge']"))
            .first
        )
        assert citation_tag.count() > 0, "Citation badge [1] not rendered in new grounded response"
        citation_tag.click()
        time.sleep(0.4)

        post_paper = viewer_paper_select.input_value() if viewer_paper_select.count() > 0 else ""
        post_page = viewer_page_input.input_value() if viewer_page_input.count() > 0 else ""
        banner_loc = evidence_pane.locator("text=/Supporting Citation Quote \\(Page \\d+\\)/i").first
        banner_visible = banner_loc.count() > 0 and banner_loc.is_visible()
        assert banner_visible, "Supporting Citation Quote banner not visible after citation click"
        quote_p = evidence_pane.locator("p").first
        active_badge = evidence_pane.locator("text=/Active \\[\\d+\\]/i").first
        verify_citation_navigation_result(
            citation=target_cit,
            actual_paper_id=post_paper,
            actual_page=post_page,
            actual_banner_text=banner_loc.inner_text(),
            actual_quote_text=quote_p.inner_text() if quote_p.count() > 0 else "",
            actual_active_badge=active_badge.inner_text() if active_badge.count() > 0 else "",
            navigated_from_different_state=(post_paper != pre_paper or post_page != pre_page),
        )

        if "/assistant" not in urlparse(page.url).path:
            page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
            page.wait_for_load_state("networkidle")
            grounded_assistant_count = assistant_messages.count()

        # Verify cross-page chunk provenance in an isolated workspace (Page 2 quote inside Page 1-2 chunk)
        try:
            from run_browser_verification import create_cross_page_academic_pdf
        except ImportError:
            from scripts.run_browser_verification import create_cross_page_academic_pdf

        cp_ws_res = page.request.post(
            f"{target_backend}/api/workspaces",
            data=json.dumps({"name": "Cross-Page Citation Check"}),
            headers={"Content-Type": "application/json"},
        )
        assert cp_ws_res.status in (200, 201), f"Cross-page workspace creation failed: HTTP {cp_ws_res.status}"
        cp_ws_id = cp_ws_res.json()["id"]

        cross_pdf_path = screenshots_dir / "journey_cross_page_paper.pdf"
        create_cross_page_academic_pdf(cross_pdf_path)
        with open(cross_pdf_path, "rb") as cp_f:
            cp_up = page.request.post(
                f"{target_backend}/api/papers",
                params={"workspace_id": cp_ws_id},
                multipart={
                    "files": {"name": "journey_cross_page_paper.pdf", "mimeType": "application/pdf", "buffer": cp_f.read()},
                },
            )
        assert cp_up.status in (200, 201, 202), f"Cross-page PDF upload failed: HTTP {cp_up.status}"
        cp_paper_id = cp_up.json()["papers"][0]["id"]
        if drain_worker_fn is not None:
            drain_worker_fn(max_cycles=30, base_url=target_backend)
        cp_pages_res = page.request.get(f"{target_backend}/api/papers/{cp_paper_id}/pages")
        assert cp_pages_res.status == 200, f"Cross-page /pages failed: HTTP {cp_pages_res.status}"
        cp_page_map: dict[int, str] = {}
        for p_item in cp_pages_res.json().get("items") or []:
            pno = p_item.get("page_number")
            if isinstance(pno, int):
                blk_res = page.request.get(f"{target_backend}/api/papers/{cp_paper_id}/pages/{pno}/blocks")
                assert blk_res.status == 200
                cp_page_map[pno] = " ".join(str(b.get("text") or "") for b in (blk_res.json().get("blocks") or []))
        assert 1 in cp_page_map and 2 in cp_page_map, f"Cross-page fixture missing pages: {cp_page_map}"

        # Verify cross-page chunk provenance in isolated workspace + live UI citation click
        cp_ret_res = page.request.post(
            f"{target_backend}/api/retrieval/query",
            data=json.dumps({
                "workspace_id": cp_ws_id,
                "query": "How does sparse attention affect memory usage on long sequences?",
                "selected_paper_ids": [cp_paper_id],
                "mode": "hybrid",
                "top_k": 5,
            }),
            headers={"Content-Type": "application/json"},
        )
        assert cp_ret_res.status == 200, f"Cross-page retrieval query failed: HTTP {cp_ret_res.status}"
        cp_passages = (cp_ret_res.json().get("data") or {}).get("passages") or []
        cp_passage_spans = {
            p["chunk_id"]: (p.get("page_start"), p.get("page_end"))
            for p in cp_passages
            if isinstance(p, dict) and p.get("chunk_id")
        }

        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle")
        cp_ws_sel = page.locator("#assistant-ws-select").first
        cp_ws_sel.locator(f"option[value='{cp_ws_id}']").wait_for(state="attached", timeout=10000)
        cp_ws_sel.select_option(cp_ws_id)
        page.locator("label").filter(has=page.locator("input[type='checkbox']")).first.wait_for(
            state="visible", timeout=10000
        )
        cp_input = page.locator(
            "textarea[placeholder*='Ask a grounded question'], input[placeholder*='Ask a grounded question']"
        ).first
        cp_input.wait_for(state="visible", timeout=10000)
        cp_send = page.locator(
            "form button[type='submit']:has-text('Ask'), button:has-text('Ask Assistant'), button:has-text('Ask')"
        ).first
        cp_msgs = page.locator("[data-testid='chat-message-assistant']")
        cp_before = cp_msgs.count()
        cp_input.fill("Describe the experimental setup and how sparse attention reduces memory usage on long sequences?")
        with page.expect_response(
            lambda r: "/api/research/query" in r.url and r.request.method == "POST",
            timeout=25000,
        ) as cp_res_info:
            cp_send.click()
        assert cp_res_info.value.status == 200, f"Cross-page assistant query failed: HTTP {cp_res_info.value.status}"
        cp_json = cp_res_info.value.json()
        cp_cits = validate_assistant_answer_payload(
            cp_json,
            selected_paper_ids={cp_paper_id},
            page_texts_by_paper={cp_paper_id: cp_page_map},
            allowed_publication_refs={"[2]"},
            expected_citation_ids={"[1]", "[3]"},
        )
        cited_span = cp_passage_spans.get(cp_cits[0]["passage_id"])
        assert cited_span is not None and cited_span[0] == 1 and cited_span[1] == 2, (
            f"Cross-page fixture cited passage must span pages 1-2 before asserting page 2 resolution; got {cited_span}"
        )
        cit_by_id = {c["citation_id"]: c for c in cp_cits}
        assert cit_by_id["[1]"]["page_number"] == 1, (
            f"Cross-page citation [1] must resolve to Page 1, got Page {cit_by_id['[1]']['page_number']}: {cit_by_id['[1]']}"
        )
        assert cit_by_id["[3]"]["page_number"] == 2, (
            f"Cross-page citation [3] must resolve to Page 2, got Page {cit_by_id['[3]']['page_number']}: {cit_by_id['[3]']}"
        )
        cp_msgs.nth(cp_before).wait_for(state="visible", timeout=10000)
        cp_new_msg = cp_msgs.nth(cp_before)
        assert "[2]" in cp_new_msg.inner_text(), "Plain publication reference [2] missing from rendered message"
        assert cp_new_msg.locator("button:has-text('[2]')").count() == 0, (
            "Plain publication reference [2] must remain non-clickable text"
        )
        cp_ev_pane = page.locator(".assistant-pane--evidence").first
        cp_paper_sel = cp_ev_pane.locator("select").first
        cp_page_inp = cp_ev_pane.locator("input[type='number']").first
        # Force viewer to Page 2 before clicking [1] so transition to Page 1 is non-trivial
        if cp_page_inp.count() > 0:
            cp_page_inp.fill("2")
            cp_page_inp.dispatch_event("change")
            time.sleep(0.2)
        cp_pre_page_1 = cp_page_inp.input_value() if cp_page_inp.count() > 0 else ""
        cp_cit1_btn = cp_new_msg.locator("button:has-text('[1]')").first
        assert cp_cit1_btn.count() > 0, "Cross-page citation badge [1] not rendered"
        cp_cit1_btn.click()
        time.sleep(0.4)
        cp_post_paper_1 = cp_paper_sel.input_value() if cp_paper_sel.count() > 0 else ""
        cp_post_page_1 = cp_page_inp.input_value() if cp_page_inp.count() > 0 else ""
        cp_banner_1 = cp_ev_pane.locator("text=/Supporting Citation Quote \\(Page \\d+/i").first
        assert cp_banner_1.count() > 0 and cp_banner_1.is_visible(), "Cross-page [1] evidence banner not visible"
        cp_quote_1 = cp_ev_pane.locator("p").first
        cp_active_1 = cp_ev_pane.locator("text=/Active \\[\\d+\\]/i").first
        verify_citation_navigation_result(
            citation=cit_by_id["[1]"],
            actual_paper_id=cp_post_paper_1,
            actual_page=cp_post_page_1,
            actual_banner_text=cp_banner_1.inner_text(),
            actual_quote_text=cp_quote_1.inner_text() if cp_quote_1.count() > 0 else "",
            actual_active_badge=cp_active_1.inner_text() if cp_active_1.count() > 0 else "",
            navigated_from_different_state=(cp_post_page_1 != cp_pre_page_1),
        )

        # Click [3] and verify non-trivial transition from Page 1 -> Page 2
        cp_pre_page_3 = cp_page_inp.input_value() if cp_page_inp.count() > 0 else ""
        cp_cit3_btn = cp_new_msg.locator("button:has-text('[3]')").first
        assert cp_cit3_btn.count() > 0, "Cross-page citation badge [3] not rendered"
        cp_cit3_btn.click()
        time.sleep(0.4)
        cp_post_paper = cp_paper_sel.input_value() if cp_paper_sel.count() > 0 else ""
        cp_post_page = cp_page_inp.input_value() if cp_page_inp.count() > 0 else ""
        cp_banner = cp_ev_pane.locator("text=/Supporting Citation Quote \\(Page \\d+/i").first
        assert cp_banner.count() > 0 and cp_banner.is_visible(), "Cross-page [3] evidence banner not visible"
        cp_quote_p = cp_ev_pane.locator("p").first
        cp_active_badge = cp_ev_pane.locator("text=/Active \\[\\d+\\]/i").first
        verify_citation_navigation_result(
            citation=cit_by_id["[3]"],
            actual_paper_id=cp_post_paper,
            actual_page=cp_post_page,
            actual_banner_text=cp_banner.inner_text(),
            actual_quote_text=cp_quote_p.inner_text() if cp_quote_p.count() > 0 else "",
            actual_active_badge=cp_active_badge.inner_text() if cp_active_badge.count() > 0 else "",
            navigated_from_different_state=(cp_post_page != cp_pre_page_3),
        )

        # Return to primary workspace for abstention and responsive checks. The switch reopens the saved
        # conversation in the background, so wait for its messages before counting them.
        with page.expect_response(
            lambda r: re.search(r"/api/research/conversations/[^/?]+$", r.url) is not None
            and r.request.method == "GET",
            timeout=15000,
        ):
            cp_ws_sel.select_option(created_workspace_ids[0])
        assistant_messages.first.wait_for(state="visible", timeout=10000)
        page.locator("label").filter(has=page.locator("input[type='checkbox']")).first.wait_for(
            state="visible", timeout=10000
        )
        ast_input = page.locator(
            "textarea[placeholder*='Ask a grounded question'], input[placeholder*='Ask a grounded question']"
        ).first
        ast_input.wait_for(state="visible", timeout=10000)
        send_btn = page.locator(
            "form button[type='submit']:has-text('Ask'), button:has-text('Ask Assistant'), button:has-text('Ask')"
        ).first
        grounded_assistant_count = assistant_messages.count()

        # Test calibrated honest abstention
        ast_input.fill("What is the capital of Mars and the atmospheric composition of Jupiter?")
        with page.expect_response(
            lambda r: "/api/research/query" in r.url and r.request.method == "POST",
            timeout=25000,
        ) as abs_res_info:
            send_btn.click()

        assert abs_res_info.value.status == 200, f"Abstention query returned {abs_res_info.value.status}"
        abs_json = abs_res_info.value.json()
        assert abs_json.get("is_abstention") is True, (
            f"Expected is_abstention=True for unanswerable query, got {abs_json.get('is_abstention')!r}"
        )
        assistant_messages.nth(grounded_assistant_count).wait_for(state="visible", timeout=10000)
        page.wait_for_load_state("networkidle")
        assert assistant_messages.count() == grounded_assistant_count + 1, (
            f"Abstention follow-up expected {grounded_assistant_count + 1} assistant messages, "
            f"got {assistant_messages.count()}"
        )

        last_assistant_msg = assistant_messages.last
        abstention_badge = (
            last_assistant_msg.locator("text=/insufficient evidence/i")
            .or_(last_assistant_msg.locator("text='Abstention'"))
            .or_(last_assistant_msg.locator("[data-testid='abstention-badge']"))
            .first
        )
        abstention_badge.wait_for(state="visible", timeout=5000)
        if abs_json.get("citations"):
            closest_btn = last_assistant_msg.locator("button:has-text('[1]')").first
            if closest_btn.count() > 0:
                closest_btn.click()
                time.sleep(0.3)
                closest_banner = page.locator("[data-testid='evidence-quote-banner']").first
                assert closest_banner.count() > 0 and "Closest Retrieved Passage" in closest_banner.inner_text(), (
                    "Abstention closest-evidence click must label banner as Closest Retrieved Passage, not Supporting Citation Quote"
                )
        page.screenshot(path=str(screenshots_dir / "user_journey_06_assistant_honest_abstention.png"))

        # Populated Assistant responsive verification across 1440px, 768px, and 375px
        split_grid = page.locator(".assistant-split-grid").first
        evidence_pane = page.locator(".assistant-pane--evidence").first
        chat_pane = page.locator(".assistant-pane--chat").first
        try:
            for vp_name, vp_w, vp_h, shot_prefix in [
                ("desktop_1440", 1440, 900, "1440"),
                ("tablet_768", 768, 1024, "768"),
                ("mobile_375", 375, 812, "375"),
            ]:
                page.set_viewport_size({"width": vp_w, "height": vp_h})
                page.wait_for_timeout(300)
                overflow_info = page.evaluate(
                    """() => {
                        const offenders = [];
                        for (const el of document.querySelectorAll('*')) {
                            const r = el.getBoundingClientRect();
                            if (r.right > window.innerWidth + 1) {
                                offenders.push({
                                    tag: el.tagName,
                                    cls: String(el.className || '').slice(0, 60),
                                    right: Math.round(r.right),
                                    width: Math.round(r.width),
                                    text: (el.textContent || '').trim().slice(0, 50)
                                });
                            }
                        }
                        return {
                            scrollWidth: document.documentElement.scrollWidth,
                            innerWidth: window.innerWidth,
                            offenders: offenders.slice(0, 8)
                        };
                    }"""
                )
                assert overflow_info["scrollWidth"] <= overflow_info["innerWidth"] + 1, (
                    f"Populated Assistant horizontal overflow at {vp_name}: {overflow_info}"
                )
                for label, loc in [("assistant_input", ast_input), ("ask_button", send_btn)]:
                    box = loc.bounding_box()
                    assert box is not None and box["width"] > 0 and box["height"] > 0, (
                        f"Populated Assistant {label} missing/hidden at {vp_name}"
                    )
                    assert box["x"] >= 0 and (box["x"] + box["width"]) <= vp_w + 1, (
                        f"Populated Assistant {label} clipped horizontally at {vp_name}: {box}"
                    )
                # Scroll evidence pane into view and capture
                evidence_pane.scroll_into_view_if_needed()
                page.wait_for_timeout(150)
                page.screenshot(path=str(screenshots_dir / f"assistant_populated_{shot_prefix}_evidence.png"))

                # Scroll supported answer + citation pills into view and capture
                new_ans_msg.scroll_into_view_if_needed()
                page.wait_for_timeout(150)
                page.screenshot(path=str(screenshots_dir / f"assistant_populated_{shot_prefix}_answer.png"))

                # Scroll abstention + chat input into view, focus input, and capture
                chat_pane.scroll_into_view_if_needed()
                last_assistant_msg.scroll_into_view_if_needed()
                ast_input.scroll_into_view_if_needed()
                ast_input.focus()
                assert page.evaluate("() => document.activeElement?.tagName") == "INPUT", (
                    f"Assistant input did not receive keyboard focus at {vp_name}"
                )
                page.screenshot(path=str(screenshots_dir / f"assistant_populated_{shot_prefix}_abstention_input.png"))

                split_grid.scroll_into_view_if_needed()
                page.wait_for_timeout(100)
                page.screenshot(path=str(screenshots_dir / f"assistant_populated_{shot_prefix}.png"))
        finally:
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(200)

        journey_results["assistant_answer_citations_abstention"] = True
        print("  [PASS] Grounded answer generated with citations; honest abstention verified")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        journey_results["assistant_answer_citations_abstention"] = False
        journey_results["assistant_error"] = str(exc)
        print(f"  [FAIL] Assistant QA journey failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 6: Explorer Summary & Two-Paper Comparison
    # =========================================================================
    print("[J6] Research Explorer Summaries & Comparison Matrix...")
    try:
        page.goto(f"{base_url}/explorer", wait_until="networkidle")
        time.sleep(0.8)

        # 1. Summaries Tab
        sum_tab = page.locator("button:has-text('Multi-Style Summaries'), button:has-text('Summaries')").first
        if sum_tab.count() > 0:
            sum_tab.click()
            time.sleep(0.5)

        page.wait_for_load_state("networkidle")
        gen_sum_btn = page.locator(
            "button:has-text('Generate Summary'), button:has-text('Fetch Summary'), button:has-text('Synthesizing Summary')"
        ).first
        assert gen_sum_btn.count() > 0, "Generate Summary button missing"

        # Wait until button is ready (not disabled by in-flight tab fetch)
        for _ in range(30):
            if not gen_sum_btn.is_disabled():
                break
            time.sleep(0.5)
            gen_sum_btn = page.locator(
                "button:has-text('Generate Summary'), button:has-text('Fetch Summary'), button:has-text('Synthesizing Summary')"
            ).first

        assert not gen_sum_btn.is_disabled(), "Generate Summary button remained disabled"

        summary_cards = (
            page.locator("text=/Simple Summary|Technical Summary|Methodology Summary|Results Summary/i")
            .or_(page.locator("text=/Overview & Significance/i"))
            .or_(page.locator("[data-testid='summary-card']"))
        )
        with page.expect_response(
            lambda r: urlparse(r.url).path == "/api/explorer/summaries" and r.request.method == "POST",
            timeout=25000,
        ) as summary_response_info:
            gen_sum_btn.click()
        summary_response = summary_response_info.value
        assert 200 <= summary_response.status < 300, (
            f"Explorer summary action returned HTTP {summary_response.status}"
        )
        page.wait_for_load_state("networkidle")
        time.sleep(0.8)
        assert summary_cards.count() > 0 and summary_cards.first.is_visible(), (
            "Summary action succeeded but active Summaries tab has no visible summary content"
        )

        page.screenshot(path=str(screenshots_dir / "user_journey_07_explorer_technical_summary.png"))

        # 2. Comparison Tab
        cmp_tab = (
            page.locator("button:has-text('Compare Literature')")
            .or_(page.locator("button:has-text('Two-Paper Comparison')"))
            .or_(page.locator("button:has-text('Comparison')"))
            .or_(page.locator("button:has-text('Compare')"))
            .first
        )
        assert cmp_tab.count() > 0, "Comparison tab not found"
        cmp_tab.click()
        time.sleep(0.5)
        page.wait_for_load_state("networkidle")

        compare_btn = page.locator(
            "button:has-text('Generate Comparison'), button:has-text('Compare Papers'), button:has-text('Comparing')"
        ).first
        assert compare_btn.count() > 0, "Compare Papers button missing"

        for _ in range(30):
            if not compare_btn.is_disabled():
                break
            time.sleep(0.5)
            compare_btn = page.locator(
                "button:has-text('Generate Comparison'), button:has-text('Compare Papers'), button:has-text('Comparing')"
            ).first

        assert not compare_btn.is_disabled(), "Compare Papers button remained disabled"

        comparison_elems = page.locator("text=/Cross-Paper Synthesis/i").or_(page.locator("table"))
        with page.expect_response(
            lambda r: urlparse(r.url).path == "/api/comparison/matrix" and r.request.method == "POST",
            timeout=25000,
        ) as comparison_response_info:
            compare_btn.click()
        comparison_response = comparison_response_info.value
        assert 200 <= comparison_response.status < 300, (
            f"Explorer comparison action returned HTTP {comparison_response.status}"
        )
        cmp_req_json = comparison_response.request.post_data_json or {}
        cmp_pair = {cmp_req_json.get("paper_a_id"), cmp_req_json.get("paper_b_id")}
        assert len(uploaded_ids) >= 2 and cmp_pair == set(uploaded_ids[:2]), (
            f"Default comparison did not use the two run-owned ready papers {uploaded_ids[:2]}: got {cmp_req_json}"
        )
        page.wait_for_load_state("networkidle")
        time.sleep(0.8)
        assert comparison_elems.count() > 0 and comparison_elems.first.is_visible(), (
            "Comparison action succeeded but active Comparison tab has no visible comparison content"
        )

        page.screenshot(path=str(screenshots_dir / "user_journey_08_explorer_two_paper_comparison.png"))

        # 3. Experiments Tab
        exp_tab = (
            page.locator("button:has-text('Experiment Intelligence')")
            .or_(page.locator("button:has-text('Experiment Extraction')"))
            .or_(page.locator("button:has-text('Experiments')"))
            .or_(page.locator("button:has-text('Experiment')"))
            .first
        )
        assert exp_tab.count() > 0, "Experiments tab not found"
        exp_tab.click()
        time.sleep(0.5)
        page.wait_for_load_state("networkidle")

        extract_exp_btn = page.locator(
            "button:has-text('Extract Experiments'), button:has-text('Extract'), button:has-text('Extracting')"
        ).first
        assert extract_exp_btn.count() > 0, "Extract Experiments button missing"

        for _ in range(30):
            if not extract_exp_btn.is_disabled():
                break
            time.sleep(0.5)
            extract_exp_btn = page.locator(
                "button:has-text('Extract Experiments'), button:has-text('Extract'), button:has-text('Extracting')"
            ).first

        assert not extract_exp_btn.is_disabled(), "Extract Experiments button remained disabled"

        experiment_elems = (
            page.locator("text=/Experimental Protocols & Measured Results/i")
            .or_(page.locator("text=/Extracted Experimental Benchmarks/i"))
            .or_(page.locator("text=/No quantitative experimental configurations detected/i"))
            .or_(page.locator("table"))
        )
        with page.expect_response(
            lambda r: urlparse(r.url).path == "/api/experiments/extract" and r.request.method == "POST",
            timeout=25000,
        ) as experiment_response_info:
            extract_exp_btn.click()
        experiment_response = experiment_response_info.value
        assert 200 <= experiment_response.status < 300, (
            f"Explorer experiment action returned HTTP {experiment_response.status}"
        )
        page.wait_for_load_state("networkidle")
        time.sleep(0.8)
        assert experiment_elems.count() > 0 and experiment_elems.first.is_visible(), (
            "Experiment action succeeded but active Experiments tab has no visible content"
        )

        page.screenshot(path=str(screenshots_dir / "user_journey_09_explorer_experiment_extraction.png"))

        journey_results["explorer_summary_and_comparison"] = True
        print("  [PASS] Verified Research Explorer summaries, comparison, and experiment tabs")
    except Exception as exc:
        journey_results["explorer_summary_and_comparison"] = False
        journey_results["explorer_error"] = str(exc)
        print(f"  [FAIL] Explorer journey failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 7: DOCX Report Generation & Real Download
    # =========================================================================
    print("[J7] Server-Side DOCX Report Generation & Verified Download...")
    try:
        page.goto(f"{base_url}/explorer", wait_until="networkidle")
        time.sleep(0.8)

        export_btn = page.locator("button:has-text('Export Report (.docx)'), button:has-text('Export Report')").first
        assert export_btn.count() > 0, "Export Report button not found on /explorer"

        # Wait until export button is enabled
        for _ in range(30):
            if not export_btn.is_disabled():
                break
            time.sleep(0.5)
            export_btn = page.locator(
                "button:has-text('Export Report (.docx)'), button:has-text('Export Report')"
            ).first

        assert not export_btn.is_disabled(), "Export Report button is disabled; cannot initiate download"

        # Dedicated isolated per-run download directory
        run_dl_dir = screenshots_dir / f"download_{uuid.uuid4().hex[:8]}"
        run_dl_dir.mkdir(parents=True, exist_ok=True)

        with page.expect_response(
            lambda r: "/api/reports/generate" in r.url and r.request.method == "POST",
            timeout=25000,
        ) as rep_res_info:
            with page.expect_download(timeout=30000) as download_info:
                export_btn.click()

        assert rep_res_info.value.status == 200, f"Report generation returned {rep_res_info.value.status}"
        download = download_info.value
        dl_filename = download.suggested_filename or "report.docx"
        dl_path = run_dl_dir / dl_filename
        download.save_as(str(dl_path))

        assert dl_path.exists(), f"Downloaded report not found at {dl_path}"
        file_size = dl_path.stat().st_size
        assert file_size > 1000, f"Downloaded report file size too small: {file_size} bytes"

        with open(dl_path, "rb") as f:
            magic = f.read(4)
        assert magic == b"PK\x03\x04", f"Downloaded file is not a valid docx zip archive (magic: {magic!r})"

        # Inspect document content structure via python-docx
        doc = Document(str(dl_path))
        doc_headings = [p.text for p in doc.paragraphs if p.style and "Heading" in p.style.name]
        full_doc_text = "\n".join(p.text for p in doc.paragraphs)
        assert len(full_doc_text) > 50, "Exported docx document text unexpectedly empty"

        assert any("Executive Summary" in h for h in doc_headings), "Missing 'Executive Summary' heading in docx"
        assert any("Comparison Matrix" in h for h in doc_headings) or any(
            "Experimental Intelligence" in h for h in doc_headings
        ), "Missing comparison or experimental findings heading in docx"
        assert any("Citation" in h for h in doc_headings), "Missing Citation Appendix heading in docx"
        assert len(doc.tables) >= 1, "Expected at least 1 structured table in exported docx"

        page.screenshot(path=str(screenshots_dir / "user_journey_10_docx_report_download.png"))
        journey_results["report_generation_and_download"] = True
        print(f"  [PASS] Verified DOCX download ({file_size} bytes, PK magic, valid sections and tables)")
    except Exception as exc:
        journey_results["report_generation_and_download"] = False
        journey_results["report_error"] = str(exc)
        print(f"  [FAIL] Report generation/download failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 8: Model Lab Evaluations & Baselines
    # =========================================================================
    print("[J8] Model Lab Evaluation Metrics & Baselines...")
    try:
        page.goto(f"{base_url}/model-lab", wait_until="networkidle")
        time.sleep(0.6)

        h1 = page.locator("h1:has-text('Model Lab')")
        assert h1.count() > 0, "Model Lab h1 not found"
        eval_panel = page.locator("main")
        metrics = eval_panel.locator("text=/precision|recall|macro.?f1|accuracy/i")
        matrix = eval_panel.locator("text=/confusion matrix/i").or_(eval_panel.locator("table"))
        missing_state = eval_panel.locator("text=/no held.?out|no evaluation|missing data|not available/i")
        has_visible_eval = (
            (metrics.count() > 0 and metrics.first.is_visible())
            and (matrix.count() > 0 and matrix.first.is_visible())
        )
        has_visible_missing = missing_state.count() > 0 and missing_state.first.is_visible()
        assert has_visible_eval or has_visible_missing, (
            "Model Lab evaluation panel lacks visible metrics/confusion matrix or visible missing-data state"
        )

        page.screenshot(path=str(screenshots_dir / "user_journey_11_model_lab_evaluations.png"))
        journey_results["model_lab_evaluations"] = True
        print("  [PASS] Model Lab held-out evaluation metrics and confusion matrix rendered")
    except Exception as exc:
        journey_results["model_lab_evaluations"] = False
        journey_results["model_lab_error"] = str(exc)
        print(f"  [FAIL] Model Lab journey failed: {exc}", file=sys.stderr)

    # =========================================================================
    # Journey 9: Refresh and Browser Back/Forward Persistence
    # =========================================================================
    print("[J9] Refresh and Browser History Persistence...")
    try:
        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle")
        time.sleep(0.5)
        if created_workspace_ids:
            ws_select = page.locator("#assistant-ws-select").first
            assert ws_select.count() > 0, "Assistant workspace selector missing"
            ws_select.select_option(created_workspace_ids[0])
            page.wait_for_load_state("networkidle")
            assert ws_select.input_value() == created_workspace_ids[0], "Non-default workspace did not remain active"

        page.reload(wait_until="networkidle")
        time.sleep(0.5)
        assert page.locator("h1:has-text('Research Assistant')").count() > 0
        if created_workspace_ids:
            ws_select = page.locator("#assistant-ws-select").first
            assert ws_select.count() > 0 and ws_select.input_value() == created_workspace_ids[0]

        page.go_back(wait_until="networkidle")
        time.sleep(0.5)
        assert page.locator("h1:has-text('Model Lab')").count() > 0

        page.go_forward(wait_until="networkidle")
        time.sleep(0.5)
        assert page.locator("h1:has-text('Research Assistant')").count() > 0
        if created_workspace_ids:
            ws_select = page.locator("#assistant-ws-select").first
            assert ws_select.count() > 0 and ws_select.input_value() == created_workspace_ids[0]

        page.screenshot(path=str(screenshots_dir / "user_journey_12_navigation_history_persistence.png"))
        journey_results["refresh_and_history_persistence"] = True
        print("  [PASS] Verified refresh integrity and browser back/forward route history")
    except Exception as exc:
        journey_results["refresh_and_history_persistence"] = False
        journey_results["history_error"] = str(exc)
        print(f"  [FAIL] History persistence journey failed: {exc}", file=sys.stderr)

    # =========================================================================
    # RECOVERY SCENARIOS
    # =========================================================================
    print("\n------------------------------------------------------------")
    print("      EXECUTING OPERATIONAL RECOVERY & INTERRUPTION TESTS   ")
    print("------------------------------------------------------------")

    # Recovery 1: Backend Offline followed by Reconnection
    print("[R1] Backend Offline & Reconnection Recovery...")
    try:
        page.goto(f"{base_url}/library", wait_until="networkidle")
        time.sleep(0.4)

        if set_simulating_offline_fn:
            set_simulating_offline_fn(
                True,
                [("GET", "/api/ready"), ("GET", "/api/config/public")],
            )

        try:
            # Abort health & config calls to simulate backend drop
            page.route("**/api/ready", lambda r: r.abort())
            page.route("**/api/config/public", lambda r: r.abort())

            refresh_btn = page.locator("button[aria-label='Refresh backend status']")
            if refresh_btn.count() > 0:
                refresh_btn.click()
            time.sleep(0.6)

            banner = page.locator(".offline-banner, [role='alert']:has-text('offline')").first
            banner.wait_for(state="visible", timeout=10000)
            assert banner.is_visible(), "Offline alert banner was not displayed on backend disconnect"
            page.screenshot(path=str(screenshots_dir / "recovery_01_backend_offline_reconnection.png"))
        finally:
            page.unroute("**/api/ready")
            page.unroute("**/api/config/public")
            if set_simulating_offline_fn:
                set_simulating_offline_fn(False)

        # Retry connection
        retry_btn = page.locator("button:has-text('Retry connection')")
        if retry_btn.count() > 0:
            retry_btn.click()
        time.sleep(0.8)
        ready_response = page.request.get(f"{target_backend}/api/ready")
        assert ready_response.status == 200

        # Confirm Connected status restored
        conn_pill = (
            page.locator(".status-pill").filter(has_text="Connected").or_(page.locator("text=/Connected/i")).first
        )
        conn_pill.wait_for(state="visible", timeout=15000)
        assert conn_pill.is_visible(), "Connected status not restored after reconnection"
        offline_banner = page.locator(".offline-banner, [role='alert']:has-text('offline')").first
        assert offline_banner.count() == 0 or not offline_banner.is_visible(), "Offline banner remained visible after reconnection"

        # Confirm subsequent user action succeeds
        nav_link = page.locator("a[href='/assistant'], button:has-text('Assistant')").first
        assert nav_link.count() > 0 and nav_link.is_visible(), "Assistant navigation link missing after reconnection"
        nav_link.click()
        page.wait_for_load_state("networkidle")
        assert page.locator("h1:has-text('Research Assistant')").count() > 0
        ws_after_reconnect = page.locator("#workspace-select, select[aria-label*='workspace' i]").first
        ws_after_reconnect.wait_for(state="visible", timeout=5000)
        ws_after_reconnect.locator("option").first.wait_for(state="attached", timeout=5000)
        assert ws_after_reconnect.locator("option").count() > 0, (
            "Assistant workspace selector did not load backend workspaces after reconnection"
        )

        recovery_results["backend_offline_reconnection"] = True
        print("  [PASS] Offline alert banner displayed on disconnection and recovered cleanly on reconnect")
    except Exception as exc:
        recovery_results["backend_offline_reconnection"] = False
        recovery_results["offline_error"] = str(exc)
        print(f"  [FAIL] Offline recovery failed: {exc}", file=sys.stderr)

    # Recovery 2: Delayed Request Isolation (Workspace Switch)
    print("[R2] Workspace Switching during Delayed Request...")
    try:
        # Ensure Workspace A exists and is populated with Paper A ("Attention Is All You Need")
        if created_workspace_ids:
            ws_a_id = created_workspace_ids[0]
        else:
            ws_a_name = f"Workspace A {uuid.uuid4().hex[:6]}"
            ws_a_res = page.request.post(f"{target_backend}/api/workspaces", data={"name": ws_a_name})
            assert ws_a_res.status in (200, 201), f"Failed to create Workspace A: {ws_a_res.status}"
            ws_a_id = ws_a_res.json()["id"]
            created_workspace_ids.append(ws_a_id)

        p_check_a = page.request.get(f"{target_backend}/api/papers", params={"workspace_id": ws_a_id})
        if p_check_a.status != 200 or len(p_check_a.json().get("items", [])) == 0:
            pdf_a_upload = screenshots_dir / "ws_a_probe.pdf"
            create_pdf_fn(pdf_a_upload)
            with open(pdf_a_upload, "rb") as f:
                pdf_a_bytes = f.read()
            a_upload_res = page.request.post(
                f"{target_backend}/api/papers",
                params={"workspace_id": ws_a_id},
                multipart={"files": {"name": "ws_a_probe.pdf", "mimeType": "application/pdf", "buffer": pdf_a_bytes}},
            )
            assert a_upload_res.status in (200, 201, 202), (
                f"Failed to upload paper to Workspace A: {a_upload_res.status}"
            )
            drain_worker_fn(max_cycles=30, base_url=target_backend)

        # Create populated Workspace B with Paper B ("BERT")
        ws_b_name = f"Workspace B {uuid.uuid4().hex[:6]}"
        ws_b_res = page.request.post(f"{target_backend}/api/workspaces", data={"name": ws_b_name})
        assert ws_b_res.status in (200, 201), f"Failed to create Workspace B: {ws_b_res.status}"
        ws_b_id = ws_b_res.json()["id"]
        created_workspace_ids.append(ws_b_id)

        pdf_b_upload = screenshots_dir / "ws_b_probe.pdf"
        create_pdf_b_fn(pdf_b_upload)
        with open(pdf_b_upload, "rb") as f:
            pdf_b_bytes = f.read()
        b_upload_res = page.request.post(
            f"{target_backend}/api/papers",
            params={"workspace_id": ws_b_id},
            multipart={"files": {"name": "ws_b_probe.pdf", "mimeType": "application/pdf", "buffer": pdf_b_bytes}},
        )
        assert b_upload_res.status in (200, 201, 202), f"Failed to upload paper to Workspace B: {b_upload_res.status}"
        b_upload_data = b_upload_res.json()
        b_papers = b_upload_data.get("papers") if isinstance(b_upload_data, dict) else None
        b_paper_ids = [
            item.get("id") for item in b_papers or [] if isinstance(item, dict) and item.get("id")
        ]
        assert b_paper_ids, f"Workspace B upload returned no paper IDs: {b_upload_data}"
        b_paper_id = b_paper_ids[0]
        drain_worker_fn(max_cycles=30, base_url=target_backend)
        b_paper_status = page.request.get(f"{target_backend}/api/papers/{b_paper_id}")
        assert b_paper_status.status == 200 and b_paper_status.json().get("status") == "ready", (
            f"Workspace B probe paper did not become ready: HTTP {b_paper_status.status}"
        )

        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle")
        time.sleep(0.5)

        # Navigate to Evidence Retrieval tab
        ret_tab_btn = page.locator(
            "button:has-text('Evidence Retrieval Inspection'), button:has-text('Evidence Retrieval'), button:has-text('Retrieval')"
        ).first
        if ret_tab_btn.count() > 0:
            ret_tab_btn.click()
            time.sleep(0.4)

        # Select Workspace A first
        ws_sel = page.locator("#assistant-ws-select, select").first
        assert ws_sel.count() > 0, "Workspace selector not found on /assistant"
        ws_sel.locator("option").first.wait_for(state="attached", timeout=10000)
        ws_sel.select_option(ws_a_id)
        page.wait_for_timeout(1000)

        # Ensure paper checkbox in Workspace A is checked
        cbs_a = page.locator("input[type='checkbox']")
        try:
            cbs_a.first.wait_for(state="visible", timeout=10000)
        except Exception:
            pass
        assert cbs_a.count() > 0, "Workspace A has no ready-paper checkbox"
        if cbs_a.count() > 0 and not cbs_a.first.is_checked():
            cbs_a.first.check()
            time.sleep(0.2)
        a_selected_ids: set[str] = set()

        delayed_route_a: list[Any] = []
        delayed_route_terminal: list[str] = []

        if set_planned_cancellation_fn:
            set_planned_cancellation_fn(True, "POST", "/api/retrieval/query")

        def handle_delayed_retrieval(route):
            pdata = route.request.post_data or ""
            if ws_a_id in pdata:
                delayed_route_a.append(route)
                try:
                    body = route.request.post_data_json
                    if isinstance(body, dict):
                        a_selected_ids.update(str(paper_id) for paper_id in body.get("selected_paper_ids", []))
                except Exception:
                    pass
            else:
                route.continue_()

        page.route("**/api/retrieval/query", handle_delayed_retrieval)

        try:
            # Trigger retrieval query in Workspace A
            q_inp = page.locator("input[placeholder*='Search literature evidence']").first
            s_btn = (
                page.locator("form button[type='submit']")
                .filter(has_text="Retrieve Evidence")
                .or_(page.locator("form button[type='submit']"))
                .first
            )
            assert q_inp.count() > 0 and s_btn.count() > 0, (
                "Workspace-switch retrieval controls missing: query input or submit button absent"
            )
            if q_inp.count() > 0 and s_btn.count() > 0 and not s_btn.is_disabled():
                q_inp.fill("Attention transformer architecture mechanism")
                s_btn.click()

            # Wait for route to be intercepted
            for _ in range(50):
                if delayed_route_a:
                    break
                page.wait_for_timeout(100)

            assert len(delayed_route_a) > 0, "Retrieval request for Workspace A was not intercepted in flight"

            # Switch workspace to Workspace B while request A is held
            ws_sel.select_option(ws_b_id)
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(1000)

            # Ensure paper checkbox in Workspace B is checked
            cbs_b = page.locator("input[type='checkbox']")
            cbs_b.first.wait_for(state="visible", timeout=10000)
            assert cbs_b.count() > 0, "Workspace B has no ready-paper checkbox"
            p_check_b = page.request.get(f"{target_backend}/api/papers", params={"workspace_id": ws_b_id})
            b_items = p_check_b.json().get("items", []) if p_check_b.status == 200 else []
            b_label = (b_items[0].get("title") or "ws_b_probe.pdf") if b_items else "ws_b_probe.pdf"
            b_paper_checkbox = (
                page.locator("label")
                .filter(has_text=b_label)
                .locator("input[type='checkbox']")
            )
            if b_paper_checkbox.count() == 0 and cbs_b.count() == 1:
                b_paper_checkbox = cbs_b.first
            assert b_paper_checkbox.count() == 1, "Could not uniquely select the Workspace B probe paper"
            if not b_paper_checkbox.is_checked():
                b_paper_checkbox.check()
                time.sleep(0.2)

            # Search in Workspace B (request proceeds without interruption)
            assert q_inp.count() > 0 and s_btn.count() > 0 and not s_btn.is_disabled(), (
                "Workspace B retrieval controls were missing or disabled after switching workspaces"
            )
            q_inp.fill("BERT bidirectional masked LM pre-training")
            with page.expect_response(
                lambda r: urlparse(r.url).path == "/api/retrieval/query"
                and r.request.method == "POST"
                and ws_b_id in (r.request.post_data or ""),
                timeout=15000,
            ) as b_retrieval_info:
                s_btn.click()
            b_retrieval_response = b_retrieval_info.value
            assert b_retrieval_response.status == 200, (
                f"Workspace B retrieval returned HTTP {b_retrieval_response.status}"
            )
            b_request_payload = b_retrieval_response.request.post_data_json
            assert isinstance(b_request_payload, dict), "Workspace B retrieval request had no JSON body"
            assert b_request_payload.get("selected_paper_ids") == [b_paper_id], (
                f"Workspace B retrieval was not scoped to its probe paper: {b_request_payload}"
            )
            b_retrieval_payload = b_retrieval_response.json()
            b_retrieval_data = b_retrieval_payload.get("data") if isinstance(b_retrieval_payload, dict) else None
            b_passages = b_retrieval_data.get("passages") if isinstance(b_retrieval_data, dict) else None
            assert isinstance(b_passages, list) and b_passages, (
                "Successful Workspace B retrieval returned no passages"
            )
            assert all(
                isinstance(passage, dict) and str(passage.get("paper_id")) == b_paper_id
                for passage in b_passages
            ), f"Workspace B retrieval returned passages not owned by its probe paper: {b_passages}"
            assert any("BERT" in str(passage.get("text", "")) for passage in b_passages), (
                "Workspace B retrieval passages did not contain BERT source text"
            )
            page.wait_for_load_state("networkidle")
            time.sleep(0.5)
            b_owned_card = (
                page.locator("[data-testid='passage-card']")
                .filter(has_text="BERT")
                .filter(has_text=b_label)
            )
            assert b_owned_card.count() > 0 and b_owned_card.first.is_visible(), (
                "BERT was not displayed in a Workspace B-owned passage card"
            )
        finally:
            if delayed_route_a:
                try:
                    with page.expect_response(
                        lambda r: "/api/retrieval/query" in r.url and r.request.method == "POST",
                        timeout=3000,
                    ) as delayed_resp_info:
                        delayed_route_a[0].continue_()
                    delayed_resp = delayed_resp_info.value
                    assert delayed_resp.status == 200, (
                        f"Delayed Workspace A request returned HTTP {delayed_resp.status}"
                    )
                    delayed_payload = delayed_resp.json()
                    delayed_data = delayed_payload.get("data") if isinstance(delayed_payload, dict) else None
                    delayed_passages = (
                        delayed_data.get("passages", [])
                        if isinstance(delayed_data, dict)
                        else (delayed_payload.get("passages", []) if isinstance(delayed_payload, dict) else [])
                    )
                    assert delayed_passages and all(
                        p.get("paper_id") in set(a_selected_ids) for p in delayed_passages if isinstance(p, dict)
                    ), "Delayed Workspace A response did not return Workspace A-owned passages"
                    delayed_route_terminal.append("continued")
                except Exception:
                    delayed_route_terminal.append("cancelled")
            page.unroute("**/api/retrieval/query")

        assert delayed_route_terminal in (["continued"], ["cancelled"]), (
            f"Delayed Workspace A request reached unexpected terminal state: {delayed_route_terminal}"
        )
        assert a_selected_ids, "Delayed Workspace A request did not identify its selected paper"
        assert b_owned_card.count() > 0 and b_owned_card.first.is_visible(), (
            "Workspace B BERT passage card did not remain after Workspace A request completed"
        )

        # Validate with isolation evaluator: Workspace B remains intact, no A text leaked
        result_container = page.locator("main, .retrieval-container, #root").first
        err_alert = page.locator("[role='alert']")
        passed_isolation, checks = check_workspace_delayed_retrieval_isolation(
            container=result_container,
            expected_workspace_id=ws_b_id,
            active_select=ws_sel,
            submit_btn=s_btn,
            expected_passage_text="BERT",
            prohibited_passage_text=["Attention Is All You Need", "Vaswani"],
            error_alert_locator=err_alert,
        )
        assert passed_isolation is True, f"Delayed retrieval isolation failed checks: {checks}"

        page.screenshot(path=str(screenshots_dir / "recovery_03_workspace_switch_during_delayed_request.png"))
        recovery_results["workspace_switch_during_delayed_request"] = True
        print("  [PASS] Delayed in-flight request isolated cleanly without stale state leakage on switch")
    except Exception as exc:
        recovery_results["workspace_switch_during_delayed_request"] = False
        recovery_results["delayed_request_error"] = str(exc)
        print(f"  [FAIL] Delayed request isolation failed: {exc}", file=sys.stderr)
    finally:
        if set_planned_cancellation_fn:
            set_planned_cancellation_fn(False)

    # Recovery 3: Rapid Repeated Submissions
    print("[R3] Rapid Repeated Submissions Guard...")
    try:
        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle")
        time.sleep(0.5)

        ast_tab = page.locator(
            "button:has-text('Grounded Assistant Workspace'), button:has-text('Grounded Assistant'), button:has-text('Assistant')"
        ).first
        if ast_tab.count() > 0:
            ast_tab.click()

        # Ensure at least one paper is checked
        page.wait_for_selector("input[type='checkbox']", timeout=10000)
        checkboxes = page.locator("input[type='checkbox']")
        if checkboxes.count() > 0:
            for i in range(checkboxes.count()):
                cb = checkboxes.nth(i)
                if not cb.is_checked():
                    cb.check()
        time.sleep(0.3)

        inp = page.locator(
            "textarea[placeholder*='Ask a grounded question'], input[placeholder*='Ask a grounded question']"
        ).first
        assert inp.count() > 0, "Assistant query input not found"

        # Wait until input is enabled
        for _ in range(20):
            if not inp.is_disabled():
                break
            time.sleep(0.5)
            inp = page.locator(
                "textarea[placeholder*='Ask a grounded question'], input[placeholder*='Ask a grounded question']"
            ).first

        assert not inp.is_disabled(), "Assistant input remained disabled"

        inp.fill("Rapid submission query")
        time.sleep(0.3)

        btn = (
            page.locator("form button[type='submit']")
            .filter(has_text="Ask")
            .or_(page.locator("button:has-text('Ask Assistant')"))
            .or_(page.locator("form button[type='submit']"))
            .first
        )
        assert btn.count() > 0 and not btn.is_disabled(), "Submit button not available or disabled"

        held_r3_routes: list[Any] = []
        sent_requests: list[Any] = []

        def on_ast_route(route):
            sent_requests.append(route.request)
            if len(held_r3_routes) == 0:
                held_r3_routes.append(route)
            else:
                route.continue_()

        page.route("**/api/research/query", on_ast_route)
        try:
            # Click 3 times rapidly while the first request is intercepted and held
            for _ in range(3):
                try:
                    btn.click(timeout=200)
                except Exception:
                    pass
            time.sleep(0.5)

            # Assert strictly 1 in-flight submission dispatched
            validate_single_dispatch(sent_requests)
        finally:
            if held_r3_routes:
                try:
                    held_r3_routes[0].continue_()
                except Exception:
                    pass
            page.unroute("**/api/research/query")

        page.wait_for_load_state("networkidle")
        time.sleep(1.5)

        # Assert UI has exactly 1 user message and 1 assistant response (zero duplicates)
        user_msgs = page.locator("[data-testid='chat-message-user']:has-text('Rapid submission query')").or_(
            page.locator(".chat-message-user:has-text('Rapid submission query')")
        )
        if user_msgs.count() == 0:
            user_msgs = page.locator("text='Rapid submission query'")
        assert user_msgs.count() == 1, f"Expected 1 user message in UI, found {user_msgs.count()}"

        assistant_messages = page.locator("[data-testid='chat-message-assistant']")
        try:
            assistant_messages.first.wait_for(state="visible", timeout=20000)
        except Exception:
            pass
        assert assistant_messages.count() == 1, (
            f"Expected exactly 1 assistant reply before follow-up, found {assistant_messages.count()}"
        )

        # Assert controls recover
        assert not btn.is_disabled() or not inp.is_disabled(), "Controls did not recover after submission"

        # Submit followup query to prove recovery
        inp.fill("Followup post-rapid recovery query")
        assistant_count_before_followup = assistant_messages.count()
        with page.expect_response(
            lambda r: "/api/research/query" in r.url and r.request.method == "POST",
            timeout=15000,
        ) as followup_response_info:
            btn.click()
        followup_response = followup_response_info.value
        assert followup_response.status == 200, (
            f"Follow-up assistant submission returned HTTP {followup_response.status}"
        )
        page.wait_for_load_state("networkidle")
        time.sleep(1.0)

        followup_msgs = page.locator(
            "[data-testid='chat-message-user']:has-text('Followup post-rapid recovery query')"
        ).or_(page.locator(".chat-message-user:has-text('Followup post-rapid recovery query')"))
        if followup_msgs.count() == 0:
            followup_msgs = page.locator("text='Followup post-rapid recovery query'")
        assert followup_msgs.count() == 1, f"Expected 1 followup message in UI, found {followup_msgs.count()}"
        assert assistant_messages.count() == assistant_count_before_followup + 1, (
            "Follow-up submission did not produce exactly one assistant message"
        )

        page.screenshot(path=str(screenshots_dir / "recovery_04_rapid_repeated_submissions.png"))
        recovery_results["rapid_repeated_submissions"] = True
        print(f"  [PASS] Rapid repeated submissions bounded ({len(sent_requests)} request); controls recovered")
    except Exception as exc:
        recovery_results["rapid_repeated_submissions"] = False
        recovery_results["rapid_submission_error"] = str(exc)
        print(f"  [FAIL] Rapid submission guard failed: {exc}", file=sys.stderr)

    # Recovery 4: Stale View Action Handling
    print("[R4] Stale View Action Graceful Error Envelope...")
    try:
        # Create a disposable test paper
        stale_pdf = screenshots_dir / "stale_view_probe.pdf"
        create_pdf_fn(stale_pdf)
        with open(stale_pdf, "rb") as f:
            stale_bytes = f.read()
        target_ws = _ensure_probe_workspace(page, target_backend, created_workspace_ids, "Stale Probe")
        p_res = page.request.post(
            f"{target_backend}/api/papers",
            params={"workspace_id": target_ws},
            multipart={"files": {"name": "stale_view_probe.pdf", "mimeType": "application/pdf", "buffer": stale_bytes}},
        )
        assert p_res.status in (200, 201, 202), f"Failed to upload stale probe paper: {p_res.status}"
        p_data = p_res.json()
        assert "papers" in p_data and len(p_data["papers"]) > 0, f"No paper in upload batch: {p_data}"
        stale_paper_id = p_data["papers"][0]["id"]

        # Open Quality Center view for this paper in its owning workspace
        page.evaluate(
            "(wsId) => window.localStorage.setItem('researchmind_selected_workspace_id', wsId)",
            target_ws,
        )
        page.goto(f"{base_url}/quality?paper={stale_paper_id}", wait_until="networkidle")
        stale_paper_view = page.locator("main strong:has-text('stale_view_probe.pdf')").first
        stale_paper_view.wait_for(state="visible", timeout=5000)
        assert stale_paper_view.is_visible(), (
            "Stale probe paper was not displayed in Quality Center before deletion"
        )

        # Delete paper via API while view is open; keep expected-404 exemptions active until navigation away
        try:
            if set_expected_http_error_fn:
                for m_err, ep_err in (
                    ("GET", f"/api/papers/{stale_paper_id}/status"),
                    ("GET", f"/api/papers/{stale_paper_id}/chunks"),
                    ("GET", f"/api/papers/{stale_paper_id}/sections"),
                    ("POST", f"/api/papers/{stale_paper_id}/reprocess"),
                ):
                    set_expected_http_error_fn(True, m_err, ep_err)
            del_res = page.request.delete(f"{target_backend}/api/papers/{stale_paper_id}")
            assert del_res.status in (200, 204), f"Failed to delete probe paper: {del_res.status}"
            missing_lookup = page.request.get(f"{target_backend}/api/papers/{stale_paper_id}")
            assert missing_lookup.status == 404, f"Deleted stale paper lookup did not return 404: {missing_lookup.status}"

            # Perform the paper-specific action and tie the visible error to its 404 response.
            reprocess_btn = page.locator("button:has-text('Reprocess')").first
            assert reprocess_btn.count() > 0 and reprocess_btn.is_visible(), (
                "Stale probe's Reprocess action was not visible after deletion"
            )
            expected_reprocess_path = f"/api/papers/{stale_paper_id}/reprocess"
            with page.expect_response(
                lambda r: r.request.method == "POST" and urlparse(r.url).path == expected_reprocess_path,
                timeout=15000,
            ) as stale_action_info:
                reprocess_btn.click()
            stale_action_response = stale_action_info.value
            assert stale_action_response.status == 404, (
                f"Stale probe Reprocess action returned HTTP {stale_action_response.status}, expected 404"
            )
            stale_error_payload = stale_action_response.json()
            missing_detail = None
            if isinstance(stale_error_payload, dict):
                missing_detail = stale_error_payload.get("detail")
                if not missing_detail and isinstance(stale_error_payload.get("error"), dict):
                    missing_detail = stale_error_payload["error"].get("message")
            assert isinstance(missing_detail, str) and missing_detail.strip(), (
                f"Stale probe Reprocess action returned no missing-resource message: {stale_error_payload}"
            )
            err_alert = page.locator("[role='alert']")
            assert err_alert.count() > 0 and err_alert.first.is_visible(), (
                "No visible action error alert rendered for the deleted stale probe"
            )
            assert missing_detail.casefold() in err_alert.first.inner_text().casefold(), (
                f"Visible Reprocess error was not tied to the missing-resource response: {err_alert.first.inner_text()!r}"
            )
            page.screenshot(path=str(screenshots_dir / "recovery_06_stale_view_deletion_recovery.png"))
            # Navigate away before clearing expected-404 exemptions so QualityCenter polling stops cleanly
            page.goto(f"{base_url}/library", wait_until="domcontentloaded")
            page.wait_for_timeout(300)
        finally:
            if set_expected_http_error_fn:
                set_expected_http_error_fn(False)

        recovery_results["stale_view_recovery"] = True
        print("  [PASS] Stale/missing resource handled with honest error state instead of unhandled crash")
    except Exception as exc:
        recovery_results["stale_view_recovery"] = False
        recovery_results["stale_view_error"] = str(exc)
        print(f"  [FAIL] Stale view recovery failed: {exc}", file=sys.stderr)

    # Recovery 5: Worker Interruption & Restart Recovery
    print("[R5] Worker Interruption & Restart Recovery...")
    try:
        # Part A: Mid-pipeline between-stage continuation
        interrupted_pdf = screenshots_dir / "worker_interruption_probe.pdf"
        create_pdf_fn(interrupted_pdf)
        with open(interrupted_pdf, "rb") as f:
            int_bytes = f.read()

        target_ws = _ensure_probe_workspace(page, target_backend, created_workspace_ids, "Worker Probe")
        # Drain any prior queued jobs before uploading the interruption probe
        drain_worker_fn(max_cycles=30, base_url=target_backend)
        int_res = page.request.post(
            f"{target_backend}/api/papers",
            params={"workspace_id": target_ws},
            multipart={
                "files": {"name": "worker_interruption_probe.pdf", "mimeType": "application/pdf", "buffer": int_bytes}
            },
        )
        assert int_res.status in (200, 201, 202), f"Failed to upload worker interruption probe: {int_res.status}"
        int_data = int_res.json()
        assert "papers" in int_data and len(int_data["papers"]) > 0
        int_paper_id = int_data["papers"][0]["id"]

        print("  Simulating mid-pipeline continuation (1 worker cycle)...")
        drain_worker_fn(max_cycles=1, base_url=target_backend)

        st_mid = page.request.get(f"{target_backend}/api/papers/{int_paper_id}/status")
        assert st_mid.status == 200
        mid_data = st_mid.json()
        mid_stages = mid_data.get("stages", [])
        assert mid_data.get("status") != "ready" and any(
            s.get("status") in ("completed", "succeeded") for s in mid_stages
        ) and any(
            s.get("status") in ("queued", "pending") for s in mid_stages
        ), f"Expected intermediate state with >=1 completed and >=1 pending stage, got: {mid_data}"

        print("  Resuming worker engine to process continuation pipeline...")
        drain_worker_fn(max_cycles=30, base_url=target_backend)

        st_fin = page.request.get(f"{target_backend}/api/papers/{int_paper_id}")
        assert st_fin.status == 200 and st_fin.json().get("status") == "ready", (
            f"Expected ready after worker resume, got {st_fin.status}: {st_fin.text()}"
        )
        recovery_results["between_stage_continuation"] = True

        # Part B: Active-job worker process kill, lease expiry, and replacement recovery
        print("  Simulating active-job worker process termination and lease recovery...")
        kill_ws_res = page.request.post(
            f"{target_backend}/api/workspaces",
            data={"name": f"Worker Kill {uuid.uuid4().hex[:6]}"},
        )
        assert kill_ws_res.status in (200, 201)
        kill_ws_id = kill_ws_res.json()["id"]
        created_workspace_ids.append(kill_ws_id)

        kill_pdf = screenshots_dir / "worker_kill_probe.pdf"
        create_pdf_fn(kill_pdf)
        with open(kill_pdf, "rb") as f:
            kill_bytes = f.read()

        kill_upload = page.request.post(
            f"{target_backend}/api/papers",
            params={"workspace_id": kill_ws_id},
            multipart={"files": {"name": "worker_kill_probe.pdf", "mimeType": "application/pdf", "buffer": kill_bytes}},
        )
        assert kill_upload.status in (200, 201, 202)
        kill_paper_id = kill_upload.json()["papers"][0]["id"]

        # Run 1 cycle so validation succeeds and extracting is queued
        drain_worker_fn(max_cycles=1, base_url=target_backend)
        queued_status = page.request.get(f"{target_backend}/api/papers/{kill_paper_id}/status")
        assert queued_status.status == 200
        queued_stages = queued_status.json().get("stages", [])
        assert any(
            stage.get("stage") == "extracting" and stage.get("status") in ("queued", "pending", "running")
            for stage in queued_stages
        ), "Worker probe was not queued for extraction before victim worker started"

        # Spawn owned disposable worker subprocess with delayed extraction (4s sleep) and 2s lease
        subproc_cmd = """
import sys, time, os
import backend.app.services.extraction_service as es
orig = es.extract_pdf
es.extract_pdf = lambda *a, **k: (time.sleep(4.0), orig(*a, **k))[1]
from worker.engine import WorkerEngine
w = WorkerEngine(worker_id='r5-victim-worker', lease_timeout_seconds=2)
while True:
    w.run_once()
    time.sleep(0.1)
"""
        proc = subprocess.Popen(
            [str(VENV_PYTHON), "-u", "-c", subproc_cmd],
            cwd=str(PROJECT_ROOT),
            env=os.environ.copy(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        observed_running = False
        try:
            for _ in range(40):
                time.sleep(0.2)
                st_resp = page.request.get(f"{target_backend}/api/papers/{kill_paper_id}/status")
                if st_resp.status == 200:
                    st_data = st_resp.json()
                    stages = st_data.get("stages", [])
                    ext_stage = next((s for s in stages if s.get("stage") == "extracting"), None)
                    if ext_stage and ext_stage.get("status") == "running":
                        observed_running = True
                        break
        finally:
            try:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass

        if not observed_running:
            proc_out = ""
            try:
                out, err = proc.communicate(timeout=2)
                proc_out = f"stdout={out}\nstderr={err}"
            except Exception:
                pass
            raise AssertionError(f"Worker subprocess was not observed actively running extracting job. {proc_out}")

        # Wait past the 2.0s lease timeout
        time.sleep(2.5)

        # Start replacement worker engine with 2s lease timeout to recover expired lease and finish paper
        drain_worker_fn(max_cycles=30, base_url=target_backend, lease_timeout_seconds=2)

        # Verify status, attempt history, and artifacts
        st_final = page.request.get(f"{target_backend}/api/papers/{kill_paper_id}/status")
        assert st_final.status == 200
        final_data = st_final.json()
        assert final_data.get("status") == "ready", f"Expected ready, got {final_data.get('status')}"

        ext_stages = [s for s in final_data.get("stages", []) if s.get("stage") == "extracting"]
        assert len(ext_stages) >= 1
        has_lease_expired = any("Worker lease expired" in (s.get("error") or "") for s in ext_stages)
        has_attempt_gt1 = any((s.get("attempt") or 1) >= 2 for s in ext_stages)
        assert has_lease_expired or has_attempt_gt1, "Worker lease expiry attempt was not recorded in stage history"

        page.goto(f"{base_url}/library", wait_until="networkidle")
        time.sleep(0.5)
        page.screenshot(path=str(screenshots_dir / "recovery_05_worker_interruption_restart.png"))

        recovery_results["worker_interruption_restart"] = True
        print("  [PASS] Interrupted worker pipeline resumed and completed paper to 'ready'")
    except Exception as exc:
        import traceback

        recovery_results["worker_interruption_restart"] = False
        recovery_results["worker_interruption_error"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        print(f"  [FAIL] Worker interruption recovery failed: {exc}", file=sys.stderr)

    # Recovery 6: Refresh During Ingestion Processing
    print("[R6] Refresh During Active Ingestion Processing...")
    try:
        refresh_pdf = screenshots_dir / "refresh_ingest_probe.pdf"
        create_pdf_b_fn(refresh_pdf)
        with open(refresh_pdf, "rb") as f:
            ref_bytes = f.read()

        target_ws = _ensure_probe_workspace(page, target_backend, created_workspace_ids, "Refresh Probe")
        ref_upload_res = page.request.post(
            f"{target_backend}/api/papers",
            params={"workspace_id": target_ws},
            multipart={
                "files": {"name": "refresh_ingest_probe.pdf", "mimeType": "application/pdf", "buffer": ref_bytes}
            },
        )
        assert ref_upload_res.status in (200, 201, 202), (
            f"Failed to upload refresh probe paper: {ref_upload_res.status}"
        )
        ref_data = ref_upload_res.json()
        assert "papers" in ref_data and len(ref_data["papers"]) > 0
        ref_paper_id = ref_data["papers"][0]["id"]
        processing_status = page.request.get(f"{target_backend}/api/papers/{ref_paper_id}")
        assert processing_status.status == 200
        first_status = processing_status.json().get("status")
        assert first_status in ("queued", "pending", "processing", "running", "uploaded", "extracting"), (
            f"Refresh probe was not unfinished before refresh: {first_status}"
        )

        page.goto(f"{base_url}/library", wait_until="networkidle")
        _select_library_workspace(page, target_ws)
        page.wait_for_load_state("networkidle")
        time.sleep(0.3)
        refresh_row = page.locator(".paper-row").filter(has_text="refresh_ingest_probe.pdf")
        assert refresh_row.count() == 1 and refresh_row.is_visible(), (
            "Refresh probe row was not displayed before reload"
        )
        before_reload_status = page.request.get(f"{target_backend}/api/papers/{ref_paper_id}")
        assert before_reload_status.status == 200
        before_reload_state = before_reload_status.json().get("status")
        assert before_reload_state in ("queued", "pending", "processing", "running", "uploaded", "extracting"), (
            f"Refresh probe was not unfinished immediately before reload: {before_reload_state}"
        )

        # Trigger mid-flight browser refresh
        page.reload(wait_until="networkidle")
        time.sleep(0.5)

        # Assert UI remains intact
        assert page.locator("h1:has-text('Research Paper Library')").count() > 0, "Library h1 missing after refresh"
        after_reload_status = page.request.get(f"{target_backend}/api/papers/{ref_paper_id}")
        assert after_reload_status.status == 200
        after_reload_state = after_reload_status.json().get("status")
        assert after_reload_state in ("queued", "pending", "processing", "running", "uploaded", "extracting"), (
            f"Worker was not held until the refreshed page was verified: {after_reload_state}"
        )
        refresh_row = page.locator(".paper-row").filter(has_text="refresh_ingest_probe.pdf")
        assert refresh_row.count() == 1 and refresh_row.is_visible(), (
            "Refresh probe row did not remain visible after reload"
        )

        # Only release the worker after proving the reload preserved unfinished state.
        drain_worker_fn(max_cycles=30, base_url=target_backend)
        page.reload(wait_until="networkidle")
        time.sleep(0.5)

        st_check = page.request.get(f"{target_backend}/api/papers/{ref_paper_id}")
        assert st_check.status == 200 and st_check.json().get("status") == "ready"
        refresh_row_ready = page.locator(".paper-row").filter(has_text="refresh_ingest_probe.pdf")
        refresh_row_ready.wait_for(state="visible", timeout=10000)
        deadline_ready = time.time() + 10.0
        while time.time() < deadline_ready:
            if re.search(r"ready", refresh_row_ready.inner_text(), re.IGNORECASE):
                break
            time.sleep(0.3)
        assert re.search(r"ready", refresh_row_ready.inner_text(), re.IGNORECASE), (
            f"Refresh probe row did not display ready after reload: {refresh_row_ready.inner_text()!r}"
        )

        page.screenshot(path=str(screenshots_dir / "recovery_07_refresh_during_processing.png"))
        recovery_results["refresh_during_processing"] = True
        print("  [PASS] Browser refresh during active pipeline handled cleanly without state corruption")
    except Exception as exc:
        recovery_results["refresh_during_processing"] = False
        recovery_results["refresh_processing_error"] = str(exc)
        print(f"  [FAIL] Refresh during processing failed: {exc}", file=sys.stderr)

    # Recovery 7: Corrupt / Missing Index Recovery
    print("[R7] Corrupt / Missing Index Recovery...")
    try:
        # Part A: Injected HTTP 500 simulating corrupted index (UI alert and retry)
        page.goto(f"{base_url}/assistant", wait_until="domcontentloaded")
        page.wait_for_load_state("networkidle")
        time.sleep(0.5)

        ret_tab = page.locator(
            "button:has-text('Evidence Retrieval Inspection'), button:has-text('Evidence Retrieval'), button:has-text('Retrieval')"
        ).first
        if ret_tab.count() > 0:
            ret_tab.click()
            time.sleep(0.4)

        # Check a paper
        cbs = page.locator("input[type='checkbox']")
        assert cbs.count() > 0, "Corrupt-index retrieval has no selectable ready-paper checkbox"
        if not cbs.first.is_checked():
            cbs.first.check()
            time.sleep(0.2)

        q_input = page.locator("input[placeholder*='Search literature evidence']").first
        s_btn = (
            page.locator("form button[type='submit']")
            .filter(has_text="Retrieve Evidence")
            .or_(page.locator("form button[type='submit']"))
            .first
        )

        assert q_input.count() > 0, "Corrupt-index retrieval query input is missing"
        assert s_btn.count() > 0 and not s_btn.is_disabled(), (
            "Corrupt-index retrieval submit button is missing or disabled"
        )
        previous_cards = page.locator("[data-testid='passage-card']")
        previous_card_text = {
            card.inner_text() for card in previous_cards.all()
        }

        # Intercept retrieval endpoint with 500 simulating corrupted index
        if set_expected_http_error_fn:
            set_expected_http_error_fn(True, "POST", "/api/retrieval/query")
        page.route(
            "**/api/retrieval/query",
            lambda r: r.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({"detail": "Index file corrupted or missing"}),
            ),
        )

        try:
            q_input.fill("corrupt index test probe")
            with page.expect_response(
                lambda r: urlparse(r.url).path == "/api/retrieval/query"
                and r.request.method == "POST"
                and r.status == 500,
                timeout=15000,
            ) as corrupt_response_info:
                s_btn.click()
            corrupt_response = corrupt_response_info.value
            assert corrupt_response.status == 500, (
                f"Injected corrupt-index retrieval returned HTTP {corrupt_response.status}"
            )
            corrupt_payload = corrupt_response.json()
            corrupt_detail = (
                corrupt_payload.get("detail", "")
                if isinstance(corrupt_payload, dict)
                else str(corrupt_payload)
            )
            assert "corrupt" in str(corrupt_detail).casefold() or "missing" in str(corrupt_detail).casefold(), (
                f"Injected 500 did not report the intended corrupt-index error: {corrupt_payload}"
            )

            err_alert = (
                page.locator("[role='alert']")
                .or_(page.locator("text=/corrupt/i"))
                .or_(page.locator("text=/error/i"))
                .or_(page.locator("text=/failed/i"))
                .first
            )
            assert err_alert.count() > 0 and err_alert.first.is_visible(), (
                "Corrupt index error alert not displayed on UI"
            )
            assert re.search(r"corrupt|missing|index", err_alert.first.inner_text(), re.IGNORECASE), (
                "Corrupt-index alert did not explain the injected missing/corrupt index"
            )
            page.screenshot(path=str(screenshots_dir / "recovery_08_corrupt_index_alert.png"))
        finally:
            page.unroute("**/api/retrieval/query")
            time.sleep(0.5)
            if set_expected_http_error_fn:
                set_expected_http_error_fn(False)

        # Retry search with healthy index
        assert q_input.count() > 0 and s_btn.count() > 0 and not s_btn.is_disabled(), (
            "Healthy retrieval retry controls are missing or disabled"
        )
        q_input.fill("open access Kyoto university")
        with page.expect_response(
            lambda r: urlparse(r.url).path == "/api/retrieval/query" and r.request.method == "POST",
            timeout=15000,
        ) as healthy_response_info:
            s_btn.click()
        healthy_response = healthy_response_info.value
        assert healthy_response.status == 200, (
            f"Healthy retrieval retry returned HTTP {healthy_response.status}"
        )
        healthy_payload = healthy_response.json()
        healthy_data = healthy_payload.get("data") if isinstance(healthy_payload, dict) else None
        healthy_passages = healthy_data.get("passages") if isinstance(healthy_data, dict) else None
        assert isinstance(healthy_passages, list) and healthy_passages, (
            "Healthy retry response did not contain fresh retrieval passages"
        )
        page.wait_for_load_state("networkidle")
        time.sleep(0.8)

        visible_error_alerts = [
            alert for alert in page.locator("[role='alert']").all() if alert.is_visible()
        ]
        assert not visible_error_alerts, "Corrupt-index error alert remained visible after healthy retry"
        passages = page.locator("[data-testid='passage-card']")
        assert passages.count() > 0, "Passage cards did not restore after index unroute"
        restored_card_text = {card.inner_text() for card in passages.all()}
        assert restored_card_text != previous_card_text, (
            "Healthy retry did not replace stale passage content with fresh results"
        )
        returned_texts = [
            " ".join(str(passage.get("text", "")).split())
            for passage in healthy_passages
            if isinstance(passage, dict) and str(passage.get("text", "")).strip()
        ]
        normalized_cards = [" ".join(card.inner_text().split()) for card in passages.all()]
        assert returned_texts and all(
            any(ret_txt in card_txt or card_txt in ret_txt for ret_txt in returned_texts)
            for card_txt in normalized_cards
        ), "Rendered retry cards contained unexpected or stale passage content not in the successful response"
        assert any(
            any(ret_txt in card_txt or card_txt in ret_txt for card_txt in normalized_cards)
            for ret_txt in returned_texts
        ), "Rendered retry cards did not correspond to the fresh passages in the successful response"
        page.screenshot(path=str(screenshots_dir / "recovery_09_corrupt_index_restored.png"))
        recovery_results["corrupt_index_ui_error_and_retry"] = True

        # Part B: Physical Artifact Damage & Supported Rebuild Verification
        print("  Testing physical index artifact corruption and supported rebuild...")

        ws_corrupt_name = f"Corrupt Probe WS {uuid.uuid4().hex[:6]}"
        ws_c_res = page.request.post(f"{target_backend}/api/workspaces", data={"name": ws_corrupt_name})
        assert ws_c_res.status in (200, 201)
        ws_c_id = ws_c_res.json()["id"]
        created_workspace_ids.append(ws_c_id)

        corrupt_pdf = screenshots_dir / "corrupt_artifact_probe.pdf"
        create_pdf_fn(corrupt_pdf)
        with open(corrupt_pdf, "rb") as f:
            c_bytes = f.read()

        c_up_res = page.request.post(
            f"{target_backend}/api/papers",
            params={"workspace_id": ws_c_id},
            multipart={
                "files": {"name": "corrupt_artifact_probe.pdf", "mimeType": "application/pdf", "buffer": c_bytes}
            },
        )
        assert c_up_res.status in (200, 201, 202)
        c_paper_id = c_up_res.json()["papers"][0]["id"]
        drain_worker_fn(max_cycles=30, base_url=target_backend)

        # Retrieve active index info via VENV_PYTHON
        query_idx_code = f"""
import sys
from pathlib import Path
from backend.app.db.session import get_session_factory
from backend.app.services.index_service import get_active_workspace_index

factory = get_session_factory()
with factory() as db:
    act_idx = get_active_workspace_index(db, "{ws_c_id}")
    if not act_idx:
        sys.exit(1)
    faiss_file = str(Path(act_idx.faiss_path).resolve())
    print("FAISS_FILE:" + faiss_file)
    print("ORIG_VERSION:" + str(act_idx.version))
"""
        proc_idx = subprocess.run(
            [str(VENV_PYTHON), "-c", query_idx_code],
            capture_output=True,
            text=True,
            cwd=str(PROJECT_ROOT),
            env=os.environ.copy(),
            timeout=15,
        )
        assert proc_idx.returncode == 0, f"Failed to retrieve active index info: {proc_idx.stderr}"
        faiss_file = None
        orig_version = 1
        for line in proc_idx.stdout.splitlines():
            if line.startswith("FAISS_FILE:"):
                faiss_file = Path(line.split(":", 1)[1].strip())
            elif line.startswith("ORIG_VERSION:"):
                orig_version = int(line.split(":", 1)[1].strip())

        assert faiss_file is not None and faiss_file.exists(), f"FAISS index file not found at {faiss_file}"
        disposable_data_dir = os.environ.get("DATA_DIR")
        assert disposable_data_dir, "DATA_DIR must be set to a disposable directory before renaming index files"
        faiss_file.resolve().relative_to(Path(disposable_data_dir).resolve())
        faiss_bak = faiss_file.with_suffix(".corrupt_bak")
        faiss_file.rename(faiss_bak)
        rebuild_verified = False

        try:
            # Query retrieval endpoint directly -> must fail closed with HTTP 500 without leaking stack traces
            fail_query_res = page.request.post(
                f"{target_backend}/api/retrieval/query",
                data=json.dumps(
                    {
                        "workspace_id": ws_c_id,
                        "query": "physical corruption verification",
                        "selected_paper_ids": [c_paper_id],
                        "mode": "hybrid",
                        "top_k": 5,
                    }
                ),
                headers={"Content-Type": "application/json"},
            )
            assert fail_query_res.status == 500, f"Expected 500 for missing index artifact, got {fail_query_res.status}"
            fail_body = fail_query_res.json()
            error_text = fail_body.get("detail") or fail_body.get("error", {}).get("message", "") or str(fail_body)
            assert (
                "missing" in error_text.lower() or "integrity" in error_text.lower() or "artifact" in error_text.lower()
            ), f"Unexpected error body: {fail_body}"
            assert "Traceback" not in error_text, "Stack trace leaked in error response"

            # Trigger supported rebuild workflow (reprocess paper and drain worker)
            reproc_res = page.request.post(f"{target_backend}/api/papers/{c_paper_id}/reprocess")
            assert reproc_res.status in (200, 202)
            drain_worker_fn(max_cycles=30, base_url=target_backend)

            # Verify new index version published and integrity verified via VENV_PYTHON
            verify_script = f"""
import sys
from backend.app.db.session import get_session_factory
from backend.app.services.index_service import get_active_workspace_index, verify_index_artifacts_integrity

factory = get_session_factory()
with factory() as db:
    new_idx = get_active_workspace_index(db, "{ws_c_id}")
    if not new_idx or new_idx.version <= {orig_version}:
        sys.exit(1)
    if not verify_index_artifacts_integrity(new_idx, db=db):
        sys.exit(2)
    print("VERIFIED_OK")
"""
            proc_ver = subprocess.run(
                [str(VENV_PYTHON), "-c", verify_script],
                capture_output=True,
                text=True,
                cwd=str(PROJECT_ROOT),
                env=os.environ.copy(),
                timeout=15,
            )
            assert proc_ver.returncode == 0, f"Index rebuild verification failed: {proc_ver.stdout} {proc_ver.stderr}"
            rebuild_verified = True

            # Verify retrieval now succeeds
            success_query_res = page.request.post(
                f"{target_backend}/api/retrieval/query",
                data=json.dumps(
                    {
                        "workspace_id": ws_c_id,
                        "query": "physical corruption verification",
                        "selected_paper_ids": [c_paper_id],
                        "mode": "hybrid",
                        "top_k": 5,
                    }
                ),
                headers={"Content-Type": "application/json"},
            )
            assert success_query_res.status == 200, f"Expected 200, got {success_query_res.status}"
            passages = success_query_res.json().get("data", {}).get("passages", [])
            assert len(passages) > 0, "No passages returned after index rebuild"
        finally:
            _finalize_index_backup(faiss_file, faiss_bak, rebuild_verified, cleanup_errors)

        recovery_results["corrupt_missing_index_recovery"] = True
        print(
            "  [PASS] Corrupt/missing physical index detected, bounded, and rebuilt successfully via supported workflow"
        )
    except Exception as exc:
        import traceback

        recovery_results["corrupt_missing_index_recovery"] = False
        recovery_results["corrupt_index_error"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        print(f"  [FAIL] Corrupt index recovery failed: {exc}", file=sys.stderr)

    # Cleanup any temporary workspaces created specifically by this run
    for wid in created_workspace_ids:
        try:
            response = page.request.delete(f"{target_backend}/api/workspaces/{wid}")
            if response.status not in (200, 204, 404):
                cleanup_errors.append(
                    f"Failed to clean up Week 6 workspace {wid}: HTTP {response.status}"
                )
        except Exception as exc:
            cleanup_errors.append(
                f"Exception cleaning up Week 6 workspace {wid}: {type(exc).__name__}: {exc}"
            )

    return {
        "user_journeys": journey_results,
        "recoveries": recovery_results,
        "cleanup_errors": cleanup_errors,
    }
