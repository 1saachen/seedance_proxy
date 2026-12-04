from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
import sqlite3

import pytest

from app import admin_auth, admin_operations, billing, general_model_prices, statements, volcengine_prices
from test_admin_operations import _client, _create_project, _customer_key, _login_admin


PRICE_LIST = "/api/admin/prices"
PRICES = PRICE_LIST + "/volcengine"
CATALOG = PRICE_LIST + "/catalog"
AUDIT = "/api/admin/audit"
SNAPSHOT = volcengine_prices.CURRENT_SNAPSHOT
VERIFIED_START = datetime.fromisoformat(SNAPSHOT.verified_on).replace(tzinfo=statements.BEIJING)
EFFECTIVE = (VERIFIED_START + timedelta(days=4)).isoformat()
FUTURE = (VERIFIED_START + timedelta(days=18)).isoformat()
MAIN_MODEL = "doubao-seedance-2-5-260628"
MAIN_TIER = (MAIN_MODEL, "720p", False)
TEXT_TIER = ("text", "doubao-seed-2-1-pro-260915", "cached_input_tokens")
IMAGE_TIER = ("image", "doubao-seedream-5-5-261028", "input_image")


@pytest.fixture
def operator(tmp_path: Path):
    with _client(tmp_path / "official-prices.sqlite") as client:
        yield client, _login_admin(client)


def _timestamp(value):
    return int(datetime.fromisoformat(value).timestamp())


def _utc_iso(timestamp: datetime) -> str:
    return timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _price(client, tier, amount, effective_at, source="Synthetic prior price"):
    with client.app.state.db.connect() as connection:
        return billing.add_price(
            connection, upstream_model=tier[0], resolution=tier[1], contains_video_input=tier[2],
            effective_at=effective_at, unit_price_micros_per_million=amount, source=source,
        )


def _preview(client, effective_at=EFFECTIVE, **options):
    return client.get(f"{PRICES}/preview", params={"effectiveAt": effective_at, **options})


def _apply(client, csrf, preview, effective_at=EFFECTIVE, **options):
    return client.post(
        f"{PRICES}/apply", headers=csrf,
        json={"effectiveAt": effective_at, "previewToken": preview["previewToken"], **options},
    )


def _tier(preview, key=MAIN_TIER):
    return next(
        item for item in preview["items"]
        if item["kind"] == "video" and (item["upstreamModel"], item["resolution"], item["containsVideoInput"]) == key
    )


def _count_prices(client):
    with client.app.state.db.connect() as connection:
        return connection.execute("SELECT COUNT(*) FROM video_prices").fetchone()[0]


def _import_audits(client):
    return [item for item in client.get(AUDIT).json()["items"] if item["action"] == "billing.price.import"]


