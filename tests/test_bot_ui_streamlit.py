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
from rag_core.bot_ui import render_bot_settings
st.sidebar.header("Workspace")
with st.sidebar:
    render_bot_settings(st.session_state["session_credential"], "a" * 32, "demo")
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
    assert not app.expander and not app.text_input and not app.button
    assert not api.operations


@pytest.mark.parametrize("reject_save", [False, True])
def test_owner_save_replacement_clears_secret_widgets_on_success_and_failure(demo, reject_save):
    app, api = demo
    api.reject_save = reject_save
    app.session_state["session_credential"] = OWNER
    app.run()
    assert not app.exception
    assert app.expander[0].label == "Messaging integrations"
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
