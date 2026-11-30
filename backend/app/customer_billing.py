import csv
import json
from datetime import datetime
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from . import statements
from .accounts import CustomerPrincipal, require_customer
from .customer_demo import customer_read_scope, usage_unavailable
from .model_access import visible_video_history


router = APIRouter(prefix="/api/customer/billing", tags=["Customer billing"])
Customer = Annotated[CustomerPrincipal, Depends(require_customer)]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
PageSize = Annotated[int, Query(alias="pageSize", ge=1, le=100)]
Month = Annotated[str | None, Query(pattern=r"^2\d{3}-(0[1-9]|1[0-2])$")]
CSV_ITEM_FIELDS = (
    "taskId", "model", "sourceMonth", "kind", "settledAt", "outputTokens", "priceVersion",
    "termsVersion", "unitPrice", "payableBps", "listAmount", "amount",
)
CSV_MODEL_FIELDS = ("modality", "promptTokens", "cachedPromptTokens", "inputImages", "generatedImages", "components")


def _http_error(error: statements.StatementError) -> HTTPException:
    status = 404 if error.code == "statement_not_found" else 422
    return HTTPException(status, {"code": error.code, "message": str(error)})


@router.get("")
def billing_month(
    request: Request, customer: Customer, month: Month = None, page: Page = 1, page_size: PageSize = 50,
) -> dict:
    try:
        if month is not None and customer.project_id == request.app.state.settings.customer_demo_project_id:
            # Explicit month selection shows confirmed bills even when estimates come from a test snapshot.
            with request.app.state.db.connect() as connection:
                connection.execute("BEGIN")
                confirmed = statements.confirmed_month_statement(
                    connection, customer.project_id, month, page=page, page_size=page_size,
                )
            if confirmed is not None:
                return visible_video_history(request, customer.project_id, confirmed)
        with customer_read_scope(request, customer.project_id) as (connection, project_id, snapshot_date):
            if month is None:
                today = snapshot_date or datetime.now(statements.BEIJING).date()
                month = today.strftime("%Y-%m")
            connection.execute("BEGIN")
            statement = statements.month_statement(connection, project_id, month, page=page, page_size=page_size)
            if snapshot_date is not None and (statement["status"] != "estimate" or statement["id"] is not None):
                raise usage_unavailable()
    except statements.StatementError as error:
        raise _http_error(error) from None
    return visible_video_history(request, customer.project_id, statement)


@router.get("/{statement_id}")
def billing_statement(
    statement_id: str, request: Request, customer: Customer, page: Page = 1, page_size: PageSize = 50,
) -> dict:
    try:
        with request.app.state.db.connect() as connection:
            connection.execute("BEGIN")
            statement = statements.confirmed_statement(
                connection, customer.project_id, statement_id, page=page, page_size=page_size,
            )
    except statements.StatementError as error:
        raise _http_error(error) from None
    return visible_video_history(request, customer.project_id, statement)


def _csv_cell(value: str | int | None) -> str | int | None:
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value


@router.get("/{statement_id}/export.csv", response_class=Response)
def export_statement(statement_id: str, request: Request, customer: Customer) -> Response:
    try:
        with request.app.state.db.connect() as connection:
            connection.execute("BEGIN")
            statement = statements.confirmed_export(connection, customer.project_id, statement_id)
    except statements.StatementError as error:
        raise _http_error(error) from None
    statement = visible_video_history(request, customer.project_id, statement)

    body = StringIO(newline="")
    body.write("\ufeff")
    writer = csv.writer(body)
    fields = CSV_ITEM_FIELDS
    if any("modality" in item for item in statement["items"]):
        fields = (*fields, *CSV_MODEL_FIELDS)
    writer.writerow(("statementId", "month", *fields))
    for item in statement["items"]:
        row = {"modality": "video", **item}
        if "components" in row:
            row["components"] = json.dumps(row["components"], ensure_ascii=False, separators=(",", ":"))
        values = (statement["id"], statement["month"], *(row.get(field) for field in fields))
        writer.writerow(_csv_cell(value) for value in values)
    filename = f"richi-proxy-billing-{statement['month']}.csv"
    return Response(body.getvalue(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
    })
