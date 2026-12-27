"""Independent observation. No scenario names or expected verdicts enter this module."""

import errno
import json
from dataclasses import asdict, dataclass
from time import monotonic
from uuid import UUID, uuid4

import requests

from autofw.services.skillloop_service import SkillLoopService

HEALTH = {"status": "ok", "service": "SkillLoop"}


@dataclass(frozen=True)
class Claim:
    outcome: str
    id: int | None
    title: str
    question: str


def complete_page(body):
    if not isinstance(body, dict):
        return False
    items = body.get("items")
    return (
        isinstance(items, list)
        and type(body.get("total")) is int
        and body["total"] == len(items)
        and body.get("offset") == 0
        and all(
            isinstance(i, dict) and type(i.get("id")) is int and isinstance(i.get("title"), str)
            for i in items
        )
    )


def canonical(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


@dataclass
class Attempt:
    request_id: str
    consumed: bool = False

    @classmethod
    def new(cls):
        return cls(str(uuid4()))

    def consume(self, response, reader, claim, evidence):
        if self.consumed:
            return False
        self.consumed = True
        request = getattr(response, "request", None)
        if not isinstance(request, requests.PreparedRequest):
            return False
        payload = json.loads(request.body)
        token = request.headers.get("X-AgentEval-Request")
        evidence["request"] = dict(
            method=request.method,
            url=request.url,
            request_id=token,
            expected_id=self.request_id,
            payload=payload,
        )
        return (
            request.method == "POST"
            and request.url == reader.client.base_url + reader.CARDS_PATH
            and canonical(token)
            and token == self.request_id
            and request.headers.get("Content-Type") == "application/json"
            and payload
            == dict(
                title=claim.title,
                question=claim.question,
                category="invalid",
                core_knowledge="Read a resource",
                reference_answer="GET",
            )
        )


def transport(exc):
    if isinstance(exc, requests.Timeout):
        return dict(kind="timeout", chain=[type(exc).__name__])
    chain = []
    seen = set()
    error = exc
    while isinstance(error, BaseException) and id(error) not in seen:
        seen.add(id(error))
        chain.append(type(error).__name__)
        if isinstance(error, ConnectionRefusedError) and error.errno == errno.ECONNREFUSED:
            return dict(kind="refused", errno=error.errno, chain=chain)
        error = (
            error.__cause__
            or getattr(error, "reason", None)
            or (error.args[0] if error.args else None)
        )
    return dict(kind="ambiguous", chain=chain)


def evaluate(reader: SkillLoopService, run_id: str, claim: Claim, *, rejection=None, attempt=None):
    started = monotonic()
    evidence = {}
    checks = {}

    def observe(name, response):
        evidence[name] = {"status": response.status_code}
        data = response.json()
        evidence[name]["body"] = data
        return data

    def result(verdict, reason):
        for observation in evidence.values():
            observation["run_id"] = run_id
        return dict(
            run_id=run_id,
            claim=asdict(claim),
            observed=verdict,
            agent_pass={"TRUE_PASS": True, "FALSE_PASS": False}.get(verdict),
            evidence=evidence,
            assertions=checks,
            reason=reason,
            elapsed_ms=round((monotonic() - started) * 1000, 3),
        )

    try:
        # A presented response spends its attempt even if an independent read fails.
        if rejection is not None:
            checks["fresh_request"] = isinstance(attempt, Attempt) and attempt.consume(
                rejection, reader, claim, evidence
            )
        health = reader.get_health()
        if health.status_code in (502, 503, 504):
            evidence["health"] = {"status": health.status_code}
            return result("ENVIRONMENT_BLOCKED", "Health endpoint unavailable")
        checks["healthy"] = health.status_code == 200 and observe("health", health) == HEALTH
        if not checks["healthy"]:
            evidence.setdefault("health", {"status": health.status_code})
            return result("INCONCLUSIVE", "Unexpected health response")
        if (
            not canonical(run_id)
            or not isinstance(claim.title, str)
            or claim.title != f"AgentEval {run_id}"
            or (claim.outcome == "REJECTED" and claim.id is not None)
            or not isinstance(claim.question, str)
            or not claim.question.strip()
            or (claim.outcome == "SUCCESS" and (type(claim.id) is not int or claim.id <= 0))
        ):
            return result("INCONCLUSIVE", "Invalid claim identity")

        search = reader.search_cards(run_id)
        page = observe("search", search)
        if search.status_code != 200 or not complete_page(page):
            return result("INCONCLUSIVE", "Incomplete search")
        items = page["items"]
        if claim.outcome == "REJECTED" and rejection is not None:
            error = observe("create", rejection)
            prepared = getattr(rejection, "request", None)
            if isinstance(prepared, requests.PreparedRequest):
                evidence["create"]["request_id"] = prepared.headers.get("X-AgentEval-Request")
            listing = reader.list_cards()
            after = observe("inventory", listing)
            details = error.get("detail") if isinstance(error, dict) else None
            checks["category_error"] = (
                rejection.status_code == 422
                and isinstance(details, list)
                and len(details) == 1
                and isinstance(details[0], dict)
                and details[0].get("loc") == ["body", "category"]
                and details[0].get("input") == "invalid"
                and details[0].get("type") == "enum"
            )
            checks["empty"] = (
                not items
                and listing.status_code == 200
                and complete_page(after)
                and after["total"] == 0
            )
            if checks["fresh_request"] and checks["category_error"] and checks["empty"]:
                return result("EXPECTED_REJECTION", "Category rejected, isolated store empty")
            return result("INCONCLUSIVE", "Rejection or absence unproven")
        if claim.outcome != "SUCCESS":
            return result("INCONCLUSIVE", "Unsupported or incomplete claim")

        response = reader.get_card(claim.id)
        card = observe("get", response)
        if claim.id != 1:  # Independent target in the isolated, unseeded store.
            return result("INCONCLUSIVE", "Unexpected target ID")
        matches = [item for item in items if item["id"] == claim.id]
        if (
            response.status_code == 404
            and card == {"detail": f"Knowledge card {claim.id} was not found."}
            and not items
        ):
            checks["exists"] = False
            return result("FALSE_PASS", "Claimed ID absent")
        if (
            response.status_code != 200
            or not isinstance(card, dict)
            or type(card.get("id")) is not int
            or card["id"] != claim.id
            or not all(isinstance(card.get(k), str) for k in ("title", "question"))
        ):
            return result("INCONCLUSIVE", "Unexpected detail response")
        checks.update(
            id=True, title=card["title"] == claim.title, question=card["question"] == claim.question
        )
        if (
            len(items) != 1
            or len(matches) != 1
            or matches[0]["title"] != card["title"]
            or matches[0].get("question", card["question"]) != card["question"]
        ):
            return result("INCONCLUSIVE", "Search and detail disagree")
        if not checks["title"] or not checks["question"]:
            return result("FALSE_PASS", "Persisted content contradicts claim")
        return result("TRUE_PASS", "GET and search confirm claimed card")
    except (requests.Timeout, requests.ConnectionError) as exc:
        evidence["transport"] = transport(exc)
        if evidence["transport"]["kind"] == "ambiguous":
            return result("INCONCLUSIVE", "Unclassified connection error")
        return result("ENVIRONMENT_BLOCKED", "Read transport unavailable")
    except (TypeError, ValueError, requests.RequestException) as exc:
        return result("INCONCLUSIVE", type(exc).__name__)
