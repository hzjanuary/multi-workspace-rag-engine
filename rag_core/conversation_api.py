"""Workspace + independent session capability; no workspace-wide conversation list."""

from typing import Literal

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .conversations import MAX_TURN_BYTES, ConversationStore
from .service import Service


class ConversationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    retention_days: int | None = Field(default=None, ge=1, le=30)


class TurnInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=MAX_TURN_BYTES)


def register_history(app: FastAPI, service: Service, history: ConversationStore, principal) -> None:
    root = "/workspaces/{wid}/conversations"

    @app.post(root, status_code=201)
    def create_history(wid: str, body: ConversationInput, p: str = Depends(principal)):
        with service.operation_lock:
            service.store.workspace(p, wid)
            data = history.create(wid, body.retention_days)
        return JSONResponse(data, status_code=201, headers={"Cache-Control": "no-store"})

    @app.get(root + "/{cid}")
    def read_history(wid: str, cid: str, request: Request, p: str = Depends(principal)):
        with service.operation_lock:
            service.store.workspace(p, wid)
            data = history.read(wid, cid, request.headers.get("X-RAG-Conversation-Token", ""))
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.post(root + "/{cid}/turns", status_code=201)
    def append_turn(
        wid: str, cid: str, body: TurnInput, request: Request, p: str = Depends(principal)
    ):
        with service.operation_lock:
            service.store.workspace(p, wid)
            data = history.append(
                wid,
                cid,
                request.headers.get("X-RAG-Conversation-Token", ""),
                body.role,
                body.content,
            )
        return JSONResponse(data, status_code=201, headers={"Cache-Control": "no-store"})

    @app.delete(root + "/{cid}")
    def delete_history(
        wid: str, cid: str, confirm: str, request: Request, p: str = Depends(principal)
    ):
        with service.operation_lock:
            service.store.workspace(p, wid)
            history.delete(wid, cid, request.headers.get("X-RAG-Conversation-Token", ""), confirm)
        return JSONResponse({"status": "deleted"}, headers={"Cache-Control": "no-store"})
