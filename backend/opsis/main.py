"""FastAPI application factory.

Run with: uvicorn opsis.main:create_app --factory

Everything is mounted under settings.base_path (brief 3.1): "" locally,
"/opsis" behind the shared reverse proxy. The proxy forwards the path
unchanged, so the app owns the prefix and anything outside it is a 404.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.routing import Route

from opsis import __version__, frontend
from opsis.api import (
    admin,
    assistant,
    assistant_keys,
    auth,
    connection_auth,
    dashboards,
    exports,
    ingestion,
    operations,
    scripts,
    semantic,
    sharing,
    sql_lab,
    system,
    tokens,
    transforms,
    user_guide,
    visuals,
    workspace_model,
)
from opsis.api.errors import install_error_handlers
from opsis.assistant.runs import Runs
from opsis.auth import cookies
from opsis.jobs.worker import InlineRunner
from opsis.mcp.server import OpsisMcp
from opsis.query.duckdb_engine import DuckDBEngine, ResultCache
from opsis.services import accounts, subscriptions, users
from opsis.services.query import QueryRuntime
from opsis.services.scripts import ScriptTests
from opsis.settings import Settings, load_settings

log = logging.getLogger("opsis")

# No inline scripts: the injected config is a JSON data block, not executable. frame-src is
# for imported visuals, and also keeps one from sending its frame to another site.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "frame-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
# Served the same to everyone: a cache in between may keep them.
WITHOUT_COOKIE = ("visual-frames/", "assets/")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    base = settings.base_path
    engine = create_engine(settings.sqlalchemy_url, pool_pre_ping=True)
    session_factory = sessionmaker(engine, expire_on_commit=False)

    runtime = QueryRuntime(
        engine=DuckDBEngine(
            memory_limit_mb=settings.query_memory_limit_mb,
            threads=settings.query_threads,
            temp_dir=settings.data_dir / "tmp" / "duckdb",
            data_root=settings.data_dir,
        ),
        cache=ResultCache(settings.query_cache_entries),
        max_concurrent=settings.query_max_concurrent,
    )
    mcp = OpsisMcp(settings, session_factory, runtime)
    subscriptions.use_runtime(runtime)  # emailed dashboards, when the runner is inline
    # The in-app assistant's requests in progress. Each request makes its own provider
    # client, with the key it may use (assistant/choices.py).
    runs = Runs()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        with session_factory() as db:
            if settings.sign_in:
                accounts.ensure_first_admin(db, settings)
            else:
                users.ensure_builtin_admin(db)
        log.info(
            "%s %s started: deploy_mode=%s auth_mode=%s job_runner=%s base_path=%r",
            settings.app_name,
            __version__,
            settings.deploy_mode,
            settings.auth_mode,
            settings.job_runner,
            base,
        )
        runner = InlineRunner(settings) if settings.job_runner == "inline" else None
        if runner is not None:
            runner.start()
        try:
            # The MCP session manager owns a task group for the requests it serves.
            async with mcp.manager.run():
                yield
        finally:
            await runs.shutdown()
            if runner is not None:
                runner.stop()
            engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url=f"{base}/api/docs",
        openapi_url=f"{base}/api/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.query_runtime = runtime
    app.state.assistant_runs = runs
    app.state.script_tests = ScriptTests()
    # Tests point every model call at a fake (an httpx2 transport); None in real use.
    app.state.assistant_transport = None
    install_error_handlers(app)

    @app.middleware("http")
    async def security(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        inside = path == base or path.startswith(f"{base}/")
        if (
            request.method in cookies.UNSAFE_METHODS
            and path.startswith(f"{base}/api/")
            and not cookies.csrf_ok(request)
        ):
            response: Response = JSONResponse(
                {
                    "error": {
                        "code": "csrf_failed",
                        "message": "Missing or invalid CSRF token. Reload the page and try again.",
                        "details": [],
                    }
                },
                status_code=403,
            )
        else:
            response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "same-origin")
        if not path.startswith(f"{base}/api/docs"):
            headers.setdefault("Content-Security-Policy", CSP)
        # No HSTS: it applies to the whole domain, so it is the proxy's decision.
        if inside and not path.removeprefix(f"{base}/").startswith(WITHOUT_COOKIE):
            cookies.ensure_csrf_cookie(request, response, settings)
        return response

    api = APIRouter(prefix=base)
    api.include_router(system.health_router)
    api.include_router(system.router)
    register_feature_routers(api, settings)
    app.include_router(api)
    # The MCP endpoint is an ASGI app of its own (Streamable HTTP), mounted as one
    # exact path so that no redirect is ever needed behind the proxy.
    app.router.routes.append(Route(f"{base}/mcp", endpoint=mcp))
    frontend.mount(app, settings)
    return app


def register_feature_routers(api: APIRouter, settings: Settings) -> None:
    """Every feature router is included here, under the base path. Routes of a
    mode or feature that is off are not registered at all, so they answer 404."""
    api.include_router(ingestion.router)
    api.include_router(connection_auth.router)
    api.include_router(semantic.router)
    api.include_router(workspace_model.router)
    api.include_router(transforms.router)
    if settings.sql_lab_on:
        api.include_router(sql_lab.router)
    api.include_router(dashboards.router)
    api.include_router(exports.router)
    api.include_router(visuals.router)
    api.include_router(visuals.frames_router)
    api.include_router(tokens.router)
    api.include_router(admin.audit_router)
    api.include_router(user_guide.router)
    if settings.sign_in:
        api.include_router(auth.router)
        api.include_router(admin.users_router)
        api.include_router(sharing.router)
    if settings.feature_assistant:
        api.include_router(assistant.router)
        api.include_router(assistant_keys.router)
        if settings.sign_in:
            api.include_router(assistant_keys.access_router)
    if settings.feature_scheduled_refresh:
        api.include_router(operations.schedules_router)
    if settings.feature_backups:
        api.include_router(operations.backups_router)
    if settings.feature_scripts:
        api.include_router(scripts.router)
    api.include_router(operations.demo_router)
    if settings.feature_email:
        api.include_router(operations.email_router)
        if settings.sign_in:
            api.include_router(operations.subscriptions_router)
    if settings.feature_public_share_links:
        api.include_router(sharing.links_router)
        api.include_router(sharing.public_router)
