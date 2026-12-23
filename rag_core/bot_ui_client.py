"""Owner-only Streamlit integration client. The adapter address is never user input."""

import re
from typing import TypedDict

import httpx

from .bot_config import Platform, parse_route
from .errors import RagError

BOT_ADMIN_ORIGIN = "http://127.0.0.1:8002"
UNAVAILABLE = "Local messaging adapter unavailable."


class BotStatus(TypedDict):
    configured: bool
    enabled: bool
    available: bool


class BotSettingsError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def scope_rows(platform: Platform, text: str) -> list[dict[str, str]]:
    fields = (
        ("user_id", "chat_id") if platform == "telegram" else ("user_id", "guild_id", "channel_id")
    )
    rows = [line.split() for line in text.splitlines() if line.strip()]
    if not 1 <= len(rows) <= 32 or any(
        len(row) != len(fields) or any(not re.fullmatch(r"[1-9][0-9]{0,19}", v) for v in row)
        for row in rows
    ):
        raise BotSettingsError("Enter 1–32 allowed scopes with decimal IDs in the indicated order.")
    return [dict(zip(fields, row, strict=True)) for row in rows]


class BotSettingsApi:
    def __init__(self, token: str, *, transport: httpx.BaseTransport | None = None):
        if not re.fullmatch(r"[0-9a-f]{64}", token):
            raise BotSettingsError("Owner access is required.", 401)
        self._token = token
        self._client = httpx.Client(
            base_url=BOT_ADMIN_ORIGIN,
            headers={"Authorization": "Bearer " + token},
            timeout=httpx.Timeout(3.0, connect=0.5),
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._client.close()

    def _request(
        self, method: str, platform: Platform | None = None, **kwargs
    ) -> dict[str, BotStatus]:
        if platform is not None and platform not in ("telegram", "discord"):
            raise BotSettingsError("Select Telegram or Discord.")
        path = "/admin/bots" + (f"/{platform}" if platform is not None else "")
        try:
            rsp = self._client.request(method, path, **kwargs)
            if not rsp.is_success:
                raise BotSettingsError(
                    {
                        401: "Owner access is required.",
                        422: "The adapter rejected the configuration. Check the workspace, credentials and scopes.",
                    }.get(rsp.status_code, UNAVAILABLE),
                    rsp.status_code,
                )
            status = rsp.json()
        except (httpx.HTTPError, ValueError):
            raise BotSettingsError(UNAVAILABLE) from None
        if (
            not isinstance(status, dict)
            or set(status) != {"telegram", "discord"}
            or any(
                not isinstance(item, dict)
                or set(item) != {"configured", "enabled", "available"}
                or any(type(flag) is not bool for flag in item.values())
                for item in status.values()
            )
        ):
            raise BotSettingsError(UNAVAILABLE)
        return status

    def status(self) -> dict[str, BotStatus]:
        return self._request("GET")

    def save(
        self, platform: Platform, *, wid: str, capability: str, scopes: str, key: str, enabled: bool
    ) -> dict[str, BotStatus]:
        if platform not in ("telegram", "discord"):
            raise BotSettingsError("Select Telegram or Discord.")
        body = {
            "workspace_id": wid,
            "workspace_capability": capability,
            "scopes": scope_rows(platform, scopes),
            "webhook_secret" if platform == "telegram" else "public_key": key,
            "enabled": enabled,
        }
        try:
            parse_route(platform, body, self._token)
        except RagError:
            raise BotSettingsError(
                "Check ID ranges, duplicate scopes and credential format. Use a separate workspace capability."
            ) from None
        return self._request("PUT", platform, json=body)

    def delete(self, platform: Platform) -> dict[str, BotStatus]:
        return self._request("DELETE", platform)
