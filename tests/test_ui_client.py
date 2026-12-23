import hashlib

import httpx
import pytest

from rag_core.settings import MAX_FILE
from rag_core.ui_client import UiError, WorkspaceApi

A = "a" * 32
B = "b" * 32
D = "c" * 32
C = "d" * 32
J = "e" * 32
TOKEN = hashlib.sha256(b"private-test-workspace-fixture").hexdigest()


def source(wid=A):
    return {
        "id": C,
        "document": D,
        "citation": f"{wid}:{D}:{C}",
        "filename": "orchard.txt",
        "page": None,
        "excerpt": "Rainwater is kept in a blue tank.",
    }


def test_only_authorized_workspaces_and_retrieval_endpoint():
    requests = []

    def transport(request):
        requests.append((request.method, request.url.path))
        assert request.headers["Authorization"] == "Bearer " + TOKEN
        if request.url.path == "/workspaces":
            return httpx.Response(200, json=[{"id": A, "slug": "orchard"}])
        assert request.url.path == f"/workspaces/{A}/search"
        assert b"rainwater" in request.content
        return httpx.Response(200, json={"status": "matched", "matches": [source()]})

    with WorkspaceApi("http://api:8000", TOKEN, transport=httpx.MockTransport(transport)) as api:
        with pytest.raises(UiError, match="cannot perform"):
            api.search(A, "before authorization")
        assert api.workspaces() == {A: "orchard"}
        for illegal in (B, "../workspaces"):
            with pytest.raises(UiError):
                api.documents(illegal)
        assert api.search(A, "  rainwater  ") == [source()]
        assert requests == [("GET", "/workspaces"), ("POST", f"/workspaces/{A}/search")]


def test_upload_uses_existing_api_without_path_or_oversized_content():
    requests = []

    def transport(request):
        requests.append(request)
        if request.url.path == "/workspaces":
            return httpx.Response(200, json=[{"id": A, "slug": "local"}])
        if request.method == "POST":
            assert request.url.path == f"/workspaces/{A}/documents"
            assert request.url.params["filename"] == "field notes.txt"
            assert request.content == b"fictional"
            assert request.headers["Content-Type"] == "application/octet-stream"
        else:
            assert request.url.path == f"/workspaces/{A}/jobs/{J}"
        return httpx.Response(
            200, json={"workspace": A, "id": J, "state": "QUEUED", "filename": "field notes.txt"}
        )

    with WorkspaceApi("http://api:8000", TOKEN, transport=httpx.MockTransport(transport)) as api:
        api.workspaces()
        for name, data in (
            ("../secrets.txt", b"x"),
            ("disallowed.exe", b"x"),
            ("notes.txt", b""),
            ("notes.txt", b"x" * (MAX_FILE + 1)),
        ):
            with pytest.raises(UiError):
                api.upload(A, name, data)
        assert len(requests) == 1
        assert api.upload(A, "field notes.txt", b"fictional")["id"] == J
        assert api.job(A, J)["state"] == "QUEUED"


def test_cross_workspace_citation_is_never_displayed():
    def respond(request):
        if request.url.path == "/workspaces":
            return httpx.Response(200, json=[{"id": A, "slug": "local"}])
        return httpx.Response(200, json={"status": "matched", "matches": [source(B)]})

    with WorkspaceApi("http://api:8000", TOKEN, transport=httpx.MockTransport(respond)) as api:
        api.workspaces()
        with pytest.raises(UiError, match="unexpected response"):
            api.search(A, "rainwater")


def test_no_follow_redirect_or_untrusted_error_details():
    seen = []

    def redirect(request):
        seen.append(str(request.url))
        return httpx.Response(
            307, headers={"Location": "https://unrelated.invalid/"}, text="secret-debug-details"
        )

    with WorkspaceApi("http://api:8000", TOKEN, transport=httpx.MockTransport(redirect)) as api:
        with pytest.raises(UiError, match="unavailable") as exc:
            api.workspaces()
        assert "secret-debug-details" not in str(exc.value)
    assert seen == ["http://api:8000/workspaces"]


def test_revocation_clears_authorized_workspace_ids():
    def transport(request):
        if request.url.path == "/workspaces":
            return httpx.Response(200, json=[{"id": A, "slug": "orchard"}])
        return httpx.Response(401, text="private-exception")

    with WorkspaceApi("http://api:8000", TOKEN, transport=httpx.MockTransport(transport)) as api:
        api.workspaces()
        with pytest.raises(UiError, match="invalid or expired") as exc:
            api.documents(A)
        assert exc.value.status == 401
        with pytest.raises(UiError, match="cannot perform"):
            api.documents(A)
