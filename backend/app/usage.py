from datetime import date, datetime, time, timedelta, timezone
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .accounts import CustomerPrincipal, business_key_now, require_customer
from .customer_demo import customer_read_scope
from .key_limits import general_request_cutoff
from .model_access import visible_video_history


router = APIRouter(prefix="/api/customer", tags=["Customer usage"])
SHANGHAI = timezone(timedelta(hours=8))
VIDEO_CALLS = """
    SELECT task.id, task.model, 'video' AS modality, task.status, task.output_tokens AS outputTokens,
        task.created_at AS createdAt, task.settled_at AS settledAt,
        CAST(strftime('%s', task.created_at) AS INTEGER) AS created_epoch,
        charge.status AS billing_status, charge.pending_reason, charge.resolution,
        charge.contains_video_input, charge.price_id, charge.terms_id,
        charge.unit_price_micros_per_million, charge.payable_bps, charge.list_amount_micros, charge.amount_micros,
        NULL AS promptTokens, NULL AS cachedPromptTokens, NULL AS inputImages, NULL AS generatedImages,
        charge.model AS charge_model
    FROM video_tasks AS task LEFT JOIN video_charges AS charge
        ON charge.task_id = task.id AND charge.project_id = task.project_id AND charge.key_id = task.key_id
    WHERE task.project_id = :project_id
        AND datetime(task.created_at) >= datetime(:start, 'unixepoch')
        AND datetime(task.created_at) < datetime(:end, 'unixepoch')
"""
GENERAL_CALLS = """
    SELECT call.id, call.model, call.modality,
        CASE WHEN call.status = 'in_progress' AND call.created_at <= :cutoff THEN 'uncertain' ELSE call.status END,
        call.completion_tokens, strftime('%Y-%m-%dT%H:%M:%SZ', call.created_at, 'unixepoch'),
        strftime('%Y-%m-%dT%H:%M:%SZ', call.settled_at, 'unixepoch'), call.created_at,
        charge.status, charge.pending_reason, NULL, NULL, NULL, charge.terms_id,
        NULL, charge.payable_bps, charge.list_amount_micros, charge.amount_micros,
        call.prompt_tokens, call.cached_prompt_tokens, call.input_images, call.generated_images, charge.model
    FROM general_model_calls AS call LEFT JOIN general_model_charges AS charge
        ON charge.request_id = call.id AND charge.project_id = call.project_id AND charge.key_id = call.key_id
    WHERE call.project_id = :project_id AND call.created_at >= :start AND call.created_at < :end
"""


def _yuan(micros: int | None) -> str | None:
    if micros is None:
        return None
    yuan, fraction = divmod(abs(micros), 1_000_000)
    sign = "-" if micros < 0 else ""
    return f"{sign}{yuan}.{fraction:06d}"


def _usage_item(row: sqlite3.Row) -> dict:
    item = {field: row[field] for field in ("id", "model", "status", "outputTokens", "createdAt", "settledAt")}
    modality = row["modality"]
    if modality != "video":
        item.update({field: row[field] for field in (
            "modality", "promptTokens", "cachedPromptTokens", "inputImages", "generatedImages",
        )})
    if row["billing_status"] is None:
        return {**item, "billing": None}
    billing = {
        "status": row["billing_status"],
        "pendingReason": row["pending_reason"],
        "termsVersion": row["terms_id"],
        "payableBps": row["payable_bps"],
        "listAmount": _yuan(row["list_amount_micros"]),
        "amount": _yuan(row["amount_micros"]),
    }
    if modality == "video":
        contains_video = row["contains_video_input"]
        billing.update(
            resolution=row["resolution"], containsVideoInput=bool(contains_video) if contains_video is not None else None,
            priceVersion=row["price_id"], unitPrice=_yuan(row["unit_price_micros_per_million"]),
        )
    return {**item, "billing": billing}


