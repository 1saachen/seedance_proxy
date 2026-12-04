from datetime import UTC, datetime
from decimal import Decimal
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import (
    accounts, billing, general_model_prices, key_limits, model_access, official_price_import, project_spend, statements, usage,
    volcengine_prices,
)
from .admin_auth import CurrentAdmin, record_audit
from .model_api import SEEDANCE_MODELS


router = APIRouter(prefix="/api/admin", tags=["Admin operations"])
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(alias="pageSize", ge=1, le=100)]
PRICE_MODELS = {model.upstream_id: (name, model.video.resolutions) for name, model in SEEDANCE_MODELS.items()}
PROJECT_SEARCH = """
    FROM projects AS project
    LEFT JOIN customer_accounts AS customer ON customer.project_id = project.id
    WHERE instr(project.id, ?) > 0 OR instr(customer.email, ?) > 0
"""
PRICE_COLUMNS = """
    id, upstream_model AS upstreamModel, resolution, contains_video_input AS containsVideoInput,
    strftime('%Y-%m-%dT%H:%M:%SZ', effective_at, 'unixepoch') AS effectiveAt,
    unit_price_micros_per_million, source
"""
TERMS_COLUMNS = """
    id, strftime('%Y-%m-%dT%H:%M:%SZ', effective_at, 'unixepoch') AS effectiveAt, enabled, payable_bps AS payableBps
"""


class StatementConfirmation(BaseModel):
    expected_payable_amount: str = Field(alias="expectedPayableAmount", pattern=r"^(0|[1-9][0-9]{0,15})\.[0-9]{2}$")


class TermsChange(BaseModel):
    effective_at: str = Field(alias="effectiveAt", max_length=40)
    enabled: bool = Field(strict=True)
    payable_bps: int = Field(alias="payableBps", ge=0, le=billing.BASIS_POINTS, strict=True)


class PriceChange(BaseModel):
    upstream_model: str = Field(alias="upstreamModel", min_length=1, max_length=128)
    resolution: str = Field(max_length=5)
    contains_video_input: bool = Field(alias="containsVideoInput", strict=True)
    effective_at: str = Field(alias="effectiveAt", max_length=40)
    unit_price: str = Field(alias="unitPrice", pattern=r"^[0-9]{1,7}(\.[0-9]{1,6})?$")
    source: str = Field(min_length=1, max_length=200)


class GeneralPriceChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["text", "image"]
    upstream_model: str = Field(alias="upstreamModel", min_length=1, max_length=128)
    meter: str = Field(min_length=1, max_length=64)
    effective_at: str = Field(alias="effectiveAt", max_length=40)
    unit_price: str = Field(alias="unitPrice", pattern=r"^[0-9]{1,7}(\.[0-9]{1,6})?$")
    source: str = Field(min_length=1, max_length=200)


class OfficialPriceImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    effective_at: str = Field(alias="effectiveAt", max_length=40)
    preview_token: str = Field(alias="previewToken", pattern=r"^[a-f0-9]{64}$")
    kind: official_price_import.PriceScope = "video"
    upstream_model: str | None = Field(default=None, alias="upstreamModel", min_length=1, max_length=128)
    payable_bps: int = Field(
        default=billing.BASIS_POINTS, alias="payableBps", ge=0,
        le=official_price_import.MAX_PLATFORM_PAYABLE_BPS, strict=True,
    )


class KeyLimitChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    concurrency_limit: int | None = Field(
        alias="concurrencyLimit", ge=1, le=key_limits.MAX_CONCURRENCY_LIMIT, strict=True,
    )
    rpm_limit: int | None = Field(alias="rpmLimit", ge=1, le=key_limits.MAX_RPM_LIMIT, strict=True)


class ModelAccessChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seedance_enabled: bool = Field(alias="seedanceEnabled", strict=True)


class ProjectSpendChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    monthly_budget: str | None = Field(default=None, alias="monthlyBudget", pattern=r"^[0-9]{1,9}(\.[0-9]{1,6})?$")
    paused: bool = Field(default=False, strict=True)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _statement_error(error: statements.StatementError) -> HTTPException:
    status = 404 if error.code == "project_not_found" else 422
    return _error(status, error.code, str(error))


def _require_project(connection: sqlite3.Connection, project_id: str) -> None:
    if connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
        raise _error(404, "project_not_found", "项目不存在")


def _effective_at(value: str) -> int:
    try:
        timestamp = datetime.fromisoformat(value)
        offset = timestamp.utcoffset()
        if offset is not None and not offset.microseconds and not timestamp.microsecond:
            seconds = int(timestamp.astimezone(UTC).timestamp())
            if seconds >= 0:
                return seconds
    except (ValueError, OverflowError):
        pass
    raise _error(422, "invalid_effective_at", "请输入包含时区的生效时间，精确到秒")


def _terms_payload(row: sqlite3.Row) -> dict:
    return {**dict(row), "enabled": bool(row["enabled"])}


def _price_payload(row: sqlite3.Row) -> dict:
    payload = dict(row)
    yuan, fraction = divmod(payload.pop("unit_price_micros_per_million"), 1_000_000)
    payload["unitPrice"] = f"{yuan}.{fraction:06d}"
    payload["containsVideoInput"] = bool(payload["containsVideoInput"])
    return payload


def _incomplete_price_catalog() -> HTTPException:
    return _error(503, "official_price_catalog_incomplete", "官网价目未完整覆盖本站模型与档位")


@router.get("/projects")
def projects(
    request: Request, _: CurrentAdmin, q: Annotated[str, Query(max_length=254)] = "",
    page: Page = 1, page_size: PageSize = 20,
) -> dict:
    query = q.strip().lower()
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        now = accounts.business_key_now()
        total = connection.execute("SELECT COUNT(*) " + PROJECT_SEARCH, (query, query)).fetchone()[0]
        rows = connection.execute(
            f"""
            SELECT project.id, project.created_at AS createdAt, customer.id AS customerId, customer.email,
                (SELECT COUNT(*) FROM business_keys WHERE project_id = project.id
                    AND {accounts.BUSINESS_KEY_ACTIVE_SQL}) AS activeKeys,
                (SELECT COUNT(*) FROM business_keys WHERE project_id = project.id
                    AND revoked_at IS NULL AND expires_at <= ?) AS expiredKeys,
                (SELECT COUNT(*) FROM business_keys WHERE project_id = project.id AND revoked_at IS NOT NULL) AS revokedKeys,
                EXISTS (SELECT 1 FROM project_seedance_access WHERE project_id = project.id) AS seedanceEnabled
            """
            + PROJECT_SEARCH + " ORDER BY project.created_at DESC, project.id DESC LIMIT ? OFFSET ?",
            (now, now, query, query, page_size, (page - 1) * page_size),
        ).fetchall()
    return {
        "items": [{**dict(row), "seedanceEnabled": bool(row["seedanceEnabled"])} for row in rows],
        "total": total, "page": page, "pageSize": page_size,
    }


@router.post("/projects", status_code=201)
def create_customer(credentials: accounts.Credentials, request: Request, admin: CurrentAdmin) -> dict:
    email, password = accounts.parse_credentials(credentials)
    with request.app.state.db.connect() as connection:
        customer, created_at = accounts.provision_customer(connection, email, password)
        record_audit(connection, admin, "customer.create", "project", customer.project_id, {"customerId": customer.id})
    return {
        "id": customer.project_id, "customerId": customer.id, "email": customer.email, "createdAt": created_at,
        "activeKeys": 0, "expiredKeys": 0, "revokedKeys": 0, "seedanceEnabled": False,
    }


