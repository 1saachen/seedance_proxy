from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import httpx
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import accounts, key_networks, model_access
from app.config import Settings
from app.main import create_app
from app.model_api import TASKS_PATH


KEYS = "/api/customer/keys"
TRUSTED = "198.18.0.10"


@contextmanager
def fixture(tmp_path):
    def reject(request):
        raise AssertionError("No provider request expected")

    app = create_app(Settings(
        database_path=tmp_path / "ip.sqlite", registration_enabled=True, cookie_secure=False,
        ark_api_key="synthetic-key", video_poll_seconds=0, video_callback_poll_seconds=0, upload_cleanup_seconds=0,
    ), ark_transport=httpx.MockTransport(reject), ark_asset_transport=httpx.MockTransport(reject))
    proxy = ProxyHeadersMiddleware(app, trusted_hosts=TRUSTED)
    peer = ["192.0.2.7"]

    async def ingress(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "client": (peer[0], 4321) if peer[0] is not None else None}
        await proxy(scope, receive, send)

    with TestClient(ingress) as client:
        yield client, app, peer


def signup(c, name):
    c.cookies.clear()
    r = c.post("/api/customer/register", json={"email": name + "@example.test", "password": "synthetic-password"})
    assert r.status_code == 201
    return {"X-CSRF-Token": r.json()["csrfToken"]}, r.json()["customer"]["projectId"]


def test_ip_allowlist_protects_all_key_routes_and_uses_trusted_peer(tmp_path):
    with fixture(tmp_path) as (c, app, peer):
        csrf, project = signup(c, "owner")
        with app.state.db.connect() as db:
            model_access.set_seedance_access(db, project, True)
        ips = ["192.0.2.7", "198.51.100.0/24", "2001:db8:10::/48"]
        issued = c.post(KEYS, headers=csrf, json={"name": "Scoped", "ipAllowlist": [*ips, "::ffff:192.0.2.7"]})
        assert issued.status_code == 201 and issued.json()["key"]["ipAllowlist"] == ips
        secret = issued.json()["secret"]
        key = {"Authorization": "Bearer " + secret}
        for address in ("192.0.2.7", "::ffff:192.0.2.7", "198.51.100.255", "2001:db8:10:abcd::5"):
            peer[0] = address
            assert c.get("/v1/models", headers=key).status_code == 200
        peer[0] = TRUSTED
        assert c.get("/v1/models", headers={**key, "X-Forwarded-For": "192.0.2.7"}).status_code == 200
        denied = c.get("/v1/models", headers={**key, "X-Forwarded-For": "192.0.2.7, 203.0.113.8"})
        assert denied.status_code == 403
        peer[0] = "203.0.113.8"
        spoof = {**key, "X-Forwarded-For": "192.0.2.7", "X-Real-IP": "192.0.2.7", "Forwarded": "for=192.0.2.7"}
        for method, path in (("GET", "/v1/models"), ("POST", "/v1/chat/completions"), ("POST", "/v1/images/generations"),
                             ("POST", TASKS_PATH), ("GET", TASKS_PATH), ("DELETE", TASKS_PATH + "/vid_example"),
                             ("POST", "/api/asset-group/create"), ("GET", "/api/customer/playground/key")):
            denied = c.request(method, path, headers=spoof)
            assert denied.status_code == 403 and denied.json()["detail"]["code"] == "key_ip_forbidden", path
            assert all(value not in denied.text for value in [*ips, secret])
        for peer[0] in ("not-an-ip", None):
            assert c.get("/v1/models", headers=key).status_code == 403
        with app.state.db.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM business_key_requests").fetchone()[0] == 5
            assert db.execute("SELECT COUNT(*) FROM video_tasks").fetchone()[0] == 0
            assert db.execute("SELECT COUNT(*) FROM general_model_calls").fetchone()[0] == 0
        assert not key_networks.permits("[]", "192.0.2.7") and not key_networks.permits("invalid", "192.0.2.7")


def test_editing_allowlist_is_session_scoped_and_does_not_rotate_the_key(tmp_path):
    with fixture(tmp_path) as (c, app, peer):
        csrf, _ = signup(c, "alice")
        issued = c.post(KEYS, headers=csrf, json={"name": "Integration", "allowedModels": ["glm-5.4"]}).json()
        path = KEYS + "/" + issued["key"]["id"]
        bearer = {"Authorization": "Bearer " + issued["secret"]}
        assert c.get("/v1/models", headers=bearer).status_code == 200
        for invalid in (["192.0.2.7/24"], ["app.example.test"], ["2001:db8::1%eth0"], ["192.0.2.7:443"],
                        ["invalid"], [""], None, "192.0.2.7", ["192.0.2.7"] * 257):
            assert c.patch(path, json={"ipAllowlist": invalid}, headers=csrf).status_code == 422
            assert c.post(KEYS, json={"name": "Invalid", "ipAllowlist": invalid}, headers=csrf).status_code == 422
        assert c.patch(path, headers=csrf, json={"allowedModels": []}).status_code == 422
        assert c.patch(path, headers=bearer, json={"ipAllowlist": []}).status_code == 403
        limited = c.patch(path, headers=csrf, json={"ipAllowlist": ["::ffff:203.0.113.0/120"]})
        assert limited.status_code == 200 and limited.json()["key"]["ipAllowlist"] == ["203.0.113.0/24"]
        assert issued["secret"] not in limited.text and "secret" not in limited.json()
        assert c.get("/v1/models", headers=bearer).status_code == 403
        peer[0] = "203.0.113.12"
        assert [m["id"] for m in c.get("/v1/models", headers=bearer).json()["data"]] == ["glm-5.4"]
        assert c.get(KEYS).json()["keys"] == [limited.json()["key"]]
        report = c.get("/api/customer/usage/report").json()
        assert report["keys"][0]["id"] == issued["key"]["id"] and "ipAllowlist" not in report["keys"][0]
        assert c.patch(path, headers=csrf, json={"name": "Production"}).json()["key"]["ipAllowlist"] == ["203.0.113.0/24"]
        peer[0] = "192.0.2.7"
        cleared = c.patch(path, headers=csrf, json={"ipAllowlist": []})
        assert cleared.status_code == 200 and not cleared.json()["key"].get("ipAllowlist")
        assert c.get("/v1/models", headers=bearer).status_code == 200
        bob, _ = signup(c, "bob")
        assert c.patch(path, headers=bob, json={"ipAllowlist": []}).status_code == 404
        assert c.get(KEYS).json() == {"keys": []}