def _created_scope(project_id: str, start: date, end: date) -> dict[str, str | int]:
    return {
        "project_id": project_id,
        "start": int(datetime.combine(start, time.min, SHANGHAI).timestamp()),
        "end": int(datetime.combine(end, time.min, SHANGHAI).timestamp()),
        "cutoff": general_request_cutoff(business_key_now()),
    }


def _calls_query(include_general: bool) -> str:
    calls = VIDEO_CALLS + (" UNION ALL " + GENERAL_CALLS if include_general else "")
    return f"WITH calls AS ({calls}) "


def _spend_trend(connection: sqlite3.Connection, query: str, project_id: str, today: date) -> dict:
    first_day = today - timedelta(days=6)
    days = {
        (first_day + timedelta(days=offset)).isoformat(): {"pricedCalls": 0, "pendingCalls": 0, "models": {}}
        for offset in range(7)
    }
    charges = connection.execute(
        query + """
            SELECT date(created_epoch, 'unixepoch', '+08:00') AS usage_day,
                charge_model, modality, billing_status, amount_micros
            FROM calls WHERE billing_status IN ('priced', 'pending')
        """,
        _created_scope(project_id, first_day, today + timedelta(days=1)),
    )
    for charge in charges:
        day = days[charge["usage_day"]]
        if charge["billing_status"] == "pending":
            day["pendingCalls"] += 1
            continue
        day["pricedCalls"] += 1
        key = (charge["charge_model"], charge["modality"])
        costs = day["models"]
        costs[key] = costs.get(key, 0) + charge["amount_micros"]

    # SQLite's integer SUM can overflow when individually valid charges are added together.
    # Accumulate microunits as Python integers, and format only for the response.
    total_micros = None
    trend = []
    for day, counts in days.items():
        costs = counts["models"]
        amount_micros = sum(costs.values()) if costs else None
        if amount_micros is not None:
            total_micros = (total_micros or 0) + amount_micros
        models = []
        for (model, modality), amount in sorted(costs.items()):
            bucket = {"model": model, "amount": _yuan(amount)}
            if modality != "video":
                bucket["modality"] = modality
            models.append(bucket)
        trend.append({
            "date": day,
            "amount": _yuan(amount_micros),
            "pricedCalls": counts["pricedCalls"],
            "pendingCalls": counts["pendingCalls"],
            "models": models,
        })
    return {"totalAmount": _yuan(total_micros), "days": trend}


def project_usage(
    connection: sqlite3.Connection, project_id: str, *, today: date, month: str | None, day: str | None = None,
    page: int, page_size: int, include_trend: bool = False, include_pending_count: bool = False, include_general: bool = True,
) -> dict:
    if day is not None:
        try:
            start = date.fromisoformat(day)
        except ValueError as error:
            raise HTTPException(422, {"code": "invalid_usage_day", "message": "请选择有效的使用日期"}) from error
        day_month = start.strftime("%Y-%m")
        if month is not None and month != day_month:
            raise HTTPException(422, {"code": "usage_day_month_mismatch", "message": "日期须属于所选月份"})
        month = day_month
        end = start + timedelta(days=1)
    else:
        month = month or today.strftime("%Y-%m")
        year, calendar_month = map(int, month.split("-"))
        start = date(year, calendar_month, 1)
        end = date(year + (calendar_month == 12), calendar_month % 12 + 1, 1)
    scope = _created_scope(project_id, start, end)
    query = _calls_query(include_general)
    totals = connection.execute(
        query + """
            SELECT COUNT(*) AS calls,
                COUNT(CASE WHEN status = 'succeeded' THEN 1 END) AS successful,
                SUM(CASE WHEN status = 'succeeded' THEN outputTokens END) AS outputTokens,
                COUNT(CASE WHEN billing_status = 'priced' THEN 1 END) AS pricedCalls,
                COUNT(CASE WHEN billing_status = 'pending' THEN 1 END) AS pendingCalls,
                COUNT(CASE WHEN modality != 'video' THEN 1 END) AS generalCalls,
                SUM(CASE WHEN status = 'succeeded' THEN promptTokens END) AS promptTokens,
                SUM(CASE WHEN status = 'succeeded' THEN generatedImages END) AS generatedImages
            FROM calls
        """,
        scope,
    ).fetchone()
    records = connection.execute(
        query + "SELECT * FROM calls ORDER BY created_epoch DESC, id DESC LIMIT :limit OFFSET :offset",
        {**scope, "limit": page_size, "offset": (page - 1) * page_size},
    ).fetchall()
    trend = {"spendTrend": _spend_trend(connection, query, project_id, today)} if include_trend else {}
    summary = dict(totals)
    if not summary.pop("generalCalls"):
        summary.pop("promptTokens")
        summary.pop("generatedImages")
    if not include_pending_count:
        summary.pop("pendingCalls")
    return {
        "month": month,
        "currency": "CNY",
        "page": page,
        "pageSize": page_size,
        "summary": summary,
        "items": [_usage_item(row) for row in records],
        **({"day": day} if day is not None else {}),
        **trend,
    }


