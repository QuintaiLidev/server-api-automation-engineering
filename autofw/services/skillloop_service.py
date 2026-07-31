from __future__ import annotations

import base64
from typing import Any

import requests

from autofw.api_client import APIClient


class SkillLoopService:
    """Read-only API facade used by the automation project."""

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

    def list_cards(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        category: str | None = None,
        is_active: bool | None = None,
    ) -> requests.Response:
        params: dict[str, Any] = {
            "offset": offset,
            "limit": limit,
        }
        if category is not None:
            params["category"] = category
        if is_active is not None:
            params["is_active"] = is_active
        return self.client.get(self.CARDS_PATH, params=params)
