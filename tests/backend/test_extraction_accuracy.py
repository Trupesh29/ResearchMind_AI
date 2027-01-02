"""Metadata and results read from real paper layouts (BERT, Attention Is All You Need)."""

import uuid

import fitz
import pytest

from backend.app.db.models import Chunk, Paper, User, Workspace
from backend.app.services.extraction_service import _author_names_in, extract_pdf
from backend.app.services.intelligence_service import extract_experiments


def _page_metadata(tmp_path, lines, margin_stamp=None):
    """Extract a one-page PDF drawn from (y, font size, text) lines; each line is its own block."""
    path = tmp_path / "paper.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        for y, size, text in lines:
            page.insert_text((72, y), text, fontsize=size)
        if margin_stamp:
            page.insert_text((30, 600), margin_stamp, fontsize=20, rotate=90)
        for i in range(12):
            page.insert_text((72, 420 + 14 * i), "Body text of the paper that says nothing about a title.", fontsize=10)
        doc.save(path)
    return extract_pdf(path).metadata


def test_second_line_of_a_two_block_title_is_not_an_author(tmp_path):
    """BERT: the title wraps into a second block, then one block lists the authors."""
    meta = _page_metadata(
        tmp_path,
        [
            (85, 14, "BERT: Pre-training of Deep Bidirectional Transformers for"),
            (101, 14, "Language Understanding"),
            (143, 12, "Jacob Devlin"),
            (157, 12, "Ming-Wei Chang"),
            (171, 12, "Kenton Lee"),
            (185, 12, "Kristina Toutanova"),
            (236, 12, "Abstract"),
        ],
    )
    assert meta.title == "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
    assert meta.authors == ["Jacob Devlin", "Ming-Wei Chang", "Kenton Lee", "Kristina Toutanova"]


def test_authors_listed_with_affiliations_and_emails(tmp_path):
    """Attention: a notice above the title, then each author with a footnote mark, affiliation and email."""
    meta = _page_metadata(
        tmp_path,
        [
            (85, 12, "Provided proper attribution is provided, Google hereby grants permission to"),
            (166, 17, "Attention Is All You Need"),
            (245, 10, "Ashish Vaswani*"),
            (256, 10, "Google Brain"),
            (267, 10, "avaswani@google.com"),
            (295, 10, "Aidan N. Gomez*"),
            (306, 10, "University of Toronto"),
            (317, 10, "aidan@cs.toronto.edu"),
            (345, 10, "Lukasz Kaiser*"),
            (356, 10, "Google Brain"),
            (390, 12, "Abstract"),
        ],
    )
    assert meta.title == "Attention Is All You Need"
    assert meta.authors == ["Ashish Vaswani", "Aidan N. Gomez", "Lukasz Kaiser"]


@pytest.mark.parametrize(
    ("line", "names"),
    [
        ("Łukasz Kaiser∗", ["Łukasz Kaiser"]),
        ("Aidan N. Gomez∗ †", ["Aidan N. Gomez"]),
        ("Jane Doe1, John Smith2 and Li Wei3", ["Jane Doe", "John Smith", "Li Wei"]),
        ("Language Understanding", ["Language Understanding"]),
        ("We introduce a new model", None),
        ("Abstract", None),
    ],
)
def test_names_keep_accents_and_lose_footnote_marks(line, names):
    # Only the layout decides that a title line is not an author; a line alone cannot tell.
    assert _author_names_in(line) == names


def test_year_comes_from_the_venue_line_not_a_dataset_name(tmp_path):
    meta = _page_metadata(
        tmp_path,
        [
            (166, 17, "Attention Is All You Need"),
            (245, 10, "Ashish Vaswani"),
            (300, 10, "Our model achieves 28.4 BLEU on the WMT 2014 English-to-German task."),
            (750, 8, "31st Conference on Neural Information Processing Systems (NIPS 2017), Long Beach, CA, USA."),
        ],
        margin_stamp="arXiv:1706.03762v7 [cs.CL] 2 Aug 2023",
    )
    assert meta.publication_year == 2017
    assert meta.sources["publication_year"]["evidence"] == "NIPS 2017"


