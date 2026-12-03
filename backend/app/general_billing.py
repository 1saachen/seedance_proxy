"""Versioned charges for successful text and image calls."""

from decimal import Decimal
import json
import re
import sqlite3

from .billing import MAX_TOKENS, SQLITE_MAX_INTEGER, TOKEN_UNIT, charge_amounts
from .volcengine_prices import GENERAL_METERS, GENERAL_PRICE_UNITS, MICROS_PER_YUAN


IMAGE_SIZE = re.compile(r"([1-9][0-9]{0,5})x([1-9][0-9]{0,5})", re.ASCII)
SMALL_IMAGE_PIXELS = 2_610_000
MEDIUM_IMAGE_PIXELS = 4_630_000
MAX_IMAGE_PIXELS = 8_300_000


def initialize(connection: sqlite3.Connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS general_model_charges (
            request_id TEXT PRIMARY KEY REFERENCES general_model_calls(id),
            project_id TEXT NOT NULL REFERENCES projects(id),
            key_id TEXT NOT NULL REFERENCES business_keys(id),
            modality TEXT NOT NULL CHECK (modality IN ('text', 'image')),
            model TEXT NOT NULL,
            upstream_model TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            settled_at INTEGER,
            status TEXT NOT NULL CHECK (status IN ('priced', 'pending', 'unbilled')),
            pending_reason TEXT,
            terms_id INTEGER REFERENCES project_billing_terms(id),
            payable_bps INTEGER CHECK (payable_bps BETWEEN 0 AND 10000),
            prompt_tokens INTEGER CHECK (prompt_tokens >= 0),
            cached_prompt_tokens INTEGER CHECK (cached_prompt_tokens >= 0),
            output_tokens INTEGER CHECK (output_tokens >= 0),
            input_images INTEGER CHECK (input_images >= 0),
            generated_images INTEGER CHECK (generated_images >= 0),
            components_json TEXT NOT NULL,
            list_amount_micros INTEGER CHECK (list_amount_micros >= 0),
            amount_micros INTEGER CHECK (amount_micros >= 0),
            CHECK ((status = 'pending') = (pending_reason IS NOT NULL)),
            CHECK ((status = 'priced') = (amount_micros IS NOT NULL AND list_amount_micros IS NOT NULL))
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS general_model_charges_statement_scope
        ON general_model_charges(project_id, settled_at, request_id)
        WHERE status IN ('priced', 'pending')
    """)


def _known_count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


def image_output_pixels(size_data: str | None, generated: int | None) -> list[int] | None:
    if size_data is None or generated is None:
        return None
    try:
        sizes = json.loads(size_data)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(sizes, list) or len(sizes) != generated:
        return None
    pixels = []
    for size in sizes:
        match = IMAGE_SIZE.fullmatch(size) if isinstance(size, str) else None
        if match is None:
            return None
        width, height = map(int, match.groups())
        count = width * height
        if count > MAX_IMAGE_PIXELS:
            return None
        pixels.append(count)
    return pixels


def _quantities(
    meters: dict[str, str], modality: str, usage: dict[str, int | None], size_data: str | None,
) -> dict[str, int | None]:
    if modality == "text":
        prompt = usage["prompt_tokens"]
        cached = usage["cached_prompt_tokens"]
        if cached is not None and prompt is not None and cached > prompt:
            cached = None
        elif cached is None and prompt == 0:
            cached = 0
        return {
            "input_tokens": prompt - cached if prompt is not None and cached is not None else None,
            "cached_input_tokens": cached,
            "output_tokens": usage["output_tokens"],
        }
    pixels = image_output_pixels(size_data, usage["generated_images"])
    return image_quantities(meters, usage["input_images"], pixels)


def image_quantities(meters: dict[str, str], inputs: int | None, pixels: list[int] | None) -> dict[str, int | None]:
    if "additional_input_image" in meters:
        return {
            "additional_input_image": max(0, inputs - 1) if inputs is not None else None,
            "output_image_up_to_2_61m": sum(value <= SMALL_IMAGE_PIXELS for value in pixels) if pixels is not None else None,
            "output_image_over_2_61m": sum(value > SMALL_IMAGE_PIXELS for value in pixels) if pixels is not None else None,
        }
    return {
        "input_image": inputs,
        "output_image_up_to_2_61m": sum(value <= SMALL_IMAGE_PIXELS for value in pixels) if pixels is not None else None,
        "output_image_2_61m_to_4_63m": (
            sum(SMALL_IMAGE_PIXELS < value <= MEDIUM_IMAGE_PIXELS for value in pixels) if pixels is not None else None
        ),
        "output_image_4_63m_to_8_30m": sum(value > MEDIUM_IMAGE_PIXELS for value in pixels) if pixels is not None else None,
    }


def price_components(
    connection: sqlite3.Connection, modality: str, upstream_model: str, price_at: int, quantities: dict[str, int | None],
    previous: dict[str, dict],
) -> tuple[list[dict], int | None]:
    meters = GENERAL_METERS[modality][upstream_model]
    unit = GENERAL_PRICE_UNITS[modality]
    multiplier = 1 if unit == "million_tokens" else TOKEN_UNIT
    numerator = 0
    missing_price = False
    components = []
    for meter, quantity in quantities.items():
        if not quantity:
            continue
        pinned = previous.get(meter)
        if pinned is not None:
            price_id = pinned["priceVersion"]
            price_micros = int(Decimal(pinned["unitPrice"]) * MICROS_PER_YUAN)
        else:
            rate = connection.execute("""
                SELECT id, unit_price_micros FROM general_model_prices
                WHERE modality = ? AND upstream_model = ? AND meter = ? AND effective_at <= ?
                ORDER BY effective_at DESC LIMIT 1
            """, (modality, upstream_model, meter, price_at)).fetchone()
            if rate is None:
                missing_price = True
                continue
            price_id, price_micros = rate
        yuan, micros = divmod(price_micros, MICROS_PER_YUAN)
        components.append({
            "meter": meter, "meterLabel": meters[meter], "quantity": quantity, "unit": unit,
            "priceVersion": price_id, "unitPrice": f"{yuan}.{micros:06d}",
        })
        numerator += quantity * price_micros * multiplier
    return components, None if missing_price else numerator


def _pricing(
    connection: sqlite3.Connection, row: sqlite3.Row, usage: dict[str, int | None], payable_bps: int, previous: dict[str, dict],
) -> tuple[list[dict], str | None, int | None, int | None]:
    meters = GENERAL_METERS[row["modality"]].get(row["upstream_model"])
    if meters is None:
        return [], "missing_pricing_dimensions", None, None
    quantities = _quantities(meters, row["modality"], usage, row["image_sizes_json"])
    if quantities.keys() != meters.keys():
        return [], "missing_pricing_dimensions", None, None
    components, numerator = price_components(
        connection, row["modality"], row["upstream_model"], row["created_at"], quantities, previous,
    )
    if None in quantities.values():
        known_image_counts = row["modality"] == "image" and None not in (usage["input_images"], usage["generated_images"])
        return components, "missing_pricing_dimensions" if known_image_counts else "missing_usage", None, None
    if numerator is None:
        return components, "missing_price", None, None
    if row["settled_at"] is None:
        return components, "missing_settlement", None, None

    listed, amount = charge_amounts(numerator, payable_bps)
    if listed > SQLITE_MAX_INTEGER:
        return components, "amount_overflow", None, None
    return components, None, listed, amount


def record_call(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    """Record a successful call or fill missing facts for a pending charge."""
    if row["status"] != "succeeded":
        return
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    existing = connection.execute("""
        SELECT status, terms_id, payable_bps, components_json
        FROM general_model_charges WHERE request_id = ?
    """, (row["id"],)).fetchone()
    if existing is not None and existing["status"] != "pending":
        return

    if existing is None:
        terms = connection.execute("""
            SELECT id, enabled, payable_bps FROM project_billing_terms
            WHERE project_id = ? AND effective_at <= ? ORDER BY effective_at DESC LIMIT 1
        """, (row["project_id"], row["created_at"])).fetchone()
        terms_id = terms["id"] if terms is not None else None
        payable_bps = terms["payable_bps"] if terms is not None else None
        enabled = terms is not None and bool(terms["enabled"])
        previous = {}
    else:
        terms_id = existing["terms_id"]
        payable_bps = existing["payable_bps"]
        enabled = True
        previous = {item["meter"]: item for item in json.loads(existing["components_json"])}

    usage = {field: _known_count(row[field]) for field in (
        "prompt_tokens", "cached_prompt_tokens", "input_images", "generated_images",
    )}
    usage["output_tokens"] = _known_count(row["completion_tokens"])
    components, pending_reason, listed, amount = [], None, None, None
    status = "unbilled"
    if enabled:
        components, pending_reason, listed, amount = _pricing(connection, row, usage, payable_bps, previous)
        status = "pending" if pending_reason is not None else "priced"

    connection.execute("""
        INSERT INTO general_model_charges (
            request_id, project_id, key_id, modality, model, upstream_model, created_at, settled_at,
            status, pending_reason, terms_id, payable_bps, prompt_tokens, cached_prompt_tokens, output_tokens,
            input_images, generated_images, components_json, list_amount_micros, amount_micros
        ) VALUES (
            :id, :project_id, :key_id, :modality, :model, :upstream_model, :created_at, :settled_at,
            :status, :pending_reason, :terms_id, :payable_bps, :prompt_tokens, :cached_prompt_tokens, :output_tokens,
            :input_images, :generated_images, :components_json, :list_amount_micros, :amount_micros
        )
        ON CONFLICT(request_id) DO UPDATE SET
            settled_at = excluded.settled_at,
            status = excluded.status, pending_reason = excluded.pending_reason,
            prompt_tokens = excluded.prompt_tokens, cached_prompt_tokens = excluded.cached_prompt_tokens,
            output_tokens = excluded.output_tokens, input_images = excluded.input_images,
            generated_images = excluded.generated_images, components_json = excluded.components_json,
            list_amount_micros = excluded.list_amount_micros, amount_micros = excluded.amount_micros
        WHERE general_model_charges.status = 'pending'
    """, {
        **{key: row[key] for key in (
            "id", "project_id", "key_id", "modality", "model", "upstream_model", "created_at", "settled_at",
        )},
        **usage, "status": status, "pending_reason": pending_reason, "terms_id": terms_id, "payable_bps": payable_bps,
        "components_json": json.dumps(components, ensure_ascii=False, separators=(",", ":")),
        "list_amount_micros": listed, "amount_micros": amount,
    })


def reconcile_batch(
    connection: sqlite3.Connection, *, after_rowid: int = 0, limit: int = 100, include_pending: bool = True,
) -> tuple[int, int]:
    if limit < 1:
        raise ValueError("limit must be positive")
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    rows = connection.execute("""
        SELECT call.rowid AS scan_rowid, call.* FROM general_model_calls AS call
        LEFT JOIN general_model_charges AS charge ON charge.request_id = call.id
        WHERE call.rowid > ? AND call.status = 'succeeded' AND (charge.request_id IS NULL OR (? AND charge.status = 'pending'))
        ORDER BY call.rowid LIMIT ?
    """, (after_rowid, include_pending, limit)).fetchall()
    for row in rows:
        record_call(connection, row)
    return (rows[-1]["scan_rowid"] if rows else after_rowid), len(rows)
