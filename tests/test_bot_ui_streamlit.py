"""AppTest coverage; run locally with the optional locked Streamlit extra."""

import secrets

import pytest

from rag_core.bot_ui_client import BotSettingsError

WORKSPACE = "a" * 32
OWNER = secrets.token_hex(32)
SCOPED = secrets.token_hex(32)
SECRET = secrets.token_urlsafe(32)
OWNER_APP = """
import streamlit as st
from rag_core.bot_ui import owner_bot_status, render_bot_settings
statuses = owner_bot_status(st.session_state["session_credential"])
if statuses is not None:
    platform = st.selectbox("Platform", ("telegram", "discord"))
    render_bot_settings(platform, statuses[platform], "a" * 32, "demo")
"""


@pytest.fixture
def demo(monkeypatch):
    framework = pytest.importorskip("streamlit.testing.v1")
    from rag_core import bot_ui

    class MockApi:
        operations = []
        configured = False
        enabled = False
        reject_save = False

        def __init__(self, token):
            self.token = token

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def status(self):
            if self.token != OWNER:
                raise BotSettingsError("Owner access is required.", 401)
            return {
                "telegram": {
                    "available": True,
                    "configured": self.configured,
                    "enabled": self.enabled,
                },
                "discord": {"available": False, "configured": False, "enabled": False},
            }

        def save(self, platform, *, wid, capability, scopes, key, enabled):
            self.status()
            self.operations.append(("save", platform, wid, capability, scopes, key, enabled))
            if self.reject_save:
                raise BotSettingsError("Configuration rejected.", 422)
            type(self).configured = True
            type(self).enabled = enabled

        def delete(self, platform):
            self.status()
            self.operations.append(("delete", platform))
            type(self).configured = False
            type(self).enabled = False

    monkeypatch.setattr(bot_ui, "BotSettingsApi", MockApi)
    return framework.AppTest.from_string(OWNER_APP), MockApi


def test_scoped_login_cannot_view_or_edit_admin_settings(demo):
    app, api = demo
    app.session_state["session_credential"] = SCOPED
    app.run()
    assert not app.exception
    assert not app.selectbox and not app.text_input and not app.button
    assert not api.operations


@pytest.mark.parametrize("reject_save", [False, True])
def test_owner_save_replacement_clears_secret_widgets_on_success_and_failure(demo, reject_save):
    app, api = demo
    api.reject_save = reject_save
    app.session_state["session_credential"] = OWNER
    app.run()
    assert not app.exception
    assert app.subheader[0].value == "Telegram integration"
    assert not app.checkbox[0].value
    assert all(widget.proto.type == 1 for widget in app.text_input)
    app.text_input[0].set_value(SCOPED)
    app.text_input[1].set_value(SECRET)
    app.text_area[0].set_value("123 123")
    app.button[0].click().run()
    assert not app.exception
    assert api.operations == [("save", "telegram", WORKSPACE, SCOPED, "123 123", SECRET, False)]
    assert all(widget.value == "" for widget in app.text_input)
    assert SECRET not in repr(app.session_state)
    assert SCOPED not in repr(app.session_state)
    if reject_save:
        assert app.error[0].value == "Configuration rejected."
    else:
        assert app.success[0].value == "Messaging configuration saved."


def test_remove_requires_confirmation_and_discord_shows_unavailable(demo):
    app, api = demo
    api.configured = True
    app.session_state["session_credential"] = OWNER
    app.run()
    app.button[1].click().run()
    assert not api.operations
    assert app.error[0].value == "Confirm removal to delete this configuration."
    app.checkbox[1].check()
    app.button[1].click().run()
    assert api.operations == [("delete", "telegram")]
    assert app.success[0].value == "Messaging configuration removed."
    app.selectbox[0].select("discord").run()
    assert "Adapter unavailable" in [item.value for item in app.caption]
    assert app.checkbox[0].proto.disabled and len(app.button) == 1


@pytest.fixture
def full_app(demo, monkeypatch):
    framework = pytest.importorskip("streamlit.testing.v1")
    from pathlib import Path

    from rag_core import ui_client

    class MockCore:
        def __init__(self, _url, token):
            if token not in {OWNER, SCOPED}:
                raise ui_client.UiError("That access token is invalid or expired.", 401)
            self.token = token

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def workspaces(self):
            return {WORKSPACE: "demo"}

        def documents(self, _wid):
            return []

    monkeypatch.setattr(ui_client, "WorkspaceApi", MockCore)
    monkeypatch.setenv("RAG_BOT_SETTINGS", "1")
    return framework.AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))


def _button(app, label):
    return next(button for button in app.button if button.label == label)


def test_guest_connection_modal_then_owner_settings_preserve_chat(full_app):
    app = full_app.run()
    assert not app.exception
    assert not app.text_input and not app.segmented_control
    _button(app, "Connect to workspace").click().run()
    assert app.text_input[0].label == "Workspace access token"
    assert not app.segmented_control
    app.text_input[0].set_value(OWNER)
    _button(app, "Connect").click().run()
    assert not app.exception
    assert not app.text_input and "settings_open" not in app.session_state
    app.session_state["workspace_threads"] = {
        WORKSPACE: [{"query": "Keep my active chat", "matches": []}]
    }
    _button(app, "Settings").click().run()
    assert app.session_state["settings_open"]
    assert app.segmented_control[0].options == ["Connection", "Telegram", "Discord"]
    assert len(app.chat_message) == 2
    app.segmented_control[0].set_value("Telegram").run()
    assert app.subheader[-1].value == "Telegram integration"
    _button(app, "Close").click().run()
    assert not app.segmented_control
    assert app.session_state["workspace_threads"][WORKSPACE][0]["query"] == "Keep my active chat"
    assert len(app.chat_message) == 2


def test_scoped_session_settings_only_show_connection_and_failed_rotation_preserves_chat(full_app):
    app = full_app
    app.session_state["session_credential"] = SCOPED
    app.session_state["workspace_threads"] = {
        WORKSPACE: [{"query": "Existing scoped message", "matches": []}]
    }
    app.run()
    _button(app, "Settings").click().run()
    assert not app.segmented_control
    assert app.text_input[0].label == "Workspace access token"
    app.text_input[0].set_value("invalid")
    _button(app, "Replace token").click().run()
    assert app.error[-1].value == "That access token is invalid or expired."
    assert app.text_input[0].value == ""
    assert app.session_state["session_credential"] == SCOPED
    assert len(app.chat_message) == 2
