"""Private operator state for the optional messaging adapter."""

import hmac
import json
import os
import stat
import tempfile
from pathlib import Path
from threading import Lock
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from .errors import RagError
from .settings import private_path

Platform = Literal["telegram", "discord"]
CONFIG_LIMIT = 16_384
WorkspaceID = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{32}$")]
PlatformID = Annotated[str, StringConstraints(strict=True, pattern=r"^[1-9][0-9]{0,19}$")]
PublicKey = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-fA-F]{64}$")]
Capability = Annotated[SecretStr, Field(min_length=64, max_length=64)]
WebhookSecret = Annotated[SecretStr, Field(min_length=32, max_length=256)]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TelegramScope(Frozen):
    user_id: PlatformID
    chat_id: PlatformID


class DiscordScope(Frozen):
    user_id: PlatformID
    guild_id: PlatformID
    channel_id: PlatformID


class Route(Frozen):
    enabled: Annotated[bool, Field(strict=True)] = False
    workspace_id: WorkspaceID
    workspace_capability: Capability


class TelegramConfig(Route):
    webhook_secret: WebhookSecret
    scopes: tuple[TelegramScope, ...] = Field(min_length=1, max_length=32)


class DiscordConfig(Route):
    public_key: PublicKey
    scopes: tuple[DiscordScope, ...] = Field(min_length=1, max_length=32)


RouteConfig = TelegramConfig | DiscordConfig


class BotConfig(Frozen):
    telegram: TelegramConfig | None = None
    discord: DiscordConfig | None = None


def object_json(data: bytes) -> dict[str, Any]:
    def pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in values:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result

    def invalid_constant(_: str) -> None:
        raise ValueError("invalid JSON constant")

    result = json.loads(
        data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid_constant
    )
    if not isinstance(result, dict):
        raise ValueError("JSON object expected")
    return result


def _check(route: RouteConfig, owner: str) -> None:
    import re

    token = route.workspace_capability.get_secret_value()
    if not re.fullmatch(r"[0-9a-f]{64}", token) or len(set(token)) < 12:
        raise ValueError("workspace capability required")
    if hmac.compare_digest(token, owner):
        raise ValueError("owner token is not a workspace capability")
    if len(set(route.scopes)) != len(route.scopes):
        raise ValueError("duplicate scope")
    if any(int(value) >= 2**64 for scope in route.scopes for value in scope.model_dump().values()):
        raise ValueError("invalid platform identifier")
    if isinstance(route, TelegramConfig):
        secret = route.webhook_secret.get_secret_value()
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret)
            or len(set(secret)) < 12
            or hmac.compare_digest(secret, token)
            or hmac.compare_digest(secret, owner)
            or any(int(s.user_id) >= 2**52 or int(s.chat_id) >= 2**52 for s in route.scopes)
        ):
            raise ValueError("independent generated webhook secret required")


def parse_route(platform: Platform, incoming: dict[str, Any], owner: str) -> RouteConfig:
    try:
        route = (
            TelegramConfig.model_validate(incoming)
            if platform == "telegram"
            else DiscordConfig.model_validate(incoming)
        )
        _check(route, owner)
        return route
    except (ValueError, TypeError, RecursionError):
        raise RagError("invalid_bot_config", 422) from None


def _file_payload(config: BotConfig) -> bytes:
    data = config.model_dump(mode="json")
    for platform, route in (("telegram", config.telegram), ("discord", config.discord)):
        if route:
            data[platform]["workspace_capability"] = route.workspace_capability.get_secret_value()
            if isinstance(route, TelegramConfig):
                data[platform]["webhook_secret"] = route.webhook_secret.get_secret_value()
    return json.dumps(data, separators=(",", ":")).encode()


class ConfigStore:
    def __init__(self, path: Path, owner: str, *, discord_available: bool):
        self.path = path.absolute()
        self.owner = owner
        self.discord_available = discord_available
        self.lock = Lock()
        private_path(self.path.parent, directory=True)
        self.config = self._load()

    def _load(self) -> BotConfig:
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return BotConfig()
        except OSError:
            raise RagError("invalid_private_bot_config", 503) from None
        try:
            with os.fdopen(fd, "rb") as f:
                st = os.fstat(f.fileno())
                if (
                    not stat.S_ISREG(st.st_mode)
                    or st.st_uid != os.getuid()
                    or stat.S_IMODE(st.st_mode) != 0o600
                ):
                    raise ValueError("regular private file required")
                data = f.read(CONFIG_LIMIT + 1)
            if len(data) > CONFIG_LIMIT:
                raise ValueError("private bot config too large")
            config = BotConfig.model_validate(object_json(data))
            for route in (config.telegram, config.discord):
                if route:
                    _check(route, self.owner)
            return config
        except (OSError, ValueError, TypeError, RecursionError):
            raise RagError("invalid_private_bot_config", 503) from None

    def status(self) -> dict:
        with self.lock:
            return {
                "telegram": {
                    "configured": self.config.telegram is not None,
                    "enabled": bool(self.config.telegram and self.config.telegram.enabled),
                    "available": True,
                },
                "discord": {
                    "configured": self.config.discord is not None,
                    "enabled": bool(
                        self.config.discord
                        and self.config.discord.enabled
                        and self.discord_available
                    ),
                    "available": self.discord_available,
                },
            }

    def route(self, platform: Platform) -> RouteConfig | None:
        with self.lock:
            return self.config.telegram if platform == "telegram" else self.config.discord

    def put(self, platform: Platform, route: RouteConfig | None) -> None:
        with self.lock:
            try:
                private_path(self.path.parent, directory=True)
                if self.path.is_symlink():
                    raise OSError("unsafe private config")
                new = self.config.model_copy(update={platform: route})
                data = _file_payload(new)
                if len(data) > CONFIG_LIMIT:
                    raise ValueError("private bot config too large")
                fd, tmp = tempfile.mkstemp(prefix=".bots-", dir=self.path.parent)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, self.path)
                    self.config = new
                    dirfd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(dirfd)
                    finally:
                        os.close(dirfd)
                finally:
                    Path(tmp).unlink(missing_ok=True)
            except (OSError, ValueError, RagError):
                raise RagError("bot_config_write_failed", 503) from None
