"""Offline bot boundary proof: no provider registration, delivery or live calls."""

import hashlib
import json
import stat
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

from rag_core.bot_api import Admission, _openssl, create_app
from rag_core.errors import RagError

STAMP = 1_800_000_000
WID = "a" * 32
CAP = hashlib.sha256(b"synthetic-scoped-capability-not-real").hexdigest()
WEBHOOK = hashlib.sha256(b"independent-fixture-webhook-only").hexdigest()
HEADERS = {"X-Telegram-Bot-Api-Secret-Token": WEBHOOK}
TG = "/telegram/webhook"
DC = "/discord/interactions"
ADMIN = "/admin/bots"


class FixtureBytes(httpx.AsyncByteStream):
    def __init__(self, data: bytes):
        self.data = data

    async def __aiter__(self):
        yield self.data


def as_json(value):
    return httpx.Response(
        200,
        headers={"content-type": "application/json"},
        stream=FixtureBytes(json.dumps(value).encode()),
    )


@pytest.fixture
def fixture_core():
    seen = []

    def handler(request: httpx.Request):
        assert request.url.host == "127.0.0.1"
        assert request.url.path == f"/workspaces/{WID}/search"
        assert request.headers["Authorization"] == "Bearer " + CAP
        input = json.loads(request.content)
        assert input["limit"] == 3
        seen.append(input["query"])
        return as_json(
            {
                "status": "matched",
                "matches": [
                    {
                        "filename": "Sources.txt",
                        "page": 2,
                        "citation": f"{WID}:{'b' * 32}:{'c' * 32}",
                        "excerpt": "Never relay document excerpts to external channels.",
                    }
                ],
            }
        )

    return httpx.MockTransport(handler), seen


@pytest.fixture
def bot(settings, fixture_core):
    transport, seen = fixture_core
    with TestClient(create_app(settings, transport=transport, now=lambda: STAMP)) as client:
        yield client, seen


def telegram_config(**extra):
    return {
        "workspace_id": WID,
        "workspace_capability": CAP,
        "webhook_secret": WEBHOOK,
        "scopes": [{"user_id": "42", "chat_id": "42"}],
        **extra,
    }


def telegram_event(
    *, message_id=1, from_user=42, chat=42, text="/rag demo", chat_type="private", date=STAMP
):
    return {
        "update_id": message_id,
        "message": {
            "from": {"id": from_user, "is_bot": False},
            "chat": {"id": chat, "type": chat_type},
            "text": text,
            "date": date,
        },
    }


def test_disabled_then_owner_can_configure_and_delete(bot, owner, settings):
    client, seen = bot
    assert client.get(ADMIN).status_code == 401
    assert client.put(ADMIN + "/telegram", json=telegram_config(enabled=True)).status_code == 401
    assert client.get(ADMIN, headers={"Authorization": "Bearer " + CAP}).status_code == 401
    assert client.post(TG, headers=HEADERS, json=telegram_event()).status_code == 404
    initial = client.get(ADMIN, headers=owner).json()
    assert initial["telegram"] == {"configured": False, "enabled": False, "available": True}
    disabled = client.put(ADMIN + "/telegram", headers=owner, json=telegram_config())
    assert disabled.status_code == 200 and not disabled.json()["telegram"]["enabled"]
    assert client.post(TG, headers=HEADERS, json=telegram_event()).status_code == 404
    enabled = client.put(ADMIN + "/telegram", headers=owner, json=telegram_config(enabled=True))
    assert enabled.status_code == 200 and enabled.json()["telegram"]["enabled"]
    path = settings.state_dir / "bot-config.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    persisted = path.read_text()
    assert CAP in persisted and WEBHOOK in persisted and settings.owner_token not in persisted
    for res in (enabled, client.get(ADMIN, headers=owner)):
        assert CAP not in res.text and WEBHOOK not in res.text and WID not in res.text
    denied_delete = client.delete(ADMIN + "/telegram", headers={"Authorization": "Bearer " + CAP})
    assert denied_delete.status_code == 401
    deleted = client.delete(ADMIN + "/telegram", headers=owner)
    assert deleted.status_code == 200 and not deleted.json()["telegram"]["configured"]
    assert CAP not in path.read_text() and WEBHOOK not in path.read_text()
    assert client.post(TG, headers=HEADERS, json=telegram_event()).status_code == 404
    assert seen == []


