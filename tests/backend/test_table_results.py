"""Results are read from a paper's tables using word positions. Layouts follow the Attention and BERT papers."""

import dataclasses
import json
import uuid

import fitz
import pytest

from backend.app.db.models import Chunk, Page, Paper, User, Workspace
from backend.app.services.extraction_service import extract_pdf
from backend.app.services.intelligence_service import extract_experiments
from backend.app.services.table_results import is_own_row, own_model_names, tables_on_page


def _block(words, text=None):
    """A stored page block: words are (x0, y0, x1, y1, word)."""
    xs0, ys0, xs1, ys1 = zip(*[(w[0], w[1], w[2], w[3]) for w in words])
    return {
        "bbox": [min(xs0), min(ys0), max(xs1), max(ys1)],
        "text": text or " ".join(w[4] for w in words),
        "words": [list(w) for w in words],
    }


def _caption(bbox, text):
    return {"bbox": list(bbox), "text": text}


def _squad_header(dy):
    return _block(
        [
            (125, 67 + dy, 152, 76 + dy, "System"), (209, 67 + dy, 223, 76 + dy, "Dev"),
            (251, 67 + dy, 266, 76 + dy, "Test"), (198, 77 + dy, 212, 86 + dy, "EM"),
            (222, 77 + dy, 232, 86 + dy, "F1"), (243, 77 + dy, 256, 86 + dy, "EM"), (267, 77 + dy, 276, 86 + dy, "F1"),
        ]
    )


def test_two_tables_stacked_in_one_column_keep_their_own_rows():
    # BERT page 7: SQuAD 1.1 (Table 2) and SQuAD 2.0 (Table 3), each with its caption underneath
    blocks = [
        _squad_header(0),
        _block(
            [
                (103, 92, 118, 101, "Top"), (120, 92, 165, 101, "Leaderboard"), (167, 92, 195, 101, "Systems"),
                (83, 102, 109, 111, "Human"), (203, 102, 206, 111, "-"), (226, 102, 229, 111, "-"),
                (241, 102, 257, 111, "82.3"), (263, 102, 279, 111, "91.2"),
            ]
        ),
        _block(
            [
                (172, 117, 190, 126, "Ours"),
                (83, 193, 130, 202, "BERTLARGE"), (132, 193, 158, 202, "(Single)"), (197, 193, 213, 202, "84.1"),
                (219, 193, 235, 202, "90.9"), (248, 193, 251, 202, "-"), (270, 193, 273, 202, "-"),
                (83, 223, 130, 233, "BERTLARGE"), (132, 223, 170, 233, "(Ens.+TriviaQA)"),
                (197, 223, 213, 233, "86.2"), (219, 223, 235, 233, "92.2"), (241, 223, 257, 233, "87.4"),
                (263, 223, 279, 233, "93.2"),
            ]
        ),
        # 18 points to the table above and 18 to the table below: the caption's own table is the one above
        _caption((72, 251, 290, 285), "Table 2:\nSQuAD 1.1 results. The BERT ensemble is 7x systems."),
        _squad_header(236),
        _block(
            [
                (172, 329, 190, 338, "Ours"),
                (81, 339, 128, 348, "BERTLARGE"), (130, 339, 156, 348, "(Single)"), (198, 339, 214, 348, "78.7"),
                (220, 339, 236, 348, "81.9"), (244, 339, 260, 348, "80.0"), (265, 339, 281, 348, "83.1"),
            ]
        ),
        _caption((72, 367, 290, 389), "Table 3: SQuAD 2.0 results. We exclude entries that use BERT."),
        {"bbox": [72, 413, 290, 438], "text": "tuning data, we only lose 0.1-0.4 F1, still outperforming all systems."},
    ]
    table_2, table_3 = tables_on_page(7, blocks)

    assert table_2.number == 2
    assert [(r.label, r.values) for r in table_2.rows] == [
        ("Human", {"Test EM": "82.3", "Test F1": "91.2"}),
        ("BERTLARGE (Single)", {"Dev EM": "84.1", "Dev F1": "90.9"}),
        ("BERTLARGE (Ens.+TriviaQA)", {"Dev EM": "86.2", "Dev F1": "92.2", "Test EM": "87.4", "Test F1": "93.2"}),
    ]
    assert table_2.rows[1].under_ours and not table_2.rows[0].under_ours
    assert table_3.number == 3
    assert [(r.label, r.values) for r in table_3.rows] == [
        ("BERTLARGE (Single)", {"Dev EM": "78.7", "Dev F1": "81.9", "Test EM": "80.0", "Test F1": "83.1"}),
    ]
    # Its "Ours" heading sits right above the first result row
    assert table_3.rows[0].under_ours


