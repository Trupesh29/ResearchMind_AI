"""Tests for the rate limiter, the GENERATOR_BUDGET_USD spend ledger and the publication-metadata filter."""

import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.core.config import Settings
from backend.app.core.errors import AppException
from backend.app.core.rate_limit import RateLimitMiddleware, SlidingWindowRateLimiter, rate_limiter
from backend.app.schemas.retrieval import RetrievalPassage
from backend.app.services.assistant_service import AssistantService
from backend.app.services.budget_ledger import (
    check_budget_available,
    estimate_cost_usd,
    record_spend_usd,
)
from backend.app.services.text_filters import is_metadata_sentence


def test_sliding_window_rate_limiter_enforces_limit_and_returns_retry_after():
    limiter = SlidingWindowRateLimiter()
    allowed1, retry1 = limiter.check("127.0.0.1", "POST", "/api/research/query", 2, 60.0)
    allowed2, retry2 = limiter.check("127.0.0.1", "POST", "/api/research/query", 2, 60.0)
    allowed3, retry3 = limiter.check("127.0.0.1", "POST", "/api/research/query", 2, 60.0)

    assert (allowed1, retry1) == (True, 0)
    assert (allowed2, retry2) == (True, 0)
    assert allowed3 is False
    assert retry3 >= 1


def test_rate_limit_middleware_returns_429_envelope():
    rate_limiter.reset()
    test_app = FastAPI()
    test_app.add_middleware(
        RateLimitMiddleware,
        limits={("POST", "/api/research/query"): (1, 60.0)},
        enabled=True,
    )

    @test_app.post("/api/research/query")
    def _query():
        return {"ok": True}

    client = TestClient(test_app)
    r1 = client.post("/api/research/query")
    assert r1.status_code == 200
    r2 = client.post("/api/research/query")
    assert r2.status_code == 429
    assert "Retry-After" in r2.headers
    body = r2.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    rate_limiter.reset()


def test_budget_ledger_records_spend_and_enforces_cap(tmp_path: Path):
    assert check_budget_available(tmp_path, 0.01) == 0.0
    cost = estimate_cost_usd("gpt-4o-mini", prompt_tokens=1000, completion_tokens=500)
    assert cost > 0

    state = record_spend_usd(tmp_path, 0.012)
    assert state["calls"] == 1
    assert state["total_usd"] >= 0.012

    with pytest.raises(AppException) as exc_info:
        check_budget_available(tmp_path, 0.01)
    assert exc_info.value.status_code == 429
    assert "budget exhausted" in exc_info.value.message.lower()

    # Budget <= 0 disables cap
    assert check_budget_available(tmp_path, 0.0) == 0.0


@pytest.mark.parametrize("content", ["{corrupt json", "[]", '{"total_usd": NaN, "calls": 1}', '{"calls": 1}'])
def test_unreadable_spend_record_blocks_calls_instead_of_resetting_the_cap(tmp_path: Path, content: str):
    ledger_file = tmp_path / "generator_spend.json"
    ledger_file.write_text(content, encoding="utf-8")
    with pytest.raises(AppException) as exc_info:
        check_budget_available(tmp_path, 1.0)
    assert exc_info.value.status_code == 503
    with pytest.raises(AppException):
        record_spend_usd(tmp_path, 0.25)
    assert ledger_file.read_text(encoding="utf-8") == content


def test_exhausted_budget_uses_the_documented_429_code(tmp_path: Path):
    record_spend_usd(tmp_path, 1.0)
    with pytest.raises(AppException) as exc_info:
        check_budget_available(tmp_path, 1.0)
    assert (exc_info.value.status_code, exc_info.value.code.value) == (429, "RATE_LIMITED")


def test_cost_estimate_never_undercharges_unlisted_models():
    """GPT-4 is not listed and costs $30/$60 per million tokens, so the fallback must cover it."""
    assert estimate_cost_usd("gpt-4", 1_000_000, 1_000_000) >= 90
    assert estimate_cost_usd("claude-opus-5-6", 1_000_000, 1_000_000) == 30.0
    assert estimate_cost_usd("claude-sonnet-5-6", 1_000_000, 1_000_000) == 12.0


