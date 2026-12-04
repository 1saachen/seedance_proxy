from decimal import Decimal

from app import billing, general_model_prices, general_models, model_access
from app.model_api import SEEDANCE_MODELS
from test_accounts import _client, _register


URL = "/api/customer/price-estimate"
PRICES = "/api/customer/prices"
TEXT = {"modality": "text", "model": "doubao-seed-2.1-lite", "inputTokens": 200, "outputTokens": 100}
IMAGE = {"modality": "image", "model": "doubao-seedream-5.0-pro", "inputImages": 2, "size": "1024x1024"}
VIDEO = {"modality": "video", "model": "doubao-seedance-2.5", "resolution": "720p", "duration": 5,
         "ratio": "16:9", "hasVideoInput": False}


def _session(client, name):
    response = _register(client, f"{name}@example.test")
    assert response.status_code == 201, response.text
    body = response.json()
    return body["customer"]["projectId"], {"X-CSRF-Token": body["csrfToken"]}


def _estimate(client, payload, headers):
    response = client.post(URL, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def _price(connection, kind, model, meter, price, effective_at=1):
    registry = general_models.TEXT_MODELS if kind == "text" else general_models.IMAGE_MODELS
    general_model_prices.add_price(
        connection, kind=kind, upstream_model=registry[model], meter=meter,
        unit_price_micros=price, effective_at=effective_at, source="Synthetic platform rate",
    )


def _catalog(client, **kwargs):
    response = client.get(PRICES, **kwargs)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    data = response.json()
    return data["payableBps"], {model["id"]: model for model in data["models"]}


def test_price_list_shows_effective_unit_rates_and_only_the_customer_project_terms(tmp_path):
    with _client(tmp_path / "catalog.sqlite") as client:
        assert client.get(PRICES).status_code == 401
        first, csrf = _session(client, "buyer")
        model_id = TEXT["model"]
        with client.app.state.db.connect() as connection:
            _price(connection, "text", model_id, "input_tokens", 100_001)
            _price(connection, "text", model_id, "input_tokens", 900_000, effective_at=9_000_000_000)
            _price(connection, "text", model_id, "output_tokens", 0)
            billing.add_project_terms(connection, project_id=first, enabled=True, payable_bps=3333, effective_at=1)
            billing.add_project_terms(connection, project_id=first, enabled=False, payable_bps=0, effective_at=9_000_000_000)
        payable, models = _catalog(client)
        assert payable == 3333
        assert set(models) == general_models.TEXT_MODELS.keys() | general_models.IMAGE_MODELS.keys()
        assert models[model_id]["unit"] == "million_tokens" and models[IMAGE["model"]]["unit"] == "image"
        assert sum(len(model["tiers"]) for model in models.values()) == 16
        tiers = {tier["meter"]: tier for tier in models[model_id]["tiers"]}
        assert tiers["input_tokens"]["platformUnitPrice"] == "0.100001"
        assert tiers["input_tokens"]["projectUnitPrice"] == "0.0333303333"
        assert tiers["cached_input_tokens"]["platformUnitPrice"] is None
        assert tiers["cached_input_tokens"]["projectUnitPrice"] is None
        assert Decimal(tiers["cached_input_tokens"]["officialUnitPrice"]) > 0
        assert Decimal(tiers["output_tokens"]["projectUnitPrice"]) == 0
        estimate = _estimate(client, {**TEXT, "inputTokens": 1_000_000, "outputTokens": 1}, csrf)
        assert estimate["minMicros"] == estimate["maxMicros"] == 33_330
        assert _catalog(client) == (payable, models)

        second, _ = _session(client, "other-buyer")
        unbilled, reference = _catalog(client, params={"projectId": first})
        assert unbilled is None
        assert all(tier["projectUnitPrice"] is None for model in reference.values() for tier in model["tiers"])
        assert reference[model_id]["tiers"][0]["platformUnitPrice"] == "0.100001"
        with client.app.state.db.connect() as connection:
            billing.add_project_terms(connection, project_id=second, enabled=True, payable_bps=0, effective_at=1)
        free, other = _catalog(client)
        assert free == 0 and Decimal(other[model_id]["tiers"][0]["projectUnitPrice"]) == 0
        assert other[model_id]["tiers"][1]["projectUnitPrice"] is None
        with client.app.state.db.connect() as connection:
            billing.add_project_terms(connection, project_id=second, enabled=False, payable_bps=5000, effective_at=2)
            for table in ("business_keys", "general_model_calls", "video_tasks"):
                assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        assert _catalog(client) == (unbilled, reference)


def test_price_list_rechecks_video_access_and_returns_only_customer_facing_dimensions(tmp_path):
    with _client(tmp_path / "catalog-access.sqlite") as client:
        project, csrf = _session(client, "producer")
        assert "seedance" not in client.get(PRICES, params={"includeVideo": True}).text.lower()
        model_id = VIDEO["model"]
        with client.app.state.db.connect() as connection:
            model_access.set_seedance_access(connection, project, True)
            billing.add_project_terms(connection, project_id=project, enabled=True, payable_bps=8000, effective_at=1)
            billing.add_price(
                connection, upstream_model=SEEDANCE_MODELS[model_id].upstream_id, resolution="720p",
                contains_video_input=True, unit_price_micros_per_million=10_000_000,
                effective_at=1, source="Private contract note",
            )
        _, models = _catalog(client)
        assert {alias for alias, model in models.items() if model["kind"] == "video"} == set(SEEDANCE_MODELS)
        assert sum(len(model["tiers"]) for model in models.values()) == 44
        assert models[model_id]["unit"] == "million_tokens"
        rates = {(tier["resolution"], tier["containsVideoInput"]): tier for tier in models[model_id]["tiers"]}
        assert Decimal(rates["720p", True]["projectUnitPrice"]) == 8
        assert rates["720p", False]["projectUnitPrice"] is None
        response = client.get(PRICES)
        for private_value in (SEEDANCE_MODELS[model_id].upstream_id, "Private contract note", "nextEffectiveAt"):
            assert private_value not in response.text
        with client.app.state.db.connect() as connection:
            model_access.set_seedance_access(connection, project, False)
        assert "seedance" not in client.get(PRICES).text.lower()
        key = client.post("/api/customer/keys", json={"name": "reader"}, headers=csrf).json()["secret"]
        client.cookies.clear()
        assert client.get(PRICES, headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_estimates_use_session_project_and_effective_discount_without_generating(tmp_path):
    with _client(tmp_path / "estimates.sqlite") as client:
        assert client.post(URL, json=TEXT).status_code == 401
        first, csrf = _session(client, "first")
        assert client.post(URL, json=TEXT).status_code == 403
        assert client.post(URL, json={**TEXT, "projectId": "other"}, headers=csrf).status_code == 422
        unbilled = _estimate(client, TEXT, csrf)
        assert (unbilled["status"], unbilled["minMicros"], unbilled["maxMicros"]) == ("unbilled", None, None)
        assert client.post(URL, json=VIDEO, headers=csrf).status_code == 403
        with client.app.state.db.connect() as connection:
            billing.add_project_terms(connection, project_id=first, enabled=True, payable_bps=5000, effective_at=1)
            _price(connection, "text", TEXT["model"], "input_tokens", 1_500_000)
        missing = _estimate(client, TEXT, csrf)
        assert (missing["status"], missing["minMicros"], missing["maxMicros"]) == ("unavailable", None, None)
        with client.app.state.db.connect() as connection:
            _price(connection, "text", TEXT["model"], "output_tokens", 4_000_000)
            _price(connection, "text", TEXT["model"], "output_tokens", 90_000_000, 9_000_000_000)
            billing.add_project_terms(connection, project_id=first, enabled=False, payable_bps=0, effective_at=9_000_000_000)
        for _ in range(2):
            estimate = _estimate(client, TEXT, csrf)
            assert (estimate["status"], estimate["minMicros"], estimate["maxMicros"], estimate["currency"]) == (
                "estimated", 350, 350, "CNY",
            )
        other, other_csrf = _session(client, "second")
        assert _estimate(client, TEXT, other_csrf)["status"] == "unbilled"
        with client.app.state.db.connect() as connection:
            billing.add_project_terms(connection, project_id=other, enabled=True, payable_bps=10_000, effective_at=1)
            for table in ("business_keys", "general_model_calls", "video_tasks", "general_model_charges",
                          "video_charges", "project_spend_reservations"):
                assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
        assert _estimate(client, TEXT, other_csrf)["maxMicros"] == 700


def test_image_estimate_respects_included_reference_output_tiers_and_dimensions(tmp_path):
    with _client(tmp_path / "images.sqlite") as client:
        project, csrf = _session(client, "artist")
        with client.app.state.db.connect() as connection:
            billing.add_project_terms(connection, project_id=project, enabled=True, payable_bps=8000, effective_at=1)
            _price(connection, "image", IMAGE["model"], "additional_input_image", 50_000)
            _price(connection, "image", IMAGE["model"], "output_image_up_to_2_61m", 230_000)
            _price(connection, "image", IMAGE["model"], "output_image_over_2_61m", 410_000)
        assert _estimate(client, IMAGE, csrf)["maxMicros"] == 224_000
        assert _estimate(client, {**IMAGE, "size": "1.5K", "inputImages": 1}, csrf)["minMicros"] == 184_000
        assert _estimate(client, {**IMAGE, "size": "2K"}, csrf)["maxMicros"] == 368_000
        assert _estimate(client, {**IMAGE, "size": None}, csrf)["maxMicros"] == 368_000
        assert client.post(URL, json={**IMAGE, "size": "3200x2000"}, headers=csrf).status_code == 422
        assert client.post(URL, json={**IMAGE, "inputImages": -1}, headers=csrf).status_code == 422


def test_video_quotes_follow_privileges_geometry_duration_and_platform_rates(tmp_path):
    with _client(tmp_path / "video.sqlite") as client:
        project, csrf = _session(client, "director")
        assert client.post(URL, json=VIDEO, headers=csrf).status_code == 403
        with client.app.state.db.connect() as connection:
            model_access.set_seedance_access(connection, project, True)
            billing.add_project_terms(connection, project_id=project, enabled=True, payable_bps=7500, effective_at=1)
            for has_video, unit_price in ((False, 20_000_000), (True, 10_000_000)):
                billing.add_price(
                    connection, upstream_model=SEEDANCE_MODELS[VIDEO["model"]].upstream_id, resolution="720p",
                    contains_video_input=has_video, unit_price_micros_per_million=unit_price,
                    effective_at=1, source="Synthetic video rate",
                )
            for alias in (VIDEO["model"], "doubao-seedance-2.0"):
                billing.add_price(
                    connection, upstream_model=SEEDANCE_MODELS[alias].upstream_id, resolution="480p",
                    contains_video_input=False, unit_price_micros_per_million=20_000_000,
                    effective_at=1, source="Synthetic video rate",
                )
        exact = _estimate(client, VIDEO, csrf)
        assert exact["minMicros"] == exact["maxMicros"] == 1_620_000
        wide = {**VIDEO, "resolution": "480p", "ratio": "9:16"}
        assert _estimate(client, wide, csrf)["maxMicros"] == 720_570
        assert _estimate(client, {**wide, "model": "doubao-seedance-2.0"}, csrf)["maxMicros"] == 753_300
        automatic = _estimate(client, {**VIDEO, "ratio": "adaptive"}, csrf)
        assert automatic["minMicros"] == exact["minMicros"] < automatic["maxMicros"]
        assert _estimate(client, {**VIDEO, "ratio": None}, csrf) == automatic
        assert _estimate(client, {**VIDEO, "duration": -1}, csrf)["maxMicros"] == 9_720_000
        reference = {**VIDEO, "hasVideoInput": True, "taskType": "reference"}
        ref = _estimate(client, reference, csrf)
        assert ref["minMicros"] is None and ref["maxMicros"] == 5_832_000
        for change in ({"taskType": "edit", "ratio": "adaptive", "duration": -1},
                       {"taskType": "extend", "ratio": None}, {"taskType": None}, {"inheritsGeometry": True}):
            unknown = _estimate(client, {**reference, **change}, csrf)
            assert (unknown["status"], unknown["minMicros"], unknown["maxMicros"]) == ("unavailable", None, None)
        assert _estimate(client, {**VIDEO, "resolution": "1080p"}, csrf)["status"] == "unavailable"
        assert client.post(URL, json={**VIDEO, "duration": 40}, headers=csrf).status_code == 422
        with client.app.state.db.connect() as connection:
            model_access.set_seedance_access(connection, project, False)
        assert client.post(URL, json=VIDEO, headers=csrf).status_code == 403