def test_spanning_headers_name_each_column_and_exponents_are_not_scores():
    # Attention page 8: the caption is above the table and "BLEU" spans two columns
    blocks = [
        _caption((107.7, 71.2, 504.0, 92.1), "Table 2: The Transformer achieves better BLEU scores than previous models."),
        _block([(136.7, 106.2, 162.7, 116.2, "Model")]),
        _block(
            [
                (311.0, 97.9, 337.0, 107.9, "BLEU"), (383.2, 97.9, 417.2, 107.9, "Training"),
                (419.7, 97.9, 438.0, 107.9, "Cost"), (440.5, 97.9, 475.3, 107.9, "(FLOPs)"),
            ]
        ),
        _block(
            [
                (288.7, 113.8, 318.6, 123.8, "EN-DE"), (330.6, 113.8, 359.3, 123.8, "EN-FR"),
                (387.5, 113.8, 417.3, 123.8, "EN-DE"), (440.0, 113.8, 468.8, 123.8, "EN-FR"),
                (136.7, 147.9, 166.0, 157.9, "GNMT"), (168.5, 147.9, 174.1, 157.9, "+"), (176.6, 147.9, 189.3, 157.9, "RL"),
                (191.8, 147.9, 208.4, 157.9, "[38]"), (294.9, 147.9, 312.4, 157.9, "24.6"),
                (333.7, 147.9, 356.1, 157.9, "39.92"), (383.2, 147.7, 396.0, 157.6, "2.3"),
                (398.2, 147.5, 401.0, 157.5, "·"), (403.2, 146.4, 421.1, 157.6, "1019"),
            ]
        ),
        _block(
            [
                (136.7, 159.3, 186.1, 169.2, "Transformer"), (188.6, 159.3, 208.0, 169.2, "(big)"),
                (294.9, 159.3, 312.4, 169.2, "28.4"), (336.2, 159.3, 353.7, 169.2, "41.8"),
                (410.1, 159.1, 422.9, 169.0, "2.3"), (425.1, 158.9, 427.8, 168.9, "·"), (430.0, 157.8, 448.0, 169.0, "1019"),
            ]
        ),
    ]
    (table,) = tables_on_page(8, blocks)
    assert [(r.label, r.values) for r in table.rows] == [
        ("GNMT + RL [38]", {"BLEU EN-DE": "24.6", "BLEU EN-FR": "39.92"}),
        ("Transformer (big)", {"BLEU EN-DE": "28.4", "BLEU EN-FR": "41.8"}),
    ]


def test_a_number_inside_a_header_is_not_a_result():
    blocks = [
        _caption((108, 280, 504, 292), "Table 4: The Transformer generalizes well to English constituency parsing."),
        _block(
            [
                (136, 300, 160, 310, "Parser"), (300, 300, 335, 310, "Training"),
                (400, 300, 418, 310, "WSJ"), (420, 300, 430, 310, "23"), (432, 300, 442, 310, "F1"),
                (136, 312, 185, 322, "Transformer"), (187, 312, 198, 322, "(4"), (200, 312, 225, 322, "layers)"),
                (300, 312, 340, 322, "semi-supervised"), (415, 312, 430, 322, "92.7"),
            ]
        ),
    ]
    (table,) = tables_on_page(10, blocks)
    assert [(r.label, r.values) for r in table.rows] == [
        ("Transformer (4 layers), semi-supervised", {"WSJ 23 F1": "92.7"}),
    ]


@pytest.mark.parametrize(
    "title, abstract, names",
    [
        ("BERT: Pre-training of Deep Bidirectional Transformers", "", {"BERT"}),
        ("Attention Is All You Need", "We propose a new simple network architecture, the Transformer.", {"Transformer"}),
        ("A Study", "We introduce a new language representation model called BERT.", {"BERT"}),
        ("Attention Is All You Need", "Our model achieves 28.4 BLEU on the WMT 2014 task.", set()),
    ],
)
def test_the_papers_own_model_is_named_by_its_title_or_abstract(title, abstract, names):
    assert own_model_names(title, abstract) == names