@router.put("/projects/{project_id}/model-access")
def update_project_model_access(
    project_id: str, payload: ModelAccessChange, request: Request, admin: CurrentAdmin,
) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _require_project(connection, project_id)
        previous = model_access.has_seedance_access(connection, project_id)
        if previous != payload.seedance_enabled:
            model_access.set_seedance_access(connection, project_id, payload.seedance_enabled)
            record_audit(connection, admin, "project.model_access.update", "project", project_id, {
                "before": {"seedanceEnabled": previous}, "after": {"seedanceEnabled": payload.seedance_enabled},
            })
    return {"seedanceEnabled": payload.seedance_enabled}


def _spend_payload(snapshot: dict) -> dict:
    def amount(micros: int | None) -> str | None:
        if micros is None:
            return None
        yuan, fraction = divmod(micros, 1_000_000)
        return f"{yuan}.{fraction:06d}"

    return {
        "paused": snapshot["paused"], "month": snapshot["month"],
        "monthlyBudget": amount(snapshot["monthlyBudgetMicros"]),
        "usedAmount": amount(snapshot["usedMicros"]), "reservedAmount": amount(snapshot["reservedMicros"]),
        "unknownCount": snapshot["unknownCount"],
    }


@router.get("/projects/{project_id}/spend-controls")
def project_spend_controls(project_id: str, request: Request, _: CurrentAdmin) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        _require_project(connection, project_id)
        return _spend_payload(project_spend.snapshot(connection, project_id))


@router.patch("/projects/{project_id}/spend-controls")
def update_project_spend_controls(
    project_id: str, payload: ProjectSpendChange, request: Request, admin: CurrentAdmin,
) -> dict:
    fields = payload.model_fields_set
    if not fields:
        raise _error(422, "invalid_request", "至少指定一项费用控制设置")
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _require_project(connection, project_id)
        previous = project_spend.snapshot(connection, project_id)
        paused = payload.paused if "paused" in fields else previous["paused"]
        budget = previous["monthlyBudgetMicros"]
        if "monthly_budget" in fields:
            budget = None if payload.monthly_budget is None else int(Decimal(payload.monthly_budget) * 1_000_000)
        if (paused, budget) == (previous["paused"], previous["monthlyBudgetMicros"]):
            return _spend_payload(previous)
        project_spend.configure(connection, project_id, paused=paused, monthly_budget_micros=budget)
        current = project_spend.snapshot(connection, project_id)
        before, after = _spend_payload(previous), _spend_payload(current)
        record_audit(connection, admin, "project.spend_controls.update", "project", project_id, {
            "before": {field: before[field] for field in ("paused", "monthlyBudget")},
            "after": {field: after[field] for field in ("paused", "monthlyBudget")},
        })
        return after


@router.get("/projects/{project_id}/keys")
def project_keys(project_id: str, request: Request, _: CurrentAdmin) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        _require_project(connection, project_id)
        keys = accounts.project_keys(connection, project_id)
        metrics = key_limits.project_key_metrics(connection, project_id)
    return {"keys": [{**key, **metrics[key["id"]]} for key in keys]}


@router.put("/projects/{project_id}/keys/{key_id}/limits")
def update_project_key_limits(
    project_id: str, key_id: str, payload: KeyLimitChange, request: Request, admin: CurrentAdmin,
) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """
            SELECT id, name, prefix, created_at, revoked_at, expires_at FROM business_keys
            WHERE id = ? AND project_id = ?
            """,
            (key_id, project_id),
        ).fetchone()
        if row is None:
            raise _error(404, "api_key_not_found", "业务 API Key 不存在")
        key = accounts._public_key(row)
        if key["status"] == "revoked":
            raise _error(409, "api_key_revoked", "业务 API Key 已注销")
        if key["status"] == "expired":
            raise _error(409, "api_key_expired", "业务 API Key 已过期")

        metrics = key_limits.project_key_metrics(connection, project_id, key_id=key_id)[key_id]
        after = payload.model_dump(by_alias=True)
        before = {field: metrics[field] for field in after}
        if before != after:
            key_limits.set_limits(connection, key_id, payload.concurrency_limit, payload.rpm_limit)
            record_audit(connection, admin, "key.limits.update", "key", key_id, {
                "projectId": project_id, "before": before, "after": after,
            })
        return {**key, **metrics, **after}