@router.get("/usage/calls/{call_id}/charge")
def customer_call_charge(
    call_id: str, request: Request, customer: Annotated[CustomerPrincipal, Depends(require_customer)],
) -> dict:
    with request.app.state.db.connect() as connection:
        row = connection.execute("""
            WITH completed AS (
                SELECT c.id, c.project_id, c.key_id, c.created_at, b.status, b.amount_micros
                FROM general_model_calls c LEFT JOIN general_model_charges b
                    ON (b.request_id, b.project_id, b.key_id) = (c.id, c.project_id, c.key_id)
                WHERE c.project_id = :project AND c.id = :id AND c.status = 'succeeded'
                UNION ALL
                SELECT v.id, v.project_id, v.key_id, CAST(strftime('%s', v.created_at) AS INTEGER),
                       b.status, b.amount_micros
                FROM video_tasks v JOIN project_seedance_access a ON a.project_id = v.project_id
                LEFT JOIN video_charges b
                    ON (b.task_id, b.project_id, b.key_id) = (v.id, v.project_id, v.key_id)
                WHERE v.project_id = :project AND v.id = :id AND v.status = 'succeeded'
            )
            SELECT COALESCE(c.status, CASE WHEN (
                SELECT enabled FROM project_billing_terms
                WHERE project_id = c.project_id AND effective_at <= c.created_at
                ORDER BY effective_at DESC LIMIT 1
            ) THEN 'pending' ELSE 'unbilled' END) AS status, c.amount_micros
            FROM completed c JOIN business_keys k ON (k.id, k.project_id) = (c.key_id, c.project_id)
        """, {"project": customer.project_id, "id": call_id}).fetchone()
    if row is None:
        raise HTTPException(404, {"code": "call_not_found", "message": "未找到此调用的结算记录"})
    return {"id": call_id, "status": row["status"], "amount": _yuan(row["amount_micros"])}


@router.get("/usage")
def customer_usage(
    request: Request,
    customer: Annotated[CustomerPrincipal, Depends(require_customer)],
    month: Annotated[str | None, Query(pattern=r"^2\d{3}-(0[1-9]|1[0-2])$")] = None,
    day: Annotated[str | None, Query(pattern=r"^2\d{3}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")] = None,
    include_trend: Annotated[bool, Query(alias="includeTrend")] = False,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 100,
):
    with customer_read_scope(request, customer.project_id) as (connection, project_id, snapshot_date):
        connection.execute("BEGIN")
        history = project_usage(
            connection, project_id, today=snapshot_date or datetime.now(SHANGHAI).date(),
            month=month, day=day, page=page, page_size=page_size, include_trend=include_trend,
            include_general=snapshot_date is None,
        )
    return visible_video_history(request, customer.project_id, history)
