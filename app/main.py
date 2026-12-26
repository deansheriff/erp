"""The FastAPI application."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio.to_thread
from fastapi import APIRouter, Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from app.audit import routes_web as audit_web
from app.authz import routes_web as authz_web
from app.authz import service as authz
from app.core.config import Settings, get_settings
from app.core.db import get_engine, session_scope, verify_database_role
from app.core.logging import configure_logging
from app.files import routes_web as files_web
from app.files import scanner
from app.identity import routes_api as identity_api
from app.identity import routes_web as identity_web
from app.identity import service as identity
from app.modules.agents import routes_api as agents_api
from app.modules.agents import routes_web as agents_web
from app.modules.announcements import routes_web as announcements_web
from app.modules.assistant import routes_api as assistant_api
from app.modules.assistant import routes_web as assistant_web
from app.modules.attendance import routes_api as attendance_api
from app.modules.attendance import routes_web as attendance_web
from app.modules.chat import routes_api as chat_api
from app.modules.chat import routes_socket as chat_socket
from app.modules.chat import routes_web as chat_web
from app.modules.chatbot import routes_panel as chatbot_panel
from app.modules.chatbot import routes_web as chatbot_web
from app.modules.chatbot import routes_webhook as chatbot_webhook
from app.modules.checks import routes_web as checks_web
from app.modules.conversations import routes_api as conversations_api
from app.modules.conversations import routes_web as conversations_web
from app.modules.conversations import routes_webhook as conversations_webhook
from app.modules.expenses import routes_api as expenses_api
from app.modules.expenses import routes_web as expenses_web
from app.modules.finance import routes_assets as finance_assets
from app.modules.finance import routes_banking as finance_banking
from app.modules.finance import routes_payables as finance_payables
from app.modules.finance import routes_sales as finance_sales
from app.modules.finance import routes_tax as finance_tax
from app.modules.finance import routes_web as finance_web
from app.modules.fleet import routes_web as fleet_web
from app.modules.forecasts import routes_web as forecasts_web
from app.modules.hr import routes_api as hr_api
from app.modules.hr import routes_people as hr_people_web
from app.modules.hr import routes_process as hr_process_web
from app.modules.hr import routes_self as hr_self_web
from app.modules.hr import routes_web as hr_web
from app.modules.inbox import routes_web as inbox_web
from app.modules.inventory import routes_web as inventory_web
from app.modules.leave import routes_api as leave_api
from app.modules.leave import routes_web as leave_web
from app.modules.payroll import routes_api as payroll_api
from app.modules.payroll import routes_outputs as payroll_outputs_web
from app.modules.payroll import routes_self as payroll_self_web
from app.modules.payroll import routes_web as payroll_web
from app.modules.pos import routes_api as pos_api
from app.modules.pos import routes_floor as pos_floor
from app.modules.pos import routes_reports as pos_reports
from app.modules.pos import routes_till as pos_till
from app.modules.pos import routes_web as pos_web
from app.modules.procurement import routes_web as procurement_web
from app.modules.projects import routes_web as projects_web
from app.modules.recruitment import routes_public as careers_public
from app.modules.recruitment import routes_staff as recruitment_staff
from app.modules.recruitment import routes_web as recruitment_web
from app.modules.support import routes_web as support_web
from app.org import routes_web as org_web
from app.realtime import broker as realtime
from app.web import routes_dev, routes_health, routes_home
from app.web.access import access_guard, csrf_guard
from app.web.errors import register_error_handlers
from app.web.middleware import RequestContextMiddleware
from app.web.templating import STATIC_DIR
from app.wiring import configure_runtime


def _announce_setup_code() -> None:
    """Until setup is complete, print a fresh one-time setup code to the log (ADR 0002)."""
    with session_scope() as db:
        if identity.is_installed(db):
            return
        code = identity.issue_setup_token(db)
    logging.getLogger("app.setup").warning(
        "kxmeleon_not_set_up",
        extra={"setup_code": code, "open": "/setup", "valid_minutes": identity.SETUP_TOKEN_MINUTES},
    )


def _check_production_secrets(settings: Settings) -> None:
    """In production, never start with a blank secret or object storage's default login."""
    if not settings.is_production:
        return
    blank = [
        name
        for name, value in (
            ("KX_ENCRYPTION_KEY", settings.encryption_key),
            ("KX_S3_ACCESS_KEY", settings.s3_access_key),
            ("KX_S3_SECRET_KEY", settings.s3_secret_key),
        )
        if not value.get_secret_value().strip()
    ]
    if blank:
        raise RuntimeError("Set these variables before starting: " + ", ".join(blank))
    if settings.s3_access_key.get_secret_value() == "minioadmin":
        raise RuntimeError("KX_S3_ACCESS_KEY is MinIO's default; set a real one")