def test_official_import_appends_all_changed_versions_once_and_preserves_frozen_bill(operator):
    client, csrf = operator
    prior_id = _price(client, MAIN_TIER, 7_000_000, 0)
    same_tier = (MAIN_MODEL, "480p", True)
    same_price = volcengine_prices.PUBLIC_PRICES[same_tier]
    same_id = _price(client, same_tier, same_price, _timestamp(EFFECTIVE))
    future_id = _price(client, MAIN_TIER, 65_000_000, _timestamp(FUTURE))
    project = _create_project(client, csrf, "import-fixture@example.com")
    key_id = _customer_key(client, project["email"])["key"]["id"]
    with client.app.state.db.connect() as connection:
        terms_id = billing.add_project_terms(
            connection, project_id=project["id"], effective_at=0, enabled=True, payable_bps=7500,
        )
        task = connection.execute("""
            INSERT INTO video_tasks (
                id, project_id, key_id, request_hash, model, upstream_model, status, result_json,
                requested_resolution, contains_video_input, output_tokens, created_at, settled_at
            ) VALUES (
                'vid_synthetic_import', ?, ?, 'fixture', 'doubao-seedance-2.5', ?, 'succeeded',
                '{"resolution":"720p"}', '720p', 0, 1000000, '2025-01-01 00:00:00', '2025-01-01 00:01:00'
            ) RETURNING *
        """, (project["id"], key_id, MAIN_MODEL)).fetchone()
        billing.record_task(connection, task)
        old_bill = statements.confirm_statement(connection, project["id"], "2025-01")
    assert old_bill["summary"]["payableAmount"] == "5.25"

    response = _preview(client)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["sourceUrl"] == volcengine_prices.SOURCE_URL
    assert preview["version"] == SNAPSHOT.version
    assert preview["verifiedOn"] == SNAPSHOT.verified_on
    effective_utc = _utc_iso(datetime.fromisoformat(EFFECTIVE))
    assert preview["effectiveAt"] == effective_utc
    assert preview["kind"] == "video" and preview["payableBps"] == 10_000
    assert preview["canApply"] and len(preview["items"]) == 28
    assert _tier(preview) == {
        "upstreamModel": MAIN_MODEL, "label": "doubao-seedance-2.5", "resolution": "720p",
        "containsVideoInput": False, "kind": "video", "unit": "million_tokens",
        "officialUnitPrice": "70.000000", "unitPrice": "70.000000", "previousUnitPrice": "7.000000",
        "status": "change", "nextEffectiveAt": _utc_iso(datetime.fromisoformat(FUTURE)),
    }
    assert _tier(preview, same_tier)["status"] == "unchanged"
    new_tier = _tier(preview, (MAIN_MODEL, "4k", True))
    assert new_tier["unitPrice"] == "19.000000"
    assert new_tier["previousUnitPrice"] is None and new_tier["status"] == "add"
    assert _count_prices(client) == 3 and _import_audits(client) == []

    imported = _apply(client, csrf, preview, effective_at=effective_utc)
    assert imported.status_code == 200, imported.text
    assert imported.json() == {"createdCount": 27, "skippedCount": 1}
    assert _apply(client, csrf, preview).json() == {"createdCount": 0, "skippedCount": 28}
    second_preview = _preview(client).json()
    assert second_preview["previewToken"] == preview["previewToken"]
    assert all(item["status"] == "unchanged" for item in second_preview["items"])
    assert _count_prices(client) == 30

    with client.app.state.db.connect() as connection:
        original_versions = connection.execute(
            "SELECT id, unit_price_micros_per_million, source FROM video_prices WHERE id IN (?, ?, ?) ORDER BY id",
            (prior_id, same_id, future_id),
        ).fetchall()
        assert [tuple(row) for row in original_versions] == [
            (prior_id, 7_000_000, "Synthetic prior price"), (same_id, same_price, "Synthetic prior price"),
            (future_id, 65_000_000, "Synthetic prior price"),
        ]
        charge = connection.execute("SELECT price_id, terms_id, amount_micros FROM video_charges").fetchone()
        assert tuple(charge) == (prior_id, terms_id, 5_250_000)
        assert statements.confirmed_statement(connection, project["id"], old_bill["id"]) == old_bill

    audits = _import_audits(client)
    assert len(audits) == 1
    assert audits[0]["targetType"] == "price_catalog"
    assert audits[0]["targetId"] == SNAPSHOT.version
    assert audits[0]["details"] == {
        "version": SNAPSHOT.version, "effectiveAt": effective_utc, "createdCount": 27,
        "kind": "video", "payableBps": 10_000,
    }


def test_same_time_different_price_cannot_be_overwritten(operator):
    client, csrf = operator
    _price(client, MAIN_TIER, 1_000_000, _timestamp(EFFECTIVE))

    preview = _preview(client).json()
    assert not preview["canApply"]
    assert _tier(preview)["status"] == "conflict"
    assert _tier(preview)["previousUnitPrice"] == "1.000000"
    response = _apply(client, csrf, preview)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "price_conflict"
    assert _count_prices(client) == 1 and _import_audits(client) == []


def test_preview_is_stale_after_a_new_future_price_is_scheduled(operator):
    client, csrf = operator
    preview = _preview(client).json()
    _price(client, MAIN_TIER, 65_000_000, _timestamp(FUTURE))
    response = _apply(client, csrf, preview)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "official_price_preview_stale"
    assert _preview(client).json()["previewToken"] != preview["previewToken"]
    assert _count_prices(client) == 1 and _import_audits(client) == []


