import asyncio
import logging
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .accounts import CurrentCustomer
from .db import Database
from .wechat_pay import WechatOrderNotFound, WechatPayError


router = APIRouter(tags=["Project wallet"])
logger = logging.getLogger(__name__)
AMOUNTS_FEN = (1_000, 5_000, 10_000, 50_000)
ORDER_LIFETIME = timedelta(minutes=15)
# The v3 notification may include up to 1 MiB of base64 ciphertext plus its JSON envelope.
NOTIFICATION_LIMIT = 2 * 1024 * 1024


class CreateTopup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_fen: int = Field(alias="amountFen", strict=True)
    request_id: UUID = Field(alias="requestId")


def initialize(connection: sqlite3.Connection) -> None:
    # A paid order is the immutable credit entry. Its amount is counted once by primary key.
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS wallet_topups (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id),
            request_id TEXT NOT NULL,
            mchid TEXT NOT NULL,
            appid TEXT NOT NULL,
            amount_fen INTEGER NOT NULL CHECK (amount_fen > 0),
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'closed')),
            code_url TEXT,
            transaction_id TEXT UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            paid_at TEXT,
            submit_until INTEGER NOT NULL DEFAULT 0,
            upstream_seen INTEGER NOT NULL DEFAULT 0 CHECK (upstream_seen IN (0, 1)),
            next_check_at INTEGER NOT NULL,
            UNIQUE (project_id, request_id),
            CHECK ((status = 'paid') = (transaction_id IS NOT NULL)),
            CHECK ((status = 'paid') = (paid_at IS NOT NULL))
        );
        CREATE INDEX IF NOT EXISTS wallet_topups_history ON wallet_topups(project_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS wallet_topups_due ON wallet_topups(mchid, appid, status, next_check_at);
    """)


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def _provider_error() -> HTTPException:
    return _error(502, "wechat_payment_unavailable", "暂未取得微信支付结果，请稍后刷新原充值订单。")


def _invalid_transaction() -> HTTPException:
    return _error(409, "wechat_transaction_mismatch", "微信交易与本地充值订单不符，请联系运营核对。")


def _require_provider(request: Request):
    provider = request.app.state.wechat_pay
    if not provider.enabled:
        raise _error(503, "wechat_payment_disabled", "微信充值暂未开通。")
    return provider


def _order(connection: sqlite3.Connection, project_id: str, order_id: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM wallet_topups WHERE project_id = ? AND id = ?", (project_id, order_id),
    ).fetchone()
    if row is None:
        raise _error(404, "topup_not_found", "充值订单不存在。")
    return row


def _expired(row: sqlite3.Row) -> bool:
    return datetime.fromisoformat(row["expires_at"]) <= datetime.now(UTC)


def _current_merchant(row: sqlite3.Row, provider) -> bool:
    return (row["mchid"], row["appid"]) == (provider.mchid, provider.appid)


def _payload(row: sqlite3.Row, provider) -> dict:
    payable = provider.enabled and _current_merchant(row, provider) and row["status"] == "pending" and not _expired(row)
    return {
        "id": row["id"], "amountFen": row["amount_fen"], "status": row["status"],
        "codeUrl": row["code_url"] if payable else None,
        "createdAt": row["created_at"], "expiresAt": row["expires_at"], "paidAt": row["paid_at"],
    }


@router.get("/api/customer/wallet")
def wallet(request: Request, customer: CurrentCustomer) -> dict:
    provider = request.app.state.wechat_pay
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        balance = connection.execute(
            "SELECT COALESCE(SUM(amount_fen), 0) FROM wallet_topups WHERE project_id = ? AND status = 'paid'",
            (customer.project_id,),
        ).fetchone()[0]
        orders = connection.execute("""
            SELECT * FROM wallet_topups WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 20
        """, (customer.project_id,)).fetchall()
    return {
        "balanceFen": balance, "enabled": provider.enabled,
        "amountOptionsFen": AMOUNTS_FEN, "orders": [_payload(row, provider) for row in orders],
    }


def _close(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    connection.execute("""
        UPDATE wallet_topups SET status = 'closed', code_url = NULL, submit_until = 0
        WHERE project_id = ? AND id = ? AND status = 'pending'
    """, (row["project_id"], row["id"]))


def _credit(connection: sqlite3.Connection, row: sqlite3.Row, transaction: dict) -> None:
    transaction_id = transaction.get("transaction_id")
    amount = transaction.get("amount")
    if not (
        isinstance(transaction_id, str) and 1 <= len(transaction_id) <= 32 and transaction_id.strip()
        and isinstance(amount, dict) and type(amount.get("total")) is int
        and amount["total"] == row["amount_fen"] and amount.get("currency") == "CNY"
    ):
        raise _invalid_transaction()
    if row["status"] == "paid":
        if row["transaction_id"] != transaction_id:
            raise _invalid_transaction()
        return

    paid_at = datetime.now(UTC)
    if "success_time" in transaction:
        try:
            paid_at = datetime.fromisoformat(transaction["success_time"])
            if paid_at.tzinfo is None:
                raise ValueError
            paid_at = paid_at.astimezone(UTC)
        except (TypeError, ValueError, OverflowError):
            raise _invalid_transaction() from None
    try:
        connection.execute("""
            UPDATE wallet_topups SET status = 'paid', transaction_id = ?, paid_at = ?, code_url = NULL, submit_until = 0
            WHERE project_id = ? AND id = ?
        """, (transaction_id, paid_at.isoformat(), row["project_id"], row["id"]))
    except sqlite3.IntegrityError:
        # A WeChat transaction must never fund two different merchant orders.
        raise _invalid_transaction() from None


def _apply_transaction(connection: sqlite3.Connection, row: sqlite3.Row, transaction: dict) -> sqlite3.Row:
    if not (
        transaction.get("out_trade_no") == row["id"] and transaction.get("mchid") == row["mchid"]
        and transaction.get("appid") == row["appid"] and transaction.get("trade_type", "NATIVE") == "NATIVE"
    ):
        raise _invalid_transaction()
    state = transaction.get("trade_state")
    if state == "SUCCESS":
        _credit(connection, row, transaction)
    elif state in ("CLOSED", "REVOKED", "PAYERROR"):
        _close(connection, row)
    elif state in ("NOTPAY", "USERPAYING", "ACCEPT"):
        connection.execute("""
            UPDATE wallet_topups SET upstream_seen = 1
            WHERE project_id = ? AND id = ? AND status = 'pending' AND upstream_seen = 0
        """, (row["project_id"], row["id"]))
    else:
        # Refunds require financial reconciliation. Never infer a credit from another state.
        raise _invalid_transaction()
    return _order(connection, row["project_id"], row["id"])


async def _prepay(database: Database, provider, row: sqlite3.Row) -> sqlite3.Row:
    # Coalesce concurrent submissions, with a bounded lease so another process can resume after a crash.
    now = int(time.time())
    lease = now + 30
    project_id, order_id = row["project_id"], row["id"]
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = _order(connection, project_id, order_id)
        expires_at = datetime.fromisoformat(row["expires_at"])
        # WeChat clamps new orders to a minimum one-minute validity.
        if (row["status"] != "pending" or row["code_url"] or row["submit_until"] > now
                or expires_at <= datetime.now(UTC) + timedelta(minutes=1)):
            return row
        connection.execute(
            "UPDATE wallet_topups SET submit_until = ? WHERE project_id = ? AND id = ?", (lease, project_id, order_id),
        )
    code_url = None
    try:
        code_url = await provider.native(order_id, row["amount_fen"], expires_at)
    except WechatPayError:
        raise _provider_error() from None
    finally:
        with database.connect() as connection:
            connection.execute("""
                UPDATE wallet_topups SET code_url = ?, submit_until = 0, upstream_seen = MAX(upstream_seen, ?)
                WHERE project_id = ? AND id = ? AND status = 'pending' AND submit_until = ?
            """, (code_url, int(code_url is not None), project_id, order_id, lease))
            row = _order(connection, project_id, order_id)
    return row


async def _refresh(database: Database, provider, row: sqlite3.Row, *, recover_qr: bool = True) -> sqlite3.Row:
    if row["status"] == "paid":
        return row
    # Never create an old merchant's order number under a newly configured merchant.
    if not _current_merchant(row, provider):
        raise _invalid_transaction()
    try:
        transaction = await provider.query(row["id"])
    except WechatOrderNotFound:
        transaction = None
    except WechatPayError:
        raise _provider_error() from None
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = _order(connection, row["project_id"], row["id"])
        if transaction is None:
            if _expired(row) and not row["upstream_seen"]:
                _close(connection, row)
                return _order(connection, row["project_id"], row["id"])
        else:
            row = _apply_transaction(connection, row, transaction)
    if recover_qr and row["status"] == "pending" and not row["code_url"] and (
        transaction is None or transaction["trade_state"] == "NOTPAY"
    ):
        return await _prepay(database, provider, row)
    return row


async def reconcile_pending(database: Database, provider, cursor: int = 0) -> int:
    """Query a bounded batch of due orders. Persist the next check before releasing the write lock."""
    if not provider.enabled:
        return 0
    now = int(time.time())
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute("""
            SELECT rowid AS sequence, * FROM wallet_topups
            WHERE mchid = ? AND appid = ? AND status = 'pending' AND next_check_at <= ? AND submit_until <= ?
            ORDER BY next_check_at, (rowid <= ?), rowid LIMIT 20
        """, (provider.mchid, provider.appid, now, now, cursor)).fetchall()
        for row in rows:
            seconds_after_expiry = now - int(datetime.fromisoformat(row["expires_at"]).timestamp())
            if seconds_after_expiry <= 0:
                interval = 60
            elif seconds_after_expiry < 86_400:
                interval = 300
            elif seconds_after_expiry < 7 * 86_400:
                interval = 3600
            else:
                interval = 86_400
            connection.execute("""
                UPDATE wallet_topups SET next_check_at = ? WHERE project_id = ? AND id = ?
            """, (now + interval, row["project_id"], row["id"]))

    async def check(row: sqlite3.Row) -> None:
        try:
            await _refresh(database, provider, row, recover_qr=False)
        except HTTPException as error:
            if error.status_code == 409:
                logger.warning("WeChat transaction requires reconciliation for merchant order %s", row["id"])
            elif error.status_code != 502:
                raise

    for offset in range(0, len(rows), 4):
        await asyncio.gather(*(check(row) for row in rows[offset:offset + 4]))
    return rows[-1]["sequence"] if rows else 0


async def poll_pending(app: FastAPI) -> None:
    cursor = 0
    while True:
        await asyncio.sleep(60)
        try:
            cursor = await reconcile_pending(app.state.db, app.state.wechat_pay, cursor)
        except Exception:
            logger.error("WeChat recharge reconciliation pass failed")


@router.post("/api/customer/wallet/topups")
async def create_topup(body: CreateTopup, request: Request, customer: CurrentCustomer) -> dict:
    provider = _require_provider(request)
    if body.amount_fen not in AMOUNTS_FEN:
        raise _error(422, "invalid_topup_amount", "请选择可用的充值金额。")
    database = request.app.state.db
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = connection.execute(
            "SELECT * FROM wallet_topups WHERE project_id = ? AND request_id = ?",
            (customer.project_id, str(body.request_id)),
        ).fetchone()
        if existing is not None:
            if existing["amount_fen"] != body.amount_fen:
                raise _error(409, "topup_request_conflict", "本次提交已绑定其他充值金额。")
            if existing["status"] == "pending" and not _current_merchant(existing, provider):
                raise _invalid_transaction()
            if existing["status"] != "pending" or (existing["code_url"] and not _expired(existing)):
                return _payload(existing, provider)
            row = existing
        else:
            now = datetime.now(UTC).replace(microsecond=0)
            order_id = uuid4().hex
            connection.execute("""
                INSERT INTO wallet_topups (
                    id, project_id, request_id, mchid, appid, amount_fen, created_at, expires_at, next_check_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                order_id, customer.project_id, str(body.request_id), provider.mchid, provider.appid, body.amount_fen,
                now.isoformat(), (now + ORDER_LIFETIME).isoformat(), int(now.timestamp()),
            ))
            row = _order(connection, customer.project_id, order_id)
    if existing is None:
        return _payload(await _prepay(database, provider, row), provider)
    return _payload(await _refresh(database, provider, row), provider)


