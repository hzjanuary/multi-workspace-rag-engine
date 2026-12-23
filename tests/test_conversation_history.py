import json
import stat

import pytest
from conftest import FixtureEmbedder, FixtureVectors
from fastapi.testclient import TestClient
from test_vectors_backup import local_vectors

from rag_core import backup
from rag_core.api import create_app
from rag_core.conversations import DAY_SECONDS, MAX_PER_WORKSPACE, MAX_TURNS, ConversationStore
from rag_core.errors import RagError
from rag_core.service import Service


def bearer(key, conversation=None):
    headers = {"Authorization": "Bearer " + key}
    if conversation is not None:
        headers["X-RAG-Conversation-Token"] = conversation
    return headers


def make_service(settings, days=2):
    configured = settings.model_copy(update={"conversation_retention_days": days})
    return Service(configured, embedder=FixtureEmbedder(), vectors=FixtureVectors())


def test_default_off_and_no_automatic_state(client, service, owner, spaces):
    wid = spaces[0]["id"]
    r = client.post(f"/workspaces/{wid}/conversations", headers=owner, json={})
    assert (r.status_code, r.json()) == (409, {"error": "conversation_history_disabled"})
    r = client.post(f"/workspaces/{wid}/search", headers=owner, json={"query": "user text"})
    assert r.json()["matches"] == []
    r = client.post(f"/workspaces/{wid}/ask", headers=owner, json={"query": "user text"})
    assert r.status_code == 409
    assert not (service.settings.state_dir / "conversations-v1.sqlite3").exists()


