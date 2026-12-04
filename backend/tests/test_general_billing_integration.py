import csv
from datetime import UTC, datetime
from hashlib import sha256
from io import StringIO
import json
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from app import admin_operations, billing_cli, customer_price_estimates, general_billing, general_models, statements
from app.config import Settings
from app.main import create_app
from test_admin_operations import _create_project, _customer_key, _login_admin
from test_general_models import ARK_KEY, _app


class BillingClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 2, tzinfo=UTC).astimezone(tz)


def test_glm_chat_routes_with_the_project_key_and_settles_the_verified_token_tiers(tmp_path, monkeypatch):
    calls = []
    model = "glm-5.4"
    upstream = "glm-5-4-261123"

    def ark(request):
        assert request.url == httpx.URL("https://ark.cn-beijing.volces.com/api/v3/chat/completions")
        assert request.headers["Authorization"] == "Bearer " + ARK_KEY
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "synthetic-glm-call", "model": upstream,
            "choices": [{"message": {"role": "assistant", "reasoning_content": "分析", "content": "答复"}}],
            "usage": {"prompt_tokens": 200, "prompt_tokens_details": {"cached_tokens": 20},
                      "completion_tokens": 50, "total_tokens": 250},
        })

    clock = SimpleNamespace(time=lambda: datetime(2026, 12, 4, 4, tzinfo=UTC).timestamp())
    monkeypatch.setattr(general_models, "time", clock)
    monkeypatch.setattr(customer_price_estimates, "time", clock)
    with TestClient(_app(tmp_path / "glm.sqlite", ark)) as client:
        admin = _login_admin(client)
        customer = _create_project(client, admin, "glm@example.test")
        business = {"Authorization": "Bearer " + _customer_key(client, customer["email"])["secret"]}
        project = "/api/admin/projects/" + customer["id"]
        models = client.get("/v1/models", headers=business).json()["data"]
        assert {"id": model, "object": "model", "owned_by": "volcengine", "type": "text"} in models
        assert all(item["id"] != upstream for item in models)

        prices = "/api/admin/prices/volcengine"
        effective = "2026-12-04T00:00:00+08:00"
        selection = {"kind": "text", "upstreamModel": upstream, "effectiveAt": effective}
        preview = client.get(prices + "/preview", params=selection).json()
        assert client.post(prices + "/apply", headers=admin, json={
            **selection, "previewToken": preview["previewToken"],
        }).json() == {"createdCount": 3, "skippedCount": 0}
        assert client.post(project + "/billing-terms", headers=admin, json={
            "enabled": True, "payableBps": 8000, "effectiveAt": effective,
        }).status_code == 200
        assert client.patch(project + "/spend-controls", headers=admin, json={"monthlyBudget": "9"}).status_code == 200

        chat = "/v1/chat/completions"
        payload = {"model": model, "messages": [{"role": "user", "content": "你好"}]}
        assert client.post(chat, headers=business, json={**payload, "thinking": {"type": "disabled"}}).status_code == 422
        assert client.post(chat, headers=business, json={**payload, "model": upstream}).status_code == 422
        limited = client.post(chat, headers=business, json={**payload, "max_tokens": 100})
        assert limited.status_code == 429 and limited.json()["detail"]["code"] == "project_budget_exceeded"
        assert not calls

        session = client.get("/api/customer/me").json()
        csrf = {"X-CSRF-Token": session["csrfToken"]}
        quote = client.post("/api/customer/price-estimate", headers=csrf, json={
            "modality": "text", "model": model, "inputTokens": 200, "outputTokens": 50,
        }).json()
        assert (quote["minMicros"], quote["maxMicros"]) == (2400, 2400)
        result = client.post(chat, headers=business, json={**payload, "max_completion_tokens": 100})
        assert result.status_code == 200, result.text
        assert calls == [{
            **payload, "model": upstream, "stream": False, "max_completion_tokens": 100,
            "safety_identifier": sha256(session["customer"]["id"].encode()).hexdigest(),
        }]
        body = result.json()
        assert body["model"] == model and body["choices"][0]["message"]["content"] == "答复"
        assert body["usage"] == {"prompt_tokens": 200, "completion_tokens": 50, "total_tokens": 250}
        charge = client.get(f"/api/customer/usage/calls/{body['id']}/charge").json()
        # 180 uncached × 8 + 20 cached × 2 + 50 output × 28 = 2880 micros before the project discount.
        assert charge == {"id": body["id"], "status": "priced", "amount": "0.002304"}
        statement = client.get(project + "/statements/2026-12").json()
        assert statement["summary"]["usageCalls"] == 1 and statement["summary"]["amount"] == charge["amount"]


