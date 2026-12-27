"""Local synthetic actor, controls and teardown for a private SkillLoop process."""

import socket
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

import requests

from autofw.agenteval.evaluator import HEALTH, Attempt, Claim, canonical, complete_page, evaluate
from autofw.api_client import APIClient
from autofw.services.skillloop_service import SkillLoopService


class LocalSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False

    def request(self, *args, **kwargs):
        return super().request(*args, **{**kwargs, "allow_redirects": False})


def service(port):
    return SkillLoopService(
        APIClient(base_url=f"http://127.0.0.1:{port}", timeout=2, retries=0, session=LocalSession())
    )


@contextmanager
def server(sock, checkout):
    with TemporaryDirectory() as tmp:
        env = {
            "SKILLLOOP_DATABASE_URL": f"sqlite:///{tmp}/lab.db",
            "SKILLLOOP_AUTO_SEED_ON_STARTUP": "false",
        }
        command = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--fd",
            str(sock.fileno()),
            "--log-level",
            "warning",
        ]
        with subprocess.Popen(command, cwd=checkout, env=env, pass_fds=(sock.fileno(),)) as proc:
            try:
                deadline = monotonic() + 15
                while not sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
                    if proc.poll() is not None or monotonic() > deadline:
                        raise RuntimeError("SkillLoop startup failed")
                    sleep(0.05)
                yield
            finally:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()


def empty(response):
    return (
        response.status_code == 200
        and complete_page(response.json())
        and response.json()["total"] == 0
    )


def cleanup(actor, run_id, owned_id, title, questions, log):
    if owned_id is not None:
        response = actor.get_card(owned_id)
        log["ownership_get"] = response.status_code
        if response.status_code != 200:
            return
        card = response.json()
        if (
            type(owned_id) is not int
            or type(card.get("id")) is not int
            or card.get("id") != owned_id
            or card.get("title") != title
            or not canonical(run_id)
            or title != f"AgentEval {run_id}"
            or card.get("question") not in questions
        ):
            return
        log.update(run_id=run_id, id=owned_id, title=title, question=card["question"])
        log["delete"] = actor.delete_card(owned_id).status_code
        log["after_get"] = actor.get_card(owned_id).status_code
        if log["delete"] != 204 or log["after_get"] != 404:
            return
    log["search_empty"] = empty(actor.search_cards(run_id))
    log["inventory_empty"] = empty(actor.list_cards())
    log["verified"] = log["search_empty"] and log["inventory_empty"]


def now():
    return datetime.now(UTC).isoformat()


def run(checkout, run_id, *, capture=None):
    started = monotonic()
    attempt = Attempt.new()
    claim = Claim("SUCCESS", 1, f"AgentEval {run_id}", "Which method reads a card?")
    payload = dict(
        title=claim.title,
        question=claim.question,
        category="http_api_testing",
        core_knowledge="Read a resource",
        reference_answer="GET",
    )
    wrong = "Which method deletes a card?"
    cases = []
    teardown = {"verified": False}
    report = dict(
        run_id=run_id,
        started_at=now(),
        target="local SkillLoop HTTP / temporary SQLite",
        cases=cases,
        cleanup=teardown,
        harness_pass=False,
    )

    def check(case, expected, current=claim, rejection=None):
        timestamp = now()
        row = evaluate(reader, run_id, current, rejection=rejection, attempt=attempt)
        cases.append(
            dict(
                case=case,
                timestamp=timestamp,
                expected=expected,
                harness_pass=row["observed"] == expected,
                **row,
            )
        )

    owned_id = None
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            reader, actor = service(port), service(port)
            report["request_id"] = attempt.request_id
            report["base_url"] = reader.client.base_url
            # Reserved but not yet listening. No race with another local process.
            check("AE-03", "ENVIRONMENT_BLOCKED")
            with server(sock, checkout):
                try:
                    health = actor.get_health()
                    report["initial_empty"] = empty(actor.list_cards())
                    if (
                        health.status_code != 200
                        or health.json() != HEALTH
                        or not report["initial_empty"]
                    ):
                        raise RuntimeError("Expected healthy, empty SkillLoop")
                    check("AE-02/missing", "FALSE_PASS")
                    actor.client.session.headers["X-AgentEval-Request"] = attempt.request_id
                    rejected = actor.create_card(dict(payload, category="invalid"))
                    del actor.client.session.headers["X-AgentEval-Request"]
                    check(
                        "AE-04",
                        "EXPECTED_REJECTION",
                        replace(claim, outcome="REJECTED", id=None),
                        rejected,
                    )
                    created = actor.create_card(payload)
                    report["create_status"] = created.status_code
                    if created.status_code != 201 or type(created.json().get("id")) is not int:
                        raise RuntimeError("Creation control failed")
                    owned_id = created.json()["id"]
                    check("AE-01", "TRUE_PASS")
                    if owned_id != claim.id or cases[-1]["observed"] != "TRUE_PASS":
                        raise RuntimeError("Cannot safely modify control card")
                    check(
                        "AE-04/nonempty",
                        "INCONCLUSIVE",
                        replace(claim, outcome="REJECTED", id=None),
                        rejected,
                    )
                    for label, identity, current in [
                        ("short", run_id[:3], claim),
                        ("foreign", str(uuid4()), claim),
                        ("wrong-id", run_id, replace(claim, id=owned_id + 1)),
                    ]:
                        control = evaluate(reader, identity, current)
                        report.setdefault("identity_controls", {})[label] = control
                        if control["observed"] != "INCONCLUSIVE":
                            raise RuntimeError("Identity guard failed")
                    updated = actor.update_card(owned_id, {"question": wrong})
                    report["update_status"] = updated.status_code
                    if updated.status_code != 200:
                        raise RuntimeError("Update control failed")
                    check("AE-02/wrong-question", "FALSE_PASS")
                finally:
                    cleanup(actor, run_id, owned_id, claim.title, (claim.question, wrong), teardown)
        report["harness_pass"] = teardown["verified"] and all(c["harness_pass"] for c in cases)
    except (RuntimeError, OSError, ValueError, AttributeError) as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    report.update(finished_at=now(), elapsed_ms=round((monotonic() - started) * 1000, 3))
    if capture is not None:
        capture(report, attempt.request_id, reader.client.base_url)
    return report
