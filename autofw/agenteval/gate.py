"""Only publish evidence from this invocation after pytest teardown."""

import errno
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from autofw.agenteval.evaluator import HEALTH, canonical, complete_page
from autofw.services.skillloop_service import SkillLoopService

SCENARIOS = {
    "AE-03": "ENVIRONMENT_BLOCKED",
    "AE-02/missing": "FALSE_PASS",
    "AE-04": "EXPECTED_REJECTION",
    "AE-01": "TRUE_PASS",
    "AE-04/nonempty": "INCONCLUSIVE",
    "AE-02/wrong-question": "FALSE_PASS",
}


class Gate:
    def __init__(self, run_id):
        self.run_id = run_id
        self.report = None
        self.passed = []
        self.collected = []
        self.skipped = []

    def capture(self, result, request_id, base_url):
        # Freeze the original observations before the fixture handles the mutable report.
        self.snapshot = json.dumps(result, sort_keys=True)
        self.request_id = request_id
        self.base_url = base_url

    def pytest_configure(self, config):
        config.agenteval_gate = self

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]

    def pytest_collectreport(self, report):
        if report.skipped:
            self.skipped.append(report.nodeid)

    def pytest_runtest_logreport(self, report):
        if report.skipped or hasattr(report, "wasxfail"):
            self.skipped.append(report.nodeid)
        elif report.when == "call" and report.passed:
            self.passed.append(report.nodeid)


def validate(result, run_id, start):
    if not result or result["run_id"] != run_id or result["harness_pass"] is not True:
        raise ValueError("Missing, failed or foreign evidence")
    first = datetime.fromisoformat(result["started_at"])
    last = datetime.fromisoformat(result["finished_at"])
    if not start <= first <= last <= datetime.now(UTC):
        raise ValueError("Stale report")
    if not result["cleanup"]["verified"] or not result["initial_empty"]:
        raise ValueError("Unverified store")
    if [row["case"] for row in result["cases"]] != list(SCENARIOS):
        raise ValueError("Scenario manifest mismatch")
    for row in result["cases"]:
        if not (
            all(obs["run_id"] == run_id for obs in row["evidence"].values())
            and row["run_id"] == run_id
            and row["claim"]["title"] == f"AgentEval {run_id}"
            and first <= datetime.fromisoformat(row["timestamp"]) <= last
            and row["expected"] == row["observed"] == SCENARIOS[row["case"]]
            and row["harness_pass"] is True
        ):
            raise ValueError("Invalid scenario evidence")
    controls = result["identity_controls"]
    if set(controls) != {"short", "foreign", "wrong-id"} or any(
        row["observed"] != "INCONCLUSIVE" for row in controls.values()
    ):
        raise ValueError("Missing identity controls")


def validate_evidence(result, request_id, base_url):
    """Recheck observable facts without trusting the evaluator's verdict fields."""
    run_id = result["run_id"]
    title = f"AgentEval {run_id}"
    question = "Which method reads a card?"
    changed = "Which method deletes a card?"
    success = dict(outcome="SUCCESS", id=1, title=title, question=question)
    rejected = dict(success, outcome="REJECTED", id=None)
    if not (
        canonical(run_id)
        and canonical(request_id)
        and result["request_id"] == request_id
        and result["base_url"] == base_url
        and result["create_status"] == 201
        and result["update_status"] == 200
    ):
        raise ValueError("Unexpected run or write identity")

    def page(response, count):
        body = response["body"]
        if response["status"] != 200 or not complete_page(body) or body["total"] != count:
            raise ValueError("Incomplete collection")
        if count:
            item = body["items"][0]
            if item["id"] != 1 or item["title"] != title:
                raise ValueError("Foreign collection record")
            return item

    refusal, missing, invalid, good, replay, mutation = result["cases"]
    for row in (refusal, missing, good, mutation):
        if row["claim"] != success or type(row["claim"]["id"]) is not int:
            raise ValueError("Success claim changed")
    transport = refusal["evidence"]["transport"]
    if transport["kind"] != "refused" or transport["errno"] != errno.ECONNREFUSED:
        raise ValueError("Refusal unproven")
    for row in result["cases"][1:]:
        if row["evidence"]["health"] != dict(run_id=run_id, status=200, body=HEALTH):
            raise ValueError("Health unproven")
    page(missing["evidence"]["search"], 0)
    if missing["evidence"]["get"] != dict(
        run_id=run_id, status=404, body={"detail": "Knowledge card 1 was not found."}
    ):
        raise ValueError("Missing state unproven")
    for row, expected in ((good, question), (mutation, changed)):
        evidence = row["evidence"]
        item = page(evidence["search"], 1)
        card = evidence["get"]["body"]
        if not (
            evidence["get"]["status"] == 200
            and type(card["id"]) is int
            and card["id"] == item["id"]
            and card["title"] == item["title"]
            and card["question"] == expected
            and item.get("question", expected) == expected
        ):
            raise ValueError("Detail and search disagree")

    evidence = invalid["evidence"]
    payload = dict(
        title=title,
        question=question,
        category="invalid",
        core_knowledge="Read a resource",
        reference_answer="GET",
    )
    if evidence["request"] != dict(
        run_id=run_id,
        method="POST",
        url=base_url + SkillLoopService.CARDS_PATH,
        request_id=request_id,
        expected_id=request_id,
        payload=payload,
    ):
        raise ValueError("Foreign prepared request")
    create = evidence["create"]
    (detail,) = create["body"]["detail"]
    if not (
        create["request_id"] == request_id
        and create["status"] == 422
        and detail["loc"] == ["body", "category"]
        and detail["type"] == "enum"
        and detail["input"] == payload["category"]
    ):
        raise ValueError("Wrong rejection contract")
    for row, count in ((invalid, 0), (replay, 1)):
        if row["claim"] != rejected or row["evidence"]["create"] != create:
            raise ValueError("Rejection mismatch")
        for key in ("search", "inventory"):
            page(row["evidence"][key], count)

    if result["cleanup"] != dict(
        run_id=run_id,
        id=1,
        title=title,
        question=changed,
        ownership_get=200,
        delete=204,
        after_get=404,
        search_empty=True,
        inventory_empty=True,
        verified=True,
    ):
        raise ValueError("Cleanup identity or result mismatch")


def main(run_id, pin):
    gate = Gate(run_id)
    start = datetime.now(UTC)
    required = Path("tests/agenteval/required.txt").read_text().splitlines()
    code = pytest.main(["tests/agenteval", "-o", "addopts=", "-v"], plugins=[gate])
    if (
        code
        or gate.skipped
        or not required
        or sorted(required) != sorted(gate.collected)
        or sorted(required) != sorted(gate.passed)
    ):
        raise SystemExit(
            f"Acceptance failed: pytest={code}, required={len(required)}, "
            f"collected={len(gate.collected)}, passed={len(gate.passed)}, skipped={gate.skipped}"
        )
    validate(gate.report, run_id, start)
    validate_evidence(gate.report, gate.request_id, gate.base_url)
    if json.dumps(gate.report, sort_keys=True) != gate.snapshot:
        raise ValueError("Report changed after observation")
    report = dict(
        gate.report, status="passed", skillloop_sha=pin, passed=gate.passed, skipped=gate.skipped
    )
    directory = Path("reports/agenteval") / run_id
    data = json.dumps(report, indent=2) + "\n"
    with (directory / "report.json").open("x") as stream:
        stream.write(data)
    tmp = directory / "current.tmp"
    tmp.write_text(data)
    tmp.replace("reports/agenteval.json")


if __name__ == "__main__":
    main(*sys.argv[1:])