_REPLY = {"choices": [{"message": {"content": "Accuracy is 91%."}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 500}}


def _call_hosted(monkeypatch, data_dir: Path, reply: dict = _REPLY, **settings):
    """Call the hosted generator with a canned reply; returns the answer and the number of paid requests."""
    sent = []

    class Reply:
        status_code = 200

        def json(self):
            return reply

    monkeypatch.setattr("httpx.Client.post", lambda self, url, headers=None, json=None: sent.append(url) or Reply())
    values = {"GENERATOR_PROVIDER": "openai", "GENERATOR_MODEL": "gpt-4o", "GENERATOR_API_KEY": "test-only", **settings}
    passage = RetrievalPassage(
        chunk_id="c", paper_id="p", paper_title="T", page_number=1, section_title="results", text="Accuracy is 91%.", score=0.9
    )
    try:
        answer = AssistantService._call_hosted_generator(
            "q", [passage], "concise", Settings(DATA_DIR=data_dir, _env_file=None, **values)
        )
    except AppException as exc:
        answer = exc
    return answer, len(sent)


def test_paid_answer_survives_a_spend_record_that_cannot_be_written(tmp_path: Path, monkeypatch):
    def deny(self, target):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(Path, "replace", deny)
    assert _call_hosted(monkeypatch, tmp_path) == ("Accuracy is 91%.", 1)


def test_billed_reply_without_text_is_counted(tmp_path: Path, monkeypatch):
    empty = {"choices": [{"message": {"content": ""}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 4096}}
    answer, _ = _call_hosted(monkeypatch, tmp_path, empty)
    assert answer.status_code == 502
    assert record_spend_usd(tmp_path, 0.0)["total_usd"] == estimate_cost_usd("gpt-4o", 1000, 4096)


@pytest.mark.parametrize("usage", [None, [], {}, {"prompt_tokens": None}])
def test_reply_without_token_counts_is_still_charged(tmp_path: Path, monkeypatch, usage):
    answer, _ = _call_hosted(monkeypatch, tmp_path, {**_REPLY, "usage": usage})
    assert answer == "Accuracy is 91%."
    assert record_spend_usd(tmp_path, 0.0)["total_usd"] > 0


@pytest.mark.parametrize(
    ("base_url", "is_free"),
    [
        ("http://127.0.0.1:11434/v1", True),
        ("http://localhost:1234/v1", True),
        ("http://[::1]:8080/v1", True),
        ("https://localhost.example.com/v1", False),
        ("", False),
    ],
)
def test_only_models_on_this_computer_are_outside_the_budget(tmp_path: Path, monkeypatch, base_url: str, is_free: bool):
    record_spend_usd(tmp_path, 5.0)
    answer, paid_calls = _call_hosted(monkeypatch, tmp_path, GENERATOR_BASE_URL=base_url, GENERATOR_BUDGET_USD=5.0)
    assert (answer == "Accuracy is 91%.", paid_calls) == (is_free, int(is_free))
    assert record_spend_usd(tmp_path, 0.0)["total_usd"] == 5.0


def test_blocked_request_keeps_its_id_security_headers_and_log_line(client, monkeypatch, caplog):
    """The limiter runs inside the request context, like every other error."""
    monkeypatch.setattr(rate_limiter, "check", lambda *args: (False, 7))
    # Running migrations in the fixture disables loggers that already exist
    monkeypatch.setattr(logging.getLogger("researchmind.main"), "disabled", False)
    with caplog.at_level("INFO"):
        blocked = client.post("/api/research/query", json={}, headers={"X-Request-ID": "trace-me"})
    assert (blocked.status_code, blocked.headers["Retry-After"]) == (429, "7")
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert blocked.json()["error"]["request_id"] == "trace-me" == blocked.headers["X-Request-ID"]
    assert blocked.headers["X-Content-Type-Options"] == "nosniff"
    assert any("trace-me" in str(vars(record)) for record in caplog.records)


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", "evil.example:8000"])
def test_requests_for_a_foreign_host_name_are_refused(client, host: str):
    """DNS rebinding: a website that points its own name at 127.0.0.1 must not reach the papers."""
    assert client.get("/api/workspaces", headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:5173", "[::1]:8000"])
def test_requests_for_this_computer_are_served(client, host: str):
    assert client.get("/api/workspaces", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "sentence",
    [
        "Our model reaches 91.2, outperforming BERT (arXiv:1810.04805) by 2.1 points.",
        "Our model reaches 91.2, outperforming BERT (Devlin et al., arXiv:1810.04805) by 2.1 points.",
        "The effect matches earlier work (doi: 10.1000/182) on the same corpus.",
        "The effect matches earlier work (Smith, J. Test., vol. 3, no. 2) on the same corpus.",
        "The corpus (published in 2019) contains 11,020 citation instances.",
    ],
)
def test_findings_that_cite_a_paper_are_not_metadata(sentence: str):
    assert is_metadata_sentence(sentence) is False


@pytest.mark.parametrize(
    "sentence",
    [
        "arXiv:1706.03762v5 [cs.CL] 6 Dec 2017",
        "Journal of Testing, Vol. 75, No. 9 (2025), pp. 1-9.",
        "Journal of Testing 2019, doi: 10.1000/182",
        "(Published in the Journal of Testing, 2019.)",
        "Authors (This article was published in the Journal of Testing.",
    ],
)
def test_publication_notes_are_still_metadata(sentence: str):
    assert is_metadata_sentence(sentence) is True


@pytest.mark.parametrize("address", ["192.168.1.20", "10.0.0.5", "2001:db8::1", "::ffff:192.168.1.20"])
def test_other_computers_are_refused_while_login_is_off(client, address: str):
    """`uvicorn --host 0.0.0.0` started by hand skips the startup check, so each request is checked too."""
    with TestClient(client.app, client=(address, 50000)) as remote:
        refused = remote.get("/api/workspaces", headers={"X-Request-ID": "lan-probe"})
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "FORBIDDEN"
    assert refused.json()["error"]["request_id"] == "lan-probe" == refused.headers["X-Request-ID"]


@pytest.mark.parametrize("address", ["127.0.0.1", "127.8.8.8", "::1", "::ffff:127.0.0.1"])
def test_this_computer_is_served_while_login_is_off(client, address: str):
    with TestClient(client.app, client=(address, 50000)) as local:
        assert local.get("/api/workspaces").status_code == 200


def test_other_computers_reach_the_login_check_when_login_is_on(client, isolated_env, monkeypatch):
    monkeypatch.setattr(isolated_env["settings"], "AUTH_ENABLED", True)
    with TestClient(client.app, client=("192.168.1.20", 50000)) as remote:
        assert remote.get("/api/workspaces").status_code != 403
