import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from . import key_limits, key_networks, model_access
from .model_catalog import SEEDANCE_MODELS, project_models


SESSION_COOKIE = "seedance_customer_session"
SESSION_PATH = "/api/customer"
SESSION_SECONDS = 12 * 60 * 60
KEY_PREFIX = "vap_live_"
MIN_KEY_TTL_SECONDS = 15 * 60
MAX_KEY_TTL_SECONDS = 24 * 60 * 60
BUSINESS_KEY_ACTIVE_SQL = "(revoked_at IS NULL AND (expires_at IS NULL OR expires_at > ?))"
AUTH_WINDOW_SECONDS = 15 * 60
EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+", re.ASCII)
PASSWORD_SCHEME = "scrypt-v1"
DUMMY_PASSWORD_HASH = f"{PASSWORD_SCHEME}${'00' * 16}${'00' * 32}"

router = APIRouter(prefix="/api/customer", tags=["customer"])
business_bearer = HTTPBearer(auto_error=False, scheme_name="Business API Key")


@dataclass(frozen=True)
class CustomerPrincipal:
    id: str
    email: str
    project_id: str


@dataclass(frozen=True)
class BusinessPrincipal:
    project_id: str
    key_id: str
    customer_id: str | None = None
    allowed_models: frozenset[str] | None = None

    def allows_model(self, model: str) -> bool:
        return self.allowed_models is None or model in self.allowed_models

    def require_model(self, model: str) -> None:
        if not self.allows_model(model):
            raise _error(403, "key_model_forbidden", "此 Key 不允许调用该模型")

    def require_video_scope(self) -> None:
        if self.allowed_models is not None and self.allowed_models.isdisjoint(SEEDANCE_MODELS):
            raise _error(403, "key_model_forbidden", "此 Key 未获准使用视频模型")

    def ark_user_identifier(self, end_user: str | None = None) -> str:
        if end_user is not None:
            return _digest(f"{self.project_id}\0{end_user}")
        return _digest(self.customer_id or self.project_id)


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: SecretStr


class KeyNetworkOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ip_allowlist: list[Annotated[str, Field(max_length=80)]] = Field(
        default_factory=list, alias="ipAllowlist", max_length=key_networks.MAX_ENTRIES,
    )

    @field_validator("ip_allowlist")
    @classmethod
    def valid_networks(cls, entries):
        try:
            return key_networks.canonical(entries)
        except ValueError:
            raise _error(422, "invalid_key_ip_allowlist", "请填写有效的 IPv4、IPv6 地址或 CIDR 网络地址") from None


class KeyName(KeyNetworkOptions):
    name: str = Field(max_length=100)


class KeyUpdate(KeyNetworkOptions):
    name: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def has_changes(self):
        if not self.model_fields_set or ("name" in self.model_fields_set and self.name is None):
            raise ValueError("Specify a name or an IP allowlist")
        return self


class KeyCreate(KeyName):
    expires_in_days: int | None = Field(default=None, alias="expiresInDays", ge=1, strict=True)
    expires_at: AwareDatetime | None = Field(default=None, alias="expiresAt")
    allowed_models: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = Field(
        default=None, alias="allowedModels", min_length=1,
    )

    @field_validator("expires_at", mode="before")
    @classmethod
    def timestamp_has_offset(cls, value):
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("expiresAt must be a timestamp with a timezone")
        return datetime.fromisoformat(value)

    @model_validator(mode="after")
    def one_expiry(self):
        if self.expires_at is not None and self.expires_in_days is not None:
            raise ValueError("Choose either expiresAt or expiresInDays")
        return self


class TemporaryKeyCreate(KeyName):
    auto_name: bool = Field(default=False, alias="autoName", strict=True)
    expires_in_seconds: int = Field(
        alias="expiresInSeconds", ge=MIN_KEY_TTL_SECONDS, le=MAX_KEY_TTL_SECONDS, strict=True,
    )


def initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS customer_accounts (
            id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            project_id TEXT UNIQUE NOT NULL REFERENCES projects(id),
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS customer_sessions (
            token_hash TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES customer_accounts(id),
            expires_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS customer_sessions_expiry
            ON customer_sessions(expires_at);
        CREATE TABLE IF NOT EXISTS business_keys (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id),
            name TEXT NOT NULL,
            prefix TEXT NOT NULL,
            secret_hash TEXT UNIQUE NOT NULL,
            created_at TEXT NOT NULL,
            revoked_at TEXT,
            expires_at INTEGER,
            allowed_models TEXT,
            ip_allowlist TEXT
        );
        CREATE INDEX IF NOT EXISTS business_keys_project
            ON business_keys(project_id, created_at);
        CREATE TABLE IF NOT EXISTS auth_rate_windows (
            action TEXT NOT NULL,
            scope_hash TEXT NOT NULL,
            window_start INTEGER NOT NULL,
            attempts INTEGER NOT NULL,
            PRIMARY KEY (action, scope_hash, window_start)
        );
        CREATE INDEX IF NOT EXISTS auth_rate_windows_start
            ON auth_rate_windows(window_start);
        """
    )
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        columns = {column[1] for column in connection.execute("PRAGMA table_info(business_keys)")}
        if "expires_at" not in columns:
            connection.execute("ALTER TABLE business_keys ADD COLUMN expires_at INTEGER")
        if "allowed_models" not in columns:
            connection.execute("ALTER TABLE business_keys ADD COLUMN allowed_models TEXT")
        if "ip_allowlist" not in columns:
            connection.execute("ALTER TABLE business_keys ADD COLUMN ip_allowlist TEXT")


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message}, headers=headers)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def business_key_now() -> int:
    return int(time.time())


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _email(raw_email: str) -> str:
    email = raw_email.strip().lower()
    if not email.isascii() or not email.isprintable() or not EMAIL_PATTERN.fullmatch(email):
        raise _error(422, "invalid_email", "请输入有效的邮箱地址")
    return email


def _password_bytes(raw_password: SecretStr) -> bytes:
    password = raw_password.get_secret_value()
    if not 8 <= len(password) <= 128:
        raise _error(422, "invalid_password", "密码长度须为 8 至 128 个字符")
    try:
        return password.encode("utf-8")
    except UnicodeError as error:
        raise _error(422, "invalid_password", "密码包含无效字符") from error


def _derive_password(password: bytes, salt: bytes) -> bytes:
    return hashlib.scrypt(password, salt=salt, n=32768, r=8, p=1, dklen=32, maxmem=64 * 1024**2)


def _hash_password(password: bytes) -> str:
    salt = secrets.token_bytes(16)
    return f"{PASSWORD_SCHEME}${salt.hex()}${_derive_password(password, salt).hex()}"


def _verify_password(password: bytes, stored_hash: str) -> bool:
    scheme, salt, expected = stored_hash.split("$")
    return scheme == PASSWORD_SCHEME and hmac.compare_digest(
        _derive_password(password, bytes.fromhex(salt)), bytes.fromhex(expected)
    )


def _consume_auth_attempt(request: Request, action: str, email: str | None = None) -> None:
    address = request.client.host if request.client else "unknown"
    now = int(time.time())
    window_start = now - now % AUTH_WINDOW_SECONDS
    scopes = [(address, 8)] if action == "register" else [(address, 30), (f"{address}\0{email}", 8)]
    with request.app.state.db.connect() as connection:
        connection.execute("DELETE FROM auth_rate_windows WHERE window_start < ?", (window_start,))
        for scope, limit in scopes:
            result = connection.execute(
                """
                INSERT INTO auth_rate_windows (action, scope_hash, window_start, attempts)
                VALUES (?, ?, ?, 1)
                ON CONFLICT (action, scope_hash, window_start) DO UPDATE SET attempts = attempts + 1
                WHERE attempts < ?
                """,
                (action, _digest(scope), window_start, limit),
            )
            if not result.rowcount:
                raise _error(429, "auth_rate_limited", "请求过于频繁，请稍后再试", {
                    "Retry-After": str(window_start + AUTH_WINDOW_SECONDS - now),
                })


def _csrf_token(session: str) -> str:
    # The database needs only the session digest, which cannot derive this token.
    return hmac.new(session.encode("ascii"), b"customer-request-csrf-v1", "sha256").hexdigest()


def _session_token(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE, "")
    if len(token) != 43 or not token.isascii():
        return ""
    return token


def _new_session(connection: sqlite3.Connection, customer_id: str, previous: str) -> str:
    now = int(time.time())
    connection.execute("DELETE FROM customer_sessions WHERE expires_at <= ?", (now,))
    if previous:
        connection.execute("DELETE FROM customer_sessions WHERE token_hash = ?", (_digest(previous),))
    token = secrets.token_urlsafe(32)
    connection.execute(
        "INSERT INTO customer_sessions (token_hash, customer_id, expires_at) VALUES (?, ?, ?)",
        (_digest(token), customer_id, now + SESSION_SECONDS),
    )
    return token


def _customer_payload(request: Request, customer: CustomerPrincipal, token: str) -> dict:
    with request.app.state.db.connect() as connection:
        seedance_enabled = model_access.has_seedance_access(connection, customer.project_id)
    return {
        "customer": {"id": customer.id, "email": customer.email, "projectId": customer.project_id},
        "csrfToken": _csrf_token(token),
        "capabilities": {"seedance": seedance_enabled},
    }


def _session_response(request: Request, response: Response, customer: CustomerPrincipal, token: str) -> dict:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_SECONDS, path=SESSION_PATH,
        secure=request.app.state.settings.cookie_secure, httponly=True, samesite="strict",
    )
    return _customer_payload(request, customer, token)


def require_customer(request: Request) -> CustomerPrincipal:
    token = _session_token(request)
    if not token:
        raise _error(401, "customer_login_required", "请先登录客户账户")
    with request.app.state.db.connect() as connection:
        customer = connection.execute(
            """
            SELECT a.id, a.email, a.project_id
            FROM customer_sessions AS s JOIN customer_accounts AS a ON a.id = s.customer_id
            WHERE s.token_hash = ? AND s.expires_at > ?
            """,
            (_digest(token), int(time.time())),
        ).fetchone()
    if customer is None:
        raise _error(401, "customer_login_required", "请先登录客户账户")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        supplied = request.headers.get("X-CSRF-Token", "")
        if not supplied.isascii() or not hmac.compare_digest(supplied, _csrf_token(token)):
            raise _error(403, "invalid_csrf_token", "会话校验失败，请刷新后重试")
    return CustomerPrincipal(**dict(customer))


def _require_key_ip(request: Request, stored: str | None) -> None:
    # Uvicorn resolves forwarding only from configured trusted peers. Never read client-supplied headers here.
    if not key_networks.permits(stored, request.client.host if request.client else None):
        raise _error(403, "key_ip_forbidden", "当前来源 IP 不在该 Key 的白名单内")


def _find_business_key(
    request: Request, credentials: HTTPAuthorizationCredentials | None, *, project_id: str | None = None,
) -> BusinessPrincipal | None:
    secret = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else ""
    if not (secret.startswith(KEY_PREFIX) and len(secret) == len(KEY_PREFIX) + 43 and secret.isascii()):
        return None
    project_clause = " AND k.project_id = ?" if project_id is not None else ""
    params = (_digest(secret), business_key_now())
    with request.app.state.db.connect() as connection:
        key = connection.execute(
            f"""
            SELECT k.id AS key_id, k.project_id, a.id AS customer_id, k.allowed_models, k.ip_allowlist
            FROM business_keys k LEFT JOIN customer_accounts a ON a.project_id = k.project_id
            WHERE k.secret_hash = ? AND {BUSINESS_KEY_ACTIVE_SQL}{project_clause}
            """,
            params if project_id is None else (*params, project_id),
        ).fetchone()
    if key is None:
        return None
    _require_key_ip(request, key["ip_allowlist"])
    scope = None if key["allowed_models"] is None else frozenset(json.loads(key["allowed_models"]))
    return BusinessPrincipal(key["project_id"], key["key_id"], key["customer_id"], scope)


def _invalid_business_key() -> HTTPException:
    return _error(401, "invalid_api_key", "请提供有效的业务 API Key", {"WWW-Authenticate": "Bearer"})


def authenticate_business_key(
    request: Request, credentials: HTTPAuthorizationCredentials | None,
) -> BusinessPrincipal:
    principal = _find_business_key(request, credentials)
    if principal is None:
        raise _invalid_business_key()
    return principal


def _admit_business_key(request: Request, principal: BusinessPrincipal, *, seedance: bool = False) -> BusinessPrincipal:
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        active = connection.execute(
            f"SELECT ip_allowlist FROM business_keys WHERE id = ? AND project_id = ? AND {BUSINESS_KEY_ACTIVE_SQL}",
            (principal.key_id, principal.project_id, business_key_now()),
        ).fetchone()
        if active is None:
            raise _invalid_business_key()
        _require_key_ip(request, active["ip_allowlist"])
        if seedance:
            model_access.require_project_access(connection, principal.project_id)
            principal.require_video_scope()
        retry_after = key_limits.admit_request(connection, principal.key_id)
    if retry_after is not None:
        raise _error(429, "key_rpm_exceeded", "API Key reached its request limit", {"Retry-After": str(retry_after)})
    return principal


def require_business_key(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(business_bearer)],
) -> BusinessPrincipal:
    return _admit_business_key(request, authenticate_business_key(request, credentials))


def require_seedance_business_key(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(business_bearer)],
) -> BusinessPrincipal:
    return _admit_business_key(request, authenticate_business_key(request, credentials), seedance=True)


def authenticate_seedance_business_key(
    request: Request, credentials: HTTPAuthorizationCredentials | None,
) -> BusinessPrincipal:
    """Reject unauthorized large video requests before FastAPI parses their bodies."""
    principal = authenticate_business_key(request, credentials)
    with request.app.state.db.connect() as connection:
        model_access.require_project_access(connection, principal.project_id)
    principal.require_video_scope()
    return principal


CurrentCustomer = Annotated[CustomerPrincipal, Depends(require_customer)]
SeedancePrincipal = Annotated[BusinessPrincipal, Depends(require_seedance_business_key)]


def require_seedance_customer(request: Request, customer: CurrentCustomer) -> CustomerPrincipal:
    with request.app.state.db.connect() as connection:
        model_access.require_project_access(connection, customer.project_id)
    return customer


SeedanceCustomer = Annotated[CustomerPrincipal, Depends(require_seedance_customer)]


@router.get("/playground/key", status_code=204)
def check_playground_key(
    request: Request,
    customer: CurrentCustomer,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(business_bearer)],
) -> Response:
    key = _find_business_key(request, credentials, project_id=customer.project_id)
    if key is None:
        raise _error(403, "invalid_api_key", "请提供当前项目有效的业务 API Key")
    return Response(status_code=204)


def parse_credentials(credentials: Credentials) -> tuple[str, bytes]:
    return _email(credentials.email), _password_bytes(credentials.password)


def provision_customer(connection: sqlite3.Connection, email: str, password: bytes) -> tuple[CustomerPrincipal, str]:
    customer = CustomerPrincipal(id=f"cus_{uuid4().hex}", email=email, project_id=f"prj_{uuid4().hex}")
    password_hash = _hash_password(password)
    created_at = _now()
    connection.execute("INSERT INTO projects (id, created_at) VALUES (?, ?)", (customer.project_id, created_at))
    result = connection.execute(
        """
        INSERT INTO customer_accounts (id, email, project_id, password_hash, created_at)
        VALUES (?, ?, ?, ?, ?) ON CONFLICT (email) DO NOTHING
        """,
        (customer.id, customer.email, customer.project_id, password_hash, created_at),
    )
    if not result.rowcount:
        raise _error(409, "email_unavailable", "无法使用该邮箱注册")
    return customer, created_at


@router.post("/register", status_code=201)
def register(credentials: Credentials, request: Request, response: Response) -> dict:
    if not request.app.state.settings.registration_enabled:
        raise _error(403, "registration_disabled", "当前未开放自助注册")
    email, password = parse_credentials(credentials)
    _consume_auth_attempt(request, "register")
    with request.app.state.db.connect() as connection:
        customer, _ = provision_customer(connection, email, password)
        token = _new_session(connection, customer.id, _session_token(request))
    return _session_response(request, response, customer, token)


@router.post("/login")
def login(credentials: Credentials, request: Request, response: Response) -> dict:
    email, password = parse_credentials(credentials)
    _consume_auth_attempt(request, "login", email)
    with request.app.state.db.connect() as connection:
        record = connection.execute(
            "SELECT id, email, project_id, password_hash FROM customer_accounts WHERE email = ?", (email,)
        ).fetchone()
    valid_password = _verify_password(password, record["password_hash"] if record else DUMMY_PASSWORD_HASH)
    if not record or not valid_password:
        raise _error(401, "invalid_credentials", "邮箱或密码不正确")
    customer = CustomerPrincipal(id=record["id"], email=record["email"], project_id=record["project_id"])
    with request.app.state.db.connect() as connection:
        token = _new_session(connection, customer.id, _session_token(request))
    return _session_response(request, response, customer, token)


@router.get("/me")
def current_customer(request: Request, customer: CurrentCustomer) -> dict:
    return _customer_payload(request, customer, _session_token(request))


@router.post("/logout", status_code=204)
def logout(request: Request, _: CurrentCustomer) -> Response:
    with request.app.state.db.connect() as connection:
        connection.execute("DELETE FROM customer_sessions WHERE token_hash = ?", (_digest(_session_token(request)),))
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE, path=SESSION_PATH, secure=request.app.state.settings.cookie_secure,
        httponly=True, samesite="strict",
    )
    return response


def business_key_status(row: sqlite3.Row | dict, *, now: int) -> str:
    if row["revoked_at"] is not None:
        return "revoked"
    if row["expires_at"] is not None and row["expires_at"] <= now:
        return "expired"
    return "active"


def _public_key(row: sqlite3.Row | dict, *, now: int | None = None) -> dict:
    expiry = row["expires_at"]
    return {
        "id": row["id"], "name": row["name"], "prefix": row["prefix"], "createdAt": row["created_at"],
        "expiresAt": datetime.fromtimestamp(expiry, UTC).isoformat(timespec="seconds") if expiry is not None else None,
        "status": business_key_status(row, now=business_key_now() if now is None else now),
    }


def project_keys(
    connection: sqlite3.Connection, project_id: str, *, now: int | None = None, key_id: str | None = None,
    include_ip_settings: bool = False,
) -> list[dict]:
    now = business_key_now() if now is None else now
    keys = connection.execute(
        f"""
        SELECT id, name, prefix, created_at, revoked_at, expires_at, allowed_models, ip_allowlist FROM business_keys
        WHERE project_id = ? {"AND id = ?" if key_id is not None else ""} ORDER BY created_at DESC, id DESC
        """,
        (project_id,) if key_id is None else (project_id, key_id),
    )
    visible = None
    result = []
    for key in keys:
        item = _public_key(key, now=now)
        if include_ip_settings and key["ip_allowlist"] is not None:
            item["ipAllowlist"] = json.loads(key["ip_allowlist"])
        if key["allowed_models"] is not None:
            if visible is None:
                visible = {m["id"] for m in project_models(model_access.has_seedance_access(connection, project_id))}
            item["allowedModels"] = [alias for alias in json.loads(key["allowed_models"]) if alias in visible]
        result.append(item)
    return result


@router.get("/keys")
def list_keys(request: Request, customer: CurrentCustomer) -> dict:
    with request.app.state.db.connect() as connection:
        return {"keys": project_keys(connection, customer.project_id, include_ip_settings=True)}


@router.get("/key-models")
def key_models(request: Request, customer: CurrentCustomer) -> dict:
    with request.app.state.db.connect() as connection:
        models = project_models(model_access.has_seedance_access(connection, customer.project_id))
    return {"models": [{"id": m["id"], "type": m["type"]} for m in models]}


def _name_identity(name: str) -> str:
    return unicodedata.normalize("NFKC", name).strip().casefold()


def _available_key_name(
    connection: sqlite3.Connection, project_id: str, name: str, now: int, *, exclude_id: str = "", auto: bool = False,
) -> str:
    name = name.strip()
    if not name or not name.isprintable() or not _name_identity(name):
        raise _error(422, "invalid_key_name", "请输入有效的密钥名称")
    # Creation and renaming both hold BEGIN IMMEDIATE across this check and the write.
    taken = {_name_identity(row["name"]) for row in connection.execute(
        f"SELECT name FROM business_keys WHERE project_id = ? AND id != ? AND {BUSINESS_KEY_ACTIVE_SQL}",
        (project_id, exclude_id, now),
    )}
    if _name_identity(name) not in taken:
        return name
    if not auto:
        raise _error(409, "key_name_conflict", "当前项目已有同名的有效 Key，请换一个名称")
    serial = 2
    while True:
        suffix = f" {serial}"
        proposed = name[:100 - len(suffix)].rstrip() + suffix
        if _name_identity(proposed) not in taken:
            return proposed
        serial += 1


def _key_expiry(now: int, expires_at: datetime | None, expires_in_seconds: int | None) -> int | None:
    try:
        expiry = int(expires_at.timestamp()) if expires_at else None
        if expires_in_seconds is not None:
            expiry = now + expires_in_seconds
        if expiry is not None:
            if expiry <= now:
                raise ValueError
            datetime.fromtimestamp(expiry, UTC)
        return expiry
    except (ValueError, OSError, OverflowError):
        raise _error(422, "invalid_key_expiry", "请选择有效的未来到期时间") from None


def _issue_key(
    request: Request, project_id: str, name: str, *, expires_in_seconds: int | None = None,
    expires_at: datetime | None = None, allowed_models: list[str] | None = None,
    ip_allowlist: list[str], auto_name: bool = False,
) -> dict:
    secret = KEY_PREFIX + secrets.token_urlsafe(32)
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = business_key_now()
        expiry = _key_expiry(now, expires_at, expires_in_seconds)
        name = _available_key_name(connection, project_id, name, now, auto=auto_name)
        key = {
            "id": f"key_{uuid4().hex}", "name": name, "prefix": secret[:16] + "…",
            "created_at": datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds"), "revoked_at": None,
            "expires_at": expiry,
        }
        if allowed_models is not None:
            visible = {m["id"] for m in project_models(model_access.has_seedance_access(connection, project_id))}
            if not allowed_models or not set(allowed_models) <= visible:
                raise _error(422, "invalid_key_models", "请选择当前项目已获授权的模型")
            allowed_models = sorted(set(allowed_models))
        connection.execute(
            """
            INSERT INTO business_keys (id, project_id, name, prefix, secret_hash, created_at, expires_at, allowed_models, ip_allowlist)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (key["id"], project_id, key["name"], key["prefix"], _digest(secret), key["created_at"], expiry,
             json.dumps(allowed_models) if allowed_models is not None else None, json.dumps(ip_allowlist) if ip_allowlist else None),
        )
    public = _public_key(key, now=now)
    if allowed_models is not None:
        public["allowedModels"] = allowed_models
    if ip_allowlist:
        public["ipAllowlist"] = ip_allowlist
    return {"key": public, "secret": secret}


