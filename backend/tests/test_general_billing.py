import json

import pytest

from app import accounts, billing, general_billing, general_model_prices, general_models, model_api, volcengine_prices
from app.db import Database


TEXT = "doubao-seed-2.1-lite"
IMAGE_55 = "doubao-seedream-5.5"
IMAGE_50 = "doubao-seedream-5.0-pro"
START = 1_795_737_600


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "general-billing.sqlite")
    with db.connect() as connection:
        accounts.initialize(connection)
        model_api.initialize(connection)
        general_models.initialize(connection)
        connection.commit()
        billing.initialize(connection)
        general_model_prices.initialize(connection)
        general_billing.initialize(connection)
        for owner in ("billing", "disabled"):
            connection.execute("INSERT INTO projects VALUES (?, '2026-11-01T00:00:00Z')", (owner,))
            connection.execute("""
                INSERT INTO business_keys (id, project_id, name, prefix, secret_hash, created_at)
                VALUES (?, ?, 'Fixture', 'fixture', ?, '2026-11-01T00:00:00Z')
            """, (f"key-{owner}", owner, f"fixture-hash-{owner}"))
    return db


def _terms(connection, payable=10_000, *, owner="billing", effective_at=START, enabled=True):
    return billing.add_project_terms(
        connection, project_id=owner, payable_bps=payable, effective_at=effective_at, enabled=enabled,
    )


def _price(connection, alias, meter, micros, *, effective_at=START):
    kind, model = _kind_model(alias)
    return general_model_prices.add_price(
        connection, kind=kind, upstream_model=model, meter=meter, effective_at=effective_at,
        unit_price_micros=micros, source="Synthetic platform rate",
    )


def _kind_model(alias):
    if alias in general_models.TEXT_MODELS:
        return "text", general_models.TEXT_MODELS[alias]
    return "image", general_models.IMAGE_MODELS[alias]


def _call(
    connection, request_id, alias=TEXT, *, owner="billing", status="succeeded", created_at=START, settled_at=START + 2,
    prompt=None, cached=None, output=None, inputs=None, generated=None, sizes=None,
):
    modality, upstream_model = _kind_model(alias)
    return connection.execute("""
        INSERT INTO general_model_calls (
            id, project_id, key_id, modality, model, upstream_model, status, created_at, settled_at,
            prompt_tokens, cached_prompt_tokens, completion_tokens, input_images, generated_images, image_sizes_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *
    """, (
        request_id, owner, f"key-{owner}", modality, alias, upstream_model, status, created_at, settled_at,
        prompt, cached, output, inputs, generated, json.dumps(sizes) if sizes is not None else None,
    )).fetchone()


def _charge(connection, request_id):
    return connection.execute("SELECT * FROM general_model_charges WHERE request_id = ?", (request_id,)).fetchone()


def test_text_uses_effective_rates_and_terms_and_rounds_the_exact_totals(database):
    with database.connect() as connection:
        older_terms = _terms(connection, 6_000, effective_at=START - 1)
        terms = _terms(connection, 5_000)
        _price(connection, TEXT, "input_tokens", 10_000_000, effective_at=START - 1)
        base = _price(connection, TEXT, "input_tokens", 100_000)
        cache = _price(connection, TEXT, "cached_input_tokens", 200_000)
        out = _price(connection, TEXT, "output_tokens", 200_000)
        _price(connection, TEXT, "input_tokens", 11_000_000, effective_at=START + 1)
        assert older_terms != terms
        call = _call(connection, "chatcmpl-price", prompt=3, cached=1, output=1)
        general_billing.record_call(connection, call)

        charge = _charge(connection, call["id"])
        assert (charge["status"], charge["terms_id"], charge["payable_bps"]) == ("priced", terms, 5_000)
        # Each meter contributes 0.2 micros. Round 0.6 and 0.3 independently.
        assert (charge["list_amount_micros"], charge["amount_micros"]) == (1, 0)
        components = json.loads(charge["components_json"])
        assert [(c["meter"], c["quantity"], c["priceVersion"], c["unitPrice"]) for c in components] == [
            ("input_tokens", 2, base, "0.100000"),
            ("cached_input_tokens", 1, cache, "0.200000"),
            ("output_tokens", 1, out, "0.200000"),
        ]
        assert all(c["unit"] == "million_tokens" and c["meterLabel"] for c in components)
        assert general_billing.reconcile_batch(connection) == (0, 0)

    with database.connect() as connection:
        general_billing.initialize(connection)
        assert _charge(connection, "chatcmpl-price")["amount_micros"] == 0
        assert not connection.execute("PRAGMA foreign_key_check").fetchall()