def test_invalid_config_never_returns_credentials_or_writes(bot, owner, settings):
    client, _ = bot
    for payload in (
        telegram_config(workspace_capability=settings.owner_token),
        telegram_config(workspace_capability="bad"),
        telegram_config(webhook_secret=CAP),
        telegram_config(enabled="true"),
        telegram_config(url="https://example.invalid/egress"),
        telegram_config(scopes=[]),
        telegram_config(scopes=[{"user_id": "42", "chat_id": "42"}] * 2),
    ):
        response = client.put(ADMIN + "/telegram", headers=owner, json=payload)
        assert response.status_code == 422 and response.json() == {"error": "invalid_bot_config"}
        assert CAP not in response.text and WEBHOOK not in response.text
    assert not (settings.state_dir / "bot-config.json").exists()


def test_telegram_private_scope_size_auth_replay_and_local_citations(bot, owner):
    client, seen = bot
    assert (
        client.put(
            ADMIN + "/telegram", headers=owner, json=telegram_config(enabled=True)
        ).status_code
        == 200
    )
    assert client.post(TG, json=telegram_event()).status_code == 401
    assert client.post(TG, headers=HEADERS, json=telegram_event(from_user=41)).status_code == 403
    assert client.post(TG, headers=HEADERS, json=telegram_event(chat=41)).status_code == 403
    assert (
        client.post(TG, headers=HEADERS, json=telegram_event(chat_type="group")).status_code == 403
    )
    assert (
        client.post(TG, headers=HEADERS, json=telegram_event(date=STAMP - 301)).status_code == 401
    )
    assert (
        client.post(TG, headers=HEADERS, json=telegram_event(text="/rag " + "a" * 301)).status_code
        == 400
    )
    assert (
        client.post(TG, headers=HEADERS, json=telegram_event(text="a" * 12_288)).status_code == 413
    )
    unsupported = client.post(TG, headers=HEADERS, json={"edited_message": telegram_event()})
    assert unsupported.status_code == 200 and unsupported.json() == {}
    assert seen == []
    ok = client.post(TG, headers=HEADERS, json=telegram_event())
    assert ok.status_code == 200
    body = ok.json()
    assert body["method"] == "sendMessage" and body["chat_id"] == 42
    assert body["link_preview_options"] == {"is_disabled": True}
    assert "Sources.txt, page 2" in body["text"] and "Never relay" not in ok.text
    assert WID not in ok.text and CAP not in ok.text and WEBHOOK not in ok.text
    replay = client.post(TG, headers=HEADERS, json=telegram_event())
    assert replay.status_code == 200 and replay.json() == {}
    assert seen == ["demo"]


def test_admission_is_bounded_and_retries_do_not_create_work():
    a = Admission()
    assert a.claim("telegram", "1")
    assert not a.claim("telegram", "1")
    for n in range(2, 13):
        assert a.claim("telegram", str(n))
    with pytest.raises(RagError, match="bot_rate_limit"):
        a.claim("telegram", "13")
    assert len(a.ids) == 12
    assert a.claim("discord", "1")
    assert not a.claim("discord", "1")


def test_enabled_persists_and_nonprivate_config_fails_closed(settings, owner, fixture_core):
    path = settings.state_dir / "bot-config.json"
    with TestClient(create_app(settings, now=lambda: STAMP)) as client:
        assert (
            client.put(
                ADMIN + "/telegram", headers=owner, json=telegram_config(enabled=True)
            ).status_code
            == 200
        )
    with TestClient(create_app(settings, now=lambda: STAMP)) as client:
        assert client.get(ADMIN, headers=owner).json()["telegram"]["enabled"]
    path.chmod(0o644)
    with pytest.raises(RagError, match="invalid_private_bot_config"):
        create_app(settings)


