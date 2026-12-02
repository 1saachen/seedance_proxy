import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
from threading import Event
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app import topups
from app.config import Settings
from app.main import create_app
from app.wechat_pay import WechatOrderNotFound, WechatPayError


WALLET = "/api/customer/wallet"
TOPUPS = f"{WALLET}/topups"
NOTIFY = "/api/payments/wechat/notify"


class SimulatedWechat:
    enabled = True
    mchid = "1234567890"
    appid = "wx0123456789abcdef"

    def __init__(self):
        self.transactions = {}
        self.creates = []
        self.queries = []
        self.drop_next_response = False

    async def native(self, order_id, amount_fen, expires_at):
        self.creates.append(order_id)
        self.transactions.setdefault(order_id, {
            "mchid": self.mchid, "appid": self.appid, "out_trade_no": order_id,
            "trade_state": "NOTPAY", "trade_type": "NATIVE",
            "amount": {"total": amount_fen, "currency": "CNY"},
        })
        if self.drop_next_response:
            self.drop_next_response = False
            raise WechatPayError("simulated timeout")
        return f"weixin://wxpay/bizpayurl?pr={order_id}"

    async def query(self, order_id):
        self.queries.append(order_id)
        if order_id not in self.transactions:
            raise WechatOrderNotFound("simulated missing order")
        return self.transactions[order_id].copy()

    def parse_notification(self, headers, body):
        if headers.get("X-Test-Notification") != "verified":
            raise WechatPayError("simulated verification failure")
        return json.loads(body)

    def pay(self, order_id):
        transaction = self.transactions[order_id]
        transaction.update(trade_state="SUCCESS", transaction_id=str(uuid4().int)[:32],
                           success_time=datetime.now(UTC).isoformat(timespec="seconds"))
        return transaction.copy()


@pytest.fixture
def wallet(tmp_path):
    settings = Settings(database_path=tmp_path / "test.sqlite", cookie_secure=False, registration_enabled=True,
                        video_poll_seconds=0, video_callback_poll_seconds=0, upload_cleanup_seconds=0,
                        wechat_pay_enabled=False)
    app = create_app(settings)
    provider = SimulatedWechat()
    app.state.wechat_pay = provider
    with TestClient(app) as client:
        yield client, provider


def register(client, email):
    response = client.post("/api/customer/register", json={"email": email, "password": "example-wallet-123"})
    assert response.status_code == 201
    return {"X-CSRF-Token": response.json()["csrfToken"]}


def create(client, headers, *, request_id=None, amount=1000):
    return client.post(TOPUPS, headers=headers, json={"amountFen": amount, "requestId": request_id or str(uuid4())})


def notify(client, transaction):
    return client.post(NOTIFY, headers={"X-Test-Notification": "verified"}, json=transaction)


def test_pending_order_is_reusable_and_only_visible_to_its_project(wallet):
    client, provider = wallet
    assert client.get(WALLET).status_code == 401
    alice = register(client, "alice@example.com")
    assert create(client, {}).status_code == 403
    assert client.get(WALLET).json() == {
        "enabled": True, "balanceFen": 0, "amountOptionsFen": [1000, 5000, 10000, 50000], "orders": [],
    }
    for value in (0, 11, 9999, -1000, "1000", 1000.5, True):
        assert create(client, alice, amount=value).status_code == 422
    assert provider.creates == []
    request_id = str(uuid4())
    order = create(client, alice, request_id=request_id).json()
    assert order["status"] == "pending" and order["amountFen"] == 1000 and order["codeUrl"]
    assert create(client, alice, request_id=request_id).json()["id"] == order["id"]
    assert create(client, alice, request_id=request_id, amount=5000).status_code == 409
    assert client.get(WALLET).json()["orders"][0]["id"] == order["id"]
    bob = register(client, "bob@example.com")
    assert client.get(WALLET).json()["orders"] == []
    assert client.post(f"{TOPUPS}/{order['id']}/refresh", headers=bob).status_code == 404
    assert order["id"] not in provider.queries
    assert create(client, bob, request_id=request_id).json()["id"] != order["id"]


def test_notify_and_refresh_racing_credit_exactly_once(wallet):
    client, provider = wallet
    headers = register(client, "payer@example.com")
    order = create(client, headers, amount=5000).json()
    order_id = order["id"]
    paid = provider.pay(order_id)
    paid["amount"].update(payer_total=4900, payer_currency="CNY")
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = [pool.submit(notify, client, paid) for _ in range(3)]
        responses.append(pool.submit(client.post, f"{TOPUPS}/{order_id}/refresh", headers=headers))
        assert all(future.result().is_success for future in responses)
    state = client.get(WALLET).json()
    assert state["balanceFen"] == 5000 and len(state["orders"]) == 1
    receipt = state["orders"][0]
    assert receipt["status"] == "paid" and receipt["paidAt"] and receipt["codeUrl"] is None
    other = create(client, headers, amount=5000).json()
    duplicate = {**paid, "out_trade_no": other["id"]}
    assert not notify(client, duplicate).is_success
    assert client.get(WALLET).json()["balanceFen"] == 5000


