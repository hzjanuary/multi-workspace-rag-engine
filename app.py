"""Optional Streamlit chat interface for private, evidence-only retrieval."""

import os

import streamlit as st

from rag_core.settings import MAX_FILE
from rag_core.ui_client import UiError, WorkspaceApi

API_URL = os.environ.get("RAG_API_URL", "http://127.0.0.1:8000")
BOT_SETTINGS_ENABLED = os.environ.get("RAG_BOT_SETTINGS") == "1"
STYLES = """
<style>
[data-testid="stSidebar"] { border-inline-end: 1px solid color-mix(in srgb, currentColor 13%, transparent); }
[data-testid="stSidebarContent"] > div { padding-top: 1.35rem; }
.st-key-sidebar_brand { padding-bottom: .65rem; }
.st-key-sidebar_brand h2 { font-size: 1.4rem; padding: .1rem 0 .2rem; letter-spacing: -.035em; }
.st-key-sidebar_brand p { font-size: .75rem; }
.st-key-capability_login { max-width: 30rem; }
[data-testid="stMainBlockContainer"] { max-width: 54rem; padding-top: 4.55rem; }
.st-key-workspace_header { padding-bottom: .85rem; border-bottom: 1px solid color-mix(in srgb, currentColor 12%, transparent); }
.st-key-workspace_header h1 { font-size: clamp(1.8rem, 3.8vw, 2.6rem); line-height: 1.1; letter-spacing: -.052em; }
.st-key-welcome { padding: clamp(.65rem, 2vw, 1.5rem); }
.st-key-welcome h2 { font-size: clamp(1.5rem, 3.6vw, 2.2rem); letter-spacing: -.045em; }
[data-testid="stChatMessage"] {
    border-radius: 18px;
    border: 1px solid color-mix(in srgb, currentColor 11%, transparent);
    padding: 1rem;
}
[data-testid="stChatMessageContent"] { min-width: 0; }
[data-testid="stChatMessageContent"] [data-testid="stText"],
[data-testid="stChatMessageContent"] [data-testid="stText"] * {
    white-space: pre-wrap !important;
    overflow-wrap: anywhere;
    font-family: inherit;
    line-height: 1.55;
}
[data-testid="stSidebar"] [data-testid="stText"] { overflow-wrap: anywhere; font-size: .88rem; }
[data-testid="stChatInput"] { border-radius: 16px; }
[data-testid="stChatInput"] textarea { font-size: 16px; }
@media (max-width: 640px) {
    [data-testid="stMainBlockContainer"] { padding: 4.25rem 1.0rem 1.25rem; }
    [data-testid="stChatMessage"] { padding: .75rem; }
}
</style>
"""


def clear_session() -> None:
    for key in list(st.session_state):
        del st.session_state[key]


def connect() -> None:
    token = st.session_state.pop("access_token_entry", "").strip()
    try:
        with WorkspaceApi(API_URL, token) as api:
            api.workspaces()
    except UiError as exc:
        st.session_state["connection_notice"] = str(exc)
    else:
        if token != st.session_state.get("session_credential"):
            clear_session()
            st.session_state["session_credential"] = token
        st.session_state["connection_accepted"] = True


def handle_access_error(exc: UiError) -> None:
    if exc.status == 401:
        clear_session()
        st.session_state["signin_notice"] = str(exc)
        st.rerun()


def sidebar_brand() -> None:
    with st.container(key="sidebar_brand"):
        st.caption("PRIVATE RETRIEVAL")
        st.markdown("## Workspace RAG")


def open_settings() -> None:
    st.session_state["settings_open"] = True


def clear_settings() -> None:
    for key in list(st.session_state):
        if key.startswith(("bot_", "settings_", "connection_")) or key == "access_token_entry":
            del st.session_state[key]


