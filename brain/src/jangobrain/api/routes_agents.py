from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..agents.registry import load_profiles, route
from ..agents.runner import AgentRunner
from ..auth import require
from ..brain.service import BrainService
from .routes_brain import svc

router = APIRouter(prefix="/v1/agents")
reader = Depends(require("read"))


class AgentAsk(BaseModel):
    question: str
    scopes: list[str] | None = None


@router.get("", dependencies=[reader])
def list_agents(request: Request):
    return [p.model_dump() for p in load_profiles(request.app.state.settings).values()]


@router.post("/route", dependencies=[reader])
def route_question(b: AgentAsk, request: Request):
    agent, scores = route(b.question, load_profiles(request.app.state.settings))
    return {"agent": agent, "scores": scores}


@router.post("/{agent_id}/ask", dependencies=[Depends(require("admin"))])
def ask_agent(agent_id: str, b: AgentAsk, request: Request, brain: BrainService = Depends(svc)):
    profiles = load_profiles(request.app.state.settings)
    if agent_id not in profiles:
        raise HTTPException(404, "unknown agent")
    if brain.provider is None:
        raise HTTPException(503, "no AI provider")
    runner = AgentRunner(brain)

    def gen():
        for ev in runner.ask_stream(profiles[agent_id], b.question, b.scopes):
            yield f"data: {json.dumps(ev, default=str)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})
