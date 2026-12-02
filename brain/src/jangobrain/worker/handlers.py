"""Job handler registry. Handlers receive a JobContext and the job payload."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from ..config import Settings


@dataclass
class JobContext:
    settings: Settings
    conn: sqlite3.Connection
    job_id: int | None = None
    attempt: int = 1
    max_attempts: int = 1


class NoRetry(Exception):
    """Raise from a handler when retrying cannot help (corrupt file, unsupported format). Fails the job at once, visibly."""


Handler = Callable[[JobContext, dict], dict | None]
FailureHook = Callable[[JobContext, dict, str], None]
HANDLERS: dict[str, Handler] = {}
FAILURE_HOOKS: dict[str, FailureHook] = {}


def register(name: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn

    return deco


def on_final_failure(name: str) -> Callable[[FailureHook], FailureHook]:
    """Hook run when a job type runs out of attempts, so the failure becomes visible for review."""

    def deco(fn: FailureHook) -> FailureHook:
        FAILURE_HOOKS[name] = fn
        return fn

    return deco


@register("system.echo")
def echo(ctx: JobContext, payload: dict) -> dict:
    return {"echo": payload}


@register("system.fail")
def always_fail(ctx: JobContext, payload: dict) -> None:
    raise RuntimeError("system.fail: deliberate failure for testing retry handling")


HANDLER_MODULES = ["jangobrain.ingest.jobs", "jangobrain.processor.process", "jangobrain.brain.jobs", "jangobrain.web.jobs",
                   "jangobrain.backup.jobs", "jangobrain.connectors.jobs"]


def load_all_handlers() -> None:
    """Import modules whose import registers handlers. Called by the worker at startup."""
    import importlib

    for mod in HANDLER_MODULES:
        try:
            importlib.import_module(mod)
        except ModuleNotFoundError as e:  # a not-yet-built module must not stop the worker
            if not (e.name and mod.startswith(e.name)):   # only a missing *planned* module is tolerated
                raise
