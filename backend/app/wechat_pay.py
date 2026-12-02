import base64
from collections.abc import Mapping
from datetime import datetime
import json
import logging
import re
import secrets
import time
from urllib.parse import quote, urlsplit

from cryptography.exceptions import InvalidSignature, InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import httpx

from .config import Settings
from .urls import is_public_https


logger = logging.getLogger(__name__)
NOTIFY_PATH = "/api/payments/wechat/notify"
SIGNATURE_TYPE = "WECHATPAY2-SHA256-RSA2048"
API_ORIGIN = "https://api.mch.weixin.qq.com"
SIGNATURE_HEADERS = {"wechatpay-signature", "wechatpay-nonce", "wechatpay-timestamp", "wechatpay-serial",
                     "wechatpay-signature-type"}
NATIVE_CODE_URL = re.compile(r"weixin://wxpay/bizpayurl(?:/[A-Za-z0-9_-]+)*\?[!-~]{1,255}")


class WechatPayError(Exception):
    pass


class WechatOrderNotFound(WechatPayError):
    pass


def _object(body: bytes) -> dict:
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        raise WechatPayError("微信支付报文格式无效") from None
    if not isinstance(value, dict):
        raise WechatPayError("微信支付报文格式无效")
    return value


def _check_order_id(order_id: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_|*-]{6,32}", order_id):
        raise WechatPayError("商户订单号格式无效")


