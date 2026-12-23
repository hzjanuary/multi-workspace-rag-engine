"""Opt-in, standalone Telegram and Discord retrieval webhooks; never a bot client."""

import asyncio
import fcntl
import hmac
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .bot_config import (
    CONFIG_LIMIT,
    ConfigStore,
    DiscordConfig,
    Platform,
    RouteConfig,
    TelegramConfig,
    object_json,
    parse_route,
)
from .errors import RagError
from .settings import Settings, filename, load_settings

WEBHOOK_LIMIT = 12_288
BODY_TIMEOUT = 0.65
DISCORD_WINDOW = 120
DISCORD_HANDLER_BUDGET = 2.55
TELEGRAM_WINDOW = 300
REPLAY_TTL = 2 * TELEGRAM_WINDOW + 1
DER_ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")


def _single_header(request: Request, name: str) -> str:
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else ""


async def _body(request: Request, limit: int) -> bytes:
    if (
        _single_header(request, "content-type").partition(";")[0].strip().lower()
        != "application/json"
    ):
        raise RagError("invalid_content_type", 415)
    content_length = request.headers.getlist("content-length")
    if content_length and (
        len(content_length) != 1
        or not re.fullmatch(r"[0-9]{1,8}", content_length[0])
        or int(content_length[0]) > limit
    ):
        raise RagError("request_size_limit", 413)
    data = bytearray()
    async with asyncio.timeout(BODY_TIMEOUT):
        async for part in request.stream():
            if len(data) + len(part) > limit:
                raise RagError("request_size_limit", 413)
            data.extend(part)
    return bytes(data)


def _json(data: bytes) -> dict:
    try:
        return object_json(data)
    except (ValueError, RecursionError):
        raise RagError("invalid_request", 400) from None


@lru_cache(maxsize=1)
def _openssl() -> str | None:
    executable = shutil.which("openssl")
    if executable:
        try:
            version = subprocess.run(
                [executable, "version"],
                capture_output=True,
                timeout=1.0,
                check=True,
                env={"PATH": os.defpath, "LC_ALL": "C"},
            ).stdout[:80]
            match = re.match(rb"OpenSSL ([0-9]+)\.", version)
            if match and int(match.group(1)) >= 3:
                return executable
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def verify_discord(executable: str, public_key: str, signature: str, message: bytes) -> bool:
    """Invoke OpenSSL's Ed25519 verifier over unmodified signed bytes."""
    try:
        with tempfile.TemporaryDirectory(prefix="rag-bot-verify-") as tmp:
            root = Path(tmp)
            (root / "pub.der").write_bytes(DER_ED25519_SPKI + bytes.fromhex(public_key))
            (root / "sig").write_bytes(bytes.fromhex(signature))
            (root / "message").write_bytes(message)
            return (
                subprocess.run(
                    [
                        executable,
                        "pkeyutl",
                        "-verify",
                        "-pubin",
                        "-keyform",
                        "DER",
                        "-inkey",
                        "pub.der",
                        "-rawin",
                        "-in",
                        "message",
                        "-sigfile",
                        "sig",
                    ],
                    cwd=root,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=0.75,
                    env={"PATH": os.defpath, "LC_ALL": "C"},
                    check=False,
                ).returncode
                == 0
            )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def _loopback(url: str) -> str:
    try:
        u = urlsplit(url)
        if (
            u.scheme not in {"http", "https"}
            or u.hostname not in {"127.0.0.1", "::1"}
            or u.username
            or u.password
            or u.query
            or u.fragment
            or u.path not in {"", "/"}
            or not u.port
        ):
            raise ValueError
        return url.rstrip("/")
    except ValueError:
        raise RagError("bot_requires_loopback_core", 503) from None


