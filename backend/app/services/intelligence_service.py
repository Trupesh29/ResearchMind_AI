import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any, TypeVar

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.core.errors import AppException, ErrorCode

logger = logging.getLogger(__name__)
from backend.app.db.models import (
    Chunk,
    Page,
    Paper,
    PaperSummary,
    Report,
    Section,
    Workspace,
    utcnow_iso,
)
from backend.app.schemas.intelligence import (
    ComparisonDimensionCell,
    ComparisonMatrixResponse,
    ExperimentExtractResponse,
    ExperimentMetric,
    ExperimentRecord,
    ModelLabReportsResponse,
    PaperSectionsResponse,
    PaperSummaryResponse,
    ReportStatusResponse,
    SectionItem,
    SummaryCitation,
    SummaryPoint,
    SummaryStyle,
)

DOCS_DIR = Path(__file__).resolve().parents[3] / "docs"


def _get_reports_dir(data_dir: Path | None = None) -> Path:
    if data_dir is not None:
        p = data_dir if data_dir.name == "reports" else data_dir / "reports"
        p.mkdir(parents=True, exist_ok=True)
        return p.resolve()
    base_data = get_settings().DATA_DIR
    p = base_data / "reports"
    p.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def _ensure_paper_access(db: Session, paper_id: str, user_id: str) -> Paper:
    stmt = (
        select(Paper)
        .join(Workspace, Paper.workspace_id == Workspace.id)
        .where(Paper.id == paper_id, Workspace.user_id == user_id)
    )
    paper = db.scalar(stmt)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found or unauthorized")
    return paper


def _ensure_paper_ready(paper: Paper) -> None:
    if paper.status != "ready":
        raise AppException(
            code=ErrorCode.PAPER_NOT_READY,
            message=f"Paper '{paper.title or paper.original_filename}' is not ready for analysis (status: '{paper.status}').",
            status_code=409,
            details={"paper_id": paper.id, "status": paper.status},
        )


def _load_page_keys(db: Session, paper_id: str, run_id: str) -> dict[int, str]:
    """Return {page number: letters and digits of the page text} for locating quotes."""
    rows = db.execute(select(Page.page_number, Page.raw_text).where(Page.paper_id == paper_id, Page.run_id == run_id))
    return {number: _match_key(text or "") for number, text in rows}


def _match_key(text: str) -> str:
    """Drop spacing and punctuation so line breaks and hyphenation cannot hide a match."""
    return re.sub(r"[\W_]+", "", text).lower()


def _page_of_quote(page_keys: dict[int, str], chunk: Chunk, quote: str) -> int:
    """Return the page a quote starts on; a chunk may span several pages."""
    key = _match_key(quote)
    pages = [n for n in range(chunk.page_start, chunk.page_end + 1) if page_keys.get(n)]
    if key and len(pages) > 1:
        # A quote that crosses a page break only matches by its beginning.
        for length in (len(key), 60, 30, 15):
            for number in pages:
                if key[:length] in page_keys[number]:
                    return number
    return chunk.page_start


ModelT = TypeVar("ModelT", bound=BaseModel)
_XML_ILLEGAL = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _xml_safe_text(text: str) -> str:
    """Remove control characters that Word documents cannot contain."""
    return _XML_ILLEGAL.sub("", text)


def _xml_safe(model: ModelT) -> ModelT:
    def clean(value: Any) -> Any:
        if isinstance(value, str):
            return _xml_safe_text(value)
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return {clean(key): clean(item) for key, item in value.items()}
        return value

    return type(model).model_validate(clean(model.model_dump()))


def _ensure_workspace_access(db: Session, workspace_id: str, user_id: str) -> Workspace:
    stmt = select(Workspace).where(Workspace.id == workspace_id, Workspace.user_id == user_id)
    workspace = db.scalar(stmt)
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace not found or unauthorized")
    return workspace


def get_paper_sections(db: Session, paper_id: str, user_id: str) -> PaperSectionsResponse:
    paper = _ensure_paper_access(db, paper_id, user_id)
    run_id = paper.published_run_id or paper.current_run_id or ""

    # Fetch sections
    sec_stmt = (
        select(Section)
        .where(Section.paper_id == paper_id, Section.run_id == run_id)
        .order_by(Section.section_index.asc())
    )
    sections = list(db.scalars(sec_stmt).all())

    # Fetch chunks to compute counts and previews
    chunk_stmt = (
        select(Chunk)
        .where(
            Chunk.paper_id == paper_id,
            Chunk.run_id == run_id,
            Chunk.is_deleted == 0,
            Chunk.is_excluded == 0,
        )
        .order_by(Chunk.chunk_index.asc())
    )
    chunks = list(db.scalars(chunk_stmt).all())

    section_items: list[SectionItem] = []

    if sections:
        # Chunks store the section label, not its id, so repeated labels are told apart by text, then by page.
        # Each chunk is counted once.
        chunks_by_section: dict[str, list[Chunk]] = {sec.id: [] for sec in sections}
        section_keys = {sec.id: _match_key(sec.text or "") for sec in sections}
        for c in chunks:
            same_label = [sec for sec in sections if sec.section.lower() == c.section.lower()]
            on_page = [sec for sec in same_label if sec.page_start <= c.page_start <= sec.page_end]
            chunk_key = _match_key(c.text)[:60]
            with_text = [sec for sec in on_page if chunk_key and chunk_key in section_keys[sec.id]]
            owner = next(iter(with_text or on_page or same_label), None)
            if owner:
                chunks_by_section[owner.id].append(c)
        for sec in sections:
            sec_chunks = chunks_by_section[sec.id]
            text_len = len(sec.text or "")
            quality = (
                "complete" if (len(sec_chunks) > 0 and text_len > 100) else ("sparse" if text_len > 0 else "empty")
            )
            preview = (sec.text or "")[:180].strip()
            if not preview and sec_chunks:
                preview = sec_chunks[0].text[:180].strip()

            section_items.append(
                SectionItem(
                    section_index=sec.section_index,
                    section_title=sec.heading or sec.section.capitalize(),
                    heading=sec.heading,
                    page_start=sec.page_start,
                    page_end=sec.page_end,
                    chunk_count=len(sec_chunks),
                    quality_status=quality,
                    preview_text=preview,
                )
            )
    elif chunks:
        # Fallback grouping by chunk section tag
        seen_sections: dict[str, list[Chunk]] = {}
        for c in chunks:
            seen_sections.setdefault(c.section, []).append(c)

        for idx, (sec_name, sec_chunks) in enumerate(seen_sections.items()):
            min_page = min(c.page_start for c in sec_chunks)
            max_page = max(c.page_end for c in sec_chunks)
            preview = sec_chunks[0].text[:180].strip()
            section_items.append(
                SectionItem(
                    section_index=idx,
                    section_title=sec_name.replace("_", " ").capitalize(),
                    heading=sec_name.replace("_", " ").capitalize(),
                    page_start=min_page,
                    page_end=max_page,
                    chunk_count=len(sec_chunks),
                    quality_status="complete",
                    preview_text=preview,
                )
            )

    return PaperSectionsResponse(
        paper_id=paper.id,
        paper_title=paper.title or paper.original_filename or "Paper",
        total_sections=len(section_items),
        sections=section_items,
    )