def test_non_loopback_core_rejected_before_any_transport(settings):
    external = settings.model_copy(update={"api_url": "https://not-authorized.invalid:443"})
    with pytest.raises(RagError, match="bot_requires_loopback_core"):
        create_app(external)


@pytest.fixture
def discord_signer(tmp_path):
    executable = _openssl()
    if not executable:
        pytest.skip("OpenSSL 3+ is required for the optional Discord adapter")
    secret = tmp_path / "ephemeral-fixture-key.pem"
    signed = tmp_path / "signed-data"
    sign_output = tmp_path / "signature"
    subprocess.run(
        [executable, "genpkey", "-algorithm", "ED25519", "-out", str(secret)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    der = subprocess.check_output(
        [executable, "pkey", "-in", str(secret), "-pubout", "-outform", "DER"]
    )
    assert der.startswith(bytes.fromhex("302a300506032b6570032100"))
    public = der[-32:].hex()

    def issuer(event: dict | bytes, stamp=STAMP):
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        signed.write_bytes(str(stamp).encode() + body)
        subprocess.run(
            [
                executable,
                "pkeyutl",
                "-sign",
                "-rawin",
                "-inkey",
                str(secret),
                "-in",
                str(signed),
                "-out",
                str(sign_output),
            ],
            check=True,
        )
        return body, {
            "content-type": "application/json",
            "X-Signature-Timestamp": str(stamp),
            "X-Signature-Ed25519": sign_output.read_bytes().hex(),
        }

    return public, issuer


def discord_command(guild="55", channel="56", user="57", name="rag"):
    return {
        "id": "101",
        "type": 2,
        "guild_id": guild,
        "channel_id": channel,
        "member": {"user": {"id": user}},
        "data": {"name": name, "options": [{"name": "query", "type": 3, "value": "source"}]},
    }


def test_discord_verifies_raw_signed_payload_before_parse_and_scopes(bot, owner, discord_signer):
    client, seen = bot
    public_key, signer = discord_signer
    config = {
        "enabled": True,
        "workspace_id": WID,
        "workspace_capability": CAP,
        "public_key": public_key,
        "scopes": [{"user_id": "57", "guild_id": "55", "channel_id": "56"}],
    }
    response = client.put(ADMIN + "/discord", headers=owner, json=config)
    assert response.status_code == 200 and response.json()["discord"]["enabled"]
    assert public_key not in response.text and CAP not in response.text
    body, signature = signer({"type": 1})
    assert client.post(DC, headers=signature, content=body).json() == {"type": 1}
    assert client.post(DC, headers=signature, content=b"{").status_code == 401
    assert client.post(DC, headers=signature, content=body + b" ").status_code == 401
    body, signature = signer(b"not JSON")
    assert client.post(DC, headers=signature, content=body).status_code == 400
    body, signature = signer({"type": 1}, stamp=STAMP - 121)
    assert client.post(DC, headers=signature, content=body).status_code == 401
    for event in (
        discord_command(guild="99"),
        discord_command(channel="99"),
        discord_command(user="99"),
    ):
        body, signature = signer(event)
        assert client.post(DC, headers=signature, content=body).status_code == 403
    body, signature = signer(discord_command(name="nope"))
    assert client.post(DC, headers=signature, content=body).status_code == 400
    assert seen == []
    body, signature = signer(discord_command())
    ok = client.post(DC, headers=signature, content=body)
    assert ok.status_code == 200 and ok.json()["type"] == 4
    assert ok.json()["data"]["flags"] == 64
    assert ok.json()["data"]["allowed_mentions"] == {"parse": []}
    assert "Sources.txt" in ok.text and CAP not in ok.text and WID not in ok.text
    assert client.post(DC, headers=signature, content=body).status_code == 409
    assert seen == ["source"]


def test_optional_discord_disabled_without_verifier(settings, owner, monkeypatch):
    monkeypatch.setattr("rag_core.bot_api._openssl", lambda: None)
    with TestClient(create_app(settings)) as client:
        payload = {
            "enabled": True,
            "workspace_id": WID,
            "workspace_capability": CAP,
            "public_key": "a" * 64,
            "scopes": [{"user_id": "57", "guild_id": "55", "channel_id": "56"}],
        }
        assert client.put(ADMIN + "/discord", headers=owner, json=payload).status_code == 503
        assert client.get(ADMIN, headers=owner).json()["discord"] == {
            "configured": False,
            "enabled": False,
            "available": False,
        }


def test_core_redirects_are_not_followed(settings, owner):
    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(307, headers={"location": "https://example.invalid/no"})

    with TestClient(
        create_app(settings, transport=httpx.MockTransport(handler), now=lambda: STAMP)
    ) as client:
        client.put(ADMIN + "/telegram", headers=owner, json=telegram_config(enabled=True))
        res = client.post(TG, headers=HEADERS, json=telegram_event())
        assert res.status_code == 200
        assert res.json()["text"] == "Retrieval is temporarily unavailable. Please try again later."
        duplicate = client.post(TG, headers=HEADERS, json=telegram_event())
        assert duplicate.status_code == 200 and duplicate.json() == {}
    assert requests == [f"http://127.0.0.1:8000/workspaces/{WID}/search"]


def test_core_enforces_workspace_capability_and_bot_uses_actual_search(service, spaces, owner):
    from rag_core.api import create_app as core_app

    alpha, beta = spaces
    service.submit("owner", alpha["id"], "Alpha.txt", b"shared subject alpha sample")
    service.submit("owner", beta["id"], "Beta.txt", b"shared subject beta sample")
    assert service.run_one() and service.run_one()
    transport = httpx.ASGITransport(
        app=core_app(service.settings, service=service, start_worker=False)
    )
    with TestClient(create_app(service.settings, transport=transport, now=lambda: STAMP)) as client:
        first = telegram_config(
            enabled=True, workspace_id=alpha["id"], workspace_capability=alpha["capability"]
        )
        assert client.put(ADMIN + "/telegram", headers=owner, json=first).status_code == 200
        allowed = client.post(TG, headers=HEADERS, json=telegram_event(text="/rag shared subject"))
        assert "Alpha.txt" in allowed.json()["text"] and "Beta.txt" not in allowed.text
        mismatched = telegram_config(
            enabled=True, workspace_id=beta["id"], workspace_capability=alpha["capability"]
        )
        assert client.put(ADMIN + "/telegram", headers=owner, json=mismatched).status_code == 200
        denied = client.post(
            TG, headers=HEADERS, json=telegram_event(message_id=2, text="/rag shared subject")
        )
        assert (
            denied.json()["text"] == "Retrieval is temporarily unavailable. Please try again later."
        )
        assert "Beta.txt" not in denied.text and "Alpha.txt" not in denied.text


def test_discord_replies_ephemerally_when_loopback_retrieval_times_out(
    settings,
    owner,
    discord_signer,
):
    import asyncio

    attempted = []

    async def delayed(request):
        attempted.append(True)
        await asyncio.sleep(5)
        raise AssertionError("Whole retrieval deadline was not applied")

    public_key, signer = discord_signer
    with TestClient(
        create_app(settings, transport=httpx.MockTransport(delayed), now=lambda: STAMP)
    ) as client:
        payload = {
            "enabled": True,
            "workspace_id": WID,
            "workspace_capability": CAP,
            "public_key": public_key,
            "scopes": [{"user_id": "57", "guild_id": "55", "channel_id": "56"}],
        }
        assert client.put(ADMIN + "/discord", headers=owner, json=payload).status_code == 200
        body, signature = signer(discord_command())
        result = client.post(DC, headers=signature, content=body)
        assert attempted == [True]
        assert result.json() == {
            "type": 4,
            "data": {
                "content": "Retrieval is temporarily unavailable. Please try again later.",
                "flags": 64,
                "allowed_mentions": {"parse": []},
            },
        }
        repeated = client.post(DC, headers=signature, content=body)
        assert repeated.status_code == 409 and attempted == [True]


def test_revoked_core_capability_fails_closed_without_reconfiguring_bot(service, spaces, owner):
    from rag_core.api import create_app as core_app
    from rag_core.store import token_hash

    workspace, _ = spaces
    service.submit("owner", workspace["id"], "PreviouslyAuthorized.txt", b"fixture subject")
    assert service.run_one()
    transport = httpx.ASGITransport(
        app=core_app(service.settings, service=service, start_worker=False)
    )
    with TestClient(create_app(service.settings, transport=transport, now=lambda: STAMP)) as client:
        config = telegram_config(
            enabled=True,
            workspace_id=workspace["id"],
            workspace_capability=workspace["capability"],
        )
        assert client.put(ADMIN + "/telegram", headers=owner, json=config).status_code == 200
        before = client.post(TG, headers=HEADERS, json=telegram_event(text="/rag fixture subject"))
        assert "PreviouslyAuthorized.txt" in before.text
        replacement = hashlib.sha256(b"replacement-fixture-workspace-capability").hexdigest()
        with service.store.connect() as db:
            db.execute(
                "UPDATE workspaces SET capability_hash=? WHERE id=?",
                (token_hash(replacement), workspace["id"]),
            )
        assert client.get(ADMIN, headers=owner).json()["telegram"]["enabled"]
        after = client.post(
            TG, headers=HEADERS, json=telegram_event(message_id=2, text="/rag fixture subject")
        )
        assert (
            after.json()["text"] == "Retrieval is temporarily unavailable. Please try again later."
        )
        assert "PreviouslyAuthorized.txt" not in after.text and replacement not in after.text


def test_bot_respects_real_core_review_before_and_after_approval(settings, owner):
    from conftest import FixtureEmbedder, FixtureVectors

    from rag_core.api import create_app as core_app
    from rag_core.service import Service

    review_settings = settings.model_copy(update={"document_review_required": True})
    service = Service(review_settings, embedder=FixtureEmbedder(), vectors=FixtureVectors())
    workspace = service.store.create_workspace("owner", "review-fixture")
    wid = workspace["id"]
    job = service.submit("owner", wid, "ReviewFixture.txt", b"orchard plum private fixture excerpt")
    assert service.run_one()
    completed = service.job("owner", wid, job["id"])
    assert completed["state"] == "COMPLETED"
    did = completed["document"]
    uri = f"/workspaces/{wid}/documents/{did}/review"
    core = core_app(review_settings, service=service, start_worker=False)
    transport = httpx.ASGITransport(app=core)
    with (
        TestClient(core) as workspace_client,
        TestClient(
            create_app(review_settings, transport=transport, now=lambda: STAMP)
        ) as bot_client,
    ):
        config = telegram_config(
            enabled=True, workspace_id=wid, workspace_capability=workspace["capability"]
        )
        assert bot_client.put(ADMIN + "/telegram", headers=owner, json=config).status_code == 200

        def search(event: int) -> str:
            response = bot_client.post(
                TG,
                headers=HEADERS,
                json=telegram_event(message_id=event, text="/rag orchard plum"),
            )
            assert response.status_code == 200
            return response.json()["text"]

        no_match = "No matching sources in the configured workspace."
        assert search(1) == no_match
        scoped = {"Authorization": "Bearer " + workspace["capability"]}
        assert (
            workspace_client.put(uri, headers=scoped, json={"state": "approved"}).status_code == 403
        )
        assert search(2) == no_match
        assert workspace_client.put(uri, headers=owner, json={"state": "approved"}).json() == {
            "id": did,
            "review_state": "approved",
        }
        approved = search(3)
        assert "ReviewFixture.txt" in approved
        assert "private fixture excerpt" not in approved
        assert workspace["capability"] not in approved
        assert workspace_client.put(uri, headers=owner, json={"state": "revoked"}).json() == {
            "id": did,
            "review_state": "revoked",
        }
        assert search(4) == no_match
        assert bot_client.get(ADMIN, headers=owner).json()["telegram"]["enabled"]
