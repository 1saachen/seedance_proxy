import asyncio
import base64
from datetime import UTC, datetime, timedelta
import json
import re
import secrets
import time
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient
import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.wechat_pay import WechatOrderNotFound, WechatPay, WechatPayError


ORDER_ID = "topup_test_0001"
PUBLIC_KEY_ID = "PUB_KEY_ID_1234567890"
QR = "weixin://wxpay/bizpayurl/up?pr=synthetic&groupid=00"


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    directory = tmp_path_factory.mktemp("wechat-keys")
    merchant = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    platform = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    merchant_path = directory / "merchant.pem"
    platform_path = directory / "public.pem"
    merchant_path.write_bytes(merchant.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    platform_path.write_bytes(platform.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    ))
    settings = Settings(
        wechat_pay_enabled=True, wechat_pay_mchid="1999900001", wechat_pay_appid="wxexample123",
        wechat_pay_merchant_serial="ABC001", wechat_pay_private_key_path=merchant_path,
        wechat_pay_public_key_id=PUBLIC_KEY_ID, wechat_pay_public_key_path=platform_path,
        wechat_pay_api_v3_key=secrets.token_hex(16),
        wechat_pay_notify_url="https://relay.example.com/api/payments/wechat/notify",
    )
    return settings, merchant, platform


def signed_headers(platform, body, *, offset=0):
    now = str(int(time.time()) + offset)
    nonce = secrets.token_hex(12)
    message = f"{now}\n{nonce}\n".encode() + body + b"\n"
    signature = platform.sign(message, padding.PKCS1v15(), hashes.SHA256())
    return {
        "Wechatpay-Timestamp": now, "Wechatpay-Nonce": nonce, "Wechatpay-Serial": PUBLIC_KEY_ID,
        "Wechatpay-Signature": base64.b64encode(signature).decode(),
    }


def sign_response(platform, status, data):
    body = json.dumps(data, ensure_ascii=False, indent=2).encode()
    return httpx.Response(status, content=body, headers=signed_headers(platform, body))


def test_native_and_query_sign_exact_request_and_verify_responses(keys):
    settings, merchant, platform = keys
    expires = datetime.now(UTC) + timedelta(minutes=15)
    unpaid = {"out_trade_no": ORDER_ID, "appid": settings.wechat_pay_appid, "mchid": settings.wechat_pay_mchid,
              "trade_state": "NOTPAY", "trade_state_desc": "未支付"}
    calls = []

    def provider(request):
        assert str(request.url).startswith("https://api.mch.weixin.qq.com/")
        authorization = request.headers["Authorization"]
        assert authorization.startswith("WECHATPAY2-SHA256-RSA2048 ")
        fields = dict(re.findall(r'([a-z_]+)="([^"]+)"', authorization))
        assert (fields["mchid"], fields["serial_no"]) == (settings.wechat_pay_mchid, settings.wechat_pay_merchant_serial)
        assert request.headers["Wechatpay-Serial"] == PUBLIC_KEY_ID
        path = request.url.raw_path.decode()
        message = f"{request.method}\n{path}\n{fields['timestamp']}\n{fields['nonce_str']}\n".encode()
        merchant.public_key().verify(base64.b64decode(fields["signature"]), message + request.content + b"\n",
                                     padding.PKCS1v15(), hashes.SHA256())
        calls.append((request.method, path))
        if request.method == "POST":
            assert json.loads(request.content) == {
                "appid": settings.wechat_pay_appid, "mchid": settings.wechat_pay_mchid, "description": "Rich 中转账户充值",
                "out_trade_no": ORDER_ID, "time_expire": expires.isoformat(timespec="seconds"),
                "notify_url": settings.wechat_pay_notify_url, "amount": {"total": 1599, "currency": "CNY"},
            }
            return sign_response(platform, 200, {"code_url": QR})
        assert request.content == b""
        return sign_response(platform, 200, unpaid)

    gateway = WechatPay(settings, httpx.MockTransport(provider))
    assert gateway.enabled
    assert asyncio.run(gateway.native(ORDER_ID, 1599, expires)) == QR
    assert asyncio.run(gateway.query(ORDER_ID)) == unpaid
    assert calls == [("POST", "/v3/pay/transactions/native"),
                     ("GET", f"/v3/pay/transactions/out-trade-no/{ORDER_ID}?mchid={settings.wechat_pay_mchid}")]