def test_year_comes_from_the_arxiv_number_when_no_venue_is_printed(tmp_path):
    meta = _page_metadata(
        tmp_path,
        [
            (85, 14, "BERT: Pre-training of Deep Bidirectional Transformers"),
            (143, 12, "Jacob Devlin"),
            (300, 10, "Language model pre-training (Dai and Le, 2015) has been shown to work."),
        ],
        margin_stamp="arXiv:1810.04805v2 [cs.CL] 24 May 2019",
    )
    assert meta.publication_year == 2018
    assert meta.sources["publication_year"]["evidence"] == "arXiv:1810.04805"


@pytest.fixture
def ready_paper(db_session):
    user_id = db_session.query(User).first().id
    ws = Workspace(id=str(uuid.uuid4()), user_id=user_id, name="Results")
    paper = Paper(
        id=str(uuid.uuid4()),
        workspace_id=ws.id,
        title="Results Paper",
        original_filename="results.pdf",
        storage_path="results.pdf",
        size_bytes=1,
        sha256=uuid.uuid4().hex,
        page_count=9,
        status="ready",
        current_run_id="run",
        published_run_id="run",
    )
    db_session.add_all([ws, paper])
    db_session.commit()

    def add_chunks(*chunks):
        for index, (section, page, text) in enumerate(chunks):
            db_session.add(
                Chunk(
                    id=f"ch-{paper.id[:8]}-{index}",
                    paper_id=paper.id,
                    run_id="run",
                    chunk_index=index,
                    text=text,
                    token_count=len(text.split()),
                    page_start=page,
                    page_end=page,
                    section=section,
                )
            )
        db_session.commit()
        return extract_experiments(db_session, paper.id, user_id).experiments

    return add_chunks


def _values(experiments):
    return [(m.metric_name, m.value) for e in experiments for m in e.metrics]


def test_overlapping_passages_give_each_result_once(ready_paper):
    sentence = "The SQuAD model reaches a Dev F1 score of 91.0% after 30 minutes."
    experiments = ready_paper(
        ("results", 5, f"Training is fast. {sentence}"),
        ("results", 5, f"{sentence} We report more below."),
    )
    assert _values(experiments) == [("F1", "91.0")]
    assert len(experiments) == 1


def test_headline_results_in_the_abstract_are_found(ready_paper):
    experiments = ready_paper(
        (
            "abstract",
            1,
            "Our model achieves 28.4 BLEU on the WMT 2014 English-to-German translation task, "
            "improving over the existing best results by over 2 BLEU. On English-to-French it "
            "establishes a new BLEU score of 41.8 after training for 3.5 days.",
        ),
        (
            "abstract",
            1,
            "BERT pushes the GLUE score to 80.5% (7.7% point absolute improvement), MultiNLI "
            "accuracy to 86.7% and SQuAD v1.1 question answering Test F1 to 93.2.",
        ),
    )
    values = _values(experiments)
    for expected in [("BLEU", "28.4"), ("BLEU", "41.8"), ("GLUE", "80.5"), ("Accuracy", "86.7"), ("F1", "93.2")]:
        assert expected in values
    # "by over 2 BLEU" is an improvement, not a result
    assert ("BLEU", "2") not in values


def test_differences_and_labels_are_not_results(ready_paper):
    experiments = ready_paper(
        (
            "results",
            6,
            "Single-head attention is 0.9 BLEU worse than the best setting. Our system outperforms the "
            "leaderboard by +1.5 F1 in ensembling. Without it we only lose 0.1-0.4 F1. Parser Training "
            "WSJ 23 F1 Vinyals et al. The feature-based model is only 0.3 F1 behind fine-tuning. "
            "The full model achieves 92.7 F1 on the test set.",
        ),
    )
    assert _values(experiments) == [("F1", "92.7")]


def test_a_value_followed_by_a_comma_is_a_result(ready_paper):
    experiments = ready_paper(
        ("results", 8, "Our big model achieves a BLEU score of 41.0, outperforming all previously published models."),
        ("results", 8, "We trained on 36,000 sentences and reached accuracy of 1,234.5 on the count task."),
    )
    assert _values(experiments) == [("BLEU", "41.0"), ("Accuracy", "1234.5")]
