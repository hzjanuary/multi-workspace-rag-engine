"""Optional Streamlit owner UI for the separate local messaging adapter."""

import streamlit as st  # type: ignore[import-not-found]

from .bot_config import Platform
from .bot_ui_client import BotSettingsApi, BotSettingsError


def _save(platform: Platform, wid: str) -> None:
    prefix = f"bot_{platform}_{wid}"
    capability = st.session_state.pop(f"{prefix}_capability", "").strip()
    key = st.session_state.pop(f"{prefix}_platform_key", "").strip()
    scopes = st.session_state.pop(f"{prefix}_scopes", "")
    enabled = st.session_state.pop(f"{prefix}_enable", False)
    try:
        with BotSettingsApi(st.session_state.get("session_credential", "")) as api:
            api.save(
                platform, wid=wid, capability=capability, scopes=scopes, key=key, enabled=enabled
            )
    except BotSettingsError as exc:
        st.session_state["bot_notice"] = (False, str(exc))
    else:
        st.session_state["bot_notice"] = (True, "Messaging configuration saved.")


def _delete(platform: Platform, wid: str) -> None:
    prefix = f"bot_{platform}_{wid}"
    if not st.session_state.pop(f"{prefix}_remove_confirm", False):
        st.session_state["bot_notice"] = (False, "Confirm removal to delete this configuration.")
        return
    try:
        with BotSettingsApi(st.session_state.get("session_credential", "")) as api:
            api.delete(platform)
    except BotSettingsError as exc:
        st.session_state["bot_notice"] = (False, str(exc))
    else:
        st.session_state["bot_notice"] = (True, "Messaging configuration removed.")


def render_bot_settings(token: str, wid: str, workspace: str) -> None:
    try:
        with BotSettingsApi(token) as api:
            statuses = api.status()
    except BotSettingsError:
        # Hide owner-only signals and settings from all unauthorized or failed probes.
        st.session_state.pop("bot_notice", None)
        return
    with st.expander("Messaging integrations"):
        st.caption("OWNER SETTINGS · TELEGRAM AND DISCORD")
        st.caption("Returns filenames and page references only. Saving never contacts a provider.")
        platform: Platform = st.selectbox(
            "Platform", ("telegram", "discord"), format_func=str.capitalize, key="bot_platform"
        )
        status = statuses[platform]
        label = "Not configured"
        if not status["available"]:
            label = "Adapter unavailable"
        elif status["enabled"]:
            label = "Enabled"
        elif status["configured"]:
            label = "Configured · disabled"
        st.caption(label)
        st.text(f"Save to workspace: {workspace}")
        st.caption("Only allow recipients who may see filenames in this workspace.")
        notice = st.session_state.pop("bot_notice", None)
        if notice:
            (st.success if notice[0] else st.error)(notice[1])
        telegram = platform == "telegram"
        prefix = f"bot_{platform}_{wid}"
        with st.form(f"bot_write_{platform}_{wid}", clear_on_submit=True):
            st.text_input(
                "Scoped workspace capability",
                type="password",
                autocomplete="off",
                max_chars=64,
                key=f"{prefix}_capability",
                help="Use a separate capability for this workspace. Never enter the owner token here.",
            )
            st.text_input(
                "Telegram webhook secret" if telegram else "Discord application public key",
                type="password",
                autocomplete="off",
                max_chars=256 if telegram else 64,
                key=f"{prefix}_platform_key",
            )
            st.text_area(
                "Allowed scopes (one per line)",
                key=f"{prefix}_scopes",
                max_chars=2048,
                placeholder="User ID · Chat ID" if telegram else "User ID · Guild ID · Channel ID",
                help="Separate the decimal IDs with spaces. Telegram accepts private chats only.",
            )
            st.checkbox(
                "Enable after saving", disabled=not status["available"], key=f"{prefix}_enable"
            )
            st.form_submit_button("Save configuration", on_click=_save, args=(platform, wid))
        st.caption(
            "Saving replaces the complete platform configuration. Stored values are not displayed."
        )
        if status["configured"]:
            with st.form(f"bot_remove_{platform}_{wid}", clear_on_submit=True):
                st.checkbox("Confirm removal", key=f"{prefix}_remove_confirm")
                st.form_submit_button(
                    "Remove configuration", on_click=_delete, args=(platform, wid)
                )