@pytest.mark.parametrize("case", [
    "unsigned", "stale", "future", "different-body", "different-key-id", "different-key", "different-order", "timeout",
    "invalid-json", "partial-not-found", "invalid-not-found", "other-404",
])
def test_uncertain_query_cannot_be_used_as_not_found(keys, case):
    settings, merchant, platform = keys
    def provider(request):
        if case == "timeout":
            raise httpx.ReadTimeout("provider internal error", request=request)
        body = json.dumps({"out_trade_no": ORDER_ID, "trade_state": "SUCCESS"}).encode()
        if case == "partial-not-found":
            return httpx.Response(404, headers={"Wechatpay-Serial": PUBLIC_KEY_ID}, json={"code": "ORDER_NOT_EXIST"})
        if case == "invalid-not-found":
            return sign_response(merchant, 404, {"code": "ORDER_NOT_EXIST"})
        if case == "other-404":
            return httpx.Response(404, json={"code": "SYSTEM_ERROR"})
        if case == "invalid-json":
            body = b"[]"
        if case == "different-order":
            body = b'{"out_trade_no":"other_test_0002"}'
        headers = signed_headers(merchant if case == "different-key" else platform, body,
                                 offset={"stale": -360, "future": 360}.get(case, 0))
        if case == "different-key-id":
            headers["Wechatpay-Serial"] = "PUB_KEY_ID_9999"
        if case == "different-body":
            body += b" "
        return httpx.Response(200, content=body, headers={} if case == "unsigned" else headers)

    gateway = WechatPay(settings, httpx.MockTransport(provider))
    with pytest.raises(WechatPayError) as caught:
        asyncio.run(gateway.query(ORDER_ID))
    assert type(caught.value) is WechatPayError


@pytest.mark.parametrize("signed", [True, False])
def test_missing_order_is_an_api_error_with_or_without_signature(keys, signed):
    settings, _, platform = keys
    response = (sign_response(platform, 404, {"code": "ORDER_NOT_EXIST"}) if signed
                else httpx.Response(404, json={"code": "ORDER_NOT_EXIST"}))
    gateway = WechatPay(settings, httpx.MockTransport(lambda request: response))
    with pytest.raises(WechatOrderNotFound):
        asyncio.run(gateway.query(ORDER_ID))


def test_signed_native_response_must_have_valid_payment_url(keys):
    settings, _, platform = keys
    def invalid_qr(request):
        return sign_response(platform, 200, {"code_url": "https://not-wechat.example.com/"})
    gateway = WechatPay(settings, httpx.MockTransport(invalid_qr))
    with pytest.raises(WechatPayError):
        asyncio.run(gateway.native(ORDER_ID, 1, datetime.now(UTC)))


def notification(settings, transaction=None):
    nonce = secrets.token_hex(6)
    key = settings.wechat_pay_api_v3_key.get_secret_value().encode()
    if transaction is None:
        transaction = {"trade_state": "SUCCESS", "out_trade_no": ORDER_ID, "amount": {"currency": "CNY", "total": 1599}}
    ciphertext = AESGCM(key).encrypt(nonce.encode(), json.dumps(transaction).encode(), b"transaction")
    return transaction, {
        "id": "synth-notification", "event_type": "TRANSACTION.SUCCESS", "resource_type": "encrypt-resource",
        "resource": {"original_type": "transaction", "algorithm": "AEAD_AES_256_GCM", "nonce": nonce,
                     "associated_data": "transaction", "ciphertext": base64.b64encode(ciphertext).decode()},
    }


def test_notification_verifies_raw_body_before_decryption(keys):
    settings, _, platform = keys
    transaction, event = notification(settings)
    body = json.dumps(event, indent=2).encode()
    gateway = WechatPay(settings)
    headers = signed_headers(platform, body)
    assert gateway.parse_notification(headers, body) == transaction
    assert gateway.parse_notification(headers, body) == transaction
    with pytest.raises(WechatPayError):
        gateway.parse_notification(headers, body + b" ")
    with pytest.raises(WechatPayError):
        gateway.parse_notification(signed_headers(platform, body, offset=-360), body)