@router.post("/api/customer/wallet/topups/{order_id}/refresh")
async def refresh_topup(order_id: str, request: Request, customer: CurrentCustomer) -> dict:
    database = request.app.state.db
    with database.connect() as connection:
        row = _order(connection, customer.project_id, order_id)
    if row["status"] == "paid":
        return _payload(row, request.app.state.wechat_pay)
    provider = _require_provider(request)
    return _payload(await _refresh(database, provider, row), provider)


@router.post("/api/payments/wechat/notify", status_code=204)
async def wechat_notify(request: Request) -> Response:
    provider = _require_provider(request)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > NOTIFICATION_LIMIT:
            return JSONResponse({"code": "FAIL", "message": "通知体过大"}, status_code=413)
        body.extend(chunk)
    try:
        transaction = provider.parse_notification(request.headers, bytes(body))
        order_id = transaction.get("out_trade_no")
        if not isinstance(order_id, str) or transaction.get("trade_state") != "SUCCESS":
            raise _invalid_transaction()
        with request.app.state.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM wallet_topups WHERE id = ?", (order_id,)).fetchone()
            if row is None:
                raise _error(404, "topup_not_found", "充值订单不存在。")
            _apply_transaction(connection, row, transaction)
    except WechatPayError:
        return JSONResponse({"code": "FAIL", "message": "微信支付通知验证失败"}, status_code=401)
    except HTTPException as exc:
        return JSONResponse({"code": "FAIL", "message": exc.detail["message"]}, status_code=exc.status_code)
    return Response(status_code=204)
