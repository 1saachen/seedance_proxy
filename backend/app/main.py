import asyncio
from contextlib import asynccontextmanager, suppress
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import httpx

from . import (
    accounts, admin_auth, admin_operations, asset_liveness, asset_presets, assets, billing, customer_billing,
    customer_price_estimates, customer_tasks, developer_docs, general_billing, general_model_prices, general_models, key_limits, model_access,
    model_api, project_spend, provider_costs, statements, topups, upload_registration, uploads, usage, usage_report, video_callbacks,
    video_task_management,
)
from .config import Settings
from .db import Database
from .upload_storage import LocalUploadStorage, UploadStorage
from .wechat_pay import WechatPay


ARK_ORIGIN = "https://ark.cn-beijing.volces.com"
logger = logging.getLogger(__name__)


class _AdminAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        return not (
            isinstance(args, tuple) and len(args) == 5
            and str(args[2]).split("?", 1)[0].startswith("/api/admin/")
        )


_admin_access_filter = _AdminAccessFilter()


def _reconcile_video_charges(database: Database) -> None:
    try:
        with database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            billing.reconcile_batch(connection, include_pending=False)
    except Exception:
        logger.error("Video charge reconciliation pass failed")


def _reconcile_general_charges(database: Database, after_rowid: int = 0) -> int:
    try:
        with database.connect() as connection:
            next_rowid, count = general_billing.reconcile_batch(connection, after_rowid=after_rowid)
            return next_rowid if count else 0
    except Exception:
        logger.error("Text and image charge reconciliation pass failed")
        return 0


async def poll_videos(app: FastAPI, seconds: int) -> None:
    database = app.state.db
    general_cursor = 0
    while True:
        await asyncio.sleep(seconds)
        try:
            await model_api.poll_unfinished(app)
        except Exception:
            logger.error("Video polling pass failed")
        await asyncio.to_thread(_reconcile_video_charges, database)
        general_cursor = await asyncio.to_thread(_reconcile_general_charges, database, general_cursor)


def create_app(
    settings: Settings | None = None,
    *,
    ark_transport: httpx.AsyncBaseTransport | None = None,
    ark_asset_transport: httpx.AsyncBaseTransport | None = None,
    upload_storage: UploadStorage | None = None,
    wechat_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings()
    database = Database(settings.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        with database.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            accounts.initialize(connection)
            model_access.initialize(connection)
            admin_auth.init_schema(connection)
            assets.initialize(connection)
            model_api.initialize(connection)
            general_models.initialize(connection)
            key_limits.initialize(connection)
            video_task_management.initialize(connection)
            video_callbacks.initialize(connection)
            billing.initialize(connection)
            general_model_prices.initialize(connection)
            general_billing.initialize(connection)
            project_spend.initialize(connection)
            statements.initialize(connection)
            topups.initialize(connection)
            provider_costs.initialize(connection)
            uploads.initialize(connection)
            upload_registration.initialize(connection)
        await asyncio.to_thread(_reconcile_video_charges, database)
        await asyncio.to_thread(_reconcile_general_charges, database)
        async with httpx.AsyncClient(
            base_url=ARK_ORIGIN,
            transport=ark_transport,
            timeout=httpx.Timeout(20, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as ark, httpx.AsyncClient(
            base_url=assets.ARK_ASSET_ORIGIN,
            transport=ark_asset_transport,
            timeout=httpx.Timeout(20, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as ark_assets:
            app.state.ark = ark
            app.state.ark_assets = ark_assets
            upload_directory = settings.upload_directory or (settings.database_path.parent / "asset-uploads")
            app.state.upload_storage = upload_storage if upload_storage is not None else LocalUploadStorage(upload_directory)
            background_tasks = []
            try:
                if app.state.wechat_pay.enabled:
                    background_tasks.append(asyncio.create_task(topups.poll_pending(app)))
                if settings.video_poll_seconds:
                    background_tasks.append(asyncio.create_task(poll_videos(app, settings.video_poll_seconds)))
                if settings.video_callback_poll_seconds:
                    background_tasks.append(asyncio.create_task(video_callbacks.run(database, settings.video_callback_poll_seconds)))
                if settings.upload_cleanup_seconds:
                    background_tasks.append(asyncio.create_task(uploads.poll_cleanup(app, settings.upload_cleanup_seconds)))
                yield
            finally:
                for task in background_tasks:
                    task.cancel()
                for task in background_tasks:
                    with suppress(asyncio.CancelledError):
                        await task

    app = FastAPI(title="Rich 中转", version="0.1.0", openapi_url=None, lifespan=lifespan)
    upload_registration.redact_source_access_log()
    logging.getLogger("uvicorn.access").addFilter(_admin_access_filter)
    app.state.settings = settings
    app.state.db = database
    app.state.wechat_pay = WechatPay(settings, transport=wechat_transport)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, __: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"detail": {"code": "invalid_request", "message": "请求参数无效"}},
        )

    @app.middleware("http")
    async def protect_api_response(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/admin/", "/api/customer/", "/api/v3/", "/api/asset/", "/api/asset-group/", "/v1/")):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith(("/api/admin/", "/api/customer/docs/")):
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(accounts.router)
    app.include_router(admin_auth.router)
    app.include_router(admin_operations.router)
    app.include_router(assets.router)
    app.include_router(asset_liveness.router)
    app.include_router(asset_presets.router)
    app.include_router(uploads.router)
    app.include_router(upload_registration.router)
    app.include_router(model_api.router)
    app.include_router(general_models.router)
    app.include_router(developer_docs.router)
    app.include_router(video_task_management.router)
    app.include_router(usage.router)
    app.include_router(usage_report.router)
    app.include_router(customer_tasks.router)
    app.include_router(customer_billing.router)
    app.include_router(customer_price_estimates.router)
    app.include_router(topups.router)
    return app


app = create_app()