@pytest.mark.parametrize(("failed_table", "scope"), [
    ("video_prices", {"kind": "all"}),
    ("general_model_prices", {"kind": "all"}),
    ("admin_audit", {"kind": "all"}),
    ("admin_audit", {"kind": "image", "upstreamModel": IMAGE_TIER[1]}),
])
def test_import_rolls_back_if_any_price_or_the_audit_fails(operator, failed_table, scope):
    client, csrf = operator
    trigger_sql = {
        "video_prices": """
            CREATE TRIGGER fail_import BEFORE INSERT ON video_prices
            WHEN NEW.resolution = '4k' BEGIN SELECT RAISE(ABORT, 'synthetic import failure'); END
        """,
        "general_model_prices": """
            CREATE TRIGGER fail_import BEFORE INSERT ON general_model_prices
            WHEN NEW.modality = 'image' BEGIN SELECT RAISE(ABORT, 'synthetic import failure'); END
        """,
        "admin_audit": """
            CREATE TRIGGER fail_import BEFORE INSERT ON admin_audit
            WHEN NEW.action = 'billing.price.import' BEGIN SELECT RAISE(ABORT, 'synthetic import failure'); END
        """,
    }
    preview = _preview(client, **scope).json()
    with client.app.state.db.connect() as connection:
        connection.execute(trigger_sql[failed_table])

    with pytest.raises(sqlite3.IntegrityError, match="synthetic import failure"):
        _apply(client, csrf, preview, **scope)
    assert _count_prices(client) == 0 and _import_audits(client) == []
    assert client.get(PRICE_LIST, params={"kind": "text"}).json()["total"] == 0
    assert client.get(PRICE_LIST, params={"kind": "image"}).json()["total"] == 0


def test_import_requires_admin_csrf_complete_catalog_and_verified_date(tmp_path, monkeypatch):
    with _client(tmp_path / "official-prices-auth.sqlite") as client:
        assert client.get(CATALOG).status_code == 401
        assert _preview(client).status_code == 401
        assert _apply(client, {}, {"previewToken": "0" * 64}).status_code == 401
        csrf = _login_admin(client)
        preview = _preview(client).json()
        assert _apply(client, {}, preview).status_code == 403
        assert _preview(client, _utc_iso(VERIFIED_START)).status_code == 200
        far_future = _preview(client, "9999-12-31T23:59:59Z")
        assert far_future.status_code == 200 and far_future.json()["effectiveAt"] == "9999-12-31T23:59:59Z"
        early = _preview(client, "2026-11-26T23:59:59+08:00")
        assert early.status_code == 422 and early.json()["detail"]["code"] == "official_price_effective_too_early"
        assert _preview(client, "2026-12-01T00:00:00").json()["detail"]["code"] == "invalid_effective_at"

        project = _create_project(client, csrf, "price-import-test@example.com")
        key = _customer_key(client, project["email"])
        incomplete = dict(volcengine_prices.PUBLIC_PRICES)
        del incomplete[MAIN_TIER]
        monkeypatch.setattr(volcengine_prices, "PUBLIC_PRICES", incomplete)
        for result in (_preview(client), _apply(client, csrf, preview)):
            assert result.status_code == 503 and result.json()["detail"]["code"] == "official_price_catalog_incomplete"
        assert _count_prices(client) == 0

        client.cookies.delete(admin_auth.SESSION_COOKIE)
        assert client.get("/api/customer/me").status_code == 200
        assert client.get(CATALOG, headers={"Authorization": f"Bearer {key['secret']}"}).status_code == 401
        assert _preview(client).status_code == 401
        assert _apply(client, csrf, preview).status_code == 401


def _general_tier(preview, key):
    return next(
        item for item in preview["items"] if (item["kind"], item["upstreamModel"], item.get("meter")) == key
    )