def test_shared_workspace_is_not_shared_history_and_restart_persists(settings):
    service = make_service(settings)
    a = service.store.create_workspace("owner", "one")
    b = service.store.create_workspace("owner", "two")
    wid = a["id"]
    owner = bearer(settings.owner_token)
    wcap = bearer(a["capability"])
    prefix = f"/workspaces/{wid}/conversations"
    with TestClient(create_app(service.settings, service=service, start_worker=False)) as client:
        assert client.get(prefix, headers=wcap).status_code == 405
        assert client.post(prefix, headers=wcap, json={"retention_days": 3}).status_code == 422
        assert client.post(prefix, headers=wcap, json={"retention_days": True}).status_code == 422
        created = client.post(prefix, headers=wcap, json={"retention_days": 1})
        assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
        first = created.json()
        second = client.post(prefix, headers=wcap, json={}).json()
        first_secret = first["conversation_token"]
        assert len(first_secret) == 64 and second["conversation_token"] != first_secret
        assert first["expires_at"] - first["created_at"] == DAY_SECONDS
        session = prefix + "/" + first["id"]
        headers = bearer(a["capability"], first_secret)
        assert client.get(session, headers=owner).status_code == 404
        assert client.get(session, headers=wcap).status_code == 404
        assert (
            client.get(session, headers={"X-RAG-Conversation-Token": first_secret}).status_code
            == 401
        )
        assert client.get(session, headers=bearer(b["capability"], first_secret)).status_code == 404
        assert (
            client.get(
                session, headers=bearer(a["capability"], second["conversation_token"])
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/workspaces/{b['id']}/conversations/{first['id']}",
                headers=bearer(b["capability"], first_secret),
            ).status_code
            == 404
        )
        assert (
            client.post(
                session + "/turns", headers=headers, json={"role": "system", "content": "no"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                session + "/turns", headers=headers, json={"role": "user", "content": "é" * 1100}
            ).status_code
            == 422
        )
        invalid_unicode = client.post(
            session + "/turns",
            headers={**headers, "Content-Type": "application/json"},
            content=json.dumps({"role": "user", "content": chr(0xD800)}).encode(),
        )
        assert invalid_unicode.status_code == 422
        explicit = "Explicit user-authored sample"
        saved = client.post(
            session + "/turns", headers=headers, json={"role": "user", "content": explicit}
        )
        assert saved.status_code == 201 and saved.json()["position"] == 1
        assert (
            client.post(
                f"/workspaces/{wid}/search", headers=wcap, json={"query": "do not save"}
            ).status_code
            == 200
        )
        state = client.get(session, headers=headers).json()
        assert [item["content"] for item in state["turns"]] == [explicit]
        assert first_secret not in json.dumps(state)
        assert client.get(session, headers=headers).headers["cache-control"] == "no-store"

    restarted = make_service(settings)
    with TestClient(
        create_app(restarted.settings, service=restarted, start_worker=False)
    ) as client:
        assert client.get(session, headers=headers).json()["turns"][0]["content"] == explicit
        assert (
            client.delete(session, headers=wcap, params={"confirm": first["id"]}).status_code == 404
        )
        assert (
            client.delete(session, headers=headers, params={"confirm": second["id"]}).status_code
            == 400
        )
        assert client.delete(session, headers=headers, params={"confirm": first["id"]}).json() == {
            "status": "deleted"
        }
        assert client.get(session, headers=headers).status_code == 404
        assert (
            client.get(
                prefix + "/" + second["id"],
                headers=bearer(a["capability"], second["conversation_token"]),
            ).status_code
            == 200
        )
    history = ConversationStore(restarted.settings)
    with history.connect() as db:
        assert db.execute("SELECT count(*) FROM conversation_turns").fetchone()[0] == 0
    assert stat.S_IMODE(history.path.stat().st_mode) == 0o600


def test_fixed_expiry_even_without_cleanup_and_limits(settings):
    service = make_service(settings, days=1)
    wid = service.store.create_workspace("owner", "uno")["id"]
    now = [1_000_000.0]
    history = ConversationStore(service.settings, clock=lambda: now[0])
    original = history.create(wid, None)
    for _ in range(MAX_PER_WORKSPACE - 1):
        history.create(wid, None)
    with pytest.raises(RagError, match="conversation_limit"):
        history.create(wid, None)
    cid, secret = original["id"], original["conversation_token"]
    now[0] += DAY_SECONDS - 1
    for i in range(MAX_TURNS):
        assert history.append(wid, cid, secret, "user", "sample")["position"] == i + 1
    with pytest.raises(RagError, match="conversation_turn_limit"):
        history.append(wid, cid, secret, "user", "over")
    with history.connect() as db:
        row = db.execute("SELECT token_digest FROM conversations WHERE id=?", (cid,)).fetchone()
        assert secret != row[0] and len(row[0]) == 64
    now[0] += 1
    with pytest.raises(RagError, match="conversation_not_found"):
        history.read(wid, cid, secret)
    with pytest.raises(RagError, match="conversation_not_found"):
        history.append(wid, cid, secret, "user", "expired")
    history.prune_expired()
    with history.connect() as db:
        assert db.execute("SELECT count(*) FROM conversations").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM conversation_turns").fetchone()[0] == 0
    assert history.create(wid, None)["id"] != cid


def test_workspace_delete_wipes_history_when_disabled(settings):
    service = make_service(settings)
    a = service.store.create_workspace("owner", "alpha")
    b = service.store.create_workspace("owner", "beta")
    history = ConversationStore(service.settings)
    for workspace in (a, b):
        session = history.create(workspace["id"], 1)
        history.append(
            workspace["id"], session["id"], session["conversation_token"], "user", "test"
        )
    disabled = make_service(settings, days=0)
    with TestClient(create_app(disabled.settings, service=disabled, start_worker=False)) as client:
        forbidden = client.delete(
            f"/workspaces/{a['id']}", params={"confirm": a["id"]}, headers=bearer(a["capability"])
        )
        assert forbidden.status_code == 403
        assert (
            client.delete(
                f"/workspaces/{a['id']}",
                params={"confirm": a["id"]},
                headers=bearer(settings.owner_token),
            ).status_code
            == 200
        )
    with history.connect() as db:
        assert [r[0] for r in db.execute("SELECT workspace FROM conversations")] == [b["id"]]
        assert [r[0] for r in db.execute("SELECT workspace FROM conversation_turns")] == [b["id"]]


def test_backup_contains_no_conversations_or_turns(settings, tmp_path, monkeypatch):
    service = make_service(settings)
    wid = service.store.create_workspace("owner", "alpha")["id"]
    history = ConversationStore(service.settings)
    session = history.create(wid, None)
    text = "fixture history privacy marker - deliberately excluded from backup"
    history.append(wid, session["id"], session["conversation_token"], "user", text)
    vectors = local_vectors(service.settings)
    monkeypatch.setattr(backup, "Vectors", lambda _: vectors)
    output = tmp_path / "backup"
    assert backup.create(service.settings, output)["points"] == 0
    assert sorted(i.name for i in output.iterdir()) == [
        "manifest.json",
        "metadata.sqlite3",
        "vectors.jsonl",
    ]
    assert all(
        text.encode() not in file.read_bytes()
        and session["conversation_token"].encode() not in file.read_bytes()
        for file in output.iterdir()
    )

    with pytest.raises(RagError, match="restore_requires_fresh_conversation_state"):
        backup.restore(service.settings, output)


def test_review_and_history_remain_independent_when_both_are_enabled(settings):
    configured = settings.model_copy(
        update={"document_review_required": True, "conversation_retention_days": 1}
    )
    service = Service(configured, embedder=FixtureEmbedder(), vectors=FixtureVectors())
    workspace = service.store.create_workspace("owner", "opt-in")
    wid = workspace["id"]
    base = f"/workspaces/{wid}"
    doc = service.submit("owner", wid, "review.txt", b"Apricot orchard material")
    assert service.run_one()
    assert service.job("owner", wid, doc["id"])["state"] == "COMPLETED"
    owner = bearer(settings.owner_token)
    reader = bearer(workspace["capability"])
    review_url = f"{base}/documents/{doc['document']}/review"
    search_url = base + "/search"
    history_url = base + "/conversations"
    with TestClient(create_app(configured, service=service, start_worker=False)) as client:
        session = client.post(history_url, headers=reader, json={}).json()
        history_url += "/" + session["id"]
        history_session = bearer(workspace["capability"], session["conversation_token"])
        appended = client.post(
            history_url + "/turns",
            headers=history_session,
            json={"role": "user", "content": "An explicit note about the orchard."},
        )
        assert appended.status_code == 201
        payload = {"query": "orchard"}
        assert client.post(search_url, headers=reader, json=payload).json()["status"] == "no_match"
        assert client.put(review_url, headers=reader, json={"state": "approved"}).status_code == 403
        assert client.put(review_url, headers=owner, json={"state": "approved"}).status_code == 200
        assert client.post(search_url, headers=reader, json=payload).json()["status"] == "matched"
        assert client.put(review_url, headers=owner, json={"state": "revoked"}).status_code == 200
        assert client.post(search_url, headers=reader, json=payload).json()["status"] == "no_match"
        assert client.get(history_url, headers=reader).status_code == 404
        history = client.get(history_url, headers=history_session).json()["turns"]
        assert history == [appended.json()]
