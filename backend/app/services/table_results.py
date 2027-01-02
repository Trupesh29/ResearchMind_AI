"""Results read from a paper's tables, using the position of each word on the page.

A PDF keeps no table structure: a row such as "Transformer (big) 28.4 41.8" is only words at positions. Words at
the same height form a row, and numbers that line up form a column named by the header words above it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

CAPTION_RE = re.compile(r"^\s*Table\s+(\d+)\s*[:.]", re.IGNORECASE)
# A score as printed in a table: 28.4, 86.7/85.9 or 91.2%
SCORE_RE = re.compile(r"^\d{1,3}(?:\.\d+)?(?:/\d{1,3}(?:\.\d+)?)?%?$")
# Header lines that count training examples ("392k") name no column
COUNT_RE = re.compile(r"^\d+(?:\.\d+)?[kKmM]$")
PLACEHOLDERS = {"-", "–", "—"}
# Model names in the sentence that introduces the paper's own work
INTRODUCED_NAME_RE = re.compile(r"\b(?:called|named|the|a|an)\s+([A-Z][A-Za-z0-9-]{2,})")
INTRODUCING_RE = re.compile(r"\b(?:we|this paper)\s+(?:propose|introduce|present)", re.IGNORECASE)
NOT_NAMES = {"The", "This", "New", "Novel", "Simple"}

SAME_CELL_GAP = 5.0  # points between the words of one cell
ROW_TOLERANCE = 4.0  # points between the middles of words in one row
COLUMN_TOLERANCE = 7.0  # points between the middles of numbers in one column
CAPTION_GAP = 24.0  # points between a caption and its table, and between the blocks of one table
HEADER_REACH = 40.0  # points a header may sit off the middle of its column


@dataclass
class Cell:
    text: str
    x0: float
    x1: float

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def is_score(self) -> bool:
        return bool(SCORE_RE.match(self.text))


@dataclass
class TableRow:
    label: str
    values: dict[str, str]  # column name -> value as printed
    text: str  # the row as printed, for the citation
    under_ours: bool = False  # listed under an "Ours" group heading


@dataclass
class Table:
    number: int
    page_number: int
    rows: list[TableRow] = field(default_factory=list)


def own_model_names(title: str, abstract: str) -> set[str]:
    """Names the paper gives its own model: "BERT: ..." in the title, or "the Transformer" where it is introduced."""
    names: set[str] = set()
    prefix = re.match(r"\s*([A-Z][A-Za-z0-9-]{1,}):", title or "")
    if prefix:
        names.add(prefix.group(1))
    for sentence in re.split(r"(?<=[.!?])\s+", abstract or ""):
        if INTRODUCING_RE.search(sentence):
            names.update(m.group(1) for m in INTRODUCED_NAME_RE.finditer(sentence))
    return names - NOT_NAMES


def is_own_row(row: TableRow, names: set[str]) -> bool:
    first_word = row.label.split()[0] if row.label.split() else ""
    return row.under_ours or any(first_word.startswith(name) for name in names)


def _cells(words: list[list]) -> list[Cell]:
    merged: list[list] = []
    for word in sorted(words, key=lambda w: w[0]):
        # "2.3 · 1019" is one number written with an exponent, not two scores
        if merged and (word[4] in ("·", "×") or merged[-1][4].endswith(("·", "×"))):
            previous = merged[-1]
            merged[-1] = [previous[0], previous[1], word[2], previous[3], f"{previous[4]} {word[4]}"]
        else:
            merged.append(list(word))
    cells: list[Cell] = []
    for x0, _y0, x1, _y1, text in merged:
        cell = Cell(str(text), float(x0), float(x1))
        # Numbers are always cells of their own; other words close together form one cell
        if cells and not cell.is_score and not cells[-1].is_score and x0 - cells[-1].x1 < SAME_CELL_GAP:
            cells[-1] = Cell(f"{cells[-1].text} {cell.text}", cells[-1].x0, cell.x1)
        else:
            cells.append(cell)
    # A number between two words belongs to a header such as "WSJ 23 F1" or "All 12 Layers"
    i = 1
    while i < len(cells) - 1:
        before, number, after = cells[i - 1], cells[i], cells[i + 1]
        if (
            number.is_score
            and not before.is_score
            and not after.is_score
            and number.x0 - before.x1 < SAME_CELL_GAP
            and after.x0 - number.x1 < SAME_CELL_GAP
        ):
            cells[i - 1 : i + 2] = [Cell(f"{before.text} {number.text} {after.text}", before.x0, after.x1)]
        else:
            i += 1
    return cells


def _rows(words: list[list]) -> list[list[Cell]]:
    rows: list[tuple[float, list[list]]] = []
    for word in sorted(words, key=lambda w: (w[1] + w[3]) / 2):
        middle = (word[1] + word[3]) / 2
        if rows and abs(rows[-1][0] - middle) <= ROW_TOLERANCE:
            rows[-1][1].append(word)
        else:
            rows.append((middle, [word]))
    return [_cells(row_words) for _, row_words in rows]


def _build_table(number: int, page_number: int, words: list[list]) -> Table:
    rows = _rows(words)
    table = Table(number, page_number)
    data = [i for i, r in enumerate(rows) if r and not r[0].is_score and any(c.is_score for c in r[1:])]
    if not data:
        return table

    centers = sorted(c.center for i in data for c in rows[i] if c.is_score)
    columns: list[list[float]] = []
    for x in centers:
        if columns and x - columns[-1][-1] <= COLUMN_TOLERANCE:
            columns[-1].append(x)
        else:
            columns.append([x])
    column_centers = [sum(c) / len(c) for c in columns]

    # Rows above the first result row, without scores, name the columns ("Dev" over "EM" gives "Dev EM").
    # A lone text right above the results in a table of several columns is a group heading, such as "Ours".
    header_rows = [r for r in rows[: data[0]] if not any(c.is_score for c in r)]
    first_group = ""
    if header_rows and len(header_rows[-1]) == 1 and len(column_centers) > 1 and header_rows[-1] is rows[data[0] - 1]:
        first_group = header_rows.pop()[0].text
    names: list[str] = []
    for n, middle in enumerate(column_centers, start=1):
        parts: list[str] = []
        for header in header_rows:
            # Text that starts in the label column, such as "System" or a group heading, names no column
            candidates = [
                c
                for c in header
                if c.x0 >= column_centers[0] - 35 and not COUNT_RE.match(c.text) and c.text not in PLACEHOLDERS
            ]
            nearest = min(candidates, key=lambda c: abs(c.center - middle), default=None)
            if nearest and abs(nearest.center - middle) <= HEADER_REACH:
                parts.append(nearest.text)
        names.append(" ".join(parts) or f"Column {n}")

    under_ours = bool(re.match(r"^ours\b", first_group, re.IGNORECASE))
    for row in rows[data[0] :]:
        if not any(c.is_score for c in row):
            # A group heading such as "Published" or "Ours"
            if len(row) == 1:
                under_ours = bool(re.match(r"^ours\b", row[0].text, re.IGNORECASE))
            continue
        label = ", ".join(
            c.text
            for c in row
            if not c.is_score and c.text not in PLACEHOLDERS and c.center < column_centers[0] - COLUMN_TOLERANCE
        )
        values: dict[str, str] = {}
        for cell in row:
            if not cell.is_score:
                continue
            column = min(range(len(column_centers)), key=lambda k: abs(column_centers[k] - cell.center))
            if abs(column_centers[column] - cell.center) <= 2 * COLUMN_TOLERANCE and names[column] not in values:
                values[names[column]] = cell.text
        if label and values:
            table.rows.append(TableRow(label, values, " ".join(c.text for c in row), under_ours))
    return table


def tables_on_page(page_number: int, blocks: list[dict]) -> list[Table]:
    """Each captioned table on a page with the rows it reports. Blocks need the word positions stored with them."""
    captions = [(b, int(m.group(1))) for b in blocks if (m := CAPTION_RE.match(b.get("text") or ""))]
    caption_ids = {id(b) for b, _ in captions}
    cell_blocks = [b for b in blocks if b.get("words") and id(b) not in caption_ids]

    # The blocks next to each caption, above or below it, within the caption's width
    sides_by_caption: dict[int, dict[int, tuple[float, list[dict]]]] = {}
    for index, (caption, _number) in enumerate(captions):
        x0, y0, x1, y1 = caption["bbox"]
        beside = [b for b in cell_blocks if b["bbox"][0] < x1 and b["bbox"][2] > x0]
        above = sorted((b for b in beside if b["bbox"][3] <= y0 + 1), key=lambda b: -b["bbox"][3])
        below = sorted((b for b in beside if b["bbox"][1] >= y1 - 1), key=lambda b: b["bbox"][1])
        for side, (ordered, edge) in enumerate(((above, y0), (below, y1))):
            group: list[dict] = []
            first_gap = None
            for block in ordered:
                gap = edge - block["bbox"][3] if side == 0 else block["bbox"][1] - edge
                if gap > CAPTION_GAP:
                    break
                first_gap = gap if first_gap is None else first_gap
                group.append(block)
                edge = block["bbox"][1] if side == 0 else block["bbox"][3]
            if group:
                sides_by_caption.setdefault(index, {})[side] = (first_gap or 0.0, group)

    # A paper puts its captions on one side of its tables. A caption with cells on one side only shows which,
    # so a caption between two stacked tables takes its own, and the other caption keeps the other table.
    votes = [next(iter(sides)) for sides in sides_by_caption.values() if len(sides) == 1]
    usual_side = max(set(votes), key=votes.count) if votes else None
    candidates = sorted(
        (0 if side == usual_side else 1, gap, index, group)
        for index, sides in sides_by_caption.items()
        for side, (gap, group) in sides.items()
    )
    tables: list[Table] = []
    used_blocks: set[int] = set()
    done: set[int] = set()
    for _usual, _gap, index, group in candidates:
        if index in done or any(id(b) in used_blocks for b in group):
            continue
        table = _build_table(captions[index][1], page_number, [w for b in group for w in b["words"]])
        if table.rows:
            done.add(index)
            used_blocks.update(id(b) for b in group)
            tables.append(table)
    return sorted(tables, key=lambda t: t.number)