def test_signed_native_checkout_and_duplicate_callback_credit_wallet_once(keys, tmp_path):
    settings, _, platform = keys
    settings = settings.model_copy(update={
        "database_path": tmp_path / "checkout.sqlite", "registration_enabled": True, "cookie_secure": False,
        "video_poll_seconds": 0, "video_callback_poll_seconds": 0, "upload_cleanup_seconds": 0,
    })
    submitted = []

    def provider(request):
        assert request.method == "POST" and request.url.path == "/v3/pay/transactions/native"
        submitted.append(json.loads(request.content))
        return sign_response(platform, 200, {"code_url": QR})

    with TestClient(create_app(settings, wechat_transport=httpx.MockTransport(provider))) as client:
        credentials = {"email": "wallet-e2e@example.com", "password": "synthetic-password-123"}
        assert client.post("/api/customer/register", json=credentials).status_code == 201
        client.cookies.clear()
        session = client.post("/api/customer/login", json=credentials)
        assert session.status_code == 200
        order = client.post("/api/customer/wallet/topups", json={"amountFen": 5000, "requestId": str(uuid4())},
                            headers={"X-CSRF-Token": session.json()["csrfToken"]})
        assert order.is_success and order.json()["codeUrl"] == QR
        assert len(submitted) == 1
        native = submitted[0]
        assert native["out_trade_no"] == order.json()["id"]
        assert native["amount"] == {"currency": "CNY", "total": 5000}
        _, event = notification(settings, {
            "mchid": native["mchid"], "appid": native["appid"], "out_trade_no": native["out_trade_no"],
            "transaction_id": "4200000000000000000000000001", "trade_type": "NATIVE", "trade_state": "SUCCESS",
            "success_time": datetime.now(UTC).isoformat(timespec="seconds"), "amount": native["amount"],
        })
        body = json.dumps(event, indent=2).encode()
        signing = signed_headers(platform, body)
        endpoint = httpx.URL(native["notify_url"]).path
        wallet_path = "/api/customer/wallet"
        customer = {"Cookie": client.build_request("GET", wallet_path).headers["Cookie"]}
        client.cookies.clear()
        assert client.post(endpoint, headers=signing, content=body + b" ").status_code == 401
        assert client.get(wallet_path, headers=customer).json()["balanceFen"] == 0
        for _ in range(2):
            assert client.post(endpoint, headers=signing, content=body).status_code == 204
            wallet = client.get(wallet_path, headers=customer).json()
            assert wallet["balanceFen"] == 5000
            assert [(row["id"], row["status"]) for row in wallet["orders"]] == [(native["out_trade_no"], "paid")]


@pytest.mark.parametrize("field,value", [
    ("event_type", "REFUND.SUCCESS"), ("algorithm", "unexpected"), ("original_type", "refund"),
    ("associated_data", "wrong"), ("ciphertext", "***"), ("nonce", {}),
])
def test_notification_rejects_wrong_event_and_invalid_encryption(keys, field, value):
    settings, _, platform = keys
    _, event = notification(settings)
    target = event if field == "event_type" else event["resource"]
    target[field] = value
    body = json.dumps(event).encode()
    with pytest.raises(WechatPayError):
        WechatPay(settings).parse_notification(signed_headers(platform, body), body)


def test_disabled_or_incomplete_configuration_cannot_dispatch(keys, caplog):
    settings, _, _ = keys
    malformed = settings.wechat_pay_private_key_path.parent / "broken.pem"
    malformed.write_text("synthetic-broken-private-key")
    for values in [
        {"wechat_pay_enabled": False}, {"wechat_pay_public_key_path": None},
        {"wechat_pay_private_key_path": malformed}, {"wechat_pay_api_v3_key": "oops"},
        {"wechat_pay_notify_url": "http://localhost/api/payments/wechat/notify"},
        {"wechat_pay_notify_url": "https://relay.example.com/api/payments/wechat/notify?customer=1"},
        {"wechat_pay_notify_url": "https://relay.example.com/api/another/notify"},
    ]:
        configured = Settings(**{**settings.model_dump(), **values})
        gateway = WechatPay(configured, httpx.MockTransport(lambda request: pytest.fail("Unexpected WeChat request")))
        assert not gateway.enabled
        with pytest.raises(WechatPayError):
            asyncio.run(gateway.query(ORDER_ID))
        with pytest.raises(WechatPayError):
            gateway.parse_notification({}, b"{}")
    assert "synthetic-broken-private-key" not in caplog.text
    assert settings.wechat_pay_api_v3_key.get_secret_value() not in repr(settings)
