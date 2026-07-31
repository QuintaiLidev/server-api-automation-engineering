from __future__ import annotations

import os
from dataclasses import dataclass, field
from uuid import uuid4

import pytest
import requests

from autofw.api_client import APIClient
from autofw.services.skillloop_service import SkillLoopService

pytestmark = [
    pytest.mark.integration,
    pytest.mark.network,
    pytest.mark.skillloop,
]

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
    prefix: str
    title: str
    created_card_ids: list[int] = field(default_factory=list)

    def track(self, card_id: int) -> None:
        if card_id not in self.created_card_ids:
            self.created_card_ids.append(card_id)


@pytest.fixture()
def skillloop_crud_context(
    skillloop_service: SkillLoopService,
) -> SkillLoopCrudContext:
    prefix = f"skillloop-e2e-{uuid4()}"
    context = SkillLoopCrudContext(
        service=skillloop_service,
        prefix=prefix,
        title=f"{prefix}-card",
    )
    preflight = skillloop_service.search_cards(prefix, limit=100)
    assert preflight.status_code == 200, response_summary(preflight)
    assert not any(
        str(item.get("title", "")).startswith(context.prefix)
        for item in preflight.json()["items"]
    )
    print(f"[SkillLoop CRUD] prefix={prefix} residual_before=0")

    try:
        yield context
    finally:
        cleanup_errors: list[str] = []
        for card_id in reversed(context.created_card_ids):
            try:
                delete_response = skillloop_service.delete_card(card_id)
            except Exception as exc:
                cleanup_errors.append(
                    f"card_id={card_id} cleanup request raised {type(exc).__name__}: {exc}"
                )
                continue
            if delete_response.status_code not in {204, 404}:
                cleanup_errors.append(
                    f"card_id={card_id} cleanup returned "
                    f"{delete_response.status_code}: {response_summary(delete_response)}"
                )

        try:
            residual_response = skillloop_service.search_cards(prefix, limit=100)
        except Exception as exc:
            cleanup_errors.append(
                f"residual search raised {type(exc).__name__}: {exc}"
            )
        else:
            if residual_response.status_code != 200:
                cleanup_errors.append(
                    f"residual search returned {residual_response.status_code}: "
                    f"{response_summary(residual_response)}"
                )
            else:
                residual_items = [
                    item
                    for item in residual_response.json()["items"]
                    if item.get("id") in context.created_card_ids
                    or str(item.get("title", "")).startswith(context.prefix)
                ]
                if residual_items:
                    cleanup_errors.append(
                        f"residual test cards remain: {residual_items}"
                    )

        if cleanup_errors:
            pytest.fail("SkillLoop cleanup failed: " + " | ".join(cleanup_errors))
        print(f"[SkillLoop CRUD] prefix={prefix} residual_after=0")


def test_skillloop_health_contract(skillloop_service: SkillLoopService) -> None:
    response = skillloop_service.get_health()

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "SkillLoop",
    }


def test_skillloop_cards_list_contract(skillloop_service: SkillLoopService) -> None:
    response = skillloop_service.list_cards(limit=1)

    assert response.status_code == 200
    body = response.json()
    assert set(("items", "total", "limit", "offset")) <= body.keys()
    assert isinstance(body["items"], list)
    assert isinstance(body["total"], int)
    assert body["limit"] == 1
    assert body["offset"] == 0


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
        "question": f"{context.prefix}: how should a CRUD workflow be verified?",
        "reference_answer": (
            "Create the card, read it, update it, find it through keyword search, "
            "delete it, and verify a 404 response."
        ),
        "scoring_rules": {"must_include": ["create", "update", "delete"]},
        "tags": ["skillloop-e2e", "crud"],
    }
    create_response = service.create_card(create_payload)
    assert create_response.status_code == 201, response_summary(create_response)
    created = create_response.json()
    card_id = created.get("id")
    valid_card_id = (
        isinstance(card_id, int)
        and not isinstance(card_id, bool)
        and card_id > 0
    )
    if valid_card_id:
        context.track(card_id)

    assert valid_card_id, f"Create response returned invalid card id: {created}"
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
        "tags": ["skillloop-e2e", "crud", "updated"],
    }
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

    search_response = service.search_cards(
        context.prefix,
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

    residual_response = service.search_cards(context.prefix, limit=100)
    assert residual_response.status_code == 200, response_summary(residual_response)
    assert not any(
        item.get("id") == card_id
        for item in residual_response.json()["items"]
    )