class Admission:
    """Single-worker bounded state. No request queue and no persisted message bodies."""

    def __init__(self):
        self.active = 0
        self.windows: dict[tuple[Platform, str], tuple[int, int]] = {}
        self.ids: dict[tuple[Platform, str], float] = {}

    def rate(self, platform: Platform, stage: str, limit: int) -> None:
        key = (platform, stage)
        now = int(time.monotonic() // 60)
        minute, count = self.windows.get(key, (now, 0))
        if minute != now:
            count = 0
        if count >= limit:
            raise RagError("bot_rate_limit", 429)
        self.windows[key] = (now, count + 1)

    def claim(self, platform: Platform, key: str) -> bool:
        now = time.monotonic()
        for expired in [event for event, ttl in self.ids.items() if ttl <= now]:
            del self.ids[expired]
        replay = platform, key
        if replay in self.ids:
            return False
        self.rate(platform, "authorized", 12)
        if len(self.ids) >= 256:
            raise RagError("bot_replay_window_full", 429)
        self.ids[replay] = now + REPLAY_TTL
        return True


def _fresh(value: int, seconds: int, now: Callable[[], float]) -> bool:
    return abs(now() - value) <= seconds


def _query(value) -> str:
    if not isinstance(value, str):
        raise RagError("invalid_bot_query", 400)
    text = value.strip()
    if not 1 <= len(text) <= 300 or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise RagError("invalid_bot_query", 400)
    return text


def _discord_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        raise RagError("invalid_bot_identity", 400)
    if int(value) >= 2**64:
        raise RagError("invalid_bot_identity", 400)
    return value


def _telegram_id(value) -> str:
    if type(value) is not int or not 0 < value < 2**52:
        raise RagError("invalid_bot_identity", 400)
    return str(value)


def _mapping(value) -> dict:
    if not isinstance(value, dict):
        raise RagError("invalid_bot_event", 400)
    return value


def _format_found(body: dict, workspace_id: str) -> str:
    matches = body.get("matches")
    if body.get("status") not in {"matched", "no_match"} or not isinstance(matches, list):
        raise RagError("bot_core_response_invalid", 502)
    if not matches:
        return "No matching sources in the configured workspace."
    items: list[str] = []
    for match in matches[:3]:
        m = _mapping(match)
        ref = m.get("citation")
        if not isinstance(ref, str) or not re.fullmatch(
            rf"{workspace_id}:[0-9a-f]{{32}}:[0-9a-f]{{32}}",
            ref,
        ):
            raise RagError("bot_core_response_invalid", 502)
        label = m.get("filename")
        if not isinstance(label, str):
            raise RagError("bot_core_response_invalid", 502)
        filename(label)
        page = m.get("page")
        location = f", page {page}" if type(page) is int and 1 <= page <= 100_000 else ""
        items.append(f"{len(items) + 1}. {label}{location} [{ref[-8:]}]")
    return "Matching sources (retrieval only)\n" + "\n".join(items)


async def _search(core: str, route: RouteConfig, query: str, transport, timeout: float) -> str:
    async with (
        asyncio.timeout(timeout),
        httpx.AsyncClient(
            timeout=httpx.Timeout(1.35),
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        ) as client,
        client.stream(
            "POST",
            f"{core}/workspaces/{route.workspace_id}/search",
            headers={
                "Authorization": "Bearer " + route.workspace_capability.get_secret_value(),
                "Accept-Encoding": "identity",
            },
            json={"query": query, "limit": 3, "rerank": True},
        ) as response,
    ):
        if (
            response.status_code != 200
            or response.headers.get("content-encoding", "identity") != "identity"
            or response.headers.get("content-type", "").partition(";")[0] != "application/json"
        ):
            raise RagError("bot_core_unavailable", 502)
        data = bytearray()
        async for part in response.aiter_raw():
            if len(data) + len(part) > CONFIG_LIMIT:
                raise RagError("bot_core_response_invalid", 502)
            data.extend(part)
    return _format_found(_json(bytes(data)), route.workspace_id)


def create_app(
    settings: Settings | None = None,
    *,
    config_path: Path | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    now: Callable[[], float] = time.time,
) -> FastAPI:
    settings = settings or load_settings()
    core = _loopback(settings.api_url)
    path = (config_path or settings.state_dir / "bot-config.json").absolute()
    openssl = _openssl()
    config = ConfigStore(path, settings.owner_token, discord_available=openssl is not None)
    gates = Admission()

    @asynccontextmanager
    async def lifespan(app):
        lockpath = path.parent / (path.name + ".lock")
        fd = os.open(lockpath, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RagError("bot_single_instance_required", 503) from None
            yield
        finally:
            os.close(fd)

    app = FastAPI(
        docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False, lifespan=lifespan
    )

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        admitted = False
        try:
            if gates.active >= 4:
                raise RagError("bot_concurrency_limit", 429)
            gates.active += 1
            admitted = True
            return await call_next(request)
        except RagError as exc:
            return JSONResponse({"error": exc.code}, status_code=exc.status)
        except TimeoutError:
            return JSONResponse({"error": "bot_request_timeout"}, status_code=408)
        except Exception:
            return JSONResponse({"error": "bot_internal_error"}, status_code=500)
        finally:
            if admitted:
                gates.active -= 1

    @app.exception_handler(RagError)
    async def domain_error(request, exc):
        return JSONResponse({"error": exc.code}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_route(request, exc):
        return JSONResponse({"error": "invalid_request"}, status_code=422)

    def _owner(request: Request) -> None:
        header = _single_header(request, "authorization")
        if (
            len(header) != 71
            or not header.isascii()
            or not header.startswith("Bearer ")
            or not hmac.compare_digest(header[7:], settings.owner_token)
        ):
            raise RagError("bot_owner_required", 401)

    async def _answer(
        platform: Platform, route: RouteConfig, query: str, *, timeout: float = 1.55
    ) -> str:
        try:
            if timeout <= 0.03:
                raise RagError("bot_core_deadline", 504)
            value = await _search(core, route, query, transport, timeout)
        except (RagError, httpx.HTTPError, TimeoutError):
            value = "Retrieval is temporarily unavailable. Please try again later."
        if config.route(platform) is not route:
            raise RagError("bot_config_changed", 409)
        return value

    @app.get("/admin/bots")
    async def bot_status(request: Request):
        _owner(request)
        return config.status()

    @app.put("/admin/bots/{platform}")
    async def bot_configure(platform: Platform, request: Request):
        _owner(request)
        route = parse_route(
            platform, _json(await _body(request, CONFIG_LIMIT)), settings.owner_token
        )
        if route.enabled and platform == "discord" and openssl is None:
            raise RagError("discord_verifier_unavailable", 503)
        await asyncio.to_thread(config.put, platform, route)
        return config.status()

    @app.delete("/admin/bots/{platform}")
    async def bot_disable(platform: Platform, request: Request):
        _owner(request)
        await asyncio.to_thread(config.put, platform, None)
        return config.status()

    @app.post("/telegram/webhook")
    async def telegram(request: Request):
        route = config.route("telegram")
        if not isinstance(route, TelegramConfig) or not route.enabled:
            raise RagError("bot_not_enabled", 404)
        gates.rate("telegram", "ingress", 120)
        secret = _single_header(request, "x-telegram-bot-api-secret-token")
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret) or not hmac.compare_digest(
            secret, route.webhook_secret.get_secret_value()
        ):
            raise RagError("bot_unauthorized", 401)
        data = _json(await _body(request, WEBHOOK_LIMIT))
        if "message" not in data:
            return {}  # Edited messages and unsupported update types never start retrieval.
        mid = data.get("update_id")
        msg = _mapping(data["message"])
        if type(mid) is not int or not 0 <= mid < 2**52:
            raise RagError("invalid_bot_event", 400)
        text = msg.get("text")
        if not isinstance(text, str) or not text.startswith("/rag "):
            return {}
        sender, chat = _mapping(msg.get("from")), _mapping(msg.get("chat"))
        user_id, chat_id = _telegram_id(sender.get("id")), _telegram_id(chat.get("id"))
        if (
            sender.get("is_bot") is not False
            or chat.get("type") != "private"
            or not any((s.user_id, s.chat_id) == (user_id, chat_id) for s in route.scopes)
        ):
            raise RagError("bot_scope_forbidden", 403)
        date = msg.get("date")
        if type(date) is not int or not _fresh(date, TELEGRAM_WINDOW, now):
            raise RagError("stale_bot_request", 401)
        query = _query(text[5:])
        if not gates.claim("telegram", str(mid)):
            return {}
        answer = await _answer("telegram", route, query)
        return {
            "method": "sendMessage",
            "chat_id": int(chat_id),
            "text": answer,
            "link_preview_options": {"is_disabled": True},
        }

    @app.post("/discord/interactions")
    async def discord(request: Request):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + DISCORD_HANDLER_BUDGET
        route = config.route("discord")
        if not isinstance(route, DiscordConfig) or not route.enabled:
            raise RagError("bot_not_enabled", 404)
        if openssl is None:
            raise RagError("discord_verifier_unavailable", 503)
        gates.rate("discord", "ingress", 120)
        ts = _single_header(request, "x-signature-timestamp")
        sig = _single_header(request, "x-signature-ed25519")
        if (
            not re.fullmatch(r"[0-9]{1,12}", ts)
            or not re.fullmatch(r"[A-Fa-f0-9]{128}", sig)
            or not _fresh(int(ts), DISCORD_WINDOW, now)
        ):
            raise RagError("bot_unauthorized", 401)
        payload = await _body(request, WEBHOOK_LIMIT)
        if not await asyncio.to_thread(
            verify_discord, openssl, route.public_key, sig, ts.encode() + payload
        ):
            raise RagError("bot_unauthorized", 401)
        data = _json(payload)
        if config.route("discord") is not route:
            raise RagError("bot_config_changed", 409)
        kind = data.get("type")
        if type(kind) is int and kind == 1:
            return {"type": 1}
        if type(kind) is not int or kind != 2:
            raise RagError("unsupported_bot_event", 400)
        interaction_id = _discord_id(data.get("id"))
        member = _mapping(data.get("member"))
        user = _mapping(member.get("user"))
        user_id, guild_id, channel_id = (
            _discord_id(user.get("id")),
            _discord_id(data.get("guild_id")),
            _discord_id(data.get("channel_id")),
        )
        if user.get("bot", False) is not False or not any(
            (s.user_id, s.guild_id, s.channel_id) == (user_id, guild_id, channel_id)
            for s in route.scopes
        ):
            raise RagError("bot_scope_forbidden", 403)
        data = _mapping(data.get("data"))
        options = data.get("options")
        if data.get("name") != "rag" or not isinstance(options, list) or len(options) != 1:
            raise RagError("unsupported_bot_command", 400)
        option = _mapping(options[0])
        if option.get("name") != "query" or option.get("type") != 3:
            raise RagError("unsupported_bot_command", 400)
        query = _query(option.get("value"))
        if not gates.claim("discord", interaction_id):
            raise RagError("duplicate_bot_request", 409)
        answer = await _answer("discord", route, query, timeout=min(1.55, deadline - loop.time()))
        return {
            "type": 4,
            "data": {"content": answer, "flags": 64, "allowed_mentions": {"parse": []}},
        }

    return app


def main() -> None:
    import uvicorn

    try:
        app = create_app()
    except RagError as exc:
        raise SystemExit(exc.code) from None
    uvicorn.run(app, host="127.0.0.1", port=8002, access_log=False, workers=1)


if __name__ == "__main__":
    main()