def _verify_permission_catalogue() -> None:
    """Refuse to start if a policies.py declares permissions no migration has added
    (or the reverse): grants would silently refer to nothing (ADR 0013)."""
    with session_scope() as db:
        problems = authz.catalogue_problems(db)
    if problems:
        raise RuntimeError("Permission catalogue out of sync: " + "; ".join(problems))


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    anyio.to_thread.current_default_thread_limiter().total_tokens = settings.web_threads
    _check_production_secrets(settings)
    await anyio.to_thread.run_sync(verify_database_role, get_engine())
    await anyio.to_thread.run_sync(_verify_permission_catalogue)
    scanner.check_configuration()
    realtime.check_configuration()
    await anyio.to_thread.run_sync(_announce_setup_code)
    yield
    get_engine().dispose()


def routers(settings: Settings) -> list[APIRouter]:
    """Every router the app serves. CI walks these to check each route's declarations."""
    included = [
        routes_health.router,
        routes_home.router,
        inbox_web.router,
        inbox_web.api,
        announcements_web.router,
        announcements_web.api,
        # Before identity: its POST /admin/users/{id}/{action} would otherwise catch
        # /admin/users/{id}/access.
        authz_web.router,
        identity_web.router,
        identity_api.router,
        audit_web.router,
        org_web.router,
        # Before hr_web: /hr/people/new must not be read as a person ID.
        hr_people_web.router,
        hr_web.router,
        hr_process_web.router,
        hr_self_web.router,
        leave_web.router,
        leave_api.api,
        attendance_web.router,
        attendance_api.api,
        expenses_web.router,
        expenses_api.api,
        payroll_web.router,
        payroll_api.api,
        hr_api.api,
        payroll_outputs_web.router,
        finance_web.router,
        finance_sales.router,
        finance_tax.router,
        finance_payables.router,
        finance_banking.router,
        finance_assets.router,
        inventory_web.router,
        procurement_web.router,
        projects_web.router,
        support_web.router,
        fleet_web.router,
        pos_web.router,
        pos_till.router,
        pos_floor.router,
        pos_api.api,
        pos_reports.router,
        chatbot_web.router,
        recruitment_web.router,
        checks_web.router,
        forecasts_web.router,
        agents_web.router,
        agents_api.api,
        recruitment_staff.router,
        recruitment_staff.api,
        careers_public.router,
        chatbot_webhook.router,
        chatbot_panel.router,
        conversations_web.router,
        conversations_api.api,
        conversations_webhook.router,
        chat_web.router,
        chat_socket.router,
        chat_api.api,
        assistant_web.router,
        assistant_api.api,
        payroll_self_web.router,
        files_web.router,
    ]
    if settings.dev_routes_enabled:
        included.append(routes_dev.router)
    return included


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    configure_runtime()

    app = FastAPI(
        title="Kxmeleon ERP",
        lifespan=lifespan,
        docs_url="/api/docs" if settings.dev_routes_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.dev_routes_enabled else None,
        # Every route passes the access guard, then the CSRF check (ADR 0009).
        dependencies=[Depends(access_guard), Depends(csrf_guard)],
    )
    app.add_middleware(RequestContextMiddleware, hsts=settings.is_production)
    register_error_handlers(app)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    for router in routers(settings):
        app.include_router(router)
    return app


app = create_app()