def test_migration_preserves_legacy_duplicate_names_and_original_secrets(tmp_path):
    with fixture(tmp_path) as (c, app, _):
        csrf, project = signup(c, "legacy")
        a, b = (c.post(KEYS, headers=csrf, json={"name": name}).json() for name in ("Legacy", "Other"))
        with app.state.db.connect() as db:
            # Reproduce a database from before IP allowlists and name validation.
            db.execute("ALTER TABLE business_keys DROP COLUMN ip_allowlist")
            db.execute("UPDATE business_keys SET name = 'Legacy' WHERE project_id = ?", (project,))
        with app.state.db.connect() as db:
            accounts.initialize(db)
            accounts.initialize(db)
        listed = c.get(KEYS).json()["keys"]
        assert len(listed) == 2 and all(k["name"] == "Legacy" and "ipAllowlist" not in k for k in listed)
        for issued in (a, b):
            assert c.get("/v1/models", headers={"Authorization": "Bearer " + issued["secret"]}).status_code == 200
        assert c.post(KEYS, headers=csrf, json={"name": "legacy"}).status_code == 409
        assert c.patch(KEYS + "/" + b["key"]["id"], headers=csrf, json={"name": "Other"}).status_code == 200


def test_key_name_uniqueness_is_atomic_and_only_applies_to_active_keys_in_the_project(tmp_path, monkeypatch):
    now = 1_800_000_000
    monkeypatch.setattr(accounts, "business_key_now", lambda: now)
    with fixture(tmp_path) as (c, _, __):
        csrf, _ = signup(c, "alice")
        def issue(name):
            return c.post(KEYS, headers=csrf, json={"name": name})
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(issue, (" Prod ", "prod", "ＰＲＯＤ", "PROD")))
        assert sorted(r.status_code for r in results) == [201, 409, 409, 409]
        assert all(r.json()["detail"]["code"] == "key_name_conflict" for r in results if r.status_code == 409)
        original = next(r.json()["key"] for r in results if r.status_code == 201)
        second = issue("Other").json()["key"]
        assert c.patch(KEYS + "/" + second["id"], headers=csrf, json={"name": "PROD"}).status_code == 409
        with ThreadPoolExecutor(max_workers=2) as pool:
            creating = pool.submit(issue, "Worker")
            renaming = pool.submit(c.patch, KEYS + "/" + second["id"], headers=csrf, json={"name": "ＷＯＲＫＥＲ"})
            codes = sorted([creating.result().status_code, renaming.result().status_code])
        assert codes in ([200, 409], [201, 409])
        assert c.delete(KEYS + "/" + original["id"], headers=csrf).status_code == 204
        assert issue("prod").status_code == 201
        def temporary(name, auto=False):
            return c.post(KEYS + "/temporary", headers=csrf, json={"name": name, "expiresInSeconds": 900, "autoName": auto})
        expiring = temporary("模型体验").json()["key"]
        assert temporary("模型体验").status_code == 409
        assert temporary("模型体验", True).json()["key"]["name"] == "模型体验 2"
        assert temporary("模型体验", True).json()["key"]["name"] == "模型体验 3"
        now += 900
        assert issue("模型体验").status_code == 201
        assert c.patch(KEYS + "/" + expiring["id"], headers=csrf, json={"name": "old"}).status_code == 404
        csrf, _ = signup(c, "bob")
        assert issue("PROD").status_code == 201


def test_allowlist_rechecked_at_admission_after_a_concurrent_edit(tmp_path, monkeypatch):
    with fixture(tmp_path) as (c, app, _):
        csrf, project = signup(c, "race")
        issued = c.post(KEYS, headers=csrf, json={"name": "race"}).json()
        authenticate = accounts.authenticate_business_key
        def tighten(request, credentials):
            principal = authenticate(request, credentials)
            with app.state.db.connect() as db:
                db.execute("UPDATE business_keys SET ip_allowlist=? WHERE id=? AND project_id=?",
                           ('["203.0.113.9"]', principal.key_id, project))
            return principal
        monkeypatch.setattr(accounts, "authenticate_business_key", tighten)
        denied = c.get("/v1/models", headers={"Authorization": "Bearer " + issued["secret"]})
        assert denied.status_code == 403 and denied.json()["detail"]["code"] == "key_ip_forbidden"
        with app.state.db.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM business_key_requests").fetchone()[0] == 0
