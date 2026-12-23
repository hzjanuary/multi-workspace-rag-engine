import json
import secrets

import httpx
import pytest

from rag_core.bot_ui_client import BotSettingsApi, BotSettingsError, scope_rows

OWNER = secrets.token_hex(32)
CAPABILITY = secrets.token_hex(32)
WEBHOOK = secrets.token_urlsafe(32)
WORKSPACE = "a" * 32
STATUS = {
    "telegram": {"configured": False, "enabled": False, "available": True},
    "discord": {"configured": False, "enabled": False, "available": True},
}


def test_admin_client_only_uses_fixed_origin_and_paths():
    actual = []

    def respond(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 8002
        assert request.headers["Authorization"] == "Bearer " + OWNER
        actual.append((request.method, request.url.path, request.content))
        return httpx.Response(200, json=STATUS)

    with BotSettingsApi(OWNER, transport=httpx.MockTransport(respond)) as api:
        assert api.status() == STATUS
        api.save(
            "telegram",
            wid=WORKSPACE,
            capability=CAPABILITY,
            scopes="123 123\n456 456",
            key=WEBHOOK,
            enabled=False,
        )
        api.delete("discord")
    assert [(method, path) for method, path, _ in actual] == [
        ("GET", "/admin/bots"),
        ("PUT", "/admin/bots/telegram"),
        ("DELETE", "/admin/bots/discord"),
    ]
    assert json.loads(actual[1][2]) == {
        "workspace_id": WORKSPACE,
        "workspace_capability": CAPABILITY,
        "scopes": [{"user_id": "123", "chat_id": "123"}, {"user_id": "456", "chat_id": "456"}],
        "webhook_secret": WEBHOOK,
        "enabled": False,
    }


def test_admin_client_does_not_forward_authorization_on_redirect():
    calls = []

    def redirect(request):
        calls.append(request.url)
        return httpx.Response(307, headers={"Location": "https://example.invalid/other"})

    with BotSettingsApi(OWNER, transport=httpx.MockTransport(redirect)) as api:
        with pytest.raises(BotSettingsError) as err:
            api.status()
    assert err.value.status == 307
    assert [str(url) for url in calls] == ["http://127.0.0.1:8002/admin/bots"]


def test_refuses_malformed_fields_before_sending():
    def unsolicited(_):
        pytest.fail("Invalid input must not send an HTTP request.")

    with BotSettingsApi(OWNER, transport=httpx.MockTransport(unsolicited)) as api:
        for cap, scopes in (
            (OWNER, "123 123"),
            (CAPABILITY, "123 123\n123 123"),
            (CAPABILITY, "not 123"),
            (CAPABILITY, "123 123 123"),
        ):
            with pytest.raises(BotSettingsError) as err:
                api.save(
                    "telegram",
                    wid=WORKSPACE,
                    capability=cap,
                    scopes=scopes,
                    key=WEBHOOK,
                    enabled=False,
                )
            assert cap not in str(err.value)
    assert scope_rows("discord", "111 222 333") == [
        {"user_id": "111", "guild_id": "222", "channel_id": "333"}
    ]


@pytest.mark.parametrize("status", [401, 503, 422, 200])
def test_malformed_or_error_responses_never_echo_details(status):
    def respond(_):
        return httpx.Response(status, json={"detail": WEBHOOK})

    with BotSettingsApi(OWNER, transport=httpx.MockTransport(respond)) as api:
        with pytest.raises(BotSettingsError) as err:
            api.status()
    assert WEBHOOK not in str(err.value)
