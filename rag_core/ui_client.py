"""Small authenticated client for the optional Streamlit UI."""

import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from .errors import RagError
from .settings import MAX_FILE, filename, identifier, slug

ERRORS = {
    401: "That access token is invalid or expired.",
    403: "This token cannot perform that action.",
    404: "This workspace or file is no longer available to this token.",
    409: "This action conflicts with the current workspace state.",
    413: "Choose a non-empty file no larger than 4 MiB.",
    415: "Only TXT, PDF and DOCX files are supported.",
    429: "The server is busy. Try again in a moment.",
}
UNAVAILABLE = "The local RAG API is unavailable. Check the server and try again."
INVALID_RESPONSE = "The RAG API returned an unexpected response."


class UiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def _require_id(value: object) -> str:
    if not isinstance(value, str):
        raise UiError("This workspace or item is not available.")
    try:
        return identifier(value)
    except (RagError, TypeError):
        raise UiError("This workspace or item is not available.") from None


def _items(value: Any) -> list[dict]:
    if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
        raise UiError(INVALID_RESPONSE)
    return value


class WorkspaceApi:
    def __init__(self, url: str, token: str, *, transport: httpx.BaseTransport | None = None):
        try:
            origin = urlsplit(url)
            if (
                origin.scheme not in {"http", "https"}
                or not origin.hostname
                or origin.username is not None
                or origin.password is not None
                or origin.path not in {"", "/"}
                or origin.query
                or origin.fragment
            ):
                raise ValueError
            _ = origin.port
        except ValueError:
            raise UiError("Configure the server with a valid HTTP or HTTPS API origin.") from None
        if not re.fullmatch(r"[0-9a-f]{64}", token):
            raise UiError(ERRORS[401], 401)
        self._client = httpx.Client(
            base_url=url,
            headers={"Authorization": "Bearer " + token},
            timeout=httpx.Timeout(35, connect=5),
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )
        self._allowed: set[str] = set()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._client.close()

    def _request(self, method: str, path: str, **kwargs) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError:
            raise UiError(UNAVAILABLE) from None
        if not response.is_success:
            if response.status_code == 401:
                self._allowed.clear()
            raise UiError(ERRORS.get(response.status_code, UNAVAILABLE), response.status_code)
        try:
            return response.json()
        except ValueError:
            raise UiError(INVALID_RESPONSE) from None

    def workspaces(self) -> dict[str, str]:
        self._allowed.clear()
        out = {}
        for item in _items(self._request("GET", "/workspaces")):
            try:
                out[identifier(item["id"])] = slug(item["slug"])
            except (KeyError, TypeError, RagError):
                raise UiError(INVALID_RESPONSE) from None
        self._allowed.update(out)
        return out

    def _workspace(self, wid: str) -> str:
        if _require_id(wid) not in self._allowed:
            raise UiError(ERRORS[403], 403)
        return f"/workspaces/{wid}"

    def documents(self, wid: str) -> list[dict]:
        return _items(self._request("GET", self._workspace(wid) + "/documents"))

    def upload(self, wid: str, name: str, content: bytes) -> dict:
        workspace = self._workspace(wid)
        try:
            filename(name)
        except (RagError, TypeError):
            raise UiError("Choose a TXT, PDF or DOCX file with a valid filename.") from None
        if not content or len(content) > MAX_FILE:
            raise UiError(ERRORS[413], 413)
        value = self._request(
            "POST",
            workspace + "/documents",
            params={"filename": name},
            content=content,
            headers={"Content-Type": "application/octet-stream"},
        )
        return self._checked_job(wid, value)

    def job(self, wid: str, jid: str) -> dict:
        value = self._request("GET", self._workspace(wid) + "/jobs/" + _require_id(jid))
        return self._checked_job(wid, value)

    @staticmethod
    def _checked_job(wid: str, value: Any) -> dict:
        if (
            not isinstance(value, dict)
            or value.get("workspace") != wid
            or value.get("state") not in {"QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"}
            or not isinstance(value.get("filename"), str)
        ):
            raise UiError(INVALID_RESPONSE)
        _require_id(value.get("id"))
        return value

    def search(self, wid: str, query: str) -> list[dict]:
        query = query.strip()
        if not 1 <= len(query) <= 1000:
            raise UiError("Enter a search query of up to 1,000 characters.")
        value = self._request(
            "POST", self._workspace(wid) + "/search", json={"query": query, "limit": 5}
        )
        if not isinstance(value, dict) or value.get("status") not in {"matched", "no_match"}:
            raise UiError(INVALID_RESPONSE)
        matches = _items(value.get("matches"))
        if len(matches) > 5 or bool(matches) != (value["status"] == "matched"):
            raise UiError(INVALID_RESPONSE)
        for item in matches:
            try:
                ref = f"{wid}:{identifier(item['document'])}:{identifier(item['id'])}"
                if (
                    item["citation"] != ref
                    or filename(item["filename"]) != item["filename"]
                    or not isinstance(item["excerpt"], str)
                    or len(item["excerpt"]) > 800
                    or (
                        item["page"] is not None
                        and (type(item["page"]) is not int or item["page"] < 1)
                    )
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError, RagError):
                raise UiError(INVALID_RESPONSE) from None
        return matches