@st.dialog("Settings", width="medium", on_dismiss=clear_settings)
def settings_dialog(wid: str | None = None, workspace: str | None = None) -> None:
    if st.session_state.pop("connection_accepted", False):
        clear_settings()
        st.rerun()
    token = st.session_state.get("session_credential")
    statuses = None
    if BOT_SETTINGS_ENABLED and token:
        from rag_core.bot_ui import owner_bot_status

        statuses = owner_bot_status(token)
    section = "Connection"
    if statuses is not None:
        section = (
            st.segmented_control(
                "Settings section",
                ("Connection", "Telegram", "Discord"),
                default="Connection",
                selection_mode="single",
                key="settings_section",
            )
            or "Connection"
        )
    if section == "Connection":
        st.subheader("RAG connection", anchor=False)
        st.write("Connected to the workspace API." if token else "Connect to the workspace API.")
        st.caption(
            "The server sets the API address. This token opens your workspace; it is not a model provider key."
        )
        if token:
            st.caption("Changing to a different token clears this session’s chat history.")
        with st.form("connection_form", border=False, clear_on_submit=True):
            st.text_input(
                "Workspace access token",
                key="access_token_entry",
                type="password",
                max_chars=64,
                autocomplete="off",
                help="Enter an owner token or a scoped workspace capability.",
            )
            st.form_submit_button(
                "Replace token" if token else "Connect", type="primary", on_click=connect
            )
        if notice := st.session_state.pop("connection_notice", None):
            st.error(notice)
    elif statuses is not None:
        from rag_core.bot_ui import render_bot_settings

        platform = "telegram" if section == "Telegram" else "discord"
        render_bot_settings(platform, statuses[platform], wid, workspace)
    if token and section == "Connection" and st.button("Disconnect"):
        clear_session()
        st.rerun()
    if st.button("Close", key="settings_close"):
        clear_settings()
        st.rerun()


def login() -> None:
    with st.sidebar:
        sidebar_brand()
        st.caption("Connect to manage your workspaces and documents.")
    st.badge("LOCAL KNOWLEDGE BASE", color="blue")
    st.title("Workspace RAG", anchor=False)
    st.write("Search your documents and inspect the passages behind each result.")
    st.button("Connect to workspace", type="primary", on_click=open_settings)
    if st.session_state.get("settings_open"):
        settings_dialog()
    if st.session_state.get("signin_notice"):
        st.error(st.session_state["signin_notice"])


def manage_documents(api, wid: str, documents: list[dict], jobs: dict[str, dict]) -> None:
    st.caption("DOCUMENTS")
    st.markdown(f"**{len(documents)} indexed**")
    with st.expander("Add a document"):
        st.caption("TXT, PDF or DOCX · up to 4 MiB")
        upload_revision = f"upload_revision_{wid}"
        version = st.session_state.get(upload_revision, 0)
        upload = st.file_uploader(
            "Choose a document",
            type=["txt", "pdf", "docx"],
            max_upload_size=4,
            key=f"upload_{wid}_{version}",
            label_visibility="collapsed",
        )
        if st.button("Queue document", disabled=upload is None, width="stretch"):
            if not 0 < upload.size <= MAX_FILE:
                st.warning("Choose a non-empty file no larger than 4 MiB.")
            else:
                try:
                    job = api.upload(wid, upload.name, upload.getvalue())
                except UiError as exc:
                    handle_access_error(exc)
                    st.error(str(exc))
                else:
                    jobs[job["id"]] = job
                    st.session_state[upload_revision] = version + 1
                    st.rerun()
    if jobs and st.button("Refresh index status", width="stretch"):
        try:
            for jid, job in list(jobs.items())[-5:]:
                if job["state"] in {"QUEUED", "RUNNING"}:
                    jobs[jid] = api.job(wid, jid)
        except UiError as exc:
            handle_access_error(exc)
            st.error(str(exc))
    for job in reversed(list(jobs.values())[-5:]):
        state = {
            "QUEUED": "Queued",
            "RUNNING": "Indexing",
            "COMPLETED": "Indexed",
            "FAILED": "Indexing failed",
            "CANCELLED": "Cancelled",
        }[job["state"]]
        st.text(f"{state} · {job['filename']}")
    if documents:
        with st.container(height=190 if len(documents) > 5 else "content", border=False):
            for doc in documents:
                st.text(doc.get("filename", "Untitled document"))
    else:
        st.caption("No documents indexed yet.")


