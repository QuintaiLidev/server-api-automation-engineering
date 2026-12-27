"""Unit-only malformed evidence and ownership guards. Real state tests live in test_lab."""

import pytest

from autofw.agenteval.evaluator import HEALTH, Claim, evaluate
from autofw.agenteval.lab import cleanup
from autofw.utils.response_builder import build_response


@pytest.mark.parametrize(
    "status, body",
    [
        (500, {}),
        (404, {"detail": "Not Found"}),
        (200, {"id": 1}),
        (200, {"id": 2, "title": "run", "question": "Q"}),
    ],
)
def test_unexplained_reads_are_inconclusive(status, body):
    class Reader:
        def get_health(self):
            return build_response(200, HEALTH)

        def search_cards(self, keyword):
            return build_response(200, {"items": [], "offset": 0, "total": 0})

        def get_card(self, card_id):
            return build_response(status, body)

    run_id = "69fe0070-6fb8-46bd-a640-8300a814a2c2"
    result = evaluate(Reader(), run_id, Claim("SUCCESS", 1, f"AgentEval {run_id}", "Q"))
    assert "get" in result["evidence"]
    assert result["observed"] == "INCONCLUSIVE"


def test_foreign_card_never_deleted():
    run_id = "69fe0070-6fb8-46bd-a640-8300a814a2c2"

    class Foreign:
        def get_card(self, card_id):
            return build_response(200, {"id": 1, "title": "other", "question": "Q"})

        def delete_card(self, card_id):
            pytest.fail("foreign delete")

    log = {"verified": False}
    cleanup(Foreign(), run_id, 1, f"AgentEval {run_id}", ("Q",), log)
    assert log == {"verified": False, "ownership_get": 200}
