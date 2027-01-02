"""ResearchMind AI — PDF Extraction and Quality Analysis Service (Phase 3).

Uses PyMuPDF (fitz) to extract text, bounding boxes, dimensions, rotation,
and metadata provenance while evaluating page and document quality heuristics.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)


class ExtractionError(Exception):
    """Base exception for extraction failures."""

    pass


class UnsupportedTextError(ExtractionError):
    """Raised when a document contains no extractable text (e.g. image-only / scan)."""

    pass


class ProvenanceInfo(dict):
    """Structured metadata provenance supporting evidence fields while comparing with source strings."""

    def __init__(self, source: str, **kwargs):
        super().__init__(source=source, **kwargs)

    @property
    def source(self) -> str:
        return self.get("source", "")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.get("source") == other
        return super().__eq__(other)


@dataclass
class ExtractedBlock:
    id: str
    bbox: list[float]  # [x0, y0, x1, y1] in PDF points (72 DPI, top-left origin)
    text: str
    text_hash: str
    # [x0, y0, x1, y1, word] for blocks of short lines, such as table cells: tables are read from word positions
    words: list[list] = field(default_factory=list)


# A block whose lines average this many characters or fewer may be part of a table
TABLE_LINE_LENGTH = 30


@dataclass
class ExtractedPage:
    page_number: int  # 1-based
    char_count: int
    width: float
    height: float
    rotation: int
    extraction_status: str  # 'ok', 'partial', 'failed'
    flags: list[str] = field(default_factory=list)
    raw_text: str = ""
    blocks: list[ExtractedBlock] = field(default_factory=list)


@dataclass
class ExtractedMetadata:
    title: str | None = None
    authors: list[str] = field(default_factory=list)
    publication_year: int | None = None
    keywords: list[str] = field(default_factory=list)
    sources: dict[str, Any] = field(default_factory=dict)  # field -> ProvenanceInfo or dict

    def get_source(self, field_name: str) -> str | None:
        val = self.sources.get(field_name)
        if isinstance(val, dict):
            return val.get("source")
        if isinstance(val, str):
            return val
        return None


@dataclass
class DocumentQualitySummary:
    readable_pages: int = 0
    flagged_pages: int = 0
    possible_scan_pages: list[int] = field(default_factory=list)
    table_unreliable_pages: list[int] = field(default_factory=list)
    equations_missing_pages: list[int] = field(default_factory=list)
    total_chars: int = 0
    all_image_document: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "readable_pages": self.readable_pages,
            "flagged_pages": self.flagged_pages,
            "possible_scan_pages": self.possible_scan_pages,
            "table_unreliable_pages": self.table_unreliable_pages,
            "equations_missing_pages": self.equations_missing_pages,
            "total_chars": self.total_chars,
            "all_image_document": self.all_image_document,
        }


@dataclass
class ExtractionResult:
    pages: list[ExtractedPage]
    metadata: ExtractedMetadata
    quality: DocumentQualitySummary
    page_count: int
    versions: dict[str, str]


# Regex patterns for quality heuristics
EQUATION_PATTERN = re.compile(
    r"(\\(?:sum|int|prod|frac|sqrt|partial|alpha|beta|gamma|theta|lambda|sigma|omega|Delta|Sigma|Omega)\b|"
    r"[∑∫∏√±≤≥≠≈∈∉⊂⊆αβγθλμσωΔΣΩ]|\(cid:\d+\)|\b[a-zA-Z]_[a-zA-Z0-9]\b|\b[a-zA-Z]\^[0-9]\b)",
    re.UNICODE,
)
TABLE_PATTERN = re.compile(
    r"(\t| {4,}\d+ {4,}|\bTable \d+[:\.]|\bTABLE [IVXLCDM]+[:\.]|\|.+\|)",
    re.IGNORECASE,
)
YEAR_PATTERN = re.compile(r"\b(19\d{2}|20\d{2})\b")
# A venue footer such as "(NIPS 2017)" or "Proceedings of NAACL-HLT 2019" names the publication year
VENUE_YEAR_PATTERN = re.compile(
    r"\b(?:NIPS|NeurIPS|ICML|ICLR|ACL|NAACL(?:-HLT)?|EMNLP|COLING|CVPR|ICCV|ECCV|AAAI|IJCAI|KDD|SIGIR|WWW|"
    r"Conference|Proceedings|Workshop|Symposium)\b[^()\n]{0,80}?\b((?:19|20)\d{2})\b"
)
# arXiv identifiers since 2007 start with the year and month of first submission: 1810.04805 is October 2018
ARXIV_ID_PATTERN = re.compile(r"\barXiv:\s?(\d{2})(0[1-9]|1[0-2])\.\d{4,5}")


def extract_pdf(pdf_path: Path | str) -> ExtractionResult:
    """Extract pages, blocks, metadata provenance, and quality indicators from a PDF file.

    Raises:
        ExtractionError: If PDF cannot be opened or is corrupted.
        UnsupportedTextError: If PDF contains no selectable text across all pages.
    """
    path_obj = Path(pdf_path)
    if not path_obj.exists():
        raise ExtractionError(f"PDF file does not exist at {path_obj}")

    doc: fitz.Document | None = None
    try:
        doc = fitz.open(str(path_obj))
    except Exception as exc:
        raise ExtractionError(f"Failed to open PDF with PyMuPDF: {exc}") from exc

    try:
        if doc.is_encrypted:
            raise ExtractionError("PDF is encrypted and cannot be processed.")

        page_count = doc.page_count
        if page_count <= 0:
            raise ExtractionError("PDF has no pages.")

        extracted_pages: list[ExtractedPage] = []
        possible_scan_pages: list[int] = []
        table_unreliable_pages: list[int] = []
        equations_missing_pages: list[int] = []
        total_chars = 0
        readable_pages = 0

        first_page_text = ""
        title_candidate: tuple[str, str] | None = None

        for page_idx in range(page_count):
            page_num = page_idx + 1  # 1-based
            page = doc[page_idx]

            rect = page.rect
            width = round(float(rect.width), 2)
            height = round(float(rect.height), 2)
            rotation = int(page.rotation)

            raw_text = page.get_text("text") or ""
            char_count = len(raw_text.strip())
            total_chars += char_count

            if page_idx == 0:
                first_page_text = raw_text
                title_candidate = _find_prominent_title(page)

            # Extract text blocks
            # page.get_text("blocks") returns (x0, y0, x1, y1, text, block_no, block_type)
            # block_type == 0 indicates text; 1 indicates image
            blocks_raw = page.get_text("blocks")
            extracted_blocks: list[ExtractedBlock] = []
            words_by_block: dict[int, list[list]] = {}
            for word in page.get_text("words"):
                word_rect = fitz.Rect(word[:4]) * page.rotation_matrix if rotation != 0 else fitz.Rect(word[:4])
                word_rect.normalize()
                words_by_block.setdefault(word[5], []).append(
                    [round(word_rect.x0, 1), round(word_rect.y0, 1), round(word_rect.x1, 1), round(word_rect.y1, 1), word[4]]
                )

            for b_idx, block_tuple in enumerate(blocks_raw):
                b_type = block_tuple[6]
                if b_type != 0:
                    continue
                b_text = block_tuple[4].strip()
                if not b_text:
                    continue

                raw_rect = fitz.Rect(block_tuple[:4])
                if rotation != 0:
                    vis_rect = raw_rect * page.rotation_matrix
                else:
                    vis_rect = raw_rect
                vis_rect.normalize()
                bbox = [
                    round(max(0.0, min(width, float(vis_rect.x0))), 2),
                    round(max(0.0, min(height, float(vis_rect.y0))), 2),
                    round(max(0.0, min(width, float(vis_rect.x1))), 2),
                    round(max(0.0, min(height, float(vis_rect.y1))), 2),
                ]
                text_hash = hashlib.sha256(b_text.encode("utf-8")).hexdigest()[:16]
                block_id = f"p{page_num}_b{b_idx}"
                block_lines = b_text.split("\n")
                short_lines = sum(len(line) for line in block_lines) / len(block_lines) <= TABLE_LINE_LENGTH

                extracted_blocks.append(
                    ExtractedBlock(
                        id=block_id,
                        bbox=bbox,
                        text=b_text,
                        text_hash=text_hash,
                        words=words_by_block.get(block_tuple[5], []) if short_lines else [],
                    )
                )

            # Evaluate Page Flags
            flags: list[str] = []

            # 1. Possible Scan: very low characters but contains image or non-empty page
            images = page.get_images()
            if char_count < 50 and len(images) > 0:
                flags.append("possible_scan")
                possible_scan_pages.append(page_num)
            elif char_count == 0:
                flags.append("possible_scan")
                possible_scan_pages.append(page_num)

            # 2. Table Unreliable: irregular spacing, tabs, or table structure
            if TABLE_PATTERN.search(raw_text):
                flags.append("table_unreliable")
                table_unreliable_pages.append(page_num)

            # 3. Equations May Be Missing: LaTeX / unicode math symbols / cid fonts
            if EQUATION_PATTERN.search(raw_text):
                flags.append("equations_may_be_missing")
                equations_missing_pages.append(page_num)

            # Determine extraction status for this page
            if char_count > 0:
                readable_pages += 1
                extraction_status = "partial" if flags else "ok"
            else:
                extraction_status = "failed"

            extracted_pages.append(
                ExtractedPage(
                    page_number=page_num,
                    char_count=char_count,
                    width=width,
                    height=height,
                    rotation=rotation,
                    extraction_status=extraction_status,
                    flags=flags,
                    raw_text=raw_text,
                    blocks=extracted_blocks,
                )
            )

        all_image_document = total_chars == 0 or readable_pages == 0

        # Construct Quality Summary
        flagged_count = len(set(possible_scan_pages + table_unreliable_pages + equations_missing_pages))
        quality_summary = DocumentQualitySummary(
            readable_pages=readable_pages,
            flagged_pages=flagged_count,
            possible_scan_pages=sorted(set(possible_scan_pages)),
            table_unreliable_pages=sorted(set(table_unreliable_pages)),
            equations_missing_pages=sorted(set(equations_missing_pages)),
            total_chars=total_chars,
            all_image_document=all_image_document,
        )

        # Enforce all-image / unsupported text outcome
        if all_image_document:
            raise UnsupportedTextError(
                "UNSUPPORTED_TEXT_NO_SELECTABLE_TEXT: Document contains no selectable text (scanned or image-only PDF without OCR). OCR is not supported in Phase 3."
            )

        # Extract metadata with provenance
        doc_meta = doc.metadata or {}
        extracted_metadata = _extract_metadata_with_provenance(
            doc_meta, first_page_text, extracted_pages, title_candidate
        )

        version_str = getattr(fitz, "VersionBind", getattr(fitz, "__version__", "1.24.x"))

        return ExtractionResult(
            pages=extracted_pages,
            metadata=extracted_metadata,
            quality=quality_summary,
            page_count=page_count,
            versions={
                "extractor": f"pymupdf {version_str}",
                "pipeline": "0.1.0-phase3",
            },
        )

    finally:
        if doc is not None:
            doc.close()


def _find_prominent_title(page: fitz.Page) -> tuple[str, str] | None:
    """Return (title, block id) for the largest text in the top half of the page.

    Journal headers and permission notices often come before the title. None means that
    no text stands out from the body text.
    """
    lines: list[tuple[int, float, str, float]] = []  # block number, font size, text, bottom edge
    chars_by_size: Counter[float] = Counter()
    # Same block numbering as get_text("blocks"), with ligatures spelled out
    flags = fitz.TEXTFLAGS_BLOCKS & ~fitz.TEXT_PRESERVE_LIGATURES
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            text = " ".join("".join(span["text"] for span in line["spans"]).split())
            # Sideways text is a margin stamp such as arXiv's; a lone letter is a drop capital
            if line["dir"][0] < 0.99 or len(text) < 2:
                continue
            size = round(max(line["spans"], key=lambda span: len(span["text"].strip()))["size"], 1)
            chars_by_size[size] += len(text)
            lines.append((block["number"], size, text, line["bbox"][3]))

    upper = [line for line in lines if line[3] <= page.rect.height / 2]
    if not upper:
        return None
    largest = max(line[1] for line in upper)
    if largest <= chars_by_size.most_common(1)[0][0] * 1.1:
        return None

    start = next(i for i, line in enumerate(upper) if line[1] == largest)
    title_lines = []
    for line in upper[start:]:
        if abs(line[1] - largest) > 0.5:
            break
        title_lines.append(line[2])
    title = " ".join(title_lines)
    if not 5 < len(title) <= 300 or _is_generic_title(title):
        return None
    return title, f"p1_b{upper[start][0]}"


def _extract_metadata_with_provenance(
    doc_meta: dict[str, Any],
    first_page_text: str,
    pages: list[ExtractedPage],
    title_candidate: tuple[str, str] | None = None,
) -> ExtractedMetadata:
    """Extract metadata while strictly tracking the source ('pdf', 'text', 'inferred').

    Missing data stays None / empty; filenames are never asserted as metadata.
    """
    sources: dict[str, Any] = {}
    title: str | None = None
    authors: list[str] = []
    publication_year: int | None = None
    keywords: list[str] = []

    # 1. Title
    raw_title = doc_meta.get("title")
    if raw_title and raw_title.strip() and not _is_generic_title(raw_title.strip()):
        title = raw_title.strip()
        sources["title"] = ProvenanceInfo("pdf", file_property="title", evidence=title)
    elif title_candidate:
        title, title_block_id = title_candidate
        sources["title"] = ProvenanceInfo("text", page_number=1, block_id=title_block_id, evidence=title)
    elif pages and pages[0].blocks:
        first_block_text = pages[0].blocks[0].text.strip()
        if len(first_block_text) > 5 and len(first_block_text.splitlines()) <= 4:
            first_line = " ".join(first_block_text.splitlines()).strip()
            if not _is_generic_title(first_line):
                title = first_line
                sources["title"] = ProvenanceInfo(
                    "text", page_number=1, block_id=pages[0].blocks[0].id, evidence=first_line
                )

    # 2. Authors
    raw_author = doc_meta.get("author")
    if raw_author and raw_author.strip() and not _is_generic_author(raw_author.strip()):
        parsed = [a.strip() for a in re.split(r"[,;]|\band\b", raw_author) if a.strip()]
        if parsed:
            authors = parsed
            sources["authors"] = ProvenanceInfo("pdf", file_property="author", evidence=raw_author.strip())
    elif pages and title:
        found = _authors_below_title(pages[0].blocks, title)
        if found:
            authors, first_block_id, evidence = found
            sources["authors"] = ProvenanceInfo("text", page_number=1, block_id=first_block_id, evidence=evidence)

    # 3. Publication Year
    # Note (R6): PDF file creationDate/modDate is a file-system property, NOT publication year.
    # We only extract publication_year if explicit textual or bibliographic evidence exists.
    venue = VENUE_YEAR_PATTERN.search(first_page_text or "")
    arxiv = ARXIV_ID_PATTERN.search(first_page_text or "")
    if venue:
        publication_year = int(venue.group(1))
        evidence = venue.group(0).split("(")[-1].strip()
        # Keep the evidence short: the venue name and year, not the whole footer
        short = re.search(r"\b[\w-]+\s+" + venue.group(1) + r"\b", evidence)
        sources["publication_year"] = ProvenanceInfo(
            "inferred", page_number=1, evidence=short.group(0) if short else venue.group(1)
        )
    elif arxiv and 2007 <= 2000 + int(arxiv.group(1)) <= 2100:
        publication_year = 2000 + int(arxiv.group(1))
        sources["publication_year"] = ProvenanceInfo(
            "inferred", page_number=1, evidence=arxiv.group(0).replace(": ", ":")
        )
    elif first_page_text:
        match = YEAR_PATTERN.search(first_page_text[:2000])
        if match:
            year_val = int(match.group(1))
            if 1900 <= year_val <= 2100:
                publication_year = year_val
                sources["publication_year"] = ProvenanceInfo("inferred", page_number=1, evidence=match.group(0).strip())

    # 4. Keywords
    raw_keywords = doc_meta.get("keywords")
    if raw_keywords and raw_keywords.strip():
        keywords = [k.strip() for k in re.split(r"[,;]", raw_keywords) if k.strip()]
        sources["keywords"] = ProvenanceInfo("pdf", file_property="keywords", evidence=raw_keywords.strip())
    elif first_page_text:
        kw_match = re.search(r"(?:Keywords|Index Terms)[:\s]([^\.\n]+)", first_page_text, re.IGNORECASE)
        if kw_match:
            kw_str = kw_match.group(1).strip()
            keywords = [k.strip() for k in re.split(r"[,;—–-]", kw_str) if k.strip()]
            if keywords:
                sources["keywords"] = ProvenanceInfo("text", page_number=1, evidence=kw_str)

    return ExtractedMetadata(
        title=title,
        authors=authors,
        publication_year=publication_year,
        keywords=keywords,
        sources=sources,
    )


# Footnote marks after author names: equal contribution, corresponding author, affiliation numbers
_AUTHOR_MARKS = re.compile(r"[\s∗*†‡§¶#⋆✝0-9,]+$")
_AFFILIATION_WORDS = re.compile(
    r"\b(?:universit(?:y|ät|é|à|ad)|institut(?:e|o)?|college|school|department|dept|faculty|laborator(?:y|ies)|labs?"
    r"|research|brain|google|microsoft|facebook|meta|openai|deepmind|inc|corp(?:oration)?|ltd|gmbh|cent(?:er|re)"
    r"|academy|hospital|foundation|group|technolog(?:y|ies)|language|ai)\b",
    re.IGNORECASE,
)
_NAME_WORD = re.compile(r"^(?:[A-ZÀ-ÖØ-ÞŁŚŻŹĆŃ][\w'’-]*|[A-Z]\.(?:-?[A-Z]\.)*)$")


def _squash(text: str) -> str:
    return re.sub(r"\W+", "", text).lower()


def _author_names_in(line: str) -> list[str] | None:
    """The names on one line, or None when the line is not a list of names."""
    names = []
    for part in re.split(r"[,;]|\band\b|&", line):
        name = _AUTHOR_MARKS.sub("", part).strip()
        if not name:
            continue
        words = name.split()
        if not 2 <= len(words) <= 4 or not all(_NAME_WORD.match(w) for w in words):
            return None
        names.append(name)
    return names or None


def _authors_below_title(blocks: list["ExtractedBlock"], title: str) -> tuple[list[str], str, str] | None:
    """Read author names from the lines after the title, skipping affiliations and emails.

    A title can wrap over several blocks (BERT), and authors can each have their own block with an
    affiliation and email below (Attention Is All You Need). Reading stops at the first line that is
    none of these, such as "Abstract" or body text.
    """
    squashed_title = _squash(title)
    title_end = None
    for i, block in enumerate(blocks[:12]):
        if _squash(block.text) and _squash(block.text) in squashed_title:
            title_end = i
        elif title_end is not None:
            break
    if title_end is None:
        return None

    authors: list[str] = []
    first_block_id = None
    evidence: list[str] = []
    for block in blocks[title_end + 1 : title_end + 40]:
        for raw_line in block.text.splitlines():
            line = " ".join(raw_line.split())
            if not line or _AUTHOR_MARKS.fullmatch(line):
                continue
            if "@" in line or "http" in line.lower() or _AFFILIATION_WORDS.search(line):
                continue  # affiliation or contact details between the names
            names = _author_names_in(line)
            if names is None or _is_generic_author(line):
                return (authors, first_block_id, "; ".join(evidence)) if authors else None
            authors.extend(n for n in names if n not in authors)
            first_block_id = first_block_id or block.id
            evidence.append(line)
    return (authors, first_block_id, "; ".join(evidence)) if authors else None


def _is_generic_title(val: str) -> bool:
    low = val.lower().strip()
    return low in {"untitled", "document", "pdf", "microsoft word", "latex", "presentation"} or low.endswith(".pdf")


def _is_generic_author(val: str) -> bool:
    low = val.lower().strip()
    return low in {"user", "author", "admin", "administrator", "unknown"}