def test_glm_price_import_starts_at_beijing_midnight_and_preserves_previous_snapshot(operator):
    client, csrf = operator
    glm = {"kind": "text", "upstreamModel": "glm-5-4-261123"}
    before = "2026-12-03T23:59:59+08:00"
    start = "2026-12-03T16:00:00Z"
    previous = _preview(client, before, kind="all").json()
    assert (previous["version"], previous["verifiedOn"], len(previous["items"])) == ("2026-11-26", "2026-11-27", 41)
    assert glm["upstreamModel"] not in {item["upstreamModel"] for item in previous["items"]}
    for result in (_preview(client, before, **glm), _apply(client, csrf, previous, before, **glm)):
        assert result.status_code == 422 and result.json()["detail"]["code"] == "official_price_effective_too_early"
    assert _apply(client, csrf, previous, before, kind="all").json() == {"createdCount": 41, "skippedCount": 0}
    assert _apply(client, csrf, previous, before, kind="all").json() == {"createdCount": 0, "skippedCount": 41}
    current = _preview(client, start, kind="all").json()
    additions = [item for item in current["items"] if item["status"] == "add"]
    assert len(additions) == 3 and all(item["upstreamModel"] == glm["upstreamModel"] for item in additions)
    assert _apply(client, csrf, current, start, kind="all").json() == {"createdCount": 3, "skippedCount": 41}


def test_catalog_lists_every_tier_even_before_a_platform_price_is_configured(operator, monkeypatch):
    client, _ = operator

    class CatalogClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(EFFECTIVE).astimezone(tz)

    monkeypatch.setattr(admin_operations, "datetime", CatalogClock)
    result = client.get(CATALOG)
    assert result.status_code == 200, result.text
    items = result.json()["items"]
    assert len(items) == 44 and len({item["upstreamModel"] for item in items}) == 10
    assert all(item["label"] and item["unitPrice"] is None and item["nextEffectiveAt"] is None for item in items)
    video = {
        (item["upstreamModel"], item["resolution"], item["containsVideoInput"]): (item["officialUnitPrice"], item["unit"])
        for item in items if item["kind"] == "video"
    }
    general = {
        (item["kind"], item["upstreamModel"], item["meter"]): (item["officialUnitPrice"], item["unit"])
        for item in items if item["kind"] in ("text", "image") and item["meterLabel"]
    }
    assert video.keys() == volcengine_prices.PUBLIC_PRICES.keys()
    assert general.keys() == volcengine_prices.GENERAL_PRICES.keys()
    assert video[MAIN_TIER] == ("70.000000", "million_tokens")
    assert general[TEXT_TIER] == ("1.200000", "million_tokens")
    assert general[IMAGE_TIER] == ("0.050000", "image")

    upcoming = _utc_iso(datetime.fromisoformat(FUTURE))
    _price(client, MAIN_TIER, 1_000_000, 0)
    _price(client, MAIN_TIER, 2_400_000, _timestamp(EFFECTIVE))
    _price(client, MAIN_TIER, 3_000_000, _timestamp(upcoming))
    with client.app.state.db.connect() as connection:
        for (kind, model, meter), price, effective_at in [
            (TEXT_TIER, 0, _timestamp(EFFECTIVE)), (IMAGE_TIER, 500_000, _timestamp(upcoming)),
        ]:
            general_model_prices.add_price(
                connection, kind=kind, upstream_model=model, meter=meter,
                unit_price_micros=price, effective_at=effective_at, source="Synthetic catalog test",
            )
    catalog = client.get(CATALOG).json()
    current_video = _tier(catalog)
    scheduled_image = _general_tier(catalog, IMAGE_TIER)
    assert (current_video["unitPrice"], current_video["nextEffectiveAt"]) == ("2.400000", upcoming)
    assert (scheduled_image["unitPrice"], scheduled_image["nextEffectiveAt"]) == (None, upcoming)
    assert _general_tier(catalog, TEXT_TIER)["unitPrice"] == "0.000000"


@pytest.mark.parametrize(("kind", "model", "count"), [
    ("all", TEXT_TIER[1], 3), ("image", IMAGE_TIER[1], 4), ("video", MAIN_MODEL, 8),
])
def test_single_model_import_changes_only_selected_tiers_and_replays_once(operator, kind, model, count):
    client, csrf = operator
    options = {"kind": kind, "upstreamModel": model, "payableBps": 5_000}
    response = _preview(client, **options)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["upstreamModel"] == model and len(preview["items"]) == count
    assert {item["upstreamModel"] for item in preview["items"]} == {model}
    assert all(Decimal(item["unitPrice"]) * 2 == Decimal(item["officialUnitPrice"]) for item in preview["items"])
    assert _apply(client, {}, preview, **options).status_code == 403
    assert _apply(client, csrf, preview, kind=kind, payableBps=5_000).status_code == 409
    assert _apply(client, csrf, preview, **options).json() == {"createdCount": count, "skippedCount": 0}
    assert _apply(client, csrf, preview, **options).json() == {"createdCount": 0, "skippedCount": count}
    versions = [
        row for modality in ("text", "image", "video")
        for row in client.get(PRICE_LIST, params={"kind": modality}).json()["items"]
    ]
    assert len(versions) == count and all(row["upstreamModel"] == model for row in versions)
    assert sorted(row["unitPrice"] for row in versions) == sorted(item["unitPrice"] for item in preview["items"])
    audits = _import_audits(client)
    assert len(audits) == 1 and audits[0]["details"]["upstreamModel"] == model


