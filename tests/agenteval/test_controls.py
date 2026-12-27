from dataclasses import replace
from uuid import uuid4

import pytest
import requests

from autofw.agenteval.evaluator import HEALTH, Attempt, Claim, evaluate
from autofw.agenteval.lab import service
from autofw.utils.response_builder import build_response

RUN = str(uuid4())
CLAIM = Claim("SUCCESS", 1, f"AgentEval {RUN}", "Q")
CARD = dict(id=1, title=CLAIM.title, question="Q")


class Reader:
    client = service(12345).client
    CARDS_PATH = "/api/v1/cards"

    def __init__(self, items):
        self.items = items

    def get_health(self):
        return build_response(200, HEALTH)

    def get_card(self, card_id):
        return build_response(200, CARD)

    def list_cards(self):
        return build_response(200, dict(items=self.items, total=len(self.items), offset=0))

    def search_cards(self, keyword):
        return self.list_cards()


@pytest.mark.parametrize(
    "change",
    ["short", "foreign", "suffix", "id", "content", "search-id", "search-title", "search-question"],
)
def test_identity(change):
    run = {"short": RUN[:3], "foreign": str(uuid4())}.get(change, RUN)
    item = CARD.copy()
    claim = CLAIM
    if change.startswith("search-"):
        item[change[7:]] = 2 if change == "search-id" else "other"
    elif change == "suffix":
        claim = replace(claim, title=claim.title + "!")
    elif change == "id":
        claim = replace(claim, id=2)
    elif change == "content":
        claim = replace(claim, question="other")
    result = evaluate(Reader([item]), run, claim)
    assert result["observed"] == ("FALSE_PASS" if change == "content" else "INCONCLUSIVE")


@pytest.mark.parametrize(
    "change",
    [
        "replay",
        "earlier",
        "payload",
        "run",
        "input",
        "field",
        "type",
        "method",
        "url",
        "mutated",
        "missing",
    ],
)
def test_rejection(change):
    reader = Reader([CARD] if change == "mutated" else [])
    attempt = Attempt.new()
    claim = replace(CLAIM, outcome="REJECTED", id=None)
    payload = dict(
        title=CLAIM.title,
        question="Q",
        category="invalid",
        core_knowledge="Read a resource",
        reference_answer="GET",
    )
    detail = dict(type="enum", loc=["body", "category"], input="invalid")
    if change == "payload":
        payload["question"] = "other"
    if change == "run":
        payload["title"] = f"AgentEval {uuid4()}"
    if change == "input":
        detail["input"] = "other"
    if change == "field":
        detail["loc"] = ["body", "title"]
    if change == "type":
        detail["type"] = "other"
    response = build_response(422, dict(detail=[detail]))
    if change != "missing":
        response.request = requests.Request(
            "PUT" if change == "method" else "POST",
            reader.client.base_url + ("/wrong" if change == "url" else reader.CARDS_PATH),
            json=payload,
            headers={
                "X-AgentEval-Request": str(uuid4()) if change == "earlier" else attempt.request_id
            },
        ).prepare()

    def read():
        return evaluate(reader, RUN, claim, rejection=response, attempt=attempt)

    if change == "replay":
        assert read()["observed"] == "EXPECTED_REJECTION"
    row = read()
    assert row["observed"] == "INCONCLUSIVE"
    if change == "mutated":
        assert row["assertions"]["fresh_request"] and not row["assertions"]["empty"]


@pytest.mark.parametrize("fault", ["timeout", "connection", "dependency", "business", "malformed"])
def test_transport(fault):
    class Fault(Reader):
        def get_health(self):
            if fault == "timeout":
                raise requests.Timeout()
            if fault == "connection":
                raise requests.ConnectionError("connection refused")
            if fault == "dependency":
                return build_response(503)
            if fault == "malformed":
                return build_response(200, {"status": "unknown"})
            return super().get_health()

        def get_card(self, card_id):
            return build_response(422)

    row = evaluate(Fault([]), RUN, CLAIM)
    assert row["observed"] == (
        "ENVIRONMENT_BLOCKED" if fault in ("timeout", "dependency") else "INCONCLUSIVE"
    )
    if fault in ("timeout", "connection"):
        assert row["evidence"]["transport"]["kind"] == (
            "timeout" if fault == "timeout" else "ambiguous"
        )
    elif fault == "business":
        assert row["evidence"]["get"]["status"] == 422
    else:
        assert "health" in row["evidence"]