def test_pending_keeps_known_prices_and_terms_until_usage_is_complete(database):
    with database.connect() as connection:
        terms = _terms(connection, 8_000, effective_at=START - 2)
        initially_known = _price(connection, TEXT, "output_tokens", 2_000_000, effective_at=START - 2)
        call = _call(connection, "chatcmpl-late", prompt=4, output=8)
        general_billing.record_call(connection, call)
        pending = _charge(connection, call["id"])
        assert (pending["status"], pending["pending_reason"], pending["amount_micros"]) == ("pending", "missing_usage", None)
        assert json.loads(pending["components_json"])[0]["priceVersion"] == initially_known

        _terms(connection, 1_000, effective_at=START - 1)
        _price(connection, TEXT, "output_tokens", 90_000_000, effective_at=START - 1)
        connection.execute("UPDATE general_model_calls SET cached_prompt_tokens = 3 WHERE id = ?", (call["id"],))
        assert general_billing.reconcile_batch(connection, include_pending=False) == (0, 0)
        cursor, count = general_billing.reconcile_batch(connection, limit=1)
        assert count == 1 and cursor > 0
        assert _charge(connection, call["id"])["pending_reason"] == "missing_price"
        assert general_billing.reconcile_batch(connection, after_rowid=cursor) == (cursor, 0)

        _price(connection, TEXT, "input_tokens", 0)
        _price(connection, TEXT, "cached_input_tokens", 1_000_000)
        assert general_billing.reconcile_batch(connection) == (cursor, 1)
        finalized = dict(_charge(connection, call["id"]))
        assert (finalized["terms_id"], finalized["list_amount_micros"], finalized["amount_micros"]) == (terms, 19, 15)
        assert {c["meter"]: c["unitPrice"] for c in json.loads(finalized["components_json"])} == {
            "input_tokens": "0.000000", "cached_input_tokens": "1.000000", "output_tokens": "2.000000",
        }
        general_billing.record_call(connection, call)
        assert dict(_charge(connection, call["id"])) == finalized


def test_image_charges_use_provider_sizes_and_first_free_reference(database):
    with database.connect() as connection:
        _terms(connection)
        for alias in (IMAGE_55, IMAGE_50):
            kind, model = _kind_model(alias)
            for (tier_kind, tier_model, meter), tier in volcengine_prices.GENERAL_PRICES.items():
                if (tier_kind, tier_model) == (kind, model):
                    _price(connection, alias, meter, tier.price_micros)
        small, medium, large = "1000x2610", "1000x4630", "1000x4631"
        for request_id, alias, inputs, sizes, expected_micros in (
            ("img-55", IMAGE_55, 2, [small, medium, large], 980_000),
            ("img-50-first-free", IMAGE_50, 1, ["1000x2611"], 600_000),
            ("img-50-extra", IMAGE_50, 2, [small], 320_000),
        ):
            call = _call(connection, request_id, alias, inputs=inputs, generated=len(sizes), sizes=sizes)
            general_billing.record_call(connection, call)
            charge = _charge(connection, request_id)
            assert (charge["status"], charge["list_amount_micros"], charge["amount_micros"]) == (
                "priced", expected_micros, expected_micros,
            )
            assert all(c["unit"] == "image" for c in json.loads(charge["components_json"]))
        missing = _call(connection, "img-mismatch", IMAGE_55, inputs=0, generated=2, sizes=[small])
        general_billing.record_call(connection, missing)
        pending = _charge(connection, missing["id"])
        assert (pending["status"], pending["pending_reason"], pending["amount_micros"]) == (
            "pending", "missing_pricing_dimensions", None,
        )


def test_disabled_and_non_success_are_never_charged(database):
    with database.connect() as connection:
        _terms(connection, owner="disabled", enabled=False)
        _terms(connection)
        _price(connection, TEXT, "output_tokens", 1_000_000)
        _call(connection, "chat-disabled", owner="disabled", prompt=0, output=100)
        _call(connection, "chat-failed", status="failed", prompt=0, output=100)
        _call(connection, "chat-uncertain", status="uncertain", prompt=0, output=100)
        _call(connection, "chat-running", status="in_progress", prompt=0, output=100)
        _call(connection, "chat-no-time", prompt=0, output=100, settled_at=None)
        _call(connection, "chat-zero", prompt=0, output=0)
        assert general_billing.reconcile_batch(connection)[1] == 3
        assert [
            tuple(row) for row in connection.execute("""
                SELECT request_id, status, pending_reason, amount_micros
                FROM general_model_charges ORDER BY request_id
            """)
        ] == [
            ("chat-disabled", "unbilled", None, None),
            ("chat-no-time", "pending", "missing_settlement", None),
            ("chat-zero", "priced", None, 0),
        ]
