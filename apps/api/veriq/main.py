from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from . import db
from .api import client, console, server
from .config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):  # noqa: ANN201
    settings = get_settings()
    if not settings.is_production:
        await db.create_all()  # production uses migrations (see README)
    yield
    await db.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="VERIQ API",
        version="0.1.0",
        description="Identity verification: documents, face match, phone ownership.",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",  # audit V14
    )
    # Browser apps (verify, console) normally reach the API through their own /api proxy
    # (same origin). CORS is only opened for the configured dev origins.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.verify_base_url, settings.console_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Veriq-Console", "Idempotency-Key"],
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # noqa: ANN001, ANN202
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        if settings.is_production:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        if request.url.path.startswith(("/client", "/console", "/v1")):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    @app.get("/health", tags=["ops"])
    async def health() -> dict:
        return {"status": "ok"}

    app.include_router(server.router)
    app.include_router(client.router)
    app.include_router(console.router)
    return app


app = create_app()