@router.post("/keys", status_code=201)
def create_key(payload: KeyCreate, request: Request, customer: CurrentCustomer) -> dict:
    return _issue_key(
        request, customer.project_id, payload.name, expires_at=payload.expires_at,
        expires_in_seconds=payload.expires_in_days * 86400 if payload.expires_in_days is not None else None,
        allowed_models=payload.allowed_models, ip_allowlist=payload.ip_allowlist,
    )


@router.post("/keys/temporary", status_code=201)
def create_temporary_key(payload: TemporaryKeyCreate, request: Request, customer: CurrentCustomer) -> dict:
    return _issue_key(
        request, customer.project_id, payload.name, expires_in_seconds=payload.expires_in_seconds,
        ip_allowlist=payload.ip_allowlist, auto_name=payload.auto_name,
    )


@router.patch("/keys/{key_id}")
def update_key(key_id: str, payload: KeyUpdate, request: Request, customer: CurrentCustomer) -> dict:
    project_id = customer.project_id
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = business_key_now()
        row = connection.execute(
            f"SELECT name FROM business_keys WHERE id = ? AND project_id = ? AND {BUSINESS_KEY_ACTIVE_SQL}",
            (key_id, project_id, now),
        ).fetchone()
        if row is None:
            raise _error(404, "api_key_not_found", "当前项目没有这枚有效的业务 Key")
        if payload.name is not None and payload.name.strip() != row["name"]:
            name = _available_key_name(connection, project_id, payload.name, now, exclude_id=key_id)
            connection.execute("UPDATE business_keys SET name = ? WHERE id = ? AND project_id = ?", (name, key_id, project_id))
        if "ip_allowlist" in payload.model_fields_set:
            connection.execute("UPDATE business_keys SET ip_allowlist = ? WHERE id = ? AND project_id = ?",
                               (json.dumps(payload.ip_allowlist) if payload.ip_allowlist else None, key_id, project_id))
        return {"key": project_keys(connection, project_id, now=now, key_id=key_id, include_ip_settings=True)[0]}


@router.delete("/keys/{key_id}", status_code=204)
def revoke_key(key_id: str, request: Request, customer: CurrentCustomer) -> Response:
    with request.app.state.db.connect() as connection:
        result = connection.execute(
            "UPDATE business_keys SET revoked_at = COALESCE(revoked_at, ?) WHERE id = ? AND project_id = ?",
            (_now(), key_id, customer.project_id),
        )
    if not result.rowcount:
        raise _error(404, "api_key_not_found", "业务 API Key 不存在")
    return Response(status_code=204)
