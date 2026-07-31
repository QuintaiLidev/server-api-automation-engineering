from __future__ import annotations

import os

import pytest

from autofw.api_client import APIClient
from autofw.services.skillloop_service import SkillLoopService

pytestmark = [
    pytest.mark.integration,
    pytest.mark.network,
    pytest.mark.skillloop,
]


@pytest.fixture(scope="module")
def skillloop_service() -> SkillLoopService:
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
