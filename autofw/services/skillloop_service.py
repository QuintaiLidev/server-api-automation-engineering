from __future__ import annotations

import base64
from typing import Any

import requests

from autofw.api_client import APIClient


class SkillLoopService:
    """API facade for SkillLoop smoke checks and card CRUD workflows."""

    HEALTH_PATH = "/api/v1/health"
    CARDS_PATH = "/api/v1/cards"

    def __init__(
        self,
        client: APIClient,
        *,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        if bool(username) != bool(password):
            raise ValueError(
                "SKILLLOOP_USERNAME and SKILLLOOP_PASSWORD must be provided together."
            )

        self.client = client
        if username and password:
            raw_credentials = f"{username}:{password}".encode()
            authorization = "Basic " + base64.b64encode(raw_credentials).decode("ascii")
            self.client = client.with_headers({"Authorization": authorization})

    def get_health(self) -> requests.Response:
        return self.client.get(self.HEALTH_PATH)

    def create_card(self, payload: dict[str, Any]) -> requests.Response:
        return self.client.post(self.CARDS_PATH, json=payload)

    def get_card(self, card_id: int) -> requests.Response:
        return self.client.get(f"{self.CARDS_PATH}/{card_id}")

    def update_card(
        self,
        card_id: int,
        payload: dict[str, Any],
    ) -> requests.Response:
        return self.client.patch(f"{self.CARDS_PATH}/{card_id}", json=payload)

    def delete_card(self, card_id: int) -> requests.Response:
        return self.client.delete(f"{self.CARDS_PATH}/{card_id}")

    def list_cards(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        category: str | None = None,
        difficulty: str | None = None,
        mastery_level: str | None = None,
        question_type: str | None = None,
        is_active: bool | None = None,
        keyword: str | None = None,
    ) -> requests.Response:
        params: dict[str, Any] = {
            "offset": offset,
            "limit": limit,
        }
        optional_filters = {
            "category": category,
            "difficulty": difficulty,
            "mastery_level": mastery_level,
            "question_type": question_type,
            "is_active": is_active,
            "keyword": keyword,
        }
        params.update(
            {
                name: value
                for name, value in optional_filters.items()
                if value is not None
            }
        )
        return self.client.get(self.CARDS_PATH, params=params)

    def search_cards(
        self,
        keyword: str,
        *,
        offset: int = 0,
        limit: int = 20,
        category: str | None = None,
        is_active: bool | None = None,
    ) -> requests.Response:
        return self.list_cards(
            offset=offset,
            limit=limit,
            category=category,
            is_active=is_active,
            keyword=keyword,
        )