SUMMARY_CONFIG_VERSION = "4.0"


_ABBREV_SENT_GUARD = re.compile(
    r"\b(?:(?i:vol|pp|figs?|eqs?|secs?|ch|dr|prof|sr|jr|st|vs|cf|approx|et\s+al|e\.g|i\.e|u\.s)|[A-Z])\.$"
)
_NUMBER_ABBREV_GUARD = re.compile(r"\bno\.$", re.IGNORECASE)
# A closing bracket or quote may follow the terminator, as in "(Published 2025.) We study ...".
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][)\]\"'”’])\s+(?=[^\Wa-z_]|[\"“(\[])")


def _split_summary_sentences(text: str) -> list[str]:
    """Normalize whitespace and split into complete sentences without breaking on abbreviations."""
    normalized = re.sub(r"\s+", " ", text or "").strip()
    if not normalized:
        return []
    raw_parts = _SENTENCE_BREAK.split(normalized)
    merged: list[str] = []
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        if merged and (
            _ABBREV_SENT_GUARD.search(merged[-1])
            or (part[0].isdigit() and _NUMBER_ABBREV_GUARD.search(merged[-1]))
        ):
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


from backend.app.services.text_filters import is_metadata_or_fragment


def _is_metadata_or_fragment(sentence: str, resolved_title: str) -> bool:
    """Return True for front-matter metadata, publication notes, or incomplete fragments."""
    return is_metadata_or_fragment(sentence, resolved_title)


def _select_summary_sentences(text: str, resolved_title: str) -> list[str]:
    return [s for s in _split_summary_sentences(text) if not _is_metadata_or_fragment(s, resolved_title)]


def _format_summary_section(section: str) -> str:
    cleaned = (section or "").strip().lower()
    if not cleaned or cleaned == "unknown":
        return "General Body"
    return cleaned.replace("_", " ").capitalize()


