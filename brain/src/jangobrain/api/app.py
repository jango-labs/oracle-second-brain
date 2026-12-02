from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .. import __version__
from ..config import Settings
from ..db import heartbeat, queue
from ..db.connection import connect
from ..db.migrations import migrate, schema_version

log = logging.getLogger("jangobrain.api")


def compute_health(settings: Settings) -> tuple[int, dict]:
    checks: dict = {"config": {"state": "ok"}}
    http = 200
    try:
        conn = connect(settings.db_path)
        try:
            conn.execute("SELECT 1").fetchone()
            checks["database"] = {"state": "ok", "schema_version": schema_version(conn)}
            checks["worker"] = heartbeat.status(
                conn, "brain-worker", settings.worker.heartbeat_stale_after_seconds
            )
            checks["queue"] = queue.counts(conn)
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        log.error("health check database failure", exc_info=True)
        checks["database"] = {"state": "error", "error": type(e).__name__}
        http = 503
    if http == 503:
        overall = "error"
    elif checks["worker"]["state"] != "ok" or checks["queue"]["failed"] > 0:
        overall = "degraded"
    else:
        overall = "ok"
    return http, {
        "status": overall,
        "service": "jango-brain",
        "version": __version__,
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "checks": checks,
    }


def create_app(settings: Settings, secret_store=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.ensure_runtime_dirs()
        conn = connect(settings.db_path)
        version = migrate(conn)
        conn.close()
        log.info("api started", extra={"version": __version__, "schema_version": version})
        yield
        log.info("api stopped")

    app = FastAPI(title="Jango Personal Brain", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    from ..auth import TokenAuth
    from ..secrets import default_secret_store
    from .routes_sources import router as sources_router

    store = secret_store or default_secret_store()
    app.state.auth = TokenAuth(store)
    app.state.secrets = store
    from ..connectors.hub import Connectors

    app.state.connectors = Connectors(settings, store)
    from .routes_brain import router as brain_router

    app.include_router(sources_router)
    app.include_router(brain_router)
    from .routes_connectors import router as connectors_router

    app.include_router(connectors_router)
    from .routes_protected import router as protected_router

    app.include_router(protected_router)
    from .routes_agents import router as agents_router

    app.include_router(agents_router)

    @app.get("/health")
    def health():
        http, body = compute_health(settings)
        return JSONResponse(body, status_code=http)

    return app
