from uuid import uuid4
from datetime import UTC, datetime
import json

from fastapi.testclient import TestClient
import httpx

from app import accounts, model_access
from app.config import Settings
from app.main import create_app
from app.model_api import TASKS_PATH


KEYS = "/api/customer/keys"
OPTIONS = "/api/customer/key-models"
GLM = "glm-5.4"
IMAGE = "doubao-seedream-5.5"
VIDEO = "doubao-seedance-2.5"
OTHER_VIDEO = "doubao-seedance-2.0"


def client_for(tmp_path, calls):
    def provider(request):
        body = json.loads(request.content)
        calls.append(body["model"])
        if request.url.path.endswith("completions"):
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
        if request.url.path.endswith("generations"):
            return httpx.Response(200, json={"data": [{"url": "https://example.com/image.png"}]})
        return httpx.Response(200, json={"id": "provider-task"})

    return TestClient(create_app(Settings(
        database_path=tmp_path / "keys.sqlite", registration_enabled=True, cookie_secure=False,
        ark_api_key="synthetic-key", video_poll_seconds=0, video_callback_poll_seconds=0, upload_cleanup_seconds=0,
    ), ark_transport=httpx.MockTransport(provider)))


def signup(client, label):
    client.cookies.clear()
    res = client.post("/api/customer/register", json={"email": f"{label}@example.com", "password": "test-password"})
    assert res.status_code == 201
    return {"X-CSRF-Token": res.json()["csrfToken"]}, res.json()["customer"]["projectId"]


def issue(client, csrf, **options):
    res = client.post(KEYS, headers=csrf, json={"name": f"Integration {uuid4().hex[:8]}", **options})
    assert res.status_code == 201, res.text
    return {"Authorization": "Bearer " + res.json()["secret"]}, res.json()["key"]


def test_key_expiration_presets_and_custom_timezone(tmp_path, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(accounts, "business_key_now", lambda: now)
    with client_for(tmp_path, []) as client:
        csrf, _ = signup(client, "dates")
        for body in ({"expiresInDays": 7}, {"expiresInDays": 30}, {"expiresInDays": 90},
                     {"expiresAt": "2028-01-01T16:20:00+08:00"}):
            _, key = issue(client, csrf, **body)
            end = datetime.fromisoformat(key["expiresAt"])
            if "expiresInDays" in body:
                assert end.timestamp() - now == body["expiresInDays"] * 86400
            else:
                assert end == datetime(2028, 1, 1, 8, 20, tzinfo=UTC)
        public, key = issue(client, csrf, expiresInDays=7)
        now += 7 * 86400 - 1
        assert client.get("/v1/models", headers=public).status_code == 200
        now += 1
        assert client.get("/v1/models", headers=public).status_code == 401
        assert next(k for k in client.get(KEYS).json()["keys"] if k["id"] == key["id"])["status"] == "expired"
        for body in ({"expiresInDays": 0}, {"expiresInDays": True}, {"expiresInDays": 10**30},
                     {"expiresAt": "2020-01-01T00:00:00Z"}, {"expiresAt": "2028-01-01T08:00"},
                     {"expiresAt": "2028-01-01T00:00:00Z", "expiresInDays": 7}):
            assert client.post(KEYS, headers=csrf, json={"name": "invalid", **body}).status_code == 422
        assert len(client.get(KEYS).json()["keys"]) == 5


def test_scoped_keys_filter_discovery_and_block_unselected_models_before_upstream(tmp_path):
    calls = []
    with client_for(tmp_path, calls) as client:
        assert client.get(OPTIONS).status_code == 401
        csrf, project = signup(client, "alice")
        assert {m["type"] for m in client.get(OPTIONS).json()["models"]} == {"text", "image"}
        for scope in ([], [VIDEO], [GLM, "unknown"]):
            assert client.post(KEYS, headers=csrf, json={"name": "invalid", "allowedModels": scope}).status_code == 422
        assert client.post(KEYS, json={"name": "no csrf", "allowedModels": [GLM]}).status_code == 403
        unrestricted, old = issue(client, csrf)
        assert not old.get("allowedModels") and old["expiresAt"] is None
        with client.app.state.db.connect() as db:
            model_access.set_seedance_access(db, project, True)
        catalog = {m["id"] for m in client.get(OPTIONS).json()["models"]}
        assert VIDEO in catalog and {m["id"] for m in client.get("/v1/models", headers=unrestricted).json()["data"]} == catalog
        text, text_info = issue(client, csrf, allowedModels=[GLM])
        media, media_info = issue(client, csrf, allowedModels=[IMAGE, VIDEO])
        assert text_info["allowedModels"] == [GLM] and set(media_info["allowedModels"]) == {IMAGE, VIDEO}
        assert [m["id"] for m in client.get("/v1/models", headers=text).json()["data"]] == [GLM]
        chat = {"model": GLM, "messages": [{"role": "user", "content": "demo"}]}
        img = {"model": IMAGE, "prompt": "demo"}
        video = {"model": VIDEO, "content": [{"type": "text", "text": "demo"}]}
        for url, auth, body in (("/v1/chat/completions", media, chat), ("/v1/chat/completions", media, {**chat, "stream": True}),
                                ("/v1/images/generations", text, img), (TASKS_PATH, text, video),
                                (TASKS_PATH, media, {**video, "model": OTHER_VIDEO})):
            denied = client.post(url, headers=auth, json=body)
            assert denied.status_code == 403 and denied.json()["detail"]["code"] == "key_model_forbidden"
        assert client.get("/api/asset-group/list", headers=text).status_code == 403
        assert calls == []
        with client.app.state.db.connect() as db:
            assert all(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
                       for table in ("general_model_calls", "video_tasks"))
        assert client.post("/v1/chat/completions", headers=text, json=chat).status_code == 200
        assert client.post("/v1/images/generations", headers=media, json=img).status_code == 200
        assert client.post(TASKS_PATH, headers=media, json=video).status_code == 200
        assert len(calls) == 3
        with client.app.state.db.connect() as db:
            model_access.set_seedance_access(db, project, False)
        assert [m["id"] for m in client.get("/v1/models", headers=media).json()["data"]] == [IMAGE]
        listed = client.get(KEYS).json()["keys"]
        assert next(k for k in listed if k["id"] == media_info["id"])["allowedModels"] == [IMAGE]
        assert client.post(TASKS_PATH, headers=media, json=video).status_code == 403 and len(calls) == 3
        bob, _ = signup(client, "bob")
        assert client.get(KEYS).json() == {"keys": []}
        assert client.delete(KEYS + "/" + text_info["id"], headers=bob).status_code == 404
        assert client.post(KEYS, headers=bob, json={"name": "video", "allowedModels": [VIDEO]}).status_code == 422