def generate_paper_summary(db: Session, paper_id: str, style: SummaryStyle, user_id: str) -> PaperSummaryResponse:
    paper = _ensure_paper_access(db, paper_id, user_id)
    _ensure_paper_ready(paper)
    run_id = paper.published_run_id or paper.current_run_id or ""
    resolved_title = paper.title or paper.original_filename or "Paper"

    chunk_stmt = (
        select(Chunk)
        .where(
            Chunk.paper_id == paper_id,
            Chunk.run_id == run_id,
            Chunk.is_deleted == 0,
            Chunk.is_excluded == 0,
        )
        .order_by(Chunk.chunk_index.asc())
    )
    chunks = list(db.scalars(chunk_stmt).all())
    eligible_chunk_ids = [c.id for c in chunks]

    # Check database cache
    cached_stmt = select(PaperSummary).where(
        PaperSummary.paper_id == paper_id,
        PaperSummary.style == style,
    )
    cached = db.scalar(cached_stmt)
    if cached:
        try:
            cached_data = json.loads(cached.summary_json)
            if (
                cached_data.get("run_id") == run_id
                and cached_data.get("config_version") == SUMMARY_CONFIG_VERSION
                and cached_data.get("chunk_ids") == eligible_chunk_ids
            ):
                return PaperSummaryResponse(
                    paper_id=paper.id,
                    paper_title=resolved_title,
                    style=style,
                    overview=cached.overview,
                    points=[SummaryPoint(**p) for p in cached_data["points"]],
                    cached=True,
                    generated_at=cached.updated_at,
                )
        except Exception:
            pass  # regenerate if corrupt or stale

    def _pick_usable_chunks(candidates: list[Chunk], limit: int) -> list[tuple[Chunk, list[str]]]:
        # Prefer filtered prose, then widen the search; unfiltered text is better than an uncited, empty summary.
        for pool, select_sentences in (
            (candidates, lambda text: _select_summary_sentences(text, resolved_title)),
            (chunks, lambda text: _select_summary_sentences(text, resolved_title)),
            (candidates, _split_summary_sentences),
        ):
            picked = [(c, sents) for c in pool if (sents := select_sentences(c.text))]
            if picked:
                return picked[:limit]
        return []

    def _extract_overview(sel_chunks: list[Chunk], default_tag: str) -> str:
        picked = _pick_usable_chunks(sel_chunks, 1)
        return picked[0][1][0] if picked else f"{default_tag} overview of {resolved_title}."

    page_keys = _load_page_keys(db, paper.id, run_id)

    # Build structured summary points based on style
    points: list[SummaryPoint] = []
    overview = ""

    if style == "simple":
        # Pull from abstract/introduction/conclusion
        rel_chunks = [c for c in chunks if any(k in c.section.lower() for k in ["abstract", "intro", "conclusion"])]
        if not rel_chunks:
            rel_chunks = chunks[:5]

        overview = _extract_overview(rel_chunks, "Executive")

        for idx, (chunk, sentences) in enumerate(_pick_usable_chunks(rel_chunks, 3), start=1):
            lead = sentences[0]
            quote = sentences[0]
            sec_label = _format_summary_section(chunk.section)
            points.append(
                SummaryPoint(
                    point_id=idx,
                    heading=f"Key Finding {idx}: {sec_label}",
                    content=lead,
                    citations=[
                        SummaryCitation(
                            citation_id=idx,
                            paper_id=paper.id,
                            paper_title=paper.title,
                            page_number=_page_of_quote(page_keys, chunk, quote),
                            section_title=sec_label,
                            quote=quote,
                        )
                    ],
                )
            )

    elif style == "technical":
        tech_chunks = [
            c
            for c in chunks
            if any(k in c.section.lower() for k in ["method", "architecture", "model", "approach", "formulation"])
        ]
        if not tech_chunks:
            tech_chunks = chunks[:6]

        overview = _extract_overview(tech_chunks, "Technical")

        for idx, (chunk, sentences) in enumerate(_pick_usable_chunks(tech_chunks, 4), start=1):
            body = " ".join(sentences[:2])
            quote = sentences[0]
            sec_label = _format_summary_section(chunk.section)
            points.append(
                SummaryPoint(
                    point_id=idx,
                    heading=f"Technical Pillar {idx}: {sec_label} Specification",
                    content=body,
                    citations=[
                        SummaryCitation(
                            citation_id=idx,
                            paper_id=paper.id,
                            paper_title=paper.title,
                            page_number=_page_of_quote(page_keys, chunk, quote),
                            section_title=sec_label,
                            quote=quote,
                        )
                    ],
                )
            )

    elif style == "methodology":
        method_chunks = [
            c
            for c in chunks
            if any(k in c.section.lower() for k in ["method", "experiment", "dataset", "setup", "training"])
        ]
        if not method_chunks:
            method_chunks = chunks[1:6] if len(chunks) >= 4 else chunks

        overview = _extract_overview(method_chunks, "Methodological")

        for idx, (chunk, sentences) in enumerate(_pick_usable_chunks(method_chunks, 3), start=1):
            body = sentences[0]
            quote = sentences[0]
            sec_label = _format_summary_section(chunk.section)
            points.append(
                SummaryPoint(
                    point_id=idx,
                    heading=f"Methodology Stage {idx}: Protocol & Setup",
                    content=body,
                    citations=[
                        SummaryCitation(
                            citation_id=idx,
                            paper_id=paper.id,
                            paper_title=paper.title,
                            page_number=_page_of_quote(page_keys, chunk, quote),
                            section_title=sec_label,
                            quote=quote,
                        )
                    ],
                )
            )

    else:  # results
        res_chunks = [
            c
            for c in chunks
            if any(k in c.section.lower() for k in ["result", "eval", "table", "finding", "discussion"])
        ]
        if not res_chunks:
            res_chunks = chunks[-5:] if len(chunks) >= 3 else chunks

        overview = _extract_overview(res_chunks, "Empirical")

        for idx, (chunk, sentences) in enumerate(_pick_usable_chunks(res_chunks, 3), start=1):
            body = sentences[0]
            quote = sentences[0]
            sec_label = _format_summary_section(chunk.section)
            points.append(
                SummaryPoint(
                    point_id=idx,
                    heading=f"Empirical Result {idx}: Metric & Performance Observation",
                    content=body,
                    citations=[
                        SummaryCitation(
                            citation_id=idx,
                            paper_id=paper.id,
                            paper_title=paper.title,
                            page_number=_page_of_quote(page_keys, chunk, quote),
                            section_title=sec_label,
                            quote=quote,
                        )
                    ],
                )
            )

    now = utcnow_iso()
    summary_data = {
        "run_id": run_id,
        "config_version": SUMMARY_CONFIG_VERSION,
        "chunk_ids": eligible_chunk_ids,
        "overview": overview,
        "points": [p.model_dump() for p in points],
    }

    # Save to database cache
    if cached:
        cached.overview = overview
        cached.summary_json = json.dumps(summary_data)
        cached.updated_at = now
    else:
        new_summary = PaperSummary(
            id=str(uuid.uuid4()),
            paper_id=paper.id,
            style=style,
            overview=overview,
            summary_json=json.dumps(summary_data),
            created_at=now,
            updated_at=now,
        )
        db.add(new_summary)
    try:
        db.commit()
    except IntegrityError:
        # Another request stored this summary first; replace its content with this equivalent result.
        db.rollback()
        _ensure_paper_access(db, paper_id, user_id)
        cached = db.scalar(cached_stmt)
        if cached is None:
            raise
        cached.overview = overview
        cached.summary_json = json.dumps(summary_data)
        cached.updated_at = now
        db.commit()

    return PaperSummaryResponse(
        paper_id=paper.id,
        paper_title=resolved_title,
        style=style,
        overview=overview,
        points=points,
        cached=False,
        generated_at=now,
    )