@router.get("/projects/{project_id}/usage")
def project_usage(
    project_id: str, request: Request, _: CurrentAdmin,
    month: Annotated[str | None, Query(pattern=r"^2\d{3}-(0[1-9]|1[0-2])$")] = None,
    page: Page = 1, page_size: PageSize = 20,
) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        _require_project(connection, project_id)
        return usage.project_usage(
            connection, project_id, today=datetime.now(usage.SHANGHAI).date(), month=month, page=page,
            page_size=page_size, include_pending_count=True,
        )


@router.get("/projects/{project_id}/statements/{month}")
def project_statement(
    project_id: str, month: str, request: Request, _: CurrentAdmin, page: Page = 1, page_size: PageSize = 50,
) -> dict:
    try:
        with request.app.state.db.connect() as connection:
            return statements.month_statement(connection, project_id, month, page=page, page_size=page_size)
    except statements.StatementError as error:
        raise _statement_error(error) from None


@router.post("/projects/{project_id}/statements/{month}/confirm")
def confirm_statement(
    project_id: str, month: str, request: Request, admin: CurrentAdmin, payload: StatementConfirmation | None = None,
) -> dict:
    try:
        with request.app.state.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT 1 FROM billing_statements WHERE project_id = ? AND month = ?", (project_id, month),
            ).fetchone()
            now = datetime.now(statements.BEIJING)
            if existing is None and payload is not None and month < now.strftime("%Y-%m"):
                preview = statements.month_statement(connection, project_id, month, page_size=1, now=now)
                if preview["summary"]["payableAmount"] != payload.expected_payable_amount:
                    raise _error(409, "statement_amount_changed", "应付金额已更新，请重新查看账单后再确认")
            statement = statements.confirm_statement(connection, project_id, month, now=now)
            if existing is None:
                record_audit(connection, admin, "billing.statement.confirm", "statement", statement["id"], {
                    "projectId": project_id, "month": month, "payableAmount": statement["summary"]["payableAmount"],
                })
            return statement
    except statements.StatementError as error:
        raise _statement_error(error) from None


@router.get("/projects/{project_id}/billing-terms")
def billing_terms(project_id: str, request: Request, _: CurrentAdmin) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        _require_project(connection, project_id)
        rows = connection.execute(
            f"SELECT {TERMS_COLUMNS} FROM project_billing_terms WHERE project_id = ? ORDER BY effective_at DESC",
            (project_id,),
        ).fetchall()
    return {"items": [_terms_payload(row) for row in rows]}


@router.post("/projects/{project_id}/billing-terms")
def add_billing_terms(project_id: str, payload: TermsChange, request: Request, admin: CurrentAdmin) -> dict:
    effective_at = _effective_at(payload.effective_at)
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _require_project(connection, project_id)
        existing = connection.execute(
            "SELECT 1 FROM project_billing_terms WHERE project_id = ? AND effective_at = ?", (project_id, effective_at),
        ).fetchone()
        try:
            version = billing.add_project_terms(
                connection, project_id=project_id, effective_at=effective_at, enabled=payload.enabled,
                payable_bps=payload.payable_bps,
            )
        except ValueError:
            raise _error(409, "billing_terms_conflict", "同一生效时间已有不同的计费条款") from None
        terms = _terms_payload(connection.execute(
            f"SELECT {TERMS_COLUMNS} FROM project_billing_terms WHERE id = ?", (version,),
        ).fetchone())
        if existing is None:
            record_audit(connection, admin, "billing.terms.create", "project", project_id, {
                "termsVersion": version, "effectiveAt": terms["effectiveAt"], "enabled": payload.enabled,
                "payableBps": payload.payable_bps,
            })
        return terms