class WechatPay:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport
        self.mchid = settings.wechat_pay_mchid
        self.appid = settings.wechat_pay_appid
        self.enabled = False
        if not settings.wechat_pay_enabled:
            return
        try:
            self._load_keys(settings)
        except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
            logger.error("WeChat Pay disabled: check merchant settings, notification URL and PEM key files")
            return
        self.enabled = True

    def _load_keys(self, settings: Settings) -> None:
        url = settings.wechat_pay_notify_url
        if (not re.fullmatch(r"[0-9]{1,32}", self.mchid)
                or not re.fullmatch(r"[a-zA-Z0-9]{1,32}", self.appid)
                or not re.fullmatch(r"[a-fA-F0-9]{1,64}", settings.wechat_pay_merchant_serial)
                or not re.fullmatch(r"PUB_KEY_ID_[0-9]{1,64}", settings.wechat_pay_public_key_id)
                or len(url) > 255 or not is_public_https(url) or "?" in url or "#" in url
                or urlsplit(url).path != NOTIFY_PATH):
            raise ValueError
        if not (settings.wechat_pay_api_v3_key and settings.wechat_pay_private_key_path
                and settings.wechat_pay_public_key_path):
            raise ValueError
        v3_key = settings.wechat_pay_api_v3_key.get_secret_value().encode("ascii")
        if len(v3_key) != 32:
            raise ValueError
        private = serialization.load_pem_private_key(settings.wechat_pay_private_key_path.read_bytes(), password=None)
        public = serialization.load_pem_public_key(settings.wechat_pay_public_key_path.read_bytes())
        if (not isinstance(private, rsa.RSAPrivateKey) or private.key_size != 2048
                or not isinstance(public, rsa.RSAPublicKey) or public.key_size != 2048
                or private.public_key().public_numbers() == public.public_numbers()):
            raise ValueError
        self._private_key = private
        self._public_key = public
        self._aead = AESGCM(v3_key)

    def _verify(self, headers: Mapping[str, str], body: bytes) -> None:
        if not self.enabled:
            raise WechatPayError("微信支付未启用")
        fields = {name.lower(): value for name, value in headers.items()}
        timestamp = fields.get("wechatpay-timestamp", "")
        nonce = fields.get("wechatpay-nonce", "")
        if (fields.get("wechatpay-serial") != self._settings.wechat_pay_public_key_id
                or fields.get("wechatpay-signature-type", SIGNATURE_TYPE) != SIGNATURE_TYPE
                or not re.fullmatch(r"[0-9]{1,12}", timestamp)
                or abs(int(time.time()) - int(timestamp)) > 300
                or not re.fullmatch(r"[!-~]{1,128}", nonce)):
            raise WechatPayError("微信支付签名验证失败")
        try:
            signature = base64.b64decode(fields.get("wechatpay-signature", ""), validate=True)
            message = f"{timestamp}\n{nonce}\n".encode("ascii") + body + b"\n"
            self._public_key.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
        except (ValueError, InvalidSignature):
            raise WechatPayError("微信支付签名验证失败") from None

    async def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if not self.enabled:
            raise WechatPayError("微信支付未启用")
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        nonce = secrets.token_hex(16)
        timestamp = int(time.time())
        message = f"{method}\n{path}\n{timestamp}\n{nonce}\n".encode("ascii") + body + b"\n"
        signature = base64.b64encode(self._private_key.sign(message, padding.PKCS1v15(), hashes.SHA256())).decode("ascii")
        authorization = (
            f'{SIGNATURE_TYPE} mchid="{self.mchid}",nonce_str="{nonce}",timestamp="{timestamp}",'
            f'serial_no="{self._settings.wechat_pay_merchant_serial}",signature="{signature}"'
        )
        headers = {
            "Authorization": authorization, "Accept": "application/json", "Content-Type": "application/json",
            "Wechatpay-Serial": self._settings.wechat_pay_public_key_id,
        }
        try:
            async with httpx.AsyncClient(base_url=API_ORIGIN, transport=self._transport, timeout=10,
                                         follow_redirects=False, trust_env=False) as client:
                response = await client.request(method, path, headers=headers, content=body)
        except httpx.HTTPError:
            raise WechatPayError("微信支付请求结果待确认") from None
        request_id = response.headers.get("Request-ID", "")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id):
            logger.info("WeChat Pay %s returned HTTP %s (Request-ID %s)", method, response.status_code, request_id)
        if response.status_code != 200:
            if response.status_code == 404 and method == "GET":
                # WeChat can return this API error unsigned over TLS. It never confirms a payment.
                if not SIGNATURE_HEADERS.isdisjoint(response.headers):
                    self._verify(response.headers, response.content)
                if _object(response.content).get("code") == "ORDER_NOT_EXIST":
                    raise WechatOrderNotFound("微信订单尚未找到")
            raise WechatPayError("微信支付请求结果待确认")
        self._verify(response.headers, response.content)
        return _object(response.content)

    async def native(self, order_id: str, amount_fen: int, expires_at: datetime) -> str:
        _check_order_id(order_id)
        if type(amount_fen) is not int or amount_fen <= 0 or expires_at.utcoffset() is None:
            raise WechatPayError("微信支付下单参数无效")
        data = await self._request("POST", "/v3/pay/transactions/native", {
            "appid": self.appid, "mchid": self.mchid, "description": "Rich 中转账户充值", "out_trade_no": order_id,
            "time_expire": expires_at.isoformat(timespec="seconds"), "notify_url": self._settings.wechat_pay_notify_url,
            "amount": {"total": amount_fen, "currency": "CNY"},
        })
        url = data.get("code_url")
        if not isinstance(url, str) or not NATIVE_CODE_URL.fullmatch(url) or "#" in url or "\\" in url:
            raise WechatPayError("微信支付二维码地址无效")
        return url

    async def query(self, order_id: str) -> dict:
        _check_order_id(order_id)
        order_path = quote(order_id, safe="")
        data = await self._request("GET", f"/v3/pay/transactions/out-trade-no/{order_path}?mchid={self.mchid}")
        if data.get("out_trade_no") != order_id:
            raise WechatPayError("微信支付查单结果不匹配")
        return data

    def parse_notification(self, headers: Mapping[str, str], body: bytes) -> dict:
        self._verify(headers, body)
        event = _object(body)
        resource = event.get("resource")
        if (event.get("event_type") != "TRANSACTION.SUCCESS" or event.get("resource_type") != "encrypt-resource"
                or not isinstance(resource, dict) or resource.get("algorithm") != "AEAD_AES_256_GCM"
                or resource.get("original_type") != "transaction"):
            raise WechatPayError("微信支付通知类型无效")
        nonce, aad = resource.get("nonce"), resource.get("associated_data", "")
        ciphertext = resource.get("ciphertext")
        if not isinstance(nonce, str) or not isinstance(aad, str) or not isinstance(ciphertext, str):
            raise WechatPayError("微信支付通知内容无效")
        try:
            plain = self._aead.decrypt(nonce.encode(), base64.b64decode(ciphertext, validate=True), aad.encode())
        except (ValueError, InvalidTag):
            raise WechatPayError("微信支付通知解密失败") from None
        return _object(plain)
