from __future__ import annotations

import base64

import pytest

from autofw.api_client import APIClient
from autofw.services.skillloop_service import SkillLoopService
from autofw.utils.response_builder import build_response


def build_service(**credentials: str) -> SkillLoopService:
    client = APIClient(
        base_url="http://skillloop.test/",
        timeout=3,
        retries=0,
    )
    return SkillLoopService(client, **credentials)


@pytest.mark.mock
@pytest.mark.service
def test_health_uses_skillloop_health_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    service = build_service()
    captured: dict[str, object] = {}

    def fake_request(
        method: str,
        url: str,
        *,
        timeout: int,
        **kwargs: object,
    ):
        captured.update(method=method, url=url, timeout=timeout, kwargs=kwargs)
        return build_response(
            200,
            {"status": "ok", "service": "SkillLoop"},
            url=url,
        )

    monkeypatch.setattr(service.client.session, "request", fake_request)

    response = service.get_health()

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "SkillLoop"}
    assert captured["method"] == "GET"
    assert captured["url"] == "http://skillloop.test/api/v1/health"


@pytest.mark.mock
@pytest.mark.service
def test_list_cards_forwards_read_only_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    service = build_service()
    captured: dict[str, object] = {}

    def fake_request(
        method: str,
        url: str,
        *,
        timeout: int,
        **kwargs: object,
    ):
        captured.update(method=method, url=url, timeout=timeout, kwargs=kwargs)
        return build_response(
            200,
            {"items": [], "total": 0, "limit": 5, "offset": 10},
            url=url,
        )

    monkeypatch.setattr(service.client.session, "request", fake_request)

    response = service.list_cards(
        offset=10,
        limit=5,
        category="python",
        is_active=False,
    )

    assert response.status_code == 200
    assert captured["method"] == "GET"
    assert captured["url"] == "http://skillloop.test/api/v1/cards"
    assert captured["kwargs"] == {
        "params": {
            "offset": 10,
            "limit": 5,
            "category": "python",
            "is_active": False,
        }
    }


@pytest.mark.mock
@pytest.mark.service
def test_basic_auth_is_attached_to_session_without_changing_base_client() -> None:
    base_client = APIClient(
        base_url="http://skillloop.test",
        retries=0,
    )

    service = SkillLoopService(
        base_client,
        username="test-user",
        password="test-password",
    )

    encoded = service.client.session.headers["Authorization"].removeprefix("Basic ")
    assert base64.b64decode(encoded).decode("utf-8") == "test-user:test-password"
    assert "Authorization" not in base_client.session.headers


@pytest.mark.parametrize(
    ("username", "password"),
    [
        ("test-user", None),
        (None, "test-password"),
    ],
)
def test_basic_auth_requires_both_values(
    username: str | None,
    password: str | None,
) -> None:
    with pytest.raises(ValueError, match="must be provided together"):
        SkillLoopService(
            APIClient(base_url="http://skillloop.test"),
            username=username,
            password=password,
        )
@pytest.mark.mock
@pytest.mark.service
def test_card_crud_methods_forward_real_skillloop_routes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = build_service()
    calls: list[dict[str, object]] = []

    def fake_request(
        method: str,
        url: str,
        *,
        timeout: int,
        **kwargs: object,
    ):
        calls.append(
            {
                "method": method,
                "url": url,
                "timeout": timeout,
                "kwargs": kwargs,
            }
        )
        return build_response(200, {"id": 42}, url=url)

    monkeypatch.setattr(service.client.session, "request", fake_request)

    create_payload = {
        "title": "skillloop-e2e-unit",
        "category": "http_api_testing",
        "core_knowledge": "CRUD workflow",
        "question": "How is CRUD verified?",
        "reference_answer": "Create, read, update, search, and delete.",
    }
    update_payload = {
        "title": "skillloop-e2e-unit-updated",
        "tags": ["skillloop-e2e"],
    }

    service.create_card(create_payload)
    service.get_card(42)
    service.update_card(42, update_payload)
    service.delete_card(42)

    assert [call["method"] for call in calls] == [
        "POST",
        "GET",
        "PATCH",
        "DELETE",
    ]
    assert [call["url"] for call in calls] == [
        "http://skillloop.test/api/v1/cards",
        "http://skillloop.test/api/v1/cards/42",
        "http://skillloop.test/api/v1/cards/42",
        "http://skillloop.test/api/v1/cards/42",
    ]
    assert calls[0]["kwargs"] == {
        "json": create_payload,
        "data": None,
    }
    assert calls[1]["kwargs"] == {"params": None}
    assert calls[2]["kwargs"] == {"json": update_payload}
    assert calls[3]["kwargs"] == {}


@pytest.mark.mock
@pytest.mark.service
def test_search_cards_forwards_keyword_and_safe_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = build_service()
    captured: dict[str, object] = {}

    def fake_request(
        method: str,
        url: str,
        *,
        timeout: int,
        **kwargs: object,
    ):
        captured.update(method=method, url=url, timeout=timeout, kwargs=kwargs)
        return build_response(
            200,
            {"items": [], "total": 0, "limit": 100, "offset": 0},
            url=url,
        )

    monkeypatch.setattr(service.client.session, "request", fake_request)

    response = service.search_cards(
        "skillloop-e2e-unit",
        limit=100,
        category="http_api_testing",
        is_active=True,
    )

    assert response.status_code == 200
    assert captured["kwargs"] == {
        "params": {
            "offset": 0,
            "limit": 100,
            "category": "http_api_testing",
            "is_active": True,
            "keyword": "skillloop-e2e-unit",
        }
    }