@router.get("/prices")
def prices(
    request: Request, _: CurrentAdmin, page: Page = 1, page_size: PageSize = 50,
    kind: Literal["video", "text", "image"] = "video",
) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        if kind != "video":
            return general_model_prices.list_prices(connection, kind, page, page_size)
        total = connection.execute("SELECT COUNT(*) FROM video_prices").fetchone()[0]
        rows = connection.execute(
            f"SELECT {PRICE_COLUMNS} FROM video_prices ORDER BY effective_at DESC, id DESC LIMIT ? OFFSET ?",
            (page_size, (page - 1) * page_size),
        ).fetchall()
    return {
        "items": [_price_payload(row) for row in rows],
        "models": [
            {"id": model_id, "label": name, "resolutions": resolutions}
            for model_id, (name, resolutions) in PRICE_MODELS.items()
        ],
        "total": total, "page": page, "pageSize": page_size,
    }


@router.get("/prices/catalog")
def price_catalog(request: Request, _: CurrentAdmin) -> dict:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        try:
            return official_price_import.catalog(connection, int(datetime.now(UTC).timestamp()), PRICE_MODELS)
        except official_price_import.CatalogIncompleteError:
            raise _incomplete_price_catalog() from None


def _validated_unit_price(value: str, source: str) -> int:
    unit_price = int(Decimal(value).scaleb(6))
    if unit_price > billing.MAX_UNIT_PRICE or not source.strip().isprintable():
        raise _error(422, "invalid_price", "请输入支持范围内的单价和有效的价目来源")
    return unit_price


@router.post("/prices")
def add_price(payload: PriceChange, request: Request, admin: CurrentAdmin) -> dict:
    effective_at = _effective_at(payload.effective_at)
    if payload.upstream_model not in PRICE_MODELS or payload.resolution not in PRICE_MODELS[payload.upstream_model][1]:
        raise _error(422, "invalid_price_model", "请选择目录中支持该分辨率的模型版本")
    unit_price = _validated_unit_price(payload.unit_price, payload.source)
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            """
            SELECT 1 FROM video_prices
            WHERE upstream_model = ? AND resolution = ? AND contains_video_input = ? AND effective_at = ?
            """, (payload.upstream_model, payload.resolution, payload.contains_video_input, effective_at),
        ).fetchone()
        try:
            version = billing.add_price(
                connection, upstream_model=payload.upstream_model, resolution=payload.resolution,
                contains_video_input=payload.contains_video_input, effective_at=effective_at,
                unit_price_micros_per_million=unit_price, source=payload.source,
            )
        except ValueError:
            raise _error(409, "price_conflict", "同一模型计价档位和生效时间已有不同价目") from None
        price = _price_payload(connection.execute(
            f"SELECT {PRICE_COLUMNS} FROM video_prices WHERE id = ?", (version,),
        ).fetchone())
        if existing is None:
            record_audit(connection, admin, "billing.price.create", "price", str(version), {
                field: price[field]
                for field in ("upstreamModel", "resolution", "containsVideoInput", "effectiveAt", "unitPrice")
            })
        return price


@router.post("/prices/general")
def add_general_price(payload: GeneralPriceChange, request: Request, admin: CurrentAdmin) -> dict:
    effective_at = _effective_at(payload.effective_at)
    models = general_model_prices.models(payload.kind)
    if not any(
        model["id"] == payload.upstream_model and any(tier["meter"] == payload.meter for tier in model["tiers"])
        for model in models
    ):
        raise _error(422, "invalid_price_model", "请选择目录中支持该计价项目的模型版本")
    unit_price = _validated_unit_price(payload.unit_price, payload.source)
    tier = (payload.kind, payload.upstream_model, payload.meter)
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = general_model_prices.find_version(connection, tier, effective_at, "exact")
        try:
            version = general_model_prices.add_price(
                connection, kind=payload.kind, upstream_model=payload.upstream_model, meter=payload.meter,
                effective_at=effective_at, unit_price_micros=unit_price, source=payload.source,
            )
        except ValueError:
            raise _error(409, "price_conflict", "同一模型计价档位和生效时间已有不同价目") from None
        price = general_model_prices.price_payload(
            general_model_prices.find_version(connection, tier, effective_at, "exact"),
        )
        if existing is None:
            record_audit(connection, admin, "billing.price.create", "price", str(version), {
                field: price[field] for field in ("kind", "upstreamModel", "meter", "unit", "effectiveAt", "unitPrice")
            })
        return price


