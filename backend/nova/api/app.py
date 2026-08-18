"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from nova.api import oauth_routes, routes
from nova.core.config import get_settings
from nova.core.i18n import t
from nova.core.logging import configure_logging, get_logger, trace_context
from nova.store.db import init_db
from nova.store import repo

logger = get_logger("nova.app")

VERSION = "1.0.0"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    init_db()
    from nova.store.db import session_scope

    with session_scope() as session:
        repo.ensure_user(session, repo.DEMO_USER_ID)
    app.state.user_id = repo.DEMO_USER_ID
    settings = get_settings()
    logger.info("NOVA %s ready — reasoning via %s in %s",
                VERSION, settings.model_provider, settings.aws_region)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="NOVA",
        description="A personal attention agent. Watches email and calendar, "
                    "notices what changed, and interrupts only when it matters.",
        version=VERSION,
        lifespan=lifespan,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def correlate(request: Request, call_next: Any) -> Any:
        """Give every request a trace id, and never leak an internal error."""
        with trace_context() as trace_id:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception("unhandled error on %s %s",
                                 request.method, request.url.path)
                return JSONResponse(
                    status_code=500,
                    content={"detail": "internal_error", "trace_id": trace_id},
                )
            response.headers["X-NOVA-Trace"] = trace_id
            return response

    app.include_router(routes.router, prefix=settings.api_prefix)
    app.include_router(oauth_routes.router, prefix=f"{settings.api_prefix}/integrations")

    @app.get("/")
    def root() -> dict[str, str]:
        return {"name": "NOVA", "version": VERSION,
                "tagline": t("brand.tagline", "en"), "docs": "/docs"}

    return app


app = create_app()
