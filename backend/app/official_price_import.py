from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import hashlib
import json
import sqlite3
from typing import Literal

from . import billing, general_model_prices, volcengine_prices


PriceScope = Literal["all", "video", "text", "image"]
MAX_PLATFORM_PAYABLE_BPS = 100_000
VIDEO_PRICE_CONDITIONS = {
    "active": "AND effective_at <= ? ORDER BY effective_at DESC LIMIT 1",
    "before": "AND effective_at < ? ORDER BY effective_at DESC LIMIT 1",
    "exact": "AND effective_at = ?",
    "after": "AND effective_at > ? ORDER BY effective_at LIMIT 1",
}


class CatalogIncompleteError(ValueError):
    """The verified catalog does not cover the supported billing dimensions."""


class PriceOutOfRangeError(ValueError):
    """Applying the selected percentage would exceed the supported unit price."""


class InvalidPriceModelError(ValueError):
    """The selected model does not belong to the requested pricing scope."""


def _effective_iso(seconds: int) -> str:
    timestamp = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
    return timestamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def _price_version(
    connection: sqlite3.Connection, tier: dict, effective_at: int, relation: general_model_prices.PriceRelation,
) -> sqlite3.Row | None:
    if tier["kind"] != "video":
        return general_model_prices.find_version(
            connection, (tier["kind"], tier["upstreamModel"], tier["meter"]), effective_at, relation,
        )
    return connection.execute("""
        SELECT id, unit_price_micros_per_million AS unit_price_micros, source,
            strftime('%Y-%m-%dT%H:%M:%SZ', effective_at, 'unixepoch') AS effectiveAt,
            effective_at
        FROM video_prices
        WHERE upstream_model = ? AND resolution = ? AND contains_video_input = ?
    """ + VIDEO_PRICE_CONDITIONS[relation], (
        tier["upstreamModel"], tier["resolution"], tier["containsVideoInput"], effective_at,
    )).fetchone()


def _yuan(micros: int) -> str:
    return format(Decimal(micros).scaleb(-6), ".6f")


def source_label(payable_bps: int, version: str) -> str:
    label = f"火山方舟官网在线推理刊例价（{version}）"
    if payable_bps == billing.BASIS_POINTS:
        return label
    return f"{label}（平台基础价比例 {Decimal(payable_bps) / 100}%）"


def _video_tiers(models: dict[str, tuple[str, tuple[str, ...]]]) -> list[tuple[dict, int]]:
    snapshot = volcengine_prices.PUBLIC_PRICES
    dimensions = {
        (model_id, resolution, contains_video): label
        for model_id, (label, resolutions) in models.items()
        for resolution in resolutions
        for contains_video in (False, True)
    }
    if not dimensions or dimensions.keys() != snapshot.keys():
        raise CatalogIncompleteError
    return [
        ({
            "kind": "video", "unit": "million_tokens", "upstreamModel": model, "label": label,
            "resolution": resolution, "containsVideoInput": contains_video,
        }, snapshot[(model, resolution, contains_video)])
        for (model, resolution, contains_video), label in dimensions.items()
    ]


def _general_tiers(kind: Literal["text", "image"]) -> list[tuple[dict, int]]:
    models = general_model_prices.models(kind)
    if any(not model["tiers"] for model in models):
        raise CatalogIncompleteError
    dimensions = {
        (kind, model["id"], tier["meter"]): (model["label"], tier)
        for model in models
        for tier in model["tiers"]
    }
    snapshot = {key: rate for key, rate in volcengine_prices.GENERAL_PRICES.items() if key[0] == kind}
    if not dimensions or dimensions.keys() != snapshot.keys():
        raise CatalogIncompleteError
    tiers = []
    for key, (model_label, meter) in dimensions.items():
        _, model, meter_id = key
        official_tier = snapshot[key]
        if official_tier.unit != meter["unit"]:
            raise CatalogIncompleteError
        tiers.append(({
            "kind": kind, "upstreamModel": model, "label": model_label, "meter": meter_id,
            "meterLabel": meter["label"], "unit": meter["unit"],
        }, official_tier.price_micros))
    return tiers


def _catalog_tiers(models: dict[str, tuple[str, tuple[str, ...]]], kind: PriceScope) -> list[tuple[dict, int]]:
    tiers = []
    if kind in {"all", "video"}:
        tiers.extend(_video_tiers(models))
    if kind in {"all", "text"}:
        tiers.extend(_general_tiers("text"))
    if kind in {"all", "image"}:
        tiers.extend(_general_tiers("image"))
    if any(type(price) is not int or not 0 <= price <= billing.MAX_UNIT_PRICE for _, price in tiers):
        raise CatalogIncompleteError
    return tiers


def _active_catalog_tiers(
    connection: sqlite3.Connection, as_of: int, models: dict[str, tuple[str, tuple[str, ...]]], kind: PriceScope,
) -> Iterator[dict]:
    for tier, official_price in _catalog_tiers(models, kind):
        active = _price_version(connection, tier, as_of, "active")
        yield {
            **tier, "officialUnitPrice": _yuan(official_price),
            "unitPrice": _yuan(active["unit_price_micros"]) if active is not None else None,
        }


