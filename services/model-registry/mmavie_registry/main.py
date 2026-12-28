"""MMA Model Management — Phase 1 foundation.

Phase 1 delivers the registry's storage and the rule that no model is registered without
its revision and licence. Voice library, consent workflow, canary and rollback arrive in
Phase 5 on top of the same tables.
"""
from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Literal

import psycopg
from fastapi import Depends, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from mmavie_common.app import CheckResult, create_service_app
from mmavie_common.auth import make_auth_dependency
from mmavie_common.settings import ConfigError, ServiceSettings

log = logging.getLogger("mmavie.registry")

REQUIRED_SCHEMA_VERSION = 1


class Settings(ServiceSettings):
    service_name: str = "model-registry"
    database_url: str = ""
    db_pool_min: int = Field(default=1, ge=0, le=20)
    db_pool_max: int = Field(default=10, ge=1, le=100)


class ModelIn(BaseModel):
    kind: Literal["stt", "llm", "tts", "vad", "clone"]
    name: str = Field(min_length=1, max_length=200)
    revision: str = Field(min_length=7, max_length=80, description="Exact upstream commit/revision hash")
    licence: str = Field(min_length=2, max_length=80)
    source_url: str = Field(pattern=r"^https://")
    weights_uri: str | None = Field(default=None, pattern=r"^s3://")
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    notes: str = Field(default="", max_length=2000)


class StatusIn(BaseModel):
    status: Literal["candidate", "approved", "retired"]


def build_app(settings: Settings | None = None):
    settings = settings or Settings()
    if not settings.database_url:
        raise ConfigError("MMAVIE_DATABASE_URL is required")
    if settings.db_pool_max < settings.db_pool_min:
        raise ConfigError("MMAVIE_DB_POOL_MAX must be >= MMAVIE_DB_POOL_MIN")

    @contextlib.asynccontextmanager
    async def db_conn(app) -> AsyncIterator[psycopg.AsyncConnection]:
        pool = getattr(app.state, "db_pool", None)
        if pool is not None:
            async with pool.connection() as conn:
                yield conn
        else:
            # Pre-startup / degraded path (tests without lifespan): one-off connection.
            async with await psycopg.AsyncConnection.connect(
                settings.database_url, row_factory=dict_row, connect_timeout=3
            ) as conn:
                yield conn

    async def start(app) -> None:
        try:
            from psycopg_pool import AsyncConnectionPool
        except ImportError:
            # Images built with psycopg[binary] only (no [pool] extra) degrade
            # to per-request connections instead of failing to boot.
            log.warning("psycopg_pool unavailable; using per-request connections (install psycopg[pool])")
            return

        pool = AsyncConnectionPool(
            conninfo=settings.database_url,
            min_size=settings.db_pool_min,
            max_size=settings.db_pool_max,
            kwargs={"row_factory": dict_row, "connect_timeout": 3},
            open=False,
        )
        # wait=False: readiness reports DB health; a slow DB at boot must not
        # wedge startup (the pool retries in the background).
        await pool.open(wait=False)
        app.state.db_pool = pool
        log.info("database pool opened", extra={"fields": {"min": settings.db_pool_min, "max": settings.db_pool_max}})

    async def stop(app) -> None:
        pool = getattr(app.state, "db_pool", None)
        if pool is not None:
            await pool.close()

    async def db_ready(app) -> CheckResult:
        async with db_conn(app) as conn:
            cur = await conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations")
            v = (await cur.fetchone())["v"]
        ok = v >= REQUIRED_SCHEMA_VERSION
        return CheckResult(ok, f"schema v{v}" + ("" if ok else f" < required v{REQUIRED_SCHEMA_VERSION}"))

    app = create_service_app(settings, title="MMA Model Management", readiness={"database": db_ready},
                             on_startup=[start], on_shutdown=[stop])
    auth = make_auth_dependency(settings)

    @app.get("/v1/models")
    async def list_models(kind: str | None = None, _: str = Depends(auth)):
        async with db_conn(app) as conn:
            cur = await conn.execute(
                "SELECT id, kind, name, revision, licence, source_url, weights_uri, sha256, status, notes, created_at "
                "FROM models WHERE (%s::text IS NULL OR kind = %s) ORDER BY kind, name, created_at DESC", (kind, kind))
            return {"data": await cur.fetchall()}

    @app.post("/v1/models", status_code=201)
    async def register(model: ModelIn, caller: str = Depends(auth)):
        async with db_conn(app) as conn:
            try:
                cur = await conn.execute(
                    "INSERT INTO models (kind, name, revision, licence, source_url, weights_uri, sha256, notes) VALUES "
                    "(%(kind)s, %(name)s, %(revision)s, %(licence)s, %(source_url)s, %(weights_uri)s, %(sha256)s, %(notes)s) "
                    "RETURNING id, status", model.model_dump())
            except psycopg.errors.UniqueViolation as exc:
                await conn.rollback()
                raise HTTPException(409, "this kind/name/revision is already registered") from exc
            row = await cur.fetchone()
            await conn.execute(
                "INSERT INTO audit_log (actor, action, target, detail) VALUES (%s, 'model.register', %s, %s)",
                (caller, f"model:{row['id']}", psycopg.types.json.Jsonb(model.model_dump())))
            await conn.commit()
        return {"id": row["id"], "status": row["status"]}

    @app.patch("/v1/models/{model_id}/status")
    async def set_status(model_id: int, body: StatusIn, caller: str = Depends(auth)):
        """Move a model candidate -> approved / retired (licence review outcome)."""
        async with db_conn(app) as conn:
            cur = await conn.execute(
                "UPDATE models SET status = %s WHERE id = %s RETURNING id, status", (body.status, model_id))
            row = await cur.fetchone()
            if row is None:
                await conn.rollback()
                raise HTTPException(404, "model not found")
            await conn.execute(
                "INSERT INTO audit_log (actor, action, target, detail) VALUES (%s, 'model.status', %s, %s)",
                (caller, f"model:{model_id}", psycopg.types.json.Jsonb({"status": body.status})))
            await conn.commit()
        return {"id": row["id"], "status": row["status"]}

    return app


def app_factory():
    return build_app()