def _official_effective_at(value: str, upstream_model: str | None) -> int:
    effective_at = _effective_at(value)
    first = volcengine_prices.MODEL_FIRST_SNAPSHOT.get(upstream_model, volcengine_prices.NOVEMBER_SNAPSHOT)
    if effective_at < first.starts_at:
        raise _error(
            422, "official_price_effective_too_early",
            f"生效时间不得早于北京时间 {first.verified_on}",
        )
    return effective_at


def _official_price_preview(
    connection: sqlite3.Connection, effective_at: int, kind: official_price_import.PriceScope, payable_bps: int,
    upstream_model: str | None,
) -> dict:
    try:
        return official_price_import.preview(
            connection, effective_at, PRICE_MODELS, kind=kind, payable_bps=payable_bps, upstream_model=upstream_model,
        )
    except official_price_import.CatalogIncompleteError:
        raise _incomplete_price_catalog() from None
    except official_price_import.InvalidPriceModelError:
        raise _error(422, "invalid_price_model", "请选择定价范围内的模型") from None
    except official_price_import.PriceOutOfRangeError:
        raise _error(422, "official_price_out_of_range", "所选比例换算后的单价超出支持范围") from None


@router.get("/prices/volcengine/preview")
def preview_volcengine_prices(
    request: Request, _: CurrentAdmin, effective_at: Annotated[str, Query(alias="effectiveAt", max_length=40)],
    kind: official_price_import.PriceScope = "video",
    upstream_model: Annotated[str | None, Query(alias="upstreamModel", min_length=1, max_length=128)] = None,
    payable_bps: Annotated[
        int, Query(alias="payableBps", ge=0, le=official_price_import.MAX_PLATFORM_PAYABLE_BPS),
    ] = billing.BASIS_POINTS,
) -> dict:
    timestamp = _official_effective_at(effective_at, upstream_model)
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        return _official_price_preview(connection, timestamp, kind, payable_bps, upstream_model)


@router.post("/prices/volcengine/apply")
def apply_volcengine_prices(payload: OfficialPriceImport, request: Request, admin: CurrentAdmin) -> dict:
    timestamp = _official_effective_at(payload.effective_at, payload.upstream_model)
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        preview = _official_price_preview(connection, timestamp, payload.kind, payload.payable_bps, payload.upstream_model)
        if payload.preview_token != preview["previewToken"]:
            raise _error(409, "official_price_preview_stale", "价目已更新，请重新预览后再应用")
        if not preview["canApply"]:
            raise _error(409, "price_conflict", "部分计价档位在该生效时间已有不同价目，请选择其他时间")

        changes = [item for item in preview["items"] if item["status"] in {"add", "change"}]
        source = official_price_import.source_label(payload.payable_bps, preview["version"])
        for item in changes:
            unit_price = int(Decimal(item["unitPrice"]).scaleb(6))
            if item["kind"] == "video":
                billing.add_price(
                    connection, upstream_model=item["upstreamModel"], resolution=item["resolution"],
                    contains_video_input=item["containsVideoInput"], effective_at=timestamp,
                    unit_price_micros_per_million=unit_price, source=source,
                )
            else:
                general_model_prices.add_price(
                    connection, kind=item["kind"], upstream_model=item["upstreamModel"], meter=item["meter"],
                    effective_at=timestamp, unit_price_micros=unit_price, source=source,
                )
        if changes:
            details = {
                "version": preview["version"], "effectiveAt": preview["effectiveAt"], "createdCount": len(changes),
                "kind": payload.kind, "payableBps": payload.payable_bps,
            }
            if payload.upstream_model is not None:
                details["upstreamModel"] = payload.upstream_model
            record_audit(connection, admin, "billing.price.import", "price_catalog", preview["version"], details)
        return {"createdCount": len(changes), "skippedCount": len(preview["items"]) - len(changes)}
