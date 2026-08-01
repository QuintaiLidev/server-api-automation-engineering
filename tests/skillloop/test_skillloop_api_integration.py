from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import pytest
import requests

from autofw.api_client import APIClient
from autofw.services.skillloop_service import SkillLoopService
from autofw.utils.response_builder import build_response

ENABLED_VALUES = {"1", "true", "yes", "on"}


def integration_enabled() -> bool:
    return (
        os.getenv("SKILLLOOP_INTEGRATION_ENABLED", "").strip().lower()
        in ENABLED_VALUES
    )


def response_summary(response: requests.Response) -> str:
    return response.text.replace("\n", " ")[:500]


@pytest.fixture(scope="module")
def skillloop_service() -> SkillLoopService:
    if not integration_enabled():
        pytest.skip("SKILLLOOP_INTEGRATION_ENABLED is not enabled.")

    base_url = os.getenv("SKILLLOOP_BASE_URL", "").strip()
    if not base_url:
        pytest.skip("SKILLLOOP_BASE_URL is not configured.")

    username = os.getenv("SKILLLOOP_USERNAME") or None
    password = os.getenv("SKILLLOOP_PASSWORD") or None
    timeout = int(os.getenv("SKILLLOOP_TIMEOUT", "10"))
    client = APIClient(
        base_url=base_url,
        timeout=timeout,
        retries=1,
        backoff=0.2,
    )
    return SkillLoopService(
        client,
        username=username,
        password=password,
    )


@dataclass
class SkillLoopCrudContext:
    service: SkillLoopService
    run_id: str
    prefix: str
    title: str
    question: str
    run_tag: str
    created_card_ids: list[int] = field(default_factory=list)

    expected_titles: set[str] = field(default_factory=set)
    expected_questions: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.register_identity(title=self.title, question=self.question)

    def track(self, card_id: int) -> None:
        if card_id not in self.created_card_ids:
            self.created_card_ids.append(card_id)

    def register_identity(
        self,
        *,
        title: str | None = None,
        question: str | None = None,
    ) -> None:
        if title is not None:
            self.expected_titles.add(title)
        if question is not None:
            self.expected_questions.add(question)

    def owns(self, item: dict[str, Any]) -> bool:
        title = item.get("title")
        question = item.get("question")
        tags = item.get("tags")
        return (
            isinstance(title, str)
            and self.run_id in title
            and title in self.expected_titles
        ) or (
            isinstance(question, str)
            and self.run_id in question
            and question in self.expected_questions
        ) or (
            isinstance(tags, list)
            and self.run_id in self.run_tag
            and self.run_tag in tags
        )


