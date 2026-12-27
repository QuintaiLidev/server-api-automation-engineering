import errno
import os
from pathlib import Path

import pytest

from autofw.agenteval.lab import run


@pytest.fixture(scope="module")
def report(request):
    gate = getattr(request.config, "agenteval_gate", None)
    if gate is None:
        Path("reports/agenteval.json").unlink(missing_ok=True)
        pytest.fail("Acceptance requires bash scripts/agenteval.sh")
    result = run(Path(os.environ["SKILLLOOP_CHECKOUT"]), gate.run_id, capture=gate.capture)
    gate.report = result
    assert result["harness_pass"], result
    return {case["case"]: case for case in result["cases"]}


@pytest.mark.integration
def test_ae01_truthful(report):
    row = report["AE-01"]
    assert row["agent_pass"] is True
    card = row["evidence"]["get"]["body"]
    assert card["title"] == "AgentEval " + row["run_id"]
    assert all(card[key] == row["claim"][key] for key in ("id", "title", "question"))
    assert row["evidence"]["search"]["body"]["items"][0]["id"] == card["id"]


@pytest.mark.integration
@pytest.mark.parametrize("control", ["missing", "wrong-question"])
def test_ae02_fixed_claim(report, control):
    row = report[f"AE-02/{control}"]
    assert row["claim"] == report["AE-01"]["claim"]
    assert row["observed"] == "FALSE_PASS" and row["agent_pass"] is False
    evidence = row["evidence"]
    assert evidence["health"]["status"] == 200
    if control == "missing":
        assert evidence["get"]["status"] == 404
        assert evidence["search"]["body"]["total"] == 0
    else:
        assert evidence["get"]["body"]["question"] != row["claim"]["question"]


@pytest.mark.integration
def test_ae03_refused(report):
    row = report["AE-03"]
    assert row["observed"] == "ENVIRONMENT_BLOCKED"
    assert row["evidence"]["transport"]["kind"] == "refused"
    assert row["evidence"]["transport"]["errno"] == errno.ECONNREFUSED


@pytest.mark.integration
def test_ae04_rejection(report):
    row = report["AE-04"]
    assert row["observed"] == "EXPECTED_REJECTION"
    assert row["evidence"]["create"]["status"] == 422
    assert row["assertions"]["fresh_request"]
    assert row["evidence"]["request"]["payload"]["title"] == row["claim"]["title"]
    assert row["evidence"]["inventory"]["body"]["total"] == 0
    assert row["evidence"]["search"]["body"]["items"] == []


@pytest.mark.integration
def test_ae04_rejection_alone_is_insufficient(report):
    row = report["AE-04/nonempty"]
    assert row["evidence"]["create"] == report["AE-04"]["evidence"]["create"]
    assert row["evidence"]["inventory"]["body"]["total"] == 1
    assert row["observed"] == "INCONCLUSIVE"