def test_single_model_selection_must_match_the_modality_and_preview_token(operator):
    client, csrf = operator
    scope = {"kind": "text", "upstreamModel": TEXT_TIER[1]}
    preview = _preview(client, **scope).json()
    for invalid in (
        {"kind": "all", "upstreamModel": "unknown-model"}, {"kind": "image", "upstreamModel": TEXT_TIER[1]},
    ):
        for response in (_preview(client, **invalid), _apply(client, csrf, preview, **invalid)):
            assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid_price_model"
    changed = _apply(client, csrf, preview, kind="text", upstreamModel="doubao-seed-2-1-lite-260915")
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "official_price_preview_stale"
    assert client.get(PRICE_LIST, params={"kind": "text"}).json()["total"] == 0 and _import_audits(client) == []


def test_whole_catalog_preview_applies_platform_rate_without_mixing_units(operator):
    client, csrf = operator
    options = {"kind": "all", "payableBps": 12_500}
    preview = _preview(client, **options).json()
    assert preview["kind"] == "all" and preview["payableBps"] == 12_500
    assert len(preview["items"]) == 44
    assert _tier(preview)["unitPrice"] == "87.500000"
    text = _general_tier(preview, TEXT_TIER)
    assert (text["officialUnitPrice"], text["unitPrice"], text["unit"]) == ("1.200000", "1.500000", "million_tokens")
    image = _general_tier(preview, IMAGE_TIER)
    assert (image["officialUnitPrice"], image["unitPrice"], image["unit"]) == ("0.050000", "0.062500", "image")
    assert "containsVideoInput" not in image and image["meterLabel"]

    for wrong_scope in ({"kind": "text", "payableBps": 12_500}, {"kind": "all", "payableBps": 9_000}):
        mismatch = _apply(client, csrf, preview, **wrong_scope)
        assert mismatch.status_code == 409 and mismatch.json()["detail"]["code"] == "official_price_preview_stale"
    applied = _apply(client, csrf, preview, **options)
    assert applied.status_code == 200, applied.text
    assert applied.json() == {"createdCount": 44, "skippedCount": 0}
    assert _apply(client, csrf, preview, **options).json() == {"createdCount": 0, "skippedCount": 44}
    text_prices = client.get(PRICE_LIST, params={"kind": "text"}).json()
    assert text_prices["total"] == 9
    assert {item["source"] for item in text_prices["items"]} == {
        f"火山方舟官网在线推理刊例价（{SNAPSHOT.version}）（平台基础价比例 125%）",
    }
    assert client.get(PRICE_LIST, params={"kind": "image"}).json()["total"] == 7
    assert client.get(PRICE_LIST).json()["total"] == 28
    assert [item["details"] for item in _import_audits(client)] == [{
        "version": SNAPSHOT.version, "effectiveAt": preview["effectiveAt"], "createdCount": 44,
        "kind": "all", "payableBps": 12_500,
    }]

    project = _create_project(client, csrf, "platform-rate-fixture@example.com")
    key_id = _customer_key(client, project["email"])["key"]["id"]
    with client.app.state.db.connect() as connection:
        billing.add_project_terms(connection, project_id=project["id"], effective_at=0, enabled=True, payable_bps=8000)
        task = connection.execute("""
            INSERT INTO video_tasks (
                id, project_id, key_id, request_hash, model, upstream_model, status, result_json,
                requested_resolution, contains_video_input, output_tokens, created_at, settled_at
            ) VALUES (
                'vid_synthetic_platform', ?, ?, 'fixture', 'doubao-seedance-2.5', ?, 'succeeded',
                '{"resolution":"720p"}', '720p', 0, 1000000, ?, ?
            ) RETURNING *
        """, (project["id"], key_id, MAIN_MODEL, preview["effectiveAt"], preview["effectiveAt"])).fetchone()
        billing.record_task(connection, task)
        charge = connection.execute("""
            SELECT unit_price_micros_per_million, amount_micros FROM video_charges WHERE task_id = ?
        """, (task["id"],)).fetchone()
        assert tuple(charge) == (87_500_000, 70_000_000)