def citations(matches: list[dict]) -> None:
    if not matches:
        st.write("No matching passages found in this workspace.")
        st.caption("Try a more specific search or add a document in the sidebar.")
        return
    st.caption(f"RETRIEVED EVIDENCE · {len(matches)} {'MATCH' if len(matches) == 1 else 'MATCHES'}")
    best = matches[0]
    st.text(best["excerpt"])
    if best["page"]:
        st.caption(f"{best['filename']} · page {best['page']}")
    else:
        st.caption(best["filename"])
    with st.expander(f"Sources ({len(matches)})"):
        for position, source in enumerate(matches, 1):
            page = f" · page {source['page']}" if source["page"] else ""
            st.text(f"{position}. {source['filename']}{page}")
            if position > 1:
                st.text(source["excerpt"])
            st.code(source["citation"], language="text", wrap_lines=True)


def thread(api, wid: str, workspace: str, history: list[dict]) -> None:
    with st.container(key="workspace_header"):
        st.caption("DOCUMENT WORKSPACE")
        st.title(workspace, anchor=False)
        st.badge("Retrieval only", color="blue", help="Generative answers are not used in this UI.")
    query = st.chat_input("Search this workspace", max_chars=1000, key=f"query_{wid}")
    if not history and not (query and query.strip()):
        with st.container(key="welcome", border=True):
            st.subheader("What are you looking for?", anchor=False)
            st.write("Search your workspace and jump straight to the passages that match.")
            st.caption("Upload documents in the sidebar. This thread lasts for this session.")
    for entry in history:
        with st.chat_message("user"):
            st.text(entry["query"])
        with st.chat_message("assistant", avatar="🔎"):
            citations(entry["matches"])
    if query and query.strip():
        with st.chat_message("user"):
            st.text(query.strip())
        with st.chat_message("assistant", avatar="🔎"):
            with st.spinner("Searching this workspace…"):
                try:
                    matches = api.search(wid, query)
                except UiError as exc:
                    handle_access_error(exc)
                    st.error(str(exc))
                    return
            history.append({"query": query.strip(), "matches": matches})
            del history[:-30]
            citations(matches)


def render() -> None:
    if st.session_state.get("connection_accepted"):
        # A full rerun can follow an accepted token instead of a fragment rerun.
        clear_settings()
    st.set_page_config(page_title="Workspace RAG", layout="centered", initial_sidebar_state="auto")
    st.html(STYLES)
    token = st.session_state.get("session_credential")
    if not token:
        login()
        return
    try:
        with WorkspaceApi(API_URL, token) as api:
            workspaces = api.workspaces()
            histories = st.session_state.setdefault("workspace_threads", {})
            jobs_by_workspace = st.session_state.setdefault("workspace_jobs", {})
            for state in (histories, jobs_by_workspace):
                for removed in set(state).difference(workspaces):
                    del state[removed]
            if not workspaces:
                with st.sidebar:
                    sidebar_brand()
                    st.button("Settings", width="stretch", on_click=open_settings)
                    if st.session_state.get("settings_open"):
                        settings_dialog()
                st.title("No authorized workspaces", anchor=False)
                st.info("Ask the workspace owner for access, or create a workspace with the CLI.")
                return
            with st.sidebar:
                sidebar_brand()
                wid = st.selectbox("Workspace", list(workspaces), format_func=workspaces.get)
                history = histories.setdefault(wid, [])
                jobs = jobs_by_workspace.setdefault(wid, {})
                if st.button("New chat", type="primary", width="stretch"):
                    history.clear()
                st.divider()
                manage_documents(api, wid, api.documents(wid), jobs)
                st.divider()
                st.caption("Local search · Session-only chat history")
                st.button(
                    "Settings", icon=":material/settings:", width="stretch", on_click=open_settings
                )
            thread(api, wid, workspaces[wid], history)
            if st.session_state.get("settings_open"):
                settings_dialog(wid, workspaces[wid])
    except UiError as exc:
        handle_access_error(exc)
        st.error(str(exc))
        st.button("Disconnect", key="disconnect_after_error", on_click=clear_session)


render()
