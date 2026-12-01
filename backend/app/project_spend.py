"""Project-wide admission and monthly inference cost tracking at Ark list prices."""

from datetime import datetime, timedelta, timezone
import sqlite3
from typing import TypedDict

from fastapi import HTTPException

from .spend_estimates import known_general_micros, known_video_micros


BEIJING = timezone(timedelta(hours=8))
MAX_BUDGET_MICROS = 10**15


class SpendSnapshot(TypedDict):
    paused: bool
    monthlyBudgetMicros: int | None
    month: str
    usedMicros: int
    reservedMicros: int
    unknownCount: int


def initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(f"""
        CREATE TABLE IF NOT EXISTS project_spend_policies (
            project_id TEXT PRIMARY KEY NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            paused INTEGER NOT NULL CHECK (paused IN (0, 1)),
            monthly_budget_micros INTEGER CHECK (monthly_budget_micros BETWEEN 0 AND {MAX_BUDGET_MICROS})
        );
        CREATE TABLE IF NOT EXISTS project_spend_months (
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            month TEXT NOT NULL,
            used_micros INTEGER NOT NULL DEFAULT 0 CHECK (typeof(used_micros) = 'integer' AND used_micros >= 0),
            reserved_micros INTEGER NOT NULL DEFAULT 0
                CHECK (typeof(reserved_micros) = 'integer' AND reserved_micros >= 0),
            unknown_count INTEGER NOT NULL DEFAULT 0 CHECK (unknown_count >= 0),
            PRIMARY KEY (project_id, month)
        );
        CREATE TABLE IF NOT EXISTS project_spend_reservations (
            request_id TEXT PRIMARY KEY NOT NULL,
            project_id TEXT NOT NULL,
            month TEXT NOT NULL,
            reserved_micros INTEGER CHECK (reserved_micros >= 0),
            unpriced_addons INTEGER NOT NULL CHECK (unpriced_addons IN (0, 1)),
            FOREIGN KEY (project_id, month) REFERENCES project_spend_months(project_id, month) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS project_spend_reservations_month ON project_spend_reservations(project_id, month);
    """)


def _month(now: int | None) -> str:
    instant = datetime.now(BEIJING) if now is None else datetime.fromtimestamp(now, BEIJING)
    return instant.strftime("%Y-%m")


def snapshot(connection: sqlite3.Connection, project_id: str, *, now: int | None = None) -> SpendSnapshot:
    month = _month(now)
    row = connection.execute("""
        SELECT COALESCE(policy.paused, 0) AS paused, policy.monthly_budget_micros,
            COALESCE(totals.used_micros, 0) AS used_micros,
            COALESCE(totals.reserved_micros, 0) AS reserved_micros,
            COALESCE(totals.unknown_count, 0) AS unknown_count
        FROM projects
        LEFT JOIN project_spend_policies AS policy ON policy.project_id = projects.id
        LEFT JOIN project_spend_months AS totals ON totals.project_id = projects.id AND totals.month = ?
        WHERE projects.id = ?
    """, (month, project_id)).fetchone()
    if row is None:
        raise HTTPException(404, {"code": "project_not_found", "message": "项目不存在"})
    return {
        "paused": bool(row["paused"]), "monthlyBudgetMicros": row["monthly_budget_micros"], "month": month,
        "usedMicros": row["used_micros"], "reservedMicros": row["reserved_micros"], "unknownCount": row["unknown_count"],
    }


def configure(
    connection: sqlite3.Connection, project_id: str, *, paused: bool, monthly_budget_micros: int | None,
) -> None:
    if monthly_budget_micros is not None and (
        type(monthly_budget_micros) is not int or not 0 <= monthly_budget_micros <= MAX_BUDGET_MICROS
    ):
        raise ValueError("Invalid monthly project budget")
    if not paused and monthly_budget_micros is None:
        connection.execute("DELETE FROM project_spend_policies WHERE project_id = ?", (project_id,))
        return
    connection.execute("""
        INSERT INTO project_spend_policies (project_id, paused, monthly_budget_micros) VALUES (?, ?, ?)
        ON CONFLICT (project_id) DO UPDATE SET
            paused = excluded.paused, monthly_budget_micros = excluded.monthly_budget_micros
    """, (project_id, paused, monthly_budget_micros))