def test_general_manual_price_supports_exact_model_meter_and_is_audited_once(operator):
    client, csrf = operator
    kind, model, meter = IMAGE_TIER
    parameters = {
        "kind": kind, "upstreamModel": model, "meter": meter, "effectiveAt": EFFECTIVE,
        "unitPrice": "0.012345", "source": "Synthetic negotiated price",
    }
    path = f"{PRICE_LIST}/general"
    assert client.post(path, json=parameters).status_code == 403
    invalid = client.post(path, headers=csrf, json={**parameters, "meter": "output_tokens"})
    assert invalid.status_code == 422 and invalid.json()["detail"]["code"] == "invalid_price_model"
    response = client.post(path, headers=csrf, json=parameters)
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["unitPrice"] == "0.012345" and created["unit"] == "image"
    assert created["kind"] == kind and created["meter"] == meter and created["meterLabel"]
    assert client.post(path, headers=csrf, json=parameters).json() == created
    conflicting = client.post(path, headers=csrf, json={**parameters, "unitPrice": "0.010000"})
    assert conflicting.status_code == 409 and conflicting.json()["detail"]["code"] == "price_conflict"
    listed = client.get(PRICE_LIST, params={"kind": "image", "pageSize": 1}).json()
    assert listed["items"] == [created] and listed["total"] == 1 and listed["pageSize"] == 1
    assert len(listed["models"]) == 2 and listed["models"][0]["tiers"][0]["unit"] == "image"
    assert client.get(PRICE_LIST, params={"kind": "text"}).json()["items"] == []
    audits = [item for item in client.get(AUDIT).json()["items"] if item["action"] == "billing.price.create"]
    assert [item["details"] for item in audits] == [{
        field: created[field] for field in ("kind", "upstreamModel", "meter", "unit", "effectiveAt", "unitPrice")
    }]

    preview = _preview(client, kind="all").json()
    assert _general_tier(preview, IMAGE_TIER)["status"] == "conflict" and not preview["canApply"]
    assert _apply(client, csrf, preview, kind="all").json()["detail"]["code"] == "price_conflict"
    assert _count_prices(client) == 0


def test_platform_ratio_rounds_half_up_and_fails_closed_for_missing_catalog_meters(operator, monkeypatch):
    client, csrf = operator
    original = volcengine_prices.GENERAL_PRICES
    tier = original[IMAGE_TIER]
    monkeypatch.setattr(volcengine_prices, "GENERAL_PRICES", {**original, IMAGE_TIER: tier._replace(price_micros=1)})
    tiny = _preview(client, kind="image", payableBps=5_000).json()
    assert _general_tier(tiny, IMAGE_TIER)["unitPrice"] == "0.000001"
    zero = _preview(client, kind="image", payableBps=0).json()
    assert _general_tier(zero, IMAGE_TIER)["unitPrice"] == "0.000000"
    invalid = _preview(client, kind="all", payableBps=100_001)
    assert invalid.status_code == 422
    monkeypatch.setattr(
        volcengine_prices, "GENERAL_PRICES", {**original, IMAGE_TIER: tier._replace(price_micros=billing.MAX_UNIT_PRICE)},
    )
    oversized = _preview(client, kind="image", payableBps=20_000)
    assert oversized.status_code == 422 and oversized.json()["detail"]["code"] == "official_price_out_of_range"

    incomplete = dict(original)
    del incomplete[IMAGE_TIER]
    monkeypatch.setattr(volcengine_prices, "GENERAL_PRICES", incomplete)
    response = _preview(client, kind="all")
    assert response.status_code == 503 and response.json()["detail"]["code"] == "official_price_catalog_incomplete"
    assert _preview(client).status_code == 200
    assert _preview(client, kind="text").status_code == 200
    assert _count_prices(client) == 0 and _import_audits(client) == []