def test_concurrent_submissions_share_the_order_before_native_returns(wallet, monkeypatch):
    client, provider = wallet
    headers = register(client, "concurrent@example.com")
    request_id = str(uuid4())
    started, release = Event(), Event()
    native = provider.native

    async def delayed_native(order_id, amount_fen, expires_at):
        started.set()
        assert await asyncio.to_thread(release.wait, 10)
        return await native(order_id, amount_fen, expires_at)

    monkeypatch.setattr(provider, "native", delayed_native)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(create, client, headers, request_id=request_id)
        try:
            assert started.wait(5)
            waiting = create(client, headers, request_id=request_id).json()
            assert waiting["status"] == "pending" and waiting["codeUrl"] is None
        finally:
            release.set()
        order = first.result(timeout=5).json()
    assert waiting["id"] == order["id"] and order["codeUrl"]
    assert provider.creates == [order["id"]]
    assert len(client.get(WALLET).json()["orders"]) == 1


def test_validation_failures_never_credit_balance(wallet):
    client, provider = wallet
    headers = register(client, "validation@example.com")
    order = create(client, headers).json()
    paid = provider.pay(order["id"])
    assert not client.post(NOTIFY, json=paid).is_success
    for changes in (
        {"mchid": "another-merchant"}, {"appid": "another-app"}, {"out_trade_no": "unknown"},
        {"trade_type": "JSAPI"}, {"transaction_id": ""}, {"trade_state": "NOTPAY"},
        {"amount": {"total": 1000}}, {"amount": {"total": 1000, "currency": "USD"}},
        {"amount": {"total": "1000", "currency": "CNY"}}, {"amount": {"total": 999, "currency": "CNY"}},
    ):
        assert not notify(client, {**paid, **changes}).is_success
    provider.transactions[order["id"]] = {**paid, "out_trade_no": "different"}
    assert not client.post(f"{TOPUPS}/{order['id']}/refresh", headers=headers).is_success
    assert client.get(WALLET).json()["balanceFen"] == 0
    assert notify(client, paid).is_success
    assert client.get(WALLET).json()["balanceFen"] == 1000


def test_uncertain_create_and_missing_callback_recover_same_order(wallet):
    client, provider = wallet
    headers = register(client, "retry@example.com")
    request_id = str(uuid4())
    provider.drop_next_response = True
    first = create(client, headers, request_id=request_id)
    assert first.status_code == 502
    pending = client.get(WALLET).json()["orders"]
    assert len(pending) == 1 and pending[0]["status"] == "pending"
    order_id = pending[0]["id"]
    provider.pay(order_id)
    recovered = client.post(f"{TOPUPS}/{order_id}/refresh", headers=headers)
    assert recovered.is_success and recovered.json()["status"] == "paid"
    assert create(client, headers, request_id=request_id).json()["id"] == order_id
    assert set(provider.creates) == {order_id}
    assert client.get(WALLET).json()["balanceFen"] == 1000


def test_disabled_payment_rejects_new_orders(wallet):
    client, provider = wallet
    headers = register(client, "disabled@example.com")
    provider.enabled = False
    assert client.get(WALLET).json()["enabled"] is False
    assert create(client, headers).status_code == 503
    assert provider.creates == []


def test_expired_order_is_reconciled_when_customer_has_left(wallet):
    client, provider = wallet
    headers = register(client, "offline@example.com")
    order_id = create(client, headers).json()["id"]
    database = client.app.state.db
    yesterday = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    with database.connect() as connection:
        connection.execute("UPDATE wallet_topups SET expires_at = ?, next_check_at = 0 WHERE id = ?", (yesterday, order_id))
    cursor = asyncio.run(topups.reconcile_pending(database, provider))
    pending = client.get(WALLET).json()["orders"][0]
    assert pending["status"] == "pending" and pending["codeUrl"] is None
    assert provider.queries == [order_id]
    assert asyncio.run(topups.reconcile_pending(database, provider, cursor)) == 0
    provider.pay(order_id)
    with database.connect() as connection:
        connection.execute("UPDATE wallet_topups SET next_check_at = 0 WHERE id = ?", (order_id,))
    asyncio.run(topups.reconcile_pending(database, provider, cursor))
    assert client.get(WALLET).json()["balanceFen"] == 1000
    assert provider.creates == [order_id]
    assert asyncio.run(topups.reconcile_pending(database, provider)) == 0


def test_merchant_switch_hides_old_checkout_and_preserves_credits(wallet):
    client, provider = wallet
    headers = register(client, "switch@example.com")
    received = create(client, headers).json()
    assert notify(client, provider.pay(received["id"])).is_success
    request_id = str(uuid4())
    old = create(client, headers, request_id=request_id).json()
    provider.mchid = "2999900002"
    current = client.get(WALLET).json()
    assert current["balanceFen"] == 1000
    assert next(order for order in current["orders"] if order["id"] == old["id"])["codeUrl"] is None
    retried = create(client, headers, request_id=request_id)
    assert retried.status_code == 409
    assert provider.creates == [received["id"], old["id"]]


def test_closed_order_stays_uncredited_and_can_be_replaced(wallet):
    client, provider = wallet
    headers = register(client, "closed@example.com")
    request_id = str(uuid4())
    order = create(client, headers, request_id=request_id).json()
    provider.transactions[order["id"]]["trade_state"] = "CLOSED"
    result = client.post(f"{TOPUPS}/{order['id']}/refresh", headers=headers).json()
    assert result["status"] == "closed" and result["codeUrl"] is None
    assert create(client, headers, request_id=request_id).json()["status"] == "closed"
    assert create(client, headers).json()["id"] != order["id"]
    assert client.get(WALLET).json()["balanceFen"] == 0