def compare_papers(
    db: Session, workspace_id: str, paper_a_id: str, paper_b_id: str, user_id: str
) -> ComparisonMatrixResponse:
    if paper_a_id == paper_b_id:
        raise AppException(
            code=ErrorCode.UNPROCESSABLE,
            message="Choose two different papers to compare.",
            status_code=422,
            details={"paper_id": paper_a_id},
        )
    _ensure_workspace_access(db, workspace_id, user_id)
    paper_a = _ensure_paper_access(db, paper_a_id, user_id)
    paper_b = _ensure_paper_access(db, paper_b_id, user_id)
    if paper_a.workspace_id != workspace_id or paper_b.workspace_id != workspace_id:
        raise HTTPException(status_code=400, detail="Both papers must belong to the requested workspace.")
    _ensure_paper_ready(paper_a)
    _ensure_paper_ready(paper_b)
    run_a = paper_a.published_run_id or paper_a.current_run_id or ""
    run_b = paper_b.published_run_id or paper_b.current_run_id or ""

    # Fetch chunks scoped to active run for both papers
    chunks_a = list(
        db.scalars(
            select(Chunk)
            .where(
                Chunk.paper_id == paper_a_id,
                Chunk.run_id == run_a,
                Chunk.is_deleted == 0,
                Chunk.is_excluded == 0,
            )
            .order_by(Chunk.chunk_index.asc())
        ).all()
    )
    chunks_b = list(
        db.scalars(
            select(Chunk)
            .where(
                Chunk.paper_id == paper_b_id,
                Chunk.run_id == run_b,
                Chunk.is_deleted == 0,
                Chunk.is_excluded == 0,
            )
            .order_by(Chunk.chunk_index.asc())
        ).all()
    )

    page_keys_a = _load_page_keys(db, paper_a.id, run_a)
    page_keys_b = _load_page_keys(db, paper_b.id, run_b)

    dimensions_meta = [
        ("objectives", "Research Objectives & Target Problem", ["abstract", "intro"]),
        ("methodology", "Algorithmic Methodology & Datasets", ["method", "model", "setup"]),
        ("findings", "Key Findings & Benchmark Results", ["result", "eval", "table"]),
        ("limitations", "Limitations, Complexity & Assumptions", ["discussion", "limit", "conclusion"]),
    ]

    stops = {
        "the", "and", "in", "of", "to", "a", "an", "is", "for", "with", "by", "on", "as", "at",
        "this", "that", "from", "are", "were", "was", "be", "been", "being", "have", "has", "had",
        "do", "does", "did", "can", "could", "will", "would", "should", "may", "might", "must",
        "not", "but", "or", "if", "then", "than", "so", "such", "each", "other", "same", "different",
        "similar", "which", "who", "whom", "whose", "where", "when", "while", "there", "their",
        "these", "those", "they", "them", "its", "our", "we", "you", "your", "into", "onto", "upon",
        "about", "above", "below", "through", "during", "before", "after", "since", "until",
        "without", "within", "because", "although", "though", "however", "therefore", "thus",
        "hence", "further", "furthermore", "moreover", "specifically", "respectively", "particularly",
        "especially", "generally", "usually", "often", "still", "even", "very", "just", "here",
        "both", "either", "neither", "first", "second", "third", "several", "various", "many", "some",
        "make", "makes", "made", "take", "takes", "taken", "give", "gives", "given", "find", "finds",
        "found", "need", "needs", "needed", "provide", "provides", "provided", "include", "includes",
        "including", "following", "code", "github", "https", "http", "available", "appendix", "work",
        "task", "tasks", "time", "times", "example", "examples", "number", "numbers",
        "text", "conclusion", "conclusions", "achieving", "achieve", "achieved", "firstly", "secondly",
        "thirdly", "finally", "generates", "generate", "generated", "generating",
        "type", "types", "case", "cases", "part", "parts", "step", "steps", "form", "forms",
    }

    def _extract_topical_terms(text: str, excluded: set[str]) -> set[str]:
        # Short words are noise unless they are acronyms (DPR) or alphanumeric names (BM25, T5).
        terms = {
            tok.lower()
            for tok in re.findall(r"[^\W_]+", text)
            if tok[0].isalpha() and len(tok) >= 2 and (len(tok) >= 4 or tok.isupper() or not tok.isalpha())
        }
        return terms - excluded

    objective_chunks_a = [c for c in chunks_a if any(k in c.section.lower() for k in ["abstract", "intro"])]
    objective_chunks_b = [c for c in chunks_b if any(k in c.section.lower() for k in ["abstract", "intro"])]
    objective_words_a = _extract_topical_terms(" ".join(c.text for c in objective_chunks_a), stops)
    objective_words_b = _extract_topical_terms(" ".join(c.text for c in objective_chunks_b), stops)
    objective_overlap = objective_words_a & objective_words_b

    generic_results_stops = {
        "results",
        "result",
        "report",
        "reports",
        "reported",
        "study",
        "studies",
        "paper",
        "papers",
        "table",
        "tables",
        "figure",
        "figures",
        "model",
        "models",
        "method",
        "methods",
        "data",
        "dataset",
        "datasets",
        "experiment",
        "experiments",
        "experimental",
        "evaluation",
        "evaluate",
        "evaluated",
        "performance",
        "proposed",
        "propose",
        "approach",
        "system",
        "systems",
        "using",
        "used",
        "based",
        "show",
        "shows",
        "shown",
        "demonstrate",
        "demonstrates",
        "demonstrated",
        "observe",
        "observed",
        "achieve",
        "achieves",
        "achieved",
        "value",
        "values",
        "score",
        "scores",
        "section",
        "compare",
        "compared",
        "comparison",
        "higher",
        "lower",
        "better",
        "outperforms",
        "baseline",
        "baselines",
        "our",
        "we",
        "their",
        "its",
        "strong",
        "significant",
        "significantly",
        "high",
        "low",
        "good",
        "best",
        "well",
        "large",
        "small",
        "new",
        "novel",
        "across",
        "between",
        "under",
        "over",
        "both",
        "more",
        "most",
        "than",
        "also",
        "only",
        "however",
        "while",
    }
    overlap_stops = stops | generic_results_stops

    dimension_cells: list[ComparisonDimensionCell] = []

    for dim_id, dim_name, keywords in dimensions_meta:
        dimension_chunks_a = [c for c in chunks_a if any(k in c.section.lower() for k in keywords)]
        dimension_chunks_b = [c for c in chunks_b if any(k in c.section.lower() for k in keywords)]
        rel_a = dimension_chunks_a or chunks_a[:2]
        rel_b = dimension_chunks_b or chunks_b[:2]

        chunk_a = rel_a[0] if rel_a else None
        chunk_b = rel_b[0] if rel_b else None
        best_overlap: set[str] = set()
        if dimension_chunks_a and dimension_chunks_b:
            best_score = -1
            for ca in dimension_chunks_a:
                wa = _extract_topical_terms(ca.text, overlap_stops)
                for cb in dimension_chunks_b:
                    wb = _extract_topical_terms(cb.text, overlap_stops)
                    ov = wa & wb
                    if len(ov) > best_score:
                        best_score = len(ov)
                        chunk_a = ca
                        chunk_b = cb
                        best_overlap = ov

        claim_a = (chunk_a.text[:160].strip() + "...") if chunk_a else "No recorded data"
        claim_b = (chunk_b.text[:160].strip() + "...") if chunk_b else "No recorded data"

        cites_a = (
            [
                SummaryCitation(
                    citation_id=1,
                    paper_id=paper_a.id,
                    paper_title=paper_a.title,
                    page_number=_page_of_quote(page_keys_a, chunk_a, chunk_a.text[:80]),
                    section_title=chunk_a.section.replace("_", " ").capitalize(),
                    quote=chunk_a.text[:80].strip(),
                )
            ]
            if chunk_a
            else []
        )

        cites_b = (
            [
                SummaryCitation(
                    citation_id=2,
                    paper_id=paper_b.id,
                    paper_title=paper_b.title,
                    page_number=_page_of_quote(page_keys_b, chunk_b, chunk_b.text[:80]),
                    section_title=chunk_b.section.replace("_", " ").capitalize(),
                    quote=chunk_b.text[:80].strip(),
                )
            ]
            if chunk_b
            else []
        )

        # Determine comparability from matching dimension evidence, not fallback excerpts.
        if not dimension_chunks_a or not dimension_chunks_b:
            missing_papers = []
            if not dimension_chunks_a:
                missing_papers.append("Paper A")
            if not dimension_chunks_b:
                missing_papers.append("Paper B")
            status = "non_comparable"
            notes = (
                f"No meaningful topical or methodological overlap can be established because "
                f"{dim_name.lower()} evidence is missing for {' and '.join(missing_papers)}; "
                "the available excerpt cannot establish a direct comparison."
            )
        elif chunk_a and chunk_b:
            content_overlap = best_overlap
            if len(content_overlap) >= 3:
                status = "comparable"
                notes = f"Both studies examine relevant paradigms; shared topical terms: {', '.join(sorted(content_overlap)[:3])}."
            elif len(content_overlap) > 0:
                status = "partially_comparable"
                notes = f"Limited topical overlap between '{paper_a.title}' and '{paper_b.title}'; shared terms: {', '.join(sorted(content_overlap)[:3])}."
            elif len(objective_overlap) >= 3:
                status = "non_comparable"
                notes = (
                    "A shared research objective is established, but these dimension excerpts have no direct "
                    "topical overlap."
                )
            elif objective_overlap:
                status = "non_comparable"
                notes = (
                    f"Limited objective overlap ({', '.join(sorted(objective_overlap)[:3])}); "
                    "these dimension excerpts show no direct topical overlap."
                )
            else:
                status = "non_comparable"
                notes = (
                    f"No meaningful topical or methodological overlap detected; the excerpts indicate different "
                    f"research domains between '{paper_a.title}' and '{paper_b.title}'."
                )
        else:
            status = "non_comparable"
            notes = "Insufficient extracted evidence in one of the documents to establish a verifiable empirical comparison."

        dimension_cells.append(
            ComparisonDimensionCell(
                dimension_id=dim_id,
                dimension_name=dim_name,
                paper_a_claim=claim_a,
                paper_b_claim=claim_b,
                paper_a_citations=cites_a,
                paper_b_citations=cites_b,
                comparable_status=status,
                synthesis_notes=notes,
            )
        )

    status_counts = {
        status: sum(1 for cell in dimension_cells if cell.comparable_status == status)
        for status in ("comparable", "partially_comparable", "non_comparable")
    }
    overall_synthesis = (
        "Dimension-level evidence: "
        f"{status_counts['comparable']} comparable, "
        f"{status_counts['partially_comparable']} partially comparable, and "
        f"{status_counts['non_comparable']} non-comparable dimensions."
    )
    if status_counts["comparable"] == 0 and status_counts["partially_comparable"] == 0:
        dimension_summary = "Non-comparable across all dimensions based on dimension-specific evidence."
    elif status_counts["non_comparable"] == 0 and status_counts["partially_comparable"] == 0:
        dimension_summary = "Direct comparison is supported across all dimensions."
    else:
        dimension_summary = "Comparability varies by dimension-specific evidence."
    if not objective_chunks_a or not objective_chunks_b:
        missing_obj = []
        if not objective_chunks_a:
            missing_obj.append("Paper A")
        if not objective_chunks_b:
            missing_obj.append("Paper B")
        objective_summary = f"Objective overlap: evidence is missing from {' and '.join(missing_obj)}."
    elif len(objective_overlap) >= 3:
        objective_summary = (
            "Objective overlap: shared research-objective terms were found; "
            "this does not change the dimension-specific statuses."
        )
    elif objective_overlap:
        objective_summary = (
            f"Objective overlap: limited shared terms ({', '.join(sorted(objective_overlap)[:3])}); "
            "this does not change the dimension-specific statuses."
        )
    else:
        objective_summary = (
            "Objective overlap: no shared terms were found; dimension-specific statuses are reported separately."
        )
    comparability_summary = f"{dimension_summary} {objective_summary}"

    return ComparisonMatrixResponse(
        workspace_id=workspace_id,
        paper_a_id=paper_a.id,
        paper_a_title=paper_a.title or paper_a.original_filename or "Paper A",
        paper_b_id=paper_b.id,
        paper_b_title=paper_b.title or paper_b.original_filename or "Paper B",
        dimensions=dimension_cells,
        overall_synthesis=overall_synthesis,
        comparability_summary=comparability_summary,
    )