def valid_card_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def search_owned_cards(
    context: SkillLoopCrudContext,
    *,
    phase: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    try:
        response = context.service.search_cards(context.run_id, limit=100)
    except Exception as exc:
        return [], [f"{phase} search raised {type(exc).__name__}: {exc}"]

    if response.status_code != 200:
        return [], [
            f"{phase} search returned {response.status_code}: "
            f"{response_summary(response)}"
        ]

    try:
        body = response.json()
    except ValueError as exc:
        return [], [f"{phase} search returned invalid JSON: {exc}"]

    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return [], [f"{phase} search response has no items list: {body}"]

    return [
        item
        for item in items
        if isinstance(item, dict) and context.owns(item)
    ], []


def cleanup_skillloop_cards(context: SkillLoopCrudContext) -> list[str]:
    cleanup_errors: list[str] = []

    for card_id in reversed(context.created_card_ids):
        try:
            detail_response = context.service.get_card(card_id)
        except Exception as exc:
            cleanup_errors.append(
                f"tracked card_id={card_id} identity check raised "
                f"{type(exc).__name__}: {exc}"
            )
            continue
        if detail_response.status_code == 404:
            continue
        if detail_response.status_code != 200:
            cleanup_errors.append(
                f"tracked card_id={card_id} identity check returned "
                f"{detail_response.status_code}: {response_summary(detail_response)}"
            )
            continue
        try:
            detail = detail_response.json()
        except ValueError as exc:
            cleanup_errors.append(
                f"tracked card_id={card_id} identity check returned invalid JSON: {exc}"
            )
            continue
        if (
            not isinstance(detail, dict)
            or detail.get("id") != card_id
            or not context.owns(detail)
        ):
            cleanup_errors.append(
                f"refused to delete tracked card_id={card_id}; "
                f"response does not prove current run ownership: {detail}"
            )
            continue
        try:
            delete_response = context.service.delete_card(card_id)
        except Exception as exc:
            cleanup_errors.append(
                f"tracked card_id={card_id} cleanup raised {type(exc).__name__}: {exc}"
            )
            continue
        if delete_response.status_code not in {204, 404}:
            cleanup_errors.append(
                f"tracked card_id={card_id} cleanup returned "
                f"{delete_response.status_code}: {response_summary(delete_response)}"
            )

    untracked_cards, search_errors = search_owned_cards(
        context,
        phase="fallback cleanup",
    )
    cleanup_errors.extend(search_errors)
    fallback_ids: set[int] = set()
    for item in untracked_cards:
        card_id = item.get("id")
        if not valid_card_id(card_id):
            cleanup_errors.append(
                f"run-owned card has invalid id and cannot be cleaned: {item}"
            )
            continue
        if card_id in fallback_ids:
            continue
        fallback_ids.add(card_id)
        try:
            delete_response = context.service.delete_card(card_id)
        except Exception as exc:
            cleanup_errors.append(
                f"run-owned card_id={card_id} cleanup raised {type(exc).__name__}: {exc}"
            )
            continue
        if delete_response.status_code not in {204, 404}:
            cleanup_errors.append(
                f"run-owned card_id={card_id} cleanup returned "
                f"{delete_response.status_code}: {response_summary(delete_response)}"
            )

    remaining_cards, verification_errors = search_owned_cards(
        context,
        phase="post-cleanup verification",
    )
    cleanup_errors.extend(verification_errors)
    if remaining_cards:
        cleanup_errors.append(f"run-owned test cards remain: {remaining_cards}")
    return cleanup_errors


@pytest.fixture()
def skillloop_crud_context(
    skillloop_service: SkillLoopService,
) -> SkillLoopCrudContext:
    run_id = str(uuid4())
    prefix = f"skillloop-e2e-{run_id}"
    context = SkillLoopCrudContext(
        service=skillloop_service,
        run_id=run_id,
        prefix=prefix,
        title=f"{prefix}-card",
        question=f"{prefix}: how should a CRUD workflow be verified?",
        run_tag=f"skillloop-e2e-run-{run_id}",
    )
    preflight_cards, preflight_errors = search_owned_cards(context, phase="preflight")
    assert not preflight_errors, " | ".join(preflight_errors)
    assert not preflight_cards, f"Pre-existing run-owned cards found: {preflight_cards}"
    print(f"[SkillLoop CRUD] prefix={prefix} residual_before=0")

    try:
        yield context
    finally:
        cleanup_errors = cleanup_skillloop_cards(context)
        if cleanup_errors:
            pytest.fail("SkillLoop cleanup failed: " + " | ".join(cleanup_errors))
        print(f"[SkillLoop CRUD] prefix={prefix} residual_after=0")


@pytest.mark.mock
@pytest.mark.service
def test_cleanup_recovers_untracked_card_using_exact_run_identity() -> None:
    run_id = "12345678-1234-5678-1234-567812345678"
    prefix = f"skillloop-e2e-{run_id}"

    class FakeSkillLoopService:
        def __init__(self) -> None:
            self.deleted_card_ids: list[int] = []
            self.cards = [
                {
                    "id": 501,
                    "title": f"{prefix}-card",
                    "question": f"{prefix}: create response was lost?",
                    "tags": [f"skillloop-e2e-run-{run_id}"],
                },
                {
                    "id": 999,
                    "title": f"Historical note mentioning {run_id}",
                    "question": "This is not the current test card.",
                    "tags": ["skillloop-e2e"],
                },
            ]

        def search_cards(self, keyword: str, *, limit: int) -> requests.Response:
            assert keyword == run_id
            assert limit == 100
            visible_cards = [
                item
                for item in self.cards
                if item["id"] not in self.deleted_card_ids
            ]
            return build_response(
                200,
                {
                    "items": visible_cards,
                    "total": len(visible_cards),
                    "limit": limit,
                    "offset": 0,
                },
            )

        def delete_card(self, card_id: int) -> requests.Response:
            self.deleted_card_ids.append(card_id)
            return build_response(204)

    service = FakeSkillLoopService()
    context = SkillLoopCrudContext(
        service=service,
        run_id=run_id,
        prefix=prefix,
        title=f"{prefix}-card",
        question=f"{prefix}: create response was lost?",
        run_tag=f"skillloop-e2e-run-{run_id}",
    )

    cleanup_errors = cleanup_skillloop_cards(context)

    assert cleanup_errors == []
    assert service.deleted_card_ids == [501]
    assert 999 not in service.deleted_card_ids


@pytest.mark.mock
@pytest.mark.service
def test_cleanup_refuses_tracked_id_without_current_run_identity() -> None:
    run_id = "87654321-4321-8765-4321-876543218765"
    prefix = f"skillloop-e2e-{run_id}"
    unrelated_card = {
        "id": 999,
        "title": f"Historical note mentioning {run_id}",
        "question": "This card existed outside the current test run.",
        "tags": ["skillloop-e2e"],
    }

    class FakeSkillLoopService:
        def __init__(self) -> None:
            self.deleted_card_ids: list[int] = []

        def get_card(self, card_id: int) -> requests.Response:
            assert card_id == 999
            return build_response(200, unrelated_card)

        def search_cards(self, keyword: str, *, limit: int) -> requests.Response:
            assert keyword == run_id
            assert limit == 100
            return build_response(
                200,
                {
                    "items": [unrelated_card],
                    "total": 1,
                    "limit": limit,
                    "offset": 0,
                },
            )

        def delete_card(self, card_id: int) -> requests.Response:
            self.deleted_card_ids.append(card_id)
            return build_response(204)

    service = FakeSkillLoopService()
    context = SkillLoopCrudContext(
        service=service,
        run_id=run_id,
        prefix=prefix,
        title=f"{prefix}-card",
        question=f"{prefix}: current test question?",
        run_tag=f"skillloop-e2e-run-{run_id}",
    )
    context.track(999)

    cleanup_errors = cleanup_skillloop_cards(context)

    assert any(
        "refused to delete tracked card_id=999" in error
        for error in cleanup_errors
    )
    assert service.deleted_card_ids == []


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.skillloop
def test_skillloop_health_contract(skillloop_service: SkillLoopService) -> None:
    response = skillloop_service.get_health()

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "SkillLoop",
    }


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.skillloop
def test_skillloop_cards_list_contract(skillloop_service: SkillLoopService) -> None:
    response = skillloop_service.list_cards(limit=1)

    assert response.status_code == 200
    body = response.json()
    assert set(("items", "total", "limit", "offset")) <= body.keys()
    assert isinstance(body["items"], list)
    assert isinstance(body["total"], int)
    assert body["limit"] == 1
    assert body["offset"] == 0


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.skillloop
def test_skillloop_full_card_crud_workflow(
    skillloop_crud_context: SkillLoopCrudContext,
) -> None:
    context = skillloop_crud_context
    service = context.service

    health = service.get_health()
    assert health.status_code == 200, response_summary(health)
    assert health.json() == {"status": "ok", "service": "SkillLoop"}

    create_payload = {
        "title": context.title,
        "category": "http_api_testing",
        "difficulty": "medium",
        "question_type": "knowledge",
        "core_knowledge": f"{context.prefix} verifies the SkillLoop CRUD contract.",
        "question": context.question,
        "reference_answer": (
            "Create the card, read it, update it, find it through keyword search, "
            "delete it, and verify a 404 response."
        ),
        "scoring_rules": {"must_include": ["create", "update", "delete"]},
        "tags": ["skillloop-e2e", "crud", context.run_tag],
    }
    create_response = service.create_card(create_payload)
    assert create_response.status_code == 201, response_summary(create_response)
    created = create_response.json()
    card_id = created.get("id")
    card_id_is_valid = valid_card_id(card_id)
    if card_id_is_valid:
        context.track(card_id)

    assert card_id_is_valid, f"Create response returned invalid card id: {created}"
    assert created["title"] == context.title
    assert created["category"] == "http_api_testing"
    assert created["difficulty"] == "medium"
    assert created["question_type"] == "knowledge"
    assert created["question"] == create_payload["question"]
    assert created["core_knowledge"] == create_payload["core_knowledge"]
    assert created["reference_answer"] == create_payload["reference_answer"]
    assert created["scoring_rules"] == create_payload["scoring_rules"]
    assert created["tags"] == create_payload["tags"]
    assert created["mastery_level"] == "new"
    assert {"created_at", "updated_at"} <= created.keys()

    get_response = service.get_card(card_id)
    assert get_response.status_code == 200, response_summary(get_response)
    fetched = get_response.json()
    assert fetched["id"] == card_id
    assert fetched["title"] == context.title
    assert fetched["question"] == create_payload["question"]

    updated_title = f"{context.prefix}-updated"
    updated_question = f"{context.prefix}: updated CRUD verification question?"
    update_payload = {
        "title": updated_title,
        "question": updated_question,
        "reference_answer": "The update is visible through both detail and search APIs.",
        "tags": ["skillloop-e2e", "crud", "updated", context.run_tag],
    }
    context.register_identity(title=updated_title, question=updated_question)
    update_response = service.update_card(card_id, update_payload)
    assert update_response.status_code == 200, response_summary(update_response)
    updated = update_response.json()
    assert updated["id"] == card_id
    assert updated["title"] == updated_title
    assert updated["title"] != context.title
    assert updated["question"] == updated_question
    assert updated["question"] != create_payload["question"]
    assert updated["reference_answer"] == update_payload["reference_answer"]
    assert updated["tags"] == update_payload["tags"]

    persisted_response = service.get_card(card_id)
    assert persisted_response.status_code == 200, response_summary(persisted_response)
    persisted = persisted_response.json()
    assert persisted["id"] == card_id
    assert persisted["title"] == updated_title
    assert persisted["question"] == updated_question
    assert persisted["reference_answer"] == update_payload["reference_answer"]
    assert persisted["tags"] == update_payload["tags"]

    search_response = service.search_cards(
        context.run_id,
        limit=100,
        category="http_api_testing",
        is_active=True,
    )
    assert search_response.status_code == 200, response_summary(search_response)
    search_body = search_response.json()
    matching_items = [
        item for item in search_body["items"] if item.get("id") == card_id
    ]
    assert search_body["total"] >= 1
    assert len(matching_items) == 1
    assert matching_items[0]["title"] == updated_title

    delete_response = service.delete_card(card_id)
    assert delete_response.status_code == 204, response_summary(delete_response)
    assert delete_response.content == b""

    missing_response = service.get_card(card_id)
    assert missing_response.status_code == 404, response_summary(missing_response)

    residual_response = service.search_cards(context.run_id, limit=100)
    assert residual_response.status_code == 200, response_summary(residual_response)
    assert not any(
        item.get("id") == card_id
        for item in residual_response.json()["items"]
    )
