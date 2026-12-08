from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from mlc.agent.bot_socket import BadReply, BotSocket, BotUnreachable

AgentCommand = Literal["pause", "resume", "stop", "estop", "reload_config", "get_snapshot"]


class CommandBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    cmd: AgentCommand


def command_router(bot: BotSocket) -> APIRouter:
    router = APIRouter()

    @router.post("/command")
    def command(body: CommandBody) -> dict[str, Any]:
        try:
            return bot.send(body.cmd)
        except BotUnreachable as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except BadReply as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return router