def _quote_around(text: str, start: int, end: int) -> str:
    """Return the sentence containing text[start:end], cut to whole words when it is very long."""
    breaks = [m.end() for m in _SENTENCE_BREAK.finditer(text)]
    left = max([0, *(b for b in breaks if b <= start)])
    right = min([len(text), *(b for b in breaks if b >= end)])
    if start - left > 120:
        left = text.rfind(" ", left, start - 100) + 1 or start
    if right - end > 120:
        cut = text.find(" ", end + 100, right)
        right = cut if cut != -1 else right
    return re.sub(r"\s+", " ", text[left:right]).strip()


# Rows of the paper's own model read from each table, and from all tables together
TABLE_ROWS_PER_TABLE = 2
TABLE_RECORDS = 8


def _table_experiments(
    db: Session, paper: Paper, run_id: str, chunks: list[Chunk], first_citation: int
) -> list[ExperimentRecord]:
    """Results of the paper's own model in its tables, such as "Transformer (big)" in Table 2."""
    from backend.app.services.table_results import is_own_row, own_model_names, tables_on_page

    abstract = next((c.text for c in chunks if "abstract" in c.section.lower()), "")
    names = own_model_names(paper.title or "", abstract)
    pages = db.execute(
        select(Page.page_number, Page.blocks_json)
        .where(Page.paper_id == paper.id, Page.run_id == run_id, Page.blocks_json.is_not(None))
        .order_by(Page.page_number)
    ).all()
    records: list[ExperimentRecord] = []
    for page_number, blocks_json in pages:
        try:
            blocks = json.loads(blocks_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(blocks, list) or not any(isinstance(b, dict) and b.get("words") for b in blocks):
            continue
        for table in tables_on_page(page_number, [b for b in blocks if isinstance(b, dict)]):
            # Papers list their best setting last
            own_rows = [row for row in table.rows if is_own_row(row, names)][-TABLE_ROWS_PER_TABLE:]
            for row_index, row in enumerate(own_rows, start=1):
                if len(records) >= TABLE_RECORDS:
                    return records
                records.append(
                    ExperimentRecord(
                        experiment_id=f"exp-{paper.id[:8]}-t{table.number}-{row_index}",
                        paper_id=paper.id,
                        task="Empirical Evaluation & Performance",
                        method=f"{row.label} (Table {table.number})",
                        metrics=[
                            ExperimentMetric(
                                metric_name=column,
                                value=value.rstrip("%"),
                                unit="%" if value.endswith("%") else None,
                                raw_excerpt=row.text,
                            )
                            for column, value in row.values.items()
                        ],
                        limitations="No explicit limitations documented in excerpt.",
                        provenance=SummaryCitation(
                            citation_id=first_citation + len(records),
                            paper_id=paper.id,
                            paper_title=paper.title,
                            page_number=page_number,
                            section_title=f"Table {table.number}",
                            quote=row.text,
                        ),
                    )
                )
    return records


def extract_experiments(db: Session, paper_id: str, user_id: str) -> ExperimentExtractResponse:
    paper = _ensure_paper_access(db, paper_id, user_id)
    _ensure_paper_ready(paper)
    run_id = paper.published_run_id or paper.current_run_id or ""

    chunk_stmt = (
        select(Chunk)
        .where(
            Chunk.paper_id == paper_id,
            Chunk.run_id == run_id,
            Chunk.is_deleted == 0,
            Chunk.is_excluded == 0,
        )
        .order_by(Chunk.chunk_index.asc())
    )
    chunks = list(db.scalars(chunk_stmt).all())
    page_keys = _load_page_keys(db, paper.id, run_id)

    # Look for experimental/results chunks. The abstract comes first: it states the headline results.
    exp_chunks = [c for c in chunks if "abstract" in c.section.lower()] + [
        c
        for c in chunks
        if any(k in c.section.lower() for k in ["experiment", "result", "eval", "benchmark", "setup", "method"])
    ]
    # Passages overlap, so one sentence can appear in two of them: report each value once per page
    seen_results: set[tuple[str, str, int]] = set()

    records: list[ExperimentRecord] = []

    # Regex patterns for genuine quantitative metrics (avoid equation numerators like 'F1 = 1 / |Q|')
    metric_pat = re.compile(
        r"\b(accuracy|precision|recall|f1(?:-score)?|bleu|rouge|glue|loss|perplexity|error rate|auc|roc-auc|map|mrr|latency|throughput|ndcg)(?:\s+(?:score|rate))?(?:[:=\s]+|(?:(?:\s+(?:is|was|of|to|reached|attained|yields|yielded|measures|measured))\s+))((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*(samples/s|%|ms|s|points)?(?!\w|,\d|\.\d)",
        re.IGNORECASE,
    )

    # The value first, as in "achieves 28.4 BLEU"
    value_first_pat = re.compile(
        # A sign or range dash before the number makes it a change ("+1.5 F1", "0.1-0.4 F1")
        r"(?<![\w.+\-–−])((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)\s*(%)?\s+(bleu|f1|accuracy|rouge(?:-[12l])?)\b",
        re.IGNORECASE,
    )
    # "improves by over 2 BLEU" states a gain, and "WSJ 23 F1" or "Section 23 F1" is a label, not a result
    gain_before = re.compile(
        r"(?:\bby\s+(?:over\s+|more\s+than\s+|about\s+|around\s+|up\s+to\s+|nearly\s+|almost\s+)?"
        r"|\b(?:[A-Z]{2,}|Section|Table|Figure)\s+)$"
    )
    # "0.9 BLEU worse than" compares two settings
    change_after = re.compile(r"^\s*(?:worse|better|higher|lower|less|more|behind|ahead|below|above|short|gain|drop|improvement|increase|decrease)\b", re.IGNORECASE)

    for idx, c in enumerate(exp_chunks, start=1):
        if len(records) >= 4:
            break
        # A record carries one page reference, so metrics on different pages become separate records.
        metrics_by_page: dict[int, tuple[list[ExperimentMetric], list[str]]] = {}
        accepted_count = 0
        found = [(m.start(), m.end(), m.group(1), m.group(2), m.group(3), m) for m in metric_pat.finditer(c.text)]
        taken = [(start, end) for start, end, *_ in found]
        for m in value_first_pat.finditer(c.text):
            if gain_before.search(c.text[max(0, m.start() - 30) : m.start()]) or change_after.match(
                c.text[m.end() : m.end() + 20]
            ):
                continue
            if any(start < m.end() and m.start() < end for start, end in taken):
                continue
            found.append((m.start(), m.end(), m.group(3), m.group(1), m.group(2), m))
        for _start, _end, name_text, value_text, unit_text, match in sorted(found, key=lambda f: f[0]):
            trailing = c.text[match.end() : match.end() + 28]
            # Skip equation definitions, e.g. "F1 = 1 / |Q|" or "F1 = 2 * P * R", even when broken across PDF
            # lines. An error margin ("91.2 ± 0.3") or a second value ("0.91/0.89") is a real result.
            if (
                "=" in match.group(0)
                and not unit_text
                and re.match(r"\s*(?:\|[A-Za-z]+\||[∑∏]|[*×·/]\s*[|(A-Za-z]|X\s+[a-z]\s*=)", trailing)
            ):
                continue
            m_name = name_text.strip()
            val = value_text.replace(",", "").strip()
            unit = unit_text
            quote = _quote_around(c.text, match.start(), match.end())
            quote_page = _page_of_quote(page_keys, c, quote)
            result_key = (m_name.lower(), val, quote_page)
            if result_key in seen_results:
                continue
            seen_results.add(result_key)
            page_metrics, page_quotes = metrics_by_page.setdefault(quote_page, ([], []))
            if quote not in page_quotes:
                page_quotes.append(quote)
            page_metrics.append(
                ExperimentMetric(
                    metric_name=m_name.upper()
                    if m_name.lower() in ["bleu", "rouge", "glue", "auc", "mrr", "ndcg", "f1"]
                    else m_name.capitalize(),
                    value=val,
                    unit=unit,
                    raw_excerpt=match.group(0),
                )
            )
            accepted_count += 1
            if accepted_count >= 5:
                break

        # Only register an experiment record when real quantitative metrics were detected
        for page, (found_metrics, evidence_quotes) in sorted(metrics_by_page.items()):
            if len(records) >= 4:
                break
            # Extract actual conditions if stated in the text
            conditions: dict[str, str] = {}
            for cond_label, pattern in [
                ("Batch Size", r"\bbatch\s*size[:=\s]+(\d+)\b"),
                ("Learning Rate", r"\blearning\s*rate[:=\s]+([0-9.e-]+)\b"),
                ("Epochs", r"\bepochs?[:=\s]+(\d+)\b"),
                ("Optimizer", r"\boptimizer(?:\s+(?:is|was)\s+|[:=\s]+)([A-Za-z0-9_-]+)\b"),
            ]:
                match_cond = re.search(pattern, c.text, re.IGNORECASE)
                if match_cond:
                    conditions[cond_label] = match_cond.group(1)

            # Check if limitation is mentioned in text
            lim_match = re.search(
                r"\b(limitation|caveat|constraint|restricted to|bottleneck|weakness)\b[^.!?]*[.!?]",
                c.text,
                re.IGNORECASE,
            )
            limitation_text = (
                lim_match.group(0).strip() if lim_match else "No explicit limitations documented in excerpt."
            )

            records.append(
                ExperimentRecord(
                    experiment_id=f"exp-{paper_id[:8]}-{idx}" + (f"-p{page}" if len(metrics_by_page) > 1 else ""),
                    paper_id=paper_id,
                    task="Empirical Evaluation & Performance",
                    method=c.section.replace("_", " ").capitalize(),
                    conditions=conditions,
                    metrics=found_metrics,
                    limitations=limitation_text,
                    provenance=SummaryCitation(
                        citation_id=idx,
                        paper_id=paper.id,
                        paper_title=paper.title,
                        page_number=page,
                        section_title=c.section.replace("_", " ").capitalize(),
                        quote=" … ".join(evidence_quotes),
                    ),
                )
            )

    records.extend(_table_experiments(db, paper, run_id, chunks, first_citation=len(records) + 1))
    status = "experiments_extracted" if records else "no_experiments_detected"

    return ExperimentExtractResponse(
        paper_id=paper.id,
        paper_title=paper.title or paper.original_filename or "Paper",
        status=status,
        experiments=records,
    )


def generate_docx_report(
    db: Session,
    workspace_id: str,
    title: str,
    paper_ids: list[str],
    summary_style: SummaryStyle,
    include_comparison: bool,
    include_experiments: bool,
    user_id: str,
    data_dir: Path | None = None,
) -> ReportStatusResponse:
    workspace = _ensure_workspace_access(db, workspace_id, user_id)
    for paper_id in paper_ids:
        paper = _ensure_paper_access(db, paper_id, user_id)
        if paper.workspace_id != workspace_id:
            raise HTTPException(
                status_code=400,
                detail="Every report paper must belong to the requested workspace.",
            )
        _ensure_paper_ready(paper)
    reports_dir = _get_reports_dir(data_dir)

    safe_title = _xml_safe_text(title or "").strip() or "Research Intelligence Synthesis Report"
    report_id = str(uuid.uuid4())
    now = utcnow_iso()

    # Generate document
    doc = Document()

    # Title & Subtitle
    h_title = doc.add_heading(safe_title, level=0)
    h_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_sub = doc.add_paragraph(
        f"Generated by ResearchMind AI | Workspace: {_xml_safe_text(workspace.name)} | Date: {now[:10]}"
    )
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph()

    # 1. Executive Summary
    doc.add_heading("1. Executive Summary", level=1)
    doc.add_paragraph(
        "This research report compiles multi-document findings, methodology comparisons, and verified experimental metrics with strict page-level source provenance."
    )

    all_citations: list[SummaryCitation] = []
    cite_counter = 1

    for pid in paper_ids:
        try:
            summary = _xml_safe(generate_paper_summary(db, pid, summary_style, user_id))
            doc.add_heading(f"Paper: {summary.paper_title}", level=2)
            overview_citation = next(
                (citation for point in summary.points for citation in point.citations if citation.quote),
                None,
            )
            if overview_citation:
                overview_ref = overview_citation.model_copy(deep=True)
                overview_ref.citation_id = cite_counter
                cite_counter += 1
                all_citations.append(overview_ref)
                doc.add_paragraph(f"{overview_ref.quote} [{overview_ref.citation_id}]")
            else:
                doc.add_paragraph("No cited source excerpt was available for the overview.")
            for pt in summary.points:
                p = doc.add_paragraph(style="List Bullet")
                p.add_run(f"{pt.heading}: ").bold = True
                p.add_run(pt.content)
                for c in pt.citations:
                    c.citation_id = cite_counter
                    cite_counter += 1
                    all_citations.append(c)
                    p.add_run(f" [{c.citation_id}]").italic = True
        except Exception:
            db.rollback()
            logger.exception("Report summary failed for paper %s", pid)
            doc.add_paragraph("The summary of one selected paper could not be generated and is missing here.")

    # 2. Cross-Paper Comparison Matrix
    if include_comparison and len(paper_ids) >= 2:
        doc.add_heading("2. Cross-Paper Comparison Matrix", level=1)
        try:
            matrix = _xml_safe(compare_papers(db, workspace_id, paper_ids[0], paper_ids[1], user_id))
            doc.add_paragraph(matrix.overall_synthesis)
            if len(paper_ids) > 2:
                doc.add_paragraph(
                    f"This matrix compares only the first two of {len(paper_ids)} selected papers: "
                    f"{matrix.paper_a_title} and {matrix.paper_b_title}."
                )

            table = doc.add_table(rows=1, cols=4)
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.style = "Table Grid"
            hdr_cells = table.rows[0].cells
            hdr_cells[0].text = "Dimension"
            hdr_cells[1].text = f"Paper A: {(matrix.paper_a_title or 'Paper A')[:30]}"
            hdr_cells[2].text = f"Paper B: {(matrix.paper_b_title or 'Paper B')[:30]}"
            hdr_cells[3].text = "Synthesis & Status"

            for cell in hdr_cells:
                for p in cell.paragraphs:
                    for run in p.runs:
                        run.bold = True

            for dim in matrix.dimensions:
                row_cells = table.add_row().cells
                row_cells[0].text = dim.dimension_name
                row_cells[1].text = dim.paper_a_claim
                row_cells[2].text = dim.paper_b_claim
                row_cells[3].text = f"[{dim.comparable_status.upper()}] {dim.synthesis_notes}"

            doc.add_paragraph()
        except Exception as cmp_err:
            db.rollback()
            logger.error("Report comparison matrix generation failed: %s", cmp_err, exc_info=True)
            doc.add_paragraph("Comparison matrix is unavailable for the selected documents.")

    # 3. Verified Experimental Findings
    if include_experiments:
        doc.add_heading("3. Verified Experimental Intelligence", level=1)
        doc.add_paragraph(
            "Extracted experimental benchmarks, measured hyperparameters, and quantitative results verified against source passages."
        )

        exp_table = doc.add_table(rows=1, cols=5)
        exp_table.alignment = WD_TABLE_ALIGNMENT.CENTER
        exp_table.style = "Table Grid"
        e_hdr = exp_table.rows[0].cells
        e_hdr[0].text = "Paper Title"
        e_hdr[1].text = "Task & Section"
        e_hdr[2].text = "Experiment Conditions"
        e_hdr[3].text = "Measured Metrics"
        e_hdr[4].text = "Provenance"

        for cell in e_hdr:
            for p in cell.paragraphs:
                for run in p.runs:
                    run.bold = True

        for pid in paper_ids:
            try:
                exp_res = _xml_safe(extract_experiments(db, pid, user_id))
                for rec in exp_res.experiments:
                    r_cells = exp_table.add_row().cells
                    r_cells[0].text = (exp_res.paper_title or "Paper")[:30]
                    r_cells[1].text = f"{rec.task}\n({rec.method})"
                    conds_str = ", ".join(f"{k}: {v}" for k, v in rec.conditions.items())
                    r_cells[2].text = conds_str
                    metrics_str = "\n".join(f"{m.metric_name}: {m.value} {m.unit or ''}" for m in rec.metrics)
                    r_cells[3].text = metrics_str
                    if rec.provenance:
                        rec.provenance.citation_id = cite_counter
                        cite_counter += 1
                        all_citations.append(rec.provenance)
                        r_cells[4].text = f"p. {rec.provenance.page_number} [{rec.provenance.citation_id}]"
                    else:
                        r_cells[4].text = "Unlinked"
            except Exception:
                db.rollback()
                logger.exception("Report experiment extraction failed for paper %s", pid)
                doc.add_paragraph("The experiments of one selected paper could not be extracted and are missing here.")

        doc.add_paragraph()

    # 4. Citation Appendix
    doc.add_heading("4. Citation Index & Provenance Appendix", level=1)
    if all_citations:
        for c in all_citations:
            p = doc.add_paragraph()
            p.add_run(f"[{c.citation_id}] ").bold = True
            p.add_run(f"{c.paper_title or 'Paper'}, Section: {c.section_title or 'Unknown'}, Page {c.page_number}.\n")
            p.add_run(f'"{c.quote or ""}"').italic = True
    else:
        doc.add_paragraph("No citations required for the selected scope.")

    # Save DOCX
    out_path = reports_dir / f"{report_id}.docx"
    doc.save(str(out_path))

    try:
        file_size = out_path.stat().st_size
        db.add(
            Report(
                id=report_id,
                workspace_id=workspace_id,
                title=safe_title,
                summary_style=summary_style,
                paper_ids_json=json.dumps(paper_ids),
                status="completed",
                storage_path=str(out_path),
                file_size_bytes=file_size,
                created_at=now,
                completed_at=utcnow_iso(),
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        out_path.unlink(missing_ok=True)
        raise

    return ReportStatusResponse(
        report_id=report_id,
        workspace_id=workspace_id,
        title=safe_title,
        summary_style=summary_style,
        status="completed",
        file_size_bytes=file_size,
        created_at=now,
        download_url=f"/api/reports/{report_id}/download",
    )


def download_docx_report(db: Session, report_id: str, user_id: str, data_dir: Path | None = None) -> FileResponse:
    stmt = (
        select(Report)
        .join(Workspace, Report.workspace_id == Workspace.id)
        .where(Report.id == report_id, Workspace.user_id == user_id)
    )
    report = db.scalar(stmt)
    if not report or not report.storage_path:
        raise HTTPException(status_code=404, detail="Report not found")

    file_path = Path(report.storage_path).resolve()
    reports_dir = _get_reports_dir(data_dir)

    # Security check: ensure path is strictly within reports_dir
    try:
        file_path.relative_to(reports_dir)
    except ValueError:
        raise HTTPException(status_code=403, detail="Access denied: path traversal detected") from None

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Report file not found on disk")

    clean_title = re.sub(r"[^\w\s-]", "", report.title or "report").strip().replace(" ", "_")
    safe_filename = (clean_title or "report") + ".docx"

    return FileResponse(
        path=str(file_path),
        filename=safe_filename,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


def get_model_lab_reports() -> ModelLabReportsResponse:
    readiness = None
    baselines = None
    distilbert = None
    test_eval = None

    def _read_json(filename: str) -> dict | None:
        p = DOCS_DIR / filename
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                logger.exception("Model Lab report %s could not be read", filename)
                return None
        return None

    readiness = _read_json("scicite_readiness_report.json")
    baselines = _read_json("scicite_baselines_report.json")
    distilbert = _read_json("scicite_distilbert_trial_report.json")
    test_eval = _read_json("scicite_test_evaluation_report.json")

    return ModelLabReportsResponse(
        readiness=readiness,
        baselines=baselines,
        distilbert_trial=distilbert,
        test_evaluation=test_eval,
    )
