import hashlib

import httpx
import pytest
from conftest import FixtureEmbedder, FixtureVectors
from fastapi.testclient import TestClient

from rag_core.api import create_app
from rag_core.errors import RagError
from rag_core.generation import Generator
from rag_core.service import Service
from rag_core.store import Store


def make_service(settings):
    return Service(settings, embedder=FixtureEmbedder(), vectors=FixtureVectors())


def add(service, wid, name, text):
    job = service.submit("owner", wid, name, text.encode())
    assert service.run_one()
    result = service.job("owner", wid, job["id"])
    assert result["state"] == "COMPLETED"
    return result["document"]


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_default_existing_contract(client, service, owner, spaces):
    wid = spaces[0]["id"]
    did = add(service, wid, "public.txt", "orchard round fruit")
    documents = client.get(f"/workspaces/{wid}/documents", headers=owner).json()
    assert list(documents[0]) == ["id", "filename", "content_hash"]
    result = client.post(f"/workspaces/{wid}/search", headers=owner, json={"query": "orchard"})
    assert result.json()["matches"][0]["document"] == did
    change = client.put(
        f"/workspaces/{wid}/documents/{did}/review", headers=owner, json={"state": "revoked"}
    )
    assert (change.status_code, change.json()) == (409, {"error": "document_review_disabled"})
    with service.store.connect() as db:
        assert not Store.review_initialized(db)


def test_reviewed_search_bytes_visibility_and_isolation(settings, owner, monkeypatch):
    service = make_service(settings.model_copy(update={"document_review_required": True}))
    a = service.store.create_workspace("owner", "alpha")
    b = service.store.create_workspace("owner", "beta")
    wid, other_wid = a["id"], b["id"]
    reader, stranger = headers(a["capability"]), headers(b["capability"])
    did = add(service, wid, "same.txt", "orchard plum example")
    other = add(service, other_wid, "same.txt", "orchard plum example")
    assert other == did  # Content identity is not an authorization boundary.
    draft = add(service, wid, "other.txt", "hiddenseed orchard plum example")
    cid = next(c["id"] for c, _ in service.vectors.points[wid].values() if c["document"] == did)
    base = f"/workspaces/{wid}"
    review, content, chunk = (
        f"{base}/documents/{did}/review",
        f"{base}/documents/{did}/content",
        f"{base}/chunks/{cid}",
    )
    dense_scopes = []
    search = service.vectors.search

    def track(space, vector, documents):
        dense_scopes.append((space, documents))
        return search(space, vector, documents)

    monkeypatch.setattr(service.vectors, "search", track)
    with TestClient(create_app(service.settings, service=service, start_worker=False)) as client:
        assert client.get(f"{base}/documents", headers=reader).json() == []
        listed = client.get(f"{base}/documents", headers=owner).json()
        assert {x["id"]: x["review_state"] for x in listed} == {did: "pending", draft: "pending"}
        assert client.get(content, headers=reader).status_code == 404
        assert client.get(chunk, headers=reader).status_code == 404
        assert client.get(content, headers=owner).content == b"orchard plum example"
        assert client.get(chunk, headers=owner).json()["document"] == did
        for auth in (owner, reader):
            assert client.post(
                f"{base}/search", headers=auth, json={"query": "orchard"}
            ).json() == {"status": "no_match", "matches": []}
        assert dense_scopes == []
        assert client.put(review, headers=reader, json={"state": "approved"}).status_code == 403
        assert client.put(review, headers=stranger, json={"state": "approved"}).status_code == 404
        assert client.put(review, headers=owner, json={"state": "pending"}).status_code == 422
        assert (
            client.put(
                review, headers=owner, json={"state": "approved", "workspace": other_wid}
            ).status_code
            == 422
        )
        missing_document_id = "0" * 32
        missing = client.put(
            f"{base}/documents/{missing_document_id}/review",
            headers=owner,
            json={"state": "approved"},
        )
        assert missing.status_code == 404
        for _ in range(2):  # Idempotent; a retry must not add an extra audit event.
            assert client.put(review, headers=owner, json={"state": "approved"}).json() == {
                "id": did,
                "review_state": "approved",
            }
        assert client.get(content, headers=reader).content == b"orchard plum example"
        assert client.get(chunk, headers=reader).json()["document"] == did
        listed = client.get(f"{base}/documents", headers=reader).json()
        assert [x["id"] for x in listed] == [did]
        for auth in (owner, reader):
            matches = client.post(f"{base}/search", headers=auth, json={"query": "orchard"}).json()
            assert {x["document"] for x in matches["matches"]} == {did}
        assert "hiddenseed" not in str(matches)
        assert dense_scopes == [(wid, [did]), (wid, [did])]
        assert client.get(f"/workspaces/{other_wid}/documents", headers=stranger).json() == []
        assert client.put(review, headers=owner, json={"state": "revoked"}).status_code == 200
        for path in (content, chunk):
            assert client.get(path, headers=reader).status_code == 404
        assert client.get(content, headers=owner).status_code == 200
        assert (
            client.post(f"{base}/search", headers=owner, json={"query": "orchard"}).json()[
                "matches"
            ]
            == []
        )
        assert client.put(review, headers=owner, json={"state": "approved"}).status_code == 200
    review_events = [
        e for e in service.store.events("owner", wid) if e["event"].startswith("document_")
    ]
    assert [e["event"] for e in review_events] == [
        "document_approved",
        "document_revoked",
        "document_approved",
    ]
    assert all(e["job"] is None for e in review_events)


