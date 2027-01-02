"""The Assistant answers general questions from each paper's abstract, not from notices and footnotes."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.core.config import Settings
from backend.app.db.models import Workspace
from backend.app.schemas.retrieval import RetrievalPassage
from backend.app.services.assistant_service import AssistantService
from backend.app.services.index_service import build_and_publish_workspace_index
from backend.app.services.text_filters import is_metadata_sentence
from tests.backend.test_phase6_retrieval import _create_ready_paper_with_chunks
from tests.backend.test_week4_assistant import _get_user_id

NOTICE = (
    "Provided proper attribution is provided, Google hereby grants permission to reproduce the tables and "
    "figures in this paper solely for use in journalistic or scholarly works."
)
ATTENTION_ABSTRACT = (
    "Abstract\n\nThe dominant sequence transduction models are based on complex recurrent or convolutional "
    "neural networks that include an encoder and a decoder. The best performing models also connect the "
    "encoder and decoder through an attention mechanism. We propose a new simple network architecture, the "
    "Transformer, based solely on attention mechanisms, dispensing with recurrence and convolutions entirely."
)
BERT_ABSTRACT = (
    "Abstract\n\nWe introduce a new language representation model called BERT, which stands for Bidirectional "
    "Encoder Representations from Transformers. BERT is designed to pre-train deep bidirectional "
    "representations from unlabeled text by jointly conditioning on both left and right context in all layers."
)
FOOTNOTE = (
    "†Human performance is measured with 100 samples, as reported in the SWAG paper ˆ si,j = maxj≥iS·Ti + E·Tj."
)


@pytest.mark.parametrize(
    "sentence",
    [
        NOTICE,
        "†Human performance is measured with 100 samples, as reported in the SWAG paper",
        "7For example, the BERT SQuAD model can be trained in around 30 minutes on a single Cloud TPU",
        "The start score is ˆ si,j = maxj≥iS·Ti + E·Tj for each span",
        "This work is licensed under a Creative Commons Attribution 4.0 International License",
    ],
)
def test_notices_footnotes_and_formulas_are_not_answer_material(sentence):
    assert is_metadata_sentence(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "We propose a new simple network architecture, the Transformer, based solely on attention mechanisms",
        "The model reaches F1 = 91.2 on the development set",
        "BERT obtains 93.2 F1 on SQuAD v1.1 (Rajpurkar et al., 2016)",
        "3D models are rendered from two views",
    ],
)
def test_ordinary_sentences_are_kept(sentence):
    assert not is_metadata_sentence(sentence)


@pytest.fixture
def two_papers(db_session: Session, isolated_env: dict):
    ws = Workspace(id=str(uuid4()), user_id=_get_user_id(db_session), name="Answer quality")
    db_session.add(ws)
    db_session.flush()
    layouts = {
        "Attention Is All You Need": [
            {"page": 1, "section": "unknown", "text": f"{NOTICE} Attention Is All You Need. Ashish Vaswani. Google Brain."},
            {"page": 1, "section": "abstract", "text": ATTENTION_ABSTRACT},
            {"page": 8, "section": "results", "text": "The big model outperforms all models reported in the paper."},
        ],
        "BERT: Pre-training of Deep Bidirectional Transformers": [
            {"page": 1, "section": "unknown", "text": "BERT: Pre-training of Deep Bidirectional Transformers. Jacob Devlin."},
            {"page": 1, "section": "abstract", "text": BERT_ABSTRACT},
            {"page": 7, "section": "results", "text": FOOTNOTE},
        ],
    }
    papers = []
    for title, chunks in layouts.items():
        paper, _ = _create_ready_paper_with_chunks(db=db_session, workspace=ws, title=title, chunks_data=chunks)
        paper.status = "ready"
        paper.published_run_id = paper.current_run_id
        papers.append(paper)
    db_session.commit()
    for paper in papers:
        build_and_publish_workspace_index(
            db=db_session, workspace_id=ws.id, target_paper_id=paper.id, target_run_id=paper.current_run_id
        )
    return ws.id, [p.id for p in papers]


def _ask(client: TestClient, ws_id: str, paper_ids: list[str], query: str, conversation_id: str | None = None):
    payload = {"workspace_id": ws_id, "query": query, "selected_paper_ids": paper_ids, "mode": "concise"}
    if conversation_id:
        payload["conversation_id"] = conversation_id
    response = client.post("/api/research/query", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _assert_answers_from_the_abstracts(data: dict):
    answer = data["answer"]
    assert data["is_abstention"] is False
    assert "We propose a new simple network architecture, the Transformer" in answer
    assert "We introduce a new language representation model called BERT" in answer
    assert "grants permission" not in answer
    assert "Human performance" not in answer
    assert "outperforms all models reported in the paper" not in answer
    assert not answer.startswith("Abstract")
    assert [c["citation_id"] for c in data["citations"]] == [f"[{n}]" for n in range(1, len(data["citations"]) + 1)]


def test_what_is_the_paper_about_quotes_each_abstract(client: TestClient, two_papers):
    ws_id, paper_ids = two_papers
    _assert_answers_from_the_abstracts(_ask(client, ws_id, paper_ids, "what is paper about"))


def test_a_second_general_question_does_not_borrow_the_first(client: TestClient, two_papers):
    ws_id, paper_ids = two_papers
    first = _ask(client, ws_id, paper_ids, "what is paper about")
    second = _ask(client, ws_id, paper_ids, "differences between paper", first["conversation_id"])
    _assert_answers_from_the_abstracts(second)
    # Two papers: each part of the answer says which paper it describes
    assert "Attention Is All You Need: " in second["answer"]
    assert "BERT: Pre-training of Deep Bidirectional Transformers: " in second["answer"]
    # Once per paper, not before every sentence
    assert second["answer"].count("Attention Is All You Need: ") == 1


def _passage(chunk_id: str, text: str) -> RetrievalPassage:
    return RetrievalPassage(
        chunk_id=chunk_id,
        paper_id="paper-1",
        paper_title="Test Paper",
        page_number=1,
        section_title="Results",
        text=text,
        score=0.03,
        dense_rank=1,
        sparse_rank=1,
    )


def test_citation_numbers_have_no_gaps(tmp_path):
    passages = [
        _passage("c1", "Sparse attention reduces memory use on long inputs."),
        _passage("c2", "The training data came from a public web crawl."),
        _passage("c3", "Sparse attention keeps accuracy within one point of dense attention."),
    ]
    answer, abstained, citations, _ = AssistantService.generate_grounded_answer_with_metadata(
        query="What does sparse attention change?",
        passages=passages,
        mode="concise",
        settings=Settings(GENERATOR_PROVIDER="mock", DATA_DIR=tmp_path),
    )
    assert abstained is False
    assert [c.citation_id for c in citations] == ["[1]", "[2]"]
    assert "[1]" in answer and "[2]" in answer and "[3]" not in answer


def test_a_footnote_number_after_a_full_stop_still_ends_the_sentence():
    text = (
        "BERT's encoder is based on the original implementation and released in the tensor2tensor library.1 "
        "Because the use of Transformers has become common, we refer readers to “The Annotated Transformer.”2 "
        "In this work, we denote the number of self-attention heads as A.3 We primarily report results on two "
        "model sizes. Our model achieves 28.4 BLEU on the task. Section 4.1 The model is small."
    )
    assert AssistantService._split_sentences(text) == [
        "BERT's encoder is based on the original implementation and released in the tensor2tensor library.",
        "Because the use of Transformers has become common, we refer readers to “The Annotated Transformer.”",
        "In this work, we denote the number of self-attention heads as A.",
        "We primarily report results on two model sizes.",
        "Our model achieves 28.4 BLEU on the task.",
        "Section 4.1 The model is small.",
    ]


def test_a_footnote_number_before_a_line_break_keeps_the_full_stop():
    # As stored from the BERT PDF: the footnote number ends the line
    text = "such as “The Annotated Transformer.”2\n\nIn this work, we denote the number of\nheads as A.3 We report results."
    first = AssistantService._split_sentences(text)
    assert first == [
        "such as “The Annotated Transformer.”",
        "In this work, we denote the number of",
        "heads as A.",
        "We report results.",
    ]
    # The answer step splits the joined text again and must find the same full stops
    assert "such as “The Annotated Transformer.”" in AssistantService._split_sentences(" ".join(first))


def test_a_sentence_in_two_overlapping_passages_is_quoted_once(tmp_path):
    full = (
        "BERT's model architecture is a multi-layer bidirectional Transformer encoder based on the original "
        "implementation described in Vaswani et al. (2017) and released in the tensor2tensor library."
    )
    # The next passage overlaps the first and is cut off in the middle of the same sentence
    cut = "BERT's model architecture is a multi-layer bidirectional Transformer encoder based on the original"
    answer, abstained, citations, _ = AssistantService.generate_grounded_answer_with_metadata(
        query="What is the Transformer encoder based on?",
        passages=[_passage("c1", full), _passage("c2", cut)],
        mode="concise",
        settings=Settings(GENERATOR_PROVIDER="mock", DATA_DIR=tmp_path),
    )
    assert abstained is False
    assert answer.count("BERT's model architecture") == 1
    assert len(citations) == 1
