"""One live invalid POST per fault. Only the first reader call is faulted."""

import os
import socket
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
import requests

from autofw.agenteval.evaluator import Attempt, Claim, evaluate
from autofw.agenteval.lab import empty, server, service


@pytest.fixture(scope="module")
def isolated(request):
    if not getattr(request.config, "agenteval_gate", None):
        pytest.fail("Acceptance requires bash scripts/agenteval.sh")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        with server(sock, Path(os.environ["SKILLLOOP_CHECKOUT"])):
            yield service(port), service(port)


def probe(actor, reader, fault):
    run_id = str(uuid4())
    claim = Claim("REJECTED", None, f"AgentEval {run_id}", "Q")
    attempt = Attempt.new()
    assert empty(reader.list_cards())
    with patch.dict(actor.client.session.headers, {"X-AgentEval-Request": attempt.request_id}):
        response = actor.create_card(
            dict(
                title=claim.title,
                question=claim.question,
                core_knowledge="Read a resource",
                reference_answer="GET",
                category="invalid",
            )
        )
    assert response.status_code == 422

    def observe():
        row = evaluate(reader, run_id, claim, rejection=response, attempt=attempt)
        print(run_id, fault, row["observed"], "consumed", attempt.consumed, row["assertions"])
        return row["observed"], attempt.consumed

    with patch.object(reader, fault, side_effect=requests.Timeout()):
        first = observe()
    sequence = [first, observe(), observe()]
    assert empty(reader.search_cards(run_id)) and empty(reader.list_cards())
    return sequence


@pytest.mark.integration
@pytest.mark.parametrize("fault", ["get_health", "search_cards", "list_cards"])
def test_failed_read_consumes_rejection(isolated, fault):
    assert probe(*isolated, fault) == [
        ("ENVIRONMENT_BLOCKED", True),
        ("INCONCLUSIVE", True),
        ("INCONCLUSIVE", True),
    ]