def _paused_error() -> HTTPException:
    return HTTPException(403, {
        "code": "project_inference_paused", "message": "推理已被运营暂停，请联系运营人员。",
    })


def require_active(connection: sqlite3.Connection, project_id: str) -> None:
    row = connection.execute("SELECT paused FROM project_spend_policies WHERE project_id = ?", (project_id,)).fetchone()
    if row is not None and row["paused"]:
        raise _paused_error()


def reserve(
    connection: sqlite3.Connection, project_id: str, request_id: str, estimated_micros: int | None,
    *, now: int | None = None, unpriced_addons: bool = False,
) -> None:
    """Use the caller's write transaction for admission and the inference record."""
    if unpriced_addons:
        estimated_micros = None
    if estimated_micros is not None and (type(estimated_micros) is not int or estimated_micros < 0):
        raise ValueError("Invalid project spend estimate")
    usage = snapshot(connection, project_id, now=now)
    if usage["paused"]:
        raise _paused_error()
    budget = usage["monthlyBudgetMicros"]
    if budget is not None:
        remaining = budget - usage["usedMicros"] - usage["reservedMicros"]
        if budget == 0 or (estimated_micros is not None and estimated_micros > remaining):
            raise HTTPException(429, {
                "code": "project_budget_exceeded", "message": "项目本月剩余推理预算不足，请联系运营人员。",
            })
        if estimated_micros is None or usage["unknownCount"]:
            raise HTTPException(503, {
                "code": "project_budget_estimate_unavailable",
                "message": "项目有无法预估的推理费用，请联系运营人员。",
            })
    month = usage["month"]
    connection.execute("""
        INSERT INTO project_spend_months (project_id, month, reserved_micros, unknown_count) VALUES (?, ?, ?, ?)
        ON CONFLICT (project_id, month) DO UPDATE SET
            reserved_micros = reserved_micros + excluded.reserved_micros,
            unknown_count = unknown_count + excluded.unknown_count
    """, (project_id, month, estimated_micros or 0, estimated_micros is None))
    connection.execute("""
        INSERT INTO project_spend_reservations (request_id, project_id, month, reserved_micros, unpriced_addons)
        VALUES (?, ?, ?, ?, ?)
    """, (request_id, project_id, month, estimated_micros, unpriced_addons))


def settle(
    connection: sqlite3.Connection, request_id: str, actual_micros: int | None, *, include_unpriced_addons: bool = False,
) -> None:
    """Replace a reservation with a known cost once in its original submission month."""
    if actual_micros is None:
        return
    if type(actual_micros) is not int or actual_micros < 0:
        raise ValueError("Invalid project spend settlement")
    entry = connection.execute("""
        DELETE FROM project_spend_reservations
        WHERE request_id = ? AND (unpriced_addons = 0 OR ?)
        RETURNING project_id, month, reserved_micros
    """, (request_id, include_unpriced_addons)).fetchone()
    if entry is None:
        return
    held = entry["reserved_micros"]
    connection.execute("""
        UPDATE project_spend_months
        SET used_micros = used_micros + ?, reserved_micros = reserved_micros - ?, unknown_count = unknown_count - ?
        WHERE project_id = ? AND month = ?
    """, (actual_micros, held or 0, held is None, entry["project_id"], entry["month"]))


def release(connection: sqlite3.Connection, request_id: str) -> None:
    # Use only for a request that was definitively rejected before inference.
    settle(connection, request_id, 0, include_unpriced_addons=True)


def settle_general(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    settle(connection, row["id"], known_general_micros(row))


def settle_video(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    # Video usage does not settle ancillary charges such as web searches.
    status = row["status"]
    if status == "succeeded":
        settle(connection, row["id"], known_video_micros(row))
    elif status in {"failed", "canceled", "expired"}:
        settle(connection, row["id"], 0)