def catalog(connection: sqlite3.Connection, as_of: int, models: dict[str, tuple[str, tuple[str, ...]]]) -> dict:
    items = []
    for tier in _active_catalog_tiers(connection, as_of, models, "all"):
        future = _price_version(connection, tier, as_of, "after")
        items.append({
            **tier,
            "nextEffectiveAt": future["effectiveAt"] if future is not None else None,
        })
    return {
        "items": items, "verifiedOn": volcengine_prices.CURRENT_SNAPSHOT.verified_on,
        "sourceUrl": volcengine_prices.SOURCE_URL,
    }


def project_catalog(
    connection: sqlite3.Connection, as_of: int, models: dict[str, tuple[str, tuple[str, ...]]],
    *, include_video: bool, payable_bps: int | None,
) -> dict:
    by_model = {}
    kinds = ("text", "image", "video") if include_video else ("text", "image")
    for kind in kinds:
        for tier in _active_catalog_tiers(connection, as_of, models, kind):
            alias = tier["label"]
            model = by_model.setdefault(alias, {"id": alias, "kind": kind, "unit": tier["unit"], "tiers": []})
            dimensions = ("resolution", "containsVideoInput") if kind == "video" else ("meter", "meterLabel")
            platform_price = tier["unitPrice"]
            project_price = None
            if platform_price is not None and payable_bps is not None:
                # Settlement rounds the total per call. Retain sub-microyuan precision in the unit rate.
                project_price = format(Decimal(platform_price) * payable_bps / billing.BASIS_POINTS, "f")
            model["tiers"].append({
                **{key: tier[key] for key in dimensions},
                "officialUnitPrice": tier["officialUnitPrice"], "platformUnitPrice": platform_price,
                "projectUnitPrice": project_price,
            })
    return {
        "models": list(by_model.values()), "payableBps": payable_bps,
        "verifiedOn": volcengine_prices.CURRENT_SNAPSHOT.verified_on, "sourceUrl": volcengine_prices.SOURCE_URL,
    }


def preview(
    connection: sqlite3.Connection, effective_at: int, models: dict[str, tuple[str, tuple[str, ...]]],
    *, kind: PriceScope = "video", payable_bps: int = billing.BASIS_POINTS, upstream_model: str | None = None,
) -> dict:
    tiers = _catalog_tiers(models, kind)
    snapshot = volcengine_prices.CURRENT_SNAPSHOT
    if effective_at < snapshot.starts_at:
        snapshot = volcengine_prices.NOVEMBER_SNAPSHOT
        tiers = [
            (tier, price) for tier, price in tiers
            if tier["upstreamModel"] not in volcengine_prices.MODEL_FIRST_SNAPSHOT
        ]

    payload = {
        "version": snapshot.version,
        "verifiedOn": snapshot.verified_on,
        "sourceUrl": volcengine_prices.SOURCE_URL,
        "effectiveAt": _effective_iso(effective_at),
        "kind": kind,
        "payableBps": payable_bps,
    }
    if upstream_model is not None:
        tiers = [(tier, price) for tier, price in tiers if tier["upstreamModel"] == upstream_model]
        if not tiers:
            raise InvalidPriceModelError
        payload["upstreamModel"] = upstream_model
    source = source_label(payable_bps, snapshot.version)
    state = []
    items = []
    for tier, official_price in tiers:
        target = (official_price * payable_bps + billing.BASIS_POINTS // 2) // billing.BASIS_POINTS
        if target > billing.MAX_UNIT_PRICE:
            raise PriceOutOfRangeError
        previous = _price_version(connection, tier, effective_at, "before")
        exact = _price_version(connection, tier, effective_at, "exact")
        future = _price_version(connection, tier, effective_at, "after")
        active = exact or previous
        active_price = active["unit_price_micros"] if active is not None else None

        if active_price == target:
            status = "unchanged"
        elif exact is not None:
            status = "conflict"
        else:
            status = "add" if previous is None else "change"
        items.append({
            **tier, "officialUnitPrice": _yuan(official_price), "unitPrice": _yuan(target),
            "previousUnitPrice": _yuan(active_price) if active_price is not None else None, "status": status,
            "nextEffectiveAt": future["effectiveAt"] if future is not None else None,
        })

        # Retrying a completed import can reuse its token. Only versions added by this snapshot
        # at this time are omitted from the comparison; manual or historical changes still invalidate it.
        if exact is not None and active_price == target and exact["source"] == source:
            exact = None
        state.append((tier, official_price, [tuple(row) if row is not None else None for row in (previous, exact, future)]))

    token_data = json.dumps([payload, source, state], separators=(",", ":")).encode()
    return {
        **payload,
        "previewToken": hashlib.sha256(token_data).hexdigest(),
        "items": items,
        "canApply": all(item["status"] != "conflict" for item in items),
    }