def _table_pdf(path):
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((108, 80), "Table 2: The Transformer achieves better BLEU scores than previous models on the", fontsize=10)
    page.insert_text((108, 91), "English-to-German translation task at a fraction of the training cost.", fontsize=10)
    page.insert_text((311, 115), "BLEU", fontsize=10)
    for x, text in ((137, "Model"), (290, "EN-DE"), (331, "EN-FR")):
        page.insert_text((x, 127), text, fontsize=10)
    for y, label, de, fr in ((139, "ConvS2S [9]", "25.16", "40.46"), (151, "Transformer (big)", "28.4", "41.8")):
        page.insert_text((137, y), label, fontsize=10)
        page.insert_text((293, y), de, fontsize=10)
        page.insert_text((336, y), fr, fontsize=10)
    page.insert_text(
        (108, 200),
        "On the WMT 2014 English-to-German translation task, the big transformer model outperforms the best",
        fontsize=10,
    )
    page.insert_text(
        (108, 211), "previously reported models, establishing a new state of the art on this benchmark.", fontsize=10
    )
    doc.save(path)
    doc.close()


def test_table_results_reach_the_results_list(tmp_path, db_session):
    pdf = tmp_path / "table.pdf"
    _table_pdf(pdf)
    page = extract_pdf(pdf).pages[0]
    blocks = [{k: v for k, v in dataclasses.asdict(b).items() if k != "words" or v} for b in page.blocks]
    # Word positions are kept for table cells only, not for running text
    assert any(b.get("words") for b in blocks)
    assert not any(b.get("words") for b in blocks if b["text"].startswith("On the WMT"))

    user_id = db_session.query(User).first().id
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="Tables")
    paper = Paper(
        id=str(uuid.uuid4()), workspace_id=ws.id, title="Attention Is All You Need", original_filename="a.pdf",
        storage_path="a.pdf", size_bytes=1, sha256=uuid.uuid4().hex, page_count=1, status="ready",
        current_run_id="run", published_run_id="run",
    )
    abstract = "We propose a new simple network architecture, the Transformer, based solely on attention."
    db_session.add_all([ws, paper])
    db_session.add(
        Chunk(id=str(uuid.uuid4()), paper_id=paper.id, run_id="run", chunk_index=0, text=abstract,
              token_count=14, page_start=1, page_end=1, section="abstract")
    )
    db_session.add(
        Page(paper_id=paper.id, run_id="run", page_number=1, char_count=len(page.raw_text),
             raw_text=page.raw_text, blocks_json=json.dumps(blocks))
    )
    db_session.commit()

    experiments = extract_experiments(db_session, paper.id, user_id).experiments
    from_tables = [e for e in experiments if e.provenance and e.provenance.section_title == "Table 2"]
    assert [(e.method, [(m.metric_name, m.value) for m in e.metrics]) for e in from_tables] == [
        ("Transformer (big) (Table 2)", [("BLEU EN-DE", "28.4"), ("BLEU EN-FR", "41.8")]),
    ]
    assert from_tables[0].provenance.page_number == 1
    assert "28.4" in from_tables[0].provenance.quote
    assert len({e.experiment_id for e in experiments}) == len(experiments)


def test_rows_of_other_systems_are_not_reported():
    blocks = [
        _caption((72, 165, 526, 175), "Table 1: GLUE Test results."),
        _block(
            [
                (75, 68, 102, 77, "System"), (166, 68, 221, 77, "MNLI-(m/mm)"), (236, 68, 254, 77, "QQP"),
                (184, 80, 202, 89, "392k"), (236, 80, 254, 89, "363k"),
                (75, 117, 123, 125, "OpenAI"), (100, 117, 123, 125, "GPT"), (176, 117, 210, 125, "82.1/81.4"),
                (237, 117, 253, 125, "70.3"),
                (75, 141, 119, 150, "BERTLARGE"), (176, 141, 210, 150, "86.7/85.9"), (237, 141, 253, 150, "72.1"),
            ]
        ),
    ]
    (table,) = tables_on_page(6, blocks)
    names = own_model_names("BERT: Pre-training of Deep Bidirectional Transformers", "")
    own = [(r.label, r.values) for r in table.rows if is_own_row(r, names)]
    # The "392k" line counts training examples and names no column
    assert own == [("BERTLARGE", {"MNLI-(m/mm)": "86.7/85.9", "QQP": "72.1"})]
