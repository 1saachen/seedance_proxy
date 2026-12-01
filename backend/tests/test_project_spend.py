import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from threading import Event

import httpx
from fastapi.testclient import TestClient

from app import general_models, project_spend, spend_estimates
from app.config import Settings
from app.main import create_app
from app.model_api import TASKS_PATH
from test_admin_operations import _create_project, _customer_key, _login_admin


CHAT_ENDPOINT = "/v1/chat/completions"
IMAGE_ENDPOINT = "/v1/images/generations"
CHAT = {"model": "doubao-seed-2.1-lite", "messages": [{"role": "user", "content": "Hello"}]}
IMAGE = {"model": "doubao-seedream-5.5", "prompt": "Synthetic image", "size": "1024x1024"}
VIDEO = {"model": "doubao-seedance-2.5", "content": [{"type": "text", "text": "Synthetic video"}],
         "duration": 4, "resolution": "480p", "ratio": "16:9"}


def _client(tmp_path, upstream):
    return TestClient(create_app(Settings(
        database_path=tmp_path / "spend.sqlite", cookie_secure=False, ark_api_key="synthetic-provider-key",
        video_poll_seconds=0, video_callback_poll_seconds=0, upload_cleanup_seconds=0,
    ), ark_transport=httpx.MockTransport(upstream)))


def _project(client, admin, email):
    project = _create_project(client, admin, email)
    path = f"/api/admin/projects/{project['id']}"
    assert client.put(path + "/model-access", headers=admin, json={"seedanceEnabled": True}).status_code == 200
    return project["id"], path + "/spend-controls"


def _key(client, email):
    return {"Authorization": "Bearer " + _customer_key(client, email)["secret"]}


def _image_result():
    return httpx.Response(200, json={"data": [{"url": "https://example.com/result.png", "size": "1024x1024"}],
                                    "usage": {"generated_images": 1}})


def _assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code


def test_admin_pause_preserves_budget_and_existing_results_and_scopes_new_admissions(tmp_path):
    calls = []

    def upstream(request):
        calls.append((request.method, request.url.path))
        if request.url.path == general_models.IMAGE_PATH:
            return _image_result()
        if request.url.path == TASKS_PATH:
            return httpx.Response(200, json={"id": "synthetic-video"})
        assert request.url.path == TASKS_PATH + "/synthetic-video"
        return httpx.Response(200, json={"id": "synthetic-video", "status": "queued"})

    with _client(tmp_path, upstream) as client:
        email = "paused@example.test"
        admin = _login_admin(client)
        project, controls = _project(client, admin, email)
        _, other_controls = _project(client, admin, "another@example.test")
        owner = _key(client, email)
        another = _key(client, "another@example.test")
        assert client.get(controls).json()["monthlyBudget"] is None
        assert client.patch(controls, json={"paused": True}).status_code == 403
        assert client.patch(controls, headers=admin, json={}).status_code == 422
        assert client.patch(controls, headers=admin, json={"monthlyBudget": 10}).status_code == 422
        assert client.patch(controls, headers=admin, json={"paused": "true"}).status_code == 422
        assert client.patch(controls, headers=admin, json={"monthlyBudget": "100.50"}).json()["monthlyBudget"] == "100.500000"
        image_key = {**owner, "Idempotency-Key": "original-image"}
        video_key = {**owner, "Idempotency-Key": "original-video"}
        image = client.post(IMAGE_ENDPOINT, headers=image_key, json=IMAGE)
        assert image.status_code == 200, image.text
        video = client.post(TASKS_PATH, headers=video_key, json=VIDEO)
        assert video.status_code == 200, video.text

        paused = client.patch(controls, headers=admin, json={"paused": True}).json()
        assert paused["paused"] is True and paused["monthlyBudget"] == "100.500000"
        after_pause_key = _key(client, email)
        before_checks = calls.copy()
        for endpoint, payload in ((CHAT_ENDPOINT, {**CHAT, "stream": True}),
                                  (IMAGE_ENDPOINT, IMAGE), (TASKS_PATH, VIDEO)):
            _assert_error(client.post(endpoint, headers=after_pause_key, json=payload), 403, "project_inference_paused")
        assert client.post(IMAGE_ENDPOINT, headers=image_key, json=IMAGE).json() == image.json()
        assert client.post(TASKS_PATH, headers=video_key, json=VIDEO).json() == video.json()
        assert calls == before_checks
        assert client.get(TASKS_PATH + "/" + video.json()["id"], headers=owner).json()["status"] == "queued"
        assert client.post(IMAGE_ENDPOINT, headers=another, json=IMAGE).status_code == 200
        assert client.get(other_controls).json()["paused"] is False

        assert client.patch(controls, headers=admin, json={"monthlyBudget": None}).json()["paused"] is True
        resumed = client.patch(controls, headers=admin, json={"paused": False}).json()
        assert resumed["paused"] is False and resumed["monthlyBudget"] is None
        assert client.post(IMAGE_ENDPOINT, headers=after_pause_key, json=IMAGE).status_code == 200
        events = client.get("/api/admin/audit").json()["items"]
        assert sum(item["action"] == "project.spend_controls.update" and item["targetId"] == project for item in events) == 4
        client.cookies.clear()
        assert client.get(controls, headers=owner).status_code == 401
        assert client.patch(controls, headers=owner, json={"paused": True}).status_code == 401