def test_explicit_opt_in_marks_legacy_pending_and_survives_restart(settings):
    prior = make_service(settings)
    wid = prior.store.create_workspace("owner", "alpha")["id"]
    did = add(prior, wid, "legacy.txt", "legacy garden phrase")
    assert prior.search("owner", wid, "garden")["status"] == "matched"
    reviewed_settings = settings.model_copy(update={"document_review_required": True})
    reviewed = Service(reviewed_settings, embedder=prior.embedder, vectors=prior.vectors)
    assert reviewed.documents("owner", wid)[0]["review_state"] == "pending"
    assert reviewed.search("owner", wid, "garden")["status"] == "no_match"
    reviewed.review_document("owner", wid, did, "approved")
    restarted = Service(reviewed_settings, embedder=prior.embedder, vectors=prior.vectors)
    assert restarted.search("owner", wid, "garden")["status"] == "matched"
    with pytest.raises(RagError, match="document_review_config_required"):
        Store(settings)
    restarted.delete_workspace("owner", wid, wid)
    with restarted.store.connect() as db:
        assert db.execute("SELECT count(*) FROM document_reviews_v1").fetchone()[0] == 0


def test_generator_only_uses_approved_evidence(settings, monkeypatch):
    settings = settings.model_copy(
        update={
            "document_review_required": True,
            "generation_enabled": True,
            "provider_url": "http://127.0.0.1:8123/v1",
            "provider_model": "fixture-only",
        }
    )
    service = make_service(settings)
    wid = service.store.create_workspace("owner", "alpha")["id"]
    did = add(service, wid, "allowed.txt", "orchard apricot permitted")
    add(service, wid, "draft.txt", "orchard apricot withheld")
    context = []
    import json

    def mock_provider(request):
        payload = json.loads(request.content)
        evidence = json.loads(payload["messages"][1]["content"])["untrusted_evidence"]
        context.extend(evidence)
        citation = evidence[0]["citation"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": "answered",
                                    "answer": f"Apricot [{citation}]",
                                    "citations": [citation],
                                }
                            )
                        },
                    }
                ]
            },
        )

    monkeypatch.setenv(settings.provider_key_env, hashlib.sha256(b"provider-fixture").hexdigest())
    generator = Generator(settings, transport=httpx.MockTransport(mock_provider))
    assert generator.ask(service, "owner", wid, "orchard")["status"] == "no_evidence"
    assert not context
    service.review_document("owner", wid, did, "approved")
    assert generator.ask(service, "owner", wid, "orchard")["status"] == "answered"
    assert len(context) == 1 and "permitted" in context[0]["text"]
    service.review_document("owner", wid, did, "revoked")
    assert generator.ask(service, "owner", wid, "orchard")["status"] == "no_evidence"
    assert len(context) == 1


def test_review_policy_survives_backup_and_restore_refuses_unsafe_config(
    settings, tmp_path, monkeypatch
):
    from test_vectors_backup import local_vectors

    from rag_core import backup

    reviewed = settings.model_copy(update={"document_review_required": True})
    original_vectors = local_vectors(reviewed)
    source = Service(reviewed, embedder=FixtureEmbedder(), vectors=original_vectors)
    wid = source.store.create_workspace("owner", "alpha")["id"]
    did = add(source, wid, "source.txt", "orchard approved then revoked")
    source.review_document("owner", wid, did, "approved")
    source.review_document("owner", wid, did, "revoked")
    monkeypatch.setattr(backup, "Vectors", lambda _: original_vectors)
    destination = tmp_path / "review-backup"
    assert backup.create(reviewed, destination)["points"] == 1
    restore_state = tmp_path / "restored"
    restore_state.mkdir(mode=0o700)
    target_settings = settings.model_copy(update={"state_dir": restore_state})
    target_vectors = local_vectors(target_settings)
    monkeypatch.setattr(backup, "Vectors", lambda _: target_vectors)
    with pytest.raises(RagError, match="document_review_config_required"):
        backup.restore(target_settings, destination)
    assert target_vectors.client.get_collections().collections == []
    target_settings = target_settings.model_copy(update={"document_review_required": True})
    assert backup.restore(target_settings, destination)["points"] == 1
    restored = Service(target_settings, embedder=FixtureEmbedder(), vectors=target_vectors)
    assert restored.documents("owner", wid)[0]["review_state"] == "revoked"
    assert restored.search("owner", wid, "orchard")["status"] == "no_match"
