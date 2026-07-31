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