def test_concurrent_keys_share_one_reservation_and_definitive_rejection_releases_it(tmp_path):
    started = Event()
    release_response = Event()
    calls = []

    async def upstream(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            started.set()
            assert await asyncio.to_thread(release_response.wait, 10)
            return httpx.Response(400)
        return _image_result()

    with _client(tmp_path, upstream) as client:
        email = "shared@example.test"
        admin = _login_admin(client)
        _, controls = _project(client, admin, email)
        first, second = _key(client, email), _key(client, email)
        model = general_models.IMAGE_MODELS[IMAGE["model"]]
        estimate = spend_estimates.estimate_image(model, 0, size=IMAGE["size"])
        limit = f"{Decimal(estimate) / 1_000_000:.6f}"
        assert client.patch(controls, headers=admin, json={"monthlyBudget": limit}).status_code == 200
        with ThreadPoolExecutor() as pool:
            pending = pool.submit(client.post, IMAGE_ENDPOINT, headers=first, json=IMAGE)
            try:
                assert started.wait(10)
                assert client.get(controls).json()["reservedAmount"] == limit
                blocked = client.post(IMAGE_ENDPOINT, headers=second, json=IMAGE)
                _assert_error(blocked, 429, "project_budget_exceeded")
                assert calls == [general_models.IMAGE_PATH]
            finally:
                release_response.set()
            assert pending.result(timeout=10).status_code == 422

        assert client.get(controls).json()["reservedAmount"] == "0.000000"
        assert client.post(IMAGE_ENDPOINT, headers=second, json=IMAGE).status_code == 200
        state = client.get(controls).json()
        assert state["usedAmount"] == "0.130000" and state["reservedAmount"] == "0.000000"
        _assert_error(client.post(IMAGE_ENDPOINT, headers=first, json=IMAGE), 429, "project_budget_exceeded")
        assert calls == [general_models.IMAGE_PATH] * 2


def test_uncertain_image_preserves_reservation_and_zero_limit_blocks_every_modality(tmp_path):
    calls = []

    def upstream(request):
        calls.append(request.url.path)
        return httpx.Response(503)

    with _client(tmp_path, upstream) as client:
        email = "uncertain@example.test"
        admin = _login_admin(client)
        _, controls = _project(client, admin, email)
        owner = {**_key(client, email), "Idempotency-Key": "uncertain-image"}
        assert client.post(IMAGE_ENDPOINT, headers=owner, json=IMAGE).status_code == 502
        hold = client.get(controls).json()["reservedAmount"]
        assert Decimal(hold) > 0
        assert client.patch(controls, headers=admin, json={"monthlyBudget": "0"}).json()["reservedAmount"] == hold
        for endpoint, payload in ((CHAT_ENDPOINT, CHAT), (IMAGE_ENDPOINT, IMAGE), (TASKS_PATH, VIDEO)):
            key = {"Authorization": owner["Authorization"]}
            _assert_error(client.post(endpoint, headers=key, json=payload), 429, "project_budget_exceeded")
        _assert_error(client.post(IMAGE_ENDPOINT, headers=owner, json=IMAGE), 409, "image_request_unknown")
        assert calls == [general_models.IMAGE_PATH]


def test_beijing_admission_month_keeps_late_settlement_in_its_original_budget(tmp_path):
    with _client(tmp_path, lambda request: httpx.Response(500)) as client:
        project, _ = _project(client, _login_admin(client), "month@example.test")
        last_second = int(datetime.fromisoformat("2026-11-30T23:59:59+08:00").timestamp())
        with client.app.state.db.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            october = int(datetime.fromisoformat("2026-10-31T23:59:59+08:00").timestamp())
            project_spend.reserve(connection, project, "inherited-geometry", None, now=october)
            project_spend.reserve(connection, project, "unpriced-tool", None, now=october, unpriced_addons=True)
            project_spend.settle(connection, "inherited-geometry", 100_000)
            project_spend.settle(connection, "unpriced-tool", 100_000)
            incomplete = project_spend.snapshot(connection, project, now=october)
            assert (incomplete["usedMicros"], incomplete["unknownCount"]) == (100_000, 1)
            project_spend.release(connection, "unpriced-tool")
            assert project_spend.snapshot(connection, project, now=october)["unknownCount"] == 0
            project_spend.configure(connection, project, paused=False, monthly_budget_micros=1_000_000)
            project_spend.reserve(connection, project, "old", 1_000_000, now=last_second)
            project_spend.reserve(connection, project, "new", 1_000_000, now=last_second + 1)
            project_spend.settle(connection, "old", 300_000)
            old = project_spend.snapshot(connection, project, now=last_second)
            new = project_spend.snapshot(connection, project, now=last_second + 1)
        assert (old["month"], old["usedMicros"], old["reservedMicros"]) == ("2026-11", 300_000, 0)
        assert (new["month"], new["usedMicros"], new["reservedMicros"]) == ("2026-12", 0, 1_000_000)


def test_text_and_video_settle_in_project_budget_and_unpriceable_video_stays_local(tmp_path):
    calls = []

    def upstream(request):
        calls.append((request.method, request.url.path))
        if request.url.path == general_models.CHAT_PATH:
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "Mock"}}],
                                            "usage": {"prompt_tokens": 1000, "completion_tokens": 1000}})
        if request.method == "POST":
            return httpx.Response(200, json={"id": "synthetic-video"})
        return httpx.Response(200, json={"id": "synthetic-video", "status": "succeeded", "resolution": "720p",
                                        "usage": {"completion_tokens": 1000}})

    with _client(tmp_path, upstream) as client:
        email = "settled@example.test"
        admin = _login_admin(client)
        _, controls = _project(client, admin, email)
        owner = _key(client, email)
        assert client.patch(controls, headers=admin, json={"monthlyBudget": "100"}).status_code == 200
        assert client.post(CHAT_ENDPOINT, headers=owner, json=CHAT).status_code == 200
        assert client.get(controls).json()["usedAmount"] == "0.003500"
        text_video = {"model": VIDEO["model"], "content": VIDEO["content"], "duration": 4}
        _assert_error(client.post(TASKS_PATH, headers=owner, json={**text_video, "tools": [{"type": "web_search"}]}),
                      503, "project_budget_estimate_unavailable")
        assert calls == [("POST", general_models.CHAT_PATH)]
        video = client.post(TASKS_PATH, headers=owner, json=text_video)
        assert video.status_code == 200, video.text
        assert Decimal(client.get(controls).json()["reservedAmount"]) > 0
        result = TASKS_PATH + "/" + video.json()["id"]
        assert client.get(result, headers=owner).json()["status"] == "succeeded"
        assert client.get(result, headers=owner).json()["status"] == "succeeded"
        state = client.get(controls).json()
        assert state["usedAmount"] == "0.073500" and state["reservedAmount"] == "0.000000"
        assert calls == [("POST", general_models.CHAT_PATH), ("POST", TASKS_PATH), ("GET", TASKS_PATH + "/synthetic-video")]