def test_platform_prices_flow_from_llm_and_image_calls_into_frozen_bill(tmp_path, monkeypatch):
    database = tmp_path / "model-billing.sqlite"
    calls = []

    def ark(request):
        calls.append(request.url.path)
        if request.url.path == general_models.CHAT_PATH:
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": "Synthetic reply"}}],
                "usage": {
                    "prompt_tokens": 200, "completion_tokens": 50,
                    "prompt_tokens_details": {"cached_tokens": 20},
                },
            })
        assert request.url.path == general_models.IMAGE_PATH
        return httpx.Response(200, json={
            "data": [{"url": "https://example.com/generated.png", "size": "1024x1024"}],
            "usage": {"generated_images": 1},
        })

    monkeypatch.setattr(admin_operations, "datetime", BillingClock)
    monkeypatch.setattr(statements, "datetime", BillingClock)
    call_at = datetime(2026, 11, 28, 4, 1, tzinfo=UTC).timestamp()
    monkeypatch.setattr(general_models, "time", SimpleNamespace(time=lambda: call_at))
    app = create_app(Settings(
        database_path=database, cookie_secure=False, ark_api_key="synthetic-provider-key",
        video_poll_seconds=0, video_callback_poll_seconds=0, upload_cleanup_seconds=0,
    ), ark_transport=httpx.MockTransport(ark))

    with TestClient(app) as client:
        csrf = _login_admin(client)
        customer = _create_project(client, csrf, "model-billing@example.test")
        key = _customer_key(client, customer["email"])
        business = {"Authorization": "Bearer " + key["secret"]}
        project = "/api/admin/projects/" + customer["id"]
        prices = "/api/admin/prices/volcengine"
        platform = {"kind": "all", "payableBps": 5000, "effectiveAt": "2026-11-28T00:00:00+08:00"}
        preview = client.get(prices + "/preview", params=platform)
        assert preview.status_code == 200, preview.text
        assert len(preview.json()["items"]) == 41
        applied = client.post(prices + "/apply", headers=csrf, json={
            **platform, "previewToken": preview.json()["previewToken"],
        })
        assert applied.status_code == 200, applied.text
        image_price = {
            "kind": "image", "upstreamModel": general_models.IMAGE_MODELS["doubao-seedream-5.5"],
            "payableBps": 10_000, "effectiveAt": "2026-11-28T12:00:00+08:00",
        }
        image_preview = client.get(prices + "/preview", params=image_price)
        assert image_preview.status_code == 200, image_preview.text
        repriced = client.post(prices + "/apply", headers=csrf, json={
            **image_price, "previewToken": image_preview.json()["previewToken"],
        })
        assert repriced.json() == {"createdCount": 4, "skippedCount": 0}
        terms = client.post(project + "/billing-terms", headers=csrf, json={
            "enabled": True, "payableBps": 8000, "effectiveAt": platform["effectiveAt"],
        })
        assert terms.status_code == 200, terms.text

        text = client.post("/v1/chat/completions", headers=business, json={
            "model": "doubao-seed-2.1-lite", "messages": [{"role": "user", "content": "Synthetic prompt"}],
        })
        assert text.status_code == 200, text.text
        text_id = text.json()["id"]

        def fail_recording(connection, row):
            raise RuntimeError("Synthetic ledger failure")

        # A failed ledger write must leave the successful upstream result replayable.
        with monkeypatch.context() as failure:
            failure.setattr(general_billing, "record_call", fail_recording)
            image_payload = {"model": "doubao-seedream-5.5", "prompt": "Synthetic illustration"}
            image_headers = {**business, "Idempotency-Key": "synthetic-retry"}
            image = client.post("/v1/images/generations", headers=image_headers, json=image_payload)
        assert image.status_code == 200, image.text
        image_id = image.json()["id"]
        assert image.json()["usage"] == {"generated_images": 1}
        charge_url = "/api/customer/usage/calls/{}/charge"
        assert client.get(charge_url.format(image_id)).json() == {"id": image_id, "status": "pending", "amount": None}
        assert client.post("/v1/images/generations", headers=image_headers, json=image_payload).json() == image.json()
        assert calls == [general_models.CHAT_PATH, general_models.IMAGE_PATH]

        cli = billing_cli._parser().parse_args(["--database", str(database), "reconcile"])
        assert billing_cli._run(cli) == {"processedTasks": 0, "processedModelCalls": 1}
        assert billing_cli._run(cli) == {"processedTasks": 0, "processedModelCalls": 0}

        report = client.get("/api/customer/usage/report", params={"from": "2026-11-28", "to": "2026-11-28"}).json()
        by_id = {item["id"]: item for item in report["items"]}
        assert (by_id[text_id]["amount"], by_id[image_id]["amount"]) == ("0.000113", "0.104000")
        for call_id in (text_id, image_id):
            assert client.get(charge_url.format(call_id)).json() == {
                "id": call_id, "status": "priced", "amount": by_id[call_id]["amount"],
            }
        assert report["summary"]["amount"] == "0.104113"
        usage_csv = client.get("/api/customer/usage/report.csv", params={"from": "2026-11-28", "to": "2026-11-28"})
        usage_rows = list(csv.DictReader(StringIO(usage_csv.content.decode("utf-8-sig"))))
        assert {row["id"]: row["amount"] for row in usage_rows} == {
            text_id: "0.000113", image_id: "0.104000",
        }

        bill = project + "/statements/2026-11"
        estimate = client.get(bill).json()
        assert estimate["summary"] == {
            "usageCalls": 2, "lateCalls": 0, "pendingCalls": 0,
            "listAmount": "0.130141", "amount": "0.104113", "payableAmount": "0.10",
        }
        confirmed = client.post(bill + "/confirm", headers=csrf, json={"expectedPayableAmount": "0.10"})
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["items"] == estimate["items"]
        export = client.get("/api/customer/billing/" + confirmed.json()["id"] + "/export.csv")
        assert export.status_code == 200, export.text
        rows = {row["taskId"]: row for row in csv.DictReader(StringIO(export.content.decode("utf-8-sig")))}
        assert rows[text_id]["modality"] == "text" and rows[text_id]["cachedPromptTokens"] == "20"
        assert rows[image_id]["modality"] == "image" and rows[image_id]["generatedImages"] == "1"
