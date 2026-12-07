import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated, ClassVar, Literal
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import billing, general_models, key_limits, model_access, project_spend, spend_estimates
from .accounts import BusinessPrincipal, SeedancePrincipal, require_business_key
from .asset_presets import is_preset_reference, translate_preset
from .assets import is_asset_reference, is_public_https, translate_reference
from .db import Database
from .video_callbacks import register_callback
from .video_media import MAX_INLINE_URL_LENGTH, VideoBodyLimit, inline_media_type, validate_inline_media


router = APIRouter(route_class=VideoBodyLimit)
logger = logging.getLogger(__name__)
Principal = Annotated[BusinessPrincipal, Depends(require_business_key)]
TASKS_PATH = "/api/v3/contents/generations/tasks"
VARIANT_RESOLUTIONS = ("480p", "720p")
STANDARD_RESOLUTIONS = (*VARIANT_RESOLUTIONS, "1080p", "4k")
DRAFT_MODEL = "doubao-seedance-2.5"
DRAFT_RETENTION_CHANGE = datetime(2026, 10, 28, 2, tzinfo=timezone.utc)
MAX_SEED = 2**31 - 1


@dataclass(frozen=True)
class VideoCapabilities:
    max_duration: int
    resolutions: tuple[str, ...]
    audio_only: bool
    frame_ratio_adaptive: bool
    max_reference_images: int = 9
    max_reference_videos: int = 3
    max_reference_audios: int = 3


@dataclass(frozen=True)
class SeedanceModel:
    upstream_id: str
    video: VideoCapabilities


SEEDANCE_20_VARIANT = VideoCapabilities(
    max_duration=15, resolutions=VARIANT_RESOLUTIONS, audio_only=False, frame_ratio_adaptive=False,
)
SEEDANCE_MODELS = {
    DRAFT_MODEL: SeedanceModel(
        "doubao-seedance-2-5-260628",
        VideoCapabilities(
            max_duration=30, resolutions=STANDARD_RESOLUTIONS, audio_only=True, frame_ratio_adaptive=True,
            max_reference_images=30, max_reference_videos=10, max_reference_audios=10,
        ),
    ),
    "doubao-seedance-2.5-flash": SeedanceModel(
        "doubao-seedance-2-5-flash-261115",
        VideoCapabilities(
            max_duration=30, resolutions=VARIANT_RESOLUTIONS, audio_only=True, frame_ratio_adaptive=True,
            max_reference_images=10, max_reference_videos=5, max_reference_audios=5,
        ),
    ),
    "doubao-seedance-2.0": SeedanceModel(
        "doubao-seedance-2-0-260128",
        VideoCapabilities(max_duration=15, resolutions=STANDARD_RESOLUTIONS, audio_only=False, frame_ratio_adaptive=False),
    ),
    "doubao-seedance-2.0-fast": SeedanceModel("doubao-seedance-2-0-fast-260128", SEEDANCE_20_VARIANT),
    "doubao-seedance-2.0-mini": SeedanceModel("doubao-seedance-2-0-mini-260615", SEEDANCE_20_VARIANT),
}
VIDEO_PRICE_MODELS = {model.upstream_id: (alias, model.video.resolutions) for alias, model in SEEDANCE_MODELS.items()}
MAX_CONTENT_ITEMS = 1 + max(
    model.video.max_reference_images + model.video.max_reference_videos + model.video.max_reference_audios
    for model in SEEDANCE_MODELS.values()
)
UPSTREAM_STATES = {
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "canceled",
    "canceled": "canceled",
    "expired": "expired",
}
ACTIVE_STATES = {"queued", "running"}
TERMINAL_STATES = {"succeeded", "failed", "canceled", "expired"}
CANCELLATION_PENDING_FIELD = """EXISTS (
    SELECT 1 FROM video_task_cancellations
    WHERE task_id = video_tasks.id AND attempted = 1 AND video_tasks.status IN ('queued', 'running')
) AS cancellation_pending"""
RESOLUTIONS = set(STANDARD_RESOLUTIONS)
RATIOS = {"16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"}
UPSTREAM_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
ASSET_MEDIA_TYPES = {"image_url": "Image", "video_url": "Video", "audio_url": "Audio"}
VIDEO_TASK_TYPES = {"auto", "reference", "edit", "extend"}
TASK_TYPE_ERRORS = {
    "InvalidParameter.TaskTypeConstraint": "The task parameters are incompatible with the selected video operation",
    "InvalidParameter.TaskTypeMismatch": "The prompt and reference media describe a different video operation",
}


def initialize(connection: sqlite3.Connection) -> None:
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS video_tasks (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id),
            key_id TEXT NOT NULL REFERENCES business_keys(id),
            idempotency_key TEXT,
            request_hash TEXT NOT NULL,
            model TEXT NOT NULL,
            upstream_id TEXT UNIQUE,
            status TEXT NOT NULL,
            result_json TEXT NOT NULL DEFAULT '{}',
            requested_resolution TEXT,
            contains_video_input INTEGER NOT NULL CHECK (contains_video_input IN (0, 1)),
            output_tokens INTEGER CHECK (output_tokens >= 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            settled_at TEXT,
            last_polled_at TEXT,
            upstream_model TEXT,
            is_draft INTEGER NOT NULL DEFAULT 0 CHECK (is_draft IN (0, 1)),
            draft_task_id TEXT REFERENCES video_tasks(id),
            safety_identifier_hash TEXT,
            UNIQUE(key_id, idempotency_key)
        );
        CREATE INDEX IF NOT EXISTS video_tasks_project_settled
            ON video_tasks(project_id, settled_at) WHERE status = 'succeeded';
        CREATE INDEX IF NOT EXISTS video_tasks_project_created ON video_tasks(project_id, created_at);
        CREATE INDEX IF NOT EXISTS video_tasks_pending_poll
            ON video_tasks(COALESCE(last_polled_at, created_at), created_at, id)
            WHERE status IN ('queued', 'running') AND upstream_id IS NOT NULL;
    """)
    columns = {column[1] for column in connection.execute("PRAGMA table_info(video_tasks)")}
    for name, definition in (
        ("upstream_model", "TEXT"),
        ("is_draft", "INTEGER NOT NULL DEFAULT 0 CHECK (is_draft IN (0, 1))"),
        ("draft_task_id", "TEXT REFERENCES video_tasks(id)"),
        ("safety_identifier_hash", "TEXT"),
    ):
        if name not in columns:
            connection.execute(f"ALTER TABLE video_tasks ADD COLUMN {name} {definition}")


class ModelInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class MediaURL(ModelInput):
    url: str = Field(min_length=1, max_length=4096)
    inline_type: ClassVar[str | None] = None

    @field_validator("url")
    @classmethod
    def valid_media_reference(cls, value: str) -> str:
        if cls.inline_type is not None and inline_media_type(value) == cls.inline_type:
            return value
        if len(value) > 4096:
            raise ValueError("remote media URLs cannot exceed 4096 characters")
        if not (is_asset_reference(value) or is_preset_reference(value) or is_public_https(value)):
            raise ValueError("use a registered asset, public HTTPS URL, or a supported inline data URL")
        return value


class ImageURL(MediaURL):
    url: str = Field(min_length=1, max_length=MAX_INLINE_URL_LENGTH)
    inline_type: ClassVar[str] = "Image"


class AudioURL(MediaURL):
    url: str = Field(min_length=1, max_length=MAX_INLINE_URL_LENGTH)
    inline_type: ClassVar[str] = "Audio"


class TextContent(ModelInput):
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=4000)

    @field_validator("text")
    @classmethod
    def meaningful_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must contain text")
        return value


class ImageContent(ModelInput):
    type: Literal["image_url"]
    image_url: ImageURL
    role: Literal["first_frame", "last_frame", "reference_image"] = "reference_image"


class VideoContent(ModelInput):
    type: Literal["video_url"]
    video_url: MediaURL
    role: Literal["reference_video"] = "reference_video"


class AudioContent(ModelInput):
    type: Literal["audio_url"]
    audio_url: AudioURL
    role: Literal["reference_audio"] = "reference_audio"


class DraftReference(ModelInput):
    id: str = Field(pattern=r"^vid_[a-f0-9]{32}$")


class DraftContent(ModelInput):
    type: Literal["draft_task"]
    draft_task: DraftReference


class VideoTool(ModelInput):
    type: Literal["web_search"]


Content = Annotated[TextContent | ImageContent | VideoContent | AudioContent | DraftContent, Field(discriminator="type")]


class VideoRequest(ModelInput):
    model: str = Field(min_length=1, max_length=80)
    content: list[Content] = Field(min_length=1, max_length=MAX_CONTENT_ITEMS)
    duration: int | None = None
    resolution: Literal["480p", "720p", "1080p", "4k"] | None = None
    ratio: Literal["16:9", "4:3", "1:1", "3:4", "9:16", "21:9", "adaptive"] | None = None
    seed: int | None = Field(default=None, ge=-1, le=MAX_SEED)
    generate_audio: bool | None = None
    return_last_frame: bool | None = None
    watermark: bool | None = None
    draft: bool | None = None
    omni_reference_task_type: Literal["auto", "reference", "edit", "extend"] | None = None
    output_format: Literal["mp4", "mov"] | None = None
    service_tier: Literal["default"] | None = None
    priority: int | None = Field(default=None, ge=0, le=9)
    execution_expires_after: int | None = Field(default=None, ge=3600, le=259200)
    tools: list[VideoTool] | None = Field(default=None, max_length=1)
    safety_identifier: str | None = Field(
        default=None, pattern=r"^[!-~]{1,64}$",
        description="Stable end-user identifier. When omitted, the relay derives it from the customer account.",
    )
    callback_url: str | None = Field(default=None, max_length=2048)

    @field_validator("callback_url")
    @classmethod
    def valid_callback_url(cls, value: str | None) -> str | None:
        if value is not None and not is_public_https(value):
            raise ValueError("callback_url must be a public HTTPS URL")
        return value

    @model_validator(mode="after")
    def validate_request(self):
        model = SEEDANCE_MODELS.get(self.model)
        if model is None:
            raise ValueError("unknown model alias")
        limits = model.video
        if self.duration is not None and self.duration != -1 and not 4 <= self.duration <= limits.max_duration:
            raise ValueError(f"duration must be -1 or from 4 to {limits.max_duration} seconds")
        if self.resolution is not None and self.resolution not in limits.resolutions:
            raise ValueError(f"resolution must be one of {', '.join(limits.resolutions)} for {self.model}")
        kinds = [item.type for item in self.content]
        if self.output_format is not None and not limits.frame_ratio_adaptive:
            raise ValueError("output_format is available for the Seedance 2.5 series")
        if self.priority is not None and self.model == "doubao-seedance-2.5-flash":
            raise ValueError("priority is not supported by Seedance 2.5 Flash")
        if self.tools and not limits.frame_ratio_adaptive and kinds != ["text"]:
            raise ValueError("Seedance 2.0 series supports web search with text-only input")
        if "draft_task" in kinds:
            if self.model != DRAFT_MODEL or kinds != ["draft_task"] or self.draft is True:
                raise ValueError("a final video requires one Seedance 2.5 draft_task and draft omitted or false")
            if self.resolution not in {"1080p", "4k"}:
                raise ValueError("a final video from a draft requires resolution 1080p or 4k")
            if any(value is not None for value in (
                self.duration, self.ratio, self.seed, self.generate_audio, self.omni_reference_task_type, self.tools,
            )):
                raise ValueError("a final video from a draft inherits its generation parameters")
            return self
        if self.draft and (self.model != DRAFT_MODEL or self.resolution not in {None, "480p"}):
            raise ValueError("draft videos use standard Seedance 2.5 and resolution 480p")
        for kind, count in (
            ("text", 1),
            ("image_url", limits.max_reference_images),
            ("video_url", limits.max_reference_videos),
            ("audio_url", limits.max_reference_audios),
        ):
            if kinds.count(kind) > count:
                raise ValueError(f"too many {kind} content items")
        frames = [item.role for item in self.content if isinstance(item, ImageContent)]
        if {"first_frame", "last_frame"} & set(frames):
            if frames not in (["first_frame"], ["first_frame", "last_frame"], ["last_frame", "first_frame"]) or {"video_url", "audio_url"} & set(kinds):
                raise ValueError("frame generation needs one first frame and may include one last frame")
            if limits.frame_ratio_adaptive and self.ratio not in (None, "adaptive"):
                raise ValueError(f"{self.model} frame generation uses the adaptive ratio")
        if not limits.audio_only and "audio_url" in kinds and not {"image_url", "video_url"} & set(kinds):
            raise ValueError(f"{self.model} requires a reference image or video with reference audio")
        operation = self.omni_reference_task_type
        if operation is not None and not limits.frame_ratio_adaptive:
            raise ValueError("omni_reference_task_type is available for the Seedance 2.5 series")
        if operation in {"reference", "edit", "extend"}:
            if {"first_frame", "last_frame"} & set(frames) or not {"image_url", "video_url", "audio_url"} & set(kinds):
                raise ValueError("omni_reference_task_type requires reference media")
        if operation in {"edit", "extend"}:
            if "video_url" not in kinds or self.ratio not in {None, "adaptive"}:
                raise ValueError("edit and extend require a reference video and an adaptive ratio")
            if operation == "edit" and self.duration not in {None, -1}:
                raise ValueError("edit requires duration -1")
        return self


def _error(http_status: int, code: str, message: str, **details) -> HTTPException:
    return HTTPException(http_status, {"code": code, "message": message, **details})


def _ark_key(app: FastAPI) -> str | None:
    key = app.state.settings.ark_api_key
    value = key.get_secret_value().strip() if key is not None else ""
    return value if re.fullmatch(r"[\x21-\x7e]{1,512}", value) else None


def _ark_headers(app: FastAPI) -> dict[str, str]:
    value = _ark_key(app)
    if value is None:
        raise _error(503, "provider_unavailable", "Seedance is not configured")
    return {"Authorization": f"Bearer {value}"}


def _task(request: Request, principal: BusinessPrincipal, task_id: str) -> sqlite3.Row:
    with request.app.state.db.connect() as connection:
        row = connection.execute(
            f"""
            SELECT video_tasks.*, {CANCELLATION_PENDING_FIELD} FROM video_tasks WHERE id = ? AND project_id = ? AND key_id = ?
            AND NOT EXISTS (SELECT 1 FROM video_task_deletions WHERE task_id = video_tasks.id)
            """,
            (task_id, principal.project_id, principal.key_id),
        ).fetchone()
    if row is None:
        raise _error(404, "video_task_not_found", "Video task was not found")
    return row


def _public_task(row: sqlite3.Row) -> dict:
    result = {
        "id": row["id"],
        "model": row["model"],
        "status": "cancelled" if row["status"] == "canceled" else row["status"],
        **json.loads(row["result_json"]),
    }
    if row["is_draft"]:
        result["draft"] = True
    if row["draft_task_id"]:
        result["draft_task_id"] = row["draft_task_id"]
    if row["safety_identifier_hash"]:
        result["safety_identifier"] = row["safety_identifier_hash"]
    if row["cancellation_pending"]:
        result["cancellation_pending"] = True
    result.setdefault("created_at", int(datetime.fromisoformat(row["created_at"]).replace(tzinfo=timezone.utc).timestamp()))
    return result


def _usable_draft(
    connection: sqlite3.Connection, principal: BusinessPrincipal, draft_id: str, model: str, upstream_model: str,
) -> sqlite3.Row:
    draft = connection.execute("""
        SELECT * FROM video_tasks WHERE id = ? AND project_id = ? AND key_id = ?
        AND model = ? AND upstream_model = ? AND is_draft = 1 AND status = 'succeeded' AND upstream_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM video_task_deletions WHERE task_id = video_tasks.id)
    """, (draft_id, principal.project_id, principal.key_id, model, upstream_model)).fetchone()
    if draft is None:
        raise _error(404, "video_draft_not_found", "A successful draft for this API Key was not found")
    created_at = json.loads(draft["result_json"]).get("created_at")
    created = (
        datetime.fromtimestamp(created_at, tz=timezone.utc) if type(created_at) is int
        else datetime.fromisoformat(draft["created_at"]).replace(tzinfo=timezone.utc)
    )
    lifetime = timedelta(days=14 if created >= DRAFT_RETENTION_CHANGE else 7)
    if datetime.now(timezone.utc) >= created + lifetime:
        raise _error(410, "video_draft_expired", "The draft is no longer eligible for final generation")
    return draft


def _response_object(response: httpx.Response) -> dict:
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _submission_error(status: str, task_id: str) -> HTTPException:
    if status == "submission_failed":
        return _error(502, "video_submission_failed", "Seedance rejected the task", task_id=task_id)
    return _error(502, "video_submission_unknown", "Seedance submission was not confirmed", task_id=task_id)


@router.get("/v1/models")
def list_models(request: Request, response: Response, principal: Principal):
    response.headers["Cache-Control"] = "no-store"
    if not _ark_key(request.app):
        return {"object": "list", "data": []}
    models = general_models.list_public_models()
    with request.app.state.db.connect() as connection:
        if model_access.has_seedance_access(connection, principal.project_id):
            models.extend({"id": alias, "object": "model", "owned_by": "volcengine", "type": "video",
                           "video": asdict(model.video)} for alias, model in SEEDANCE_MODELS.items())
    return {"object": "list", "data": models}


def _previous_submission(
    connection: sqlite3.Connection, principal: BusinessPrincipal, idempotency_hash: str,
) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT * FROM video_tasks WHERE project_id = ? AND key_id = ? AND idempotency_key = ?",
        (principal.project_id, principal.key_id, idempotency_hash),
    ).fetchone()


@router.post(TASKS_PATH, responses=general_models.LIMIT_RESPONSES)
async def create_task(
    request: Request,
    principal: SeedancePrincipal,
    payload: VideoRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    if idempotency_key is not None and not re.fullmatch(r"[\x21-\x7e]{1,128}", idempotency_key):
        raise _error(422, "idempotency_key_invalid", "Idempotency-Key must contain 1 to 128 visible ASCII characters")
    clean = payload.model_dump(exclude_none=True)
    fingerprint = hashlib.sha256(json.dumps(clean, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    callback_url = clean.pop("callback_url", None)
    if payload.draft:
        clean.setdefault("resolution", "480p")
    if payload.omni_reference_task_type in {"edit", "extend"}:
        clean.setdefault("ratio", "adaptive")
    if payload.omni_reference_task_type == "edit":
        clean.setdefault("duration", -1)
    task_id = f"vid_{uuid4().hex}"
    idempotency_hash = hashlib.sha256(idempotency_key.encode()).hexdigest() if idempotency_key is not None else None
    if idempotency_hash is not None:
        with request.app.state.db.connect() as connection:
            existing = _previous_submission(connection, principal, idempotency_hash)
        if existing is not None:
            return _replay(existing, fingerprint)
    if callback_url is not None and not request.app.state.settings.video_callback_poll_seconds:
        raise _error(503, "video_callback_unavailable", "Video callback delivery is not configured")
    headers = _ark_headers(request.app)
    model = SEEDANCE_MODELS[payload.model]
    upstream_model = model.upstream_id
    has_video_input = any(isinstance(item, VideoContent) for item in payload.content)
    if any(
        item["type"] in ASSET_MEDIA_TYPES and inline_media_type(item[item["type"]]["url"])
        for item in clean["content"]
    ):
        await asyncio.to_thread(validate_inline_media, clean["content"])
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        model_access.require_project_access(connection, principal.project_id)
        if idempotency_hash is not None:
            existing = _previous_submission(connection, principal, idempotency_hash)
            if existing is not None:
                return _replay(existing, fingerprint)
        project_spend.require_active(connection, principal.project_id)
        key_limits.enforce_concurrency(connection, principal.key_id)
        safety_identifier_hash = principal.ark_user_identifier(payload.safety_identifier)
        result = connection.execute(
            """INSERT INTO video_tasks
                (id, project_id, key_id, idempotency_key, request_hash, model, status,
                 requested_resolution, contains_video_input, upstream_model, is_draft, safety_identifier_hash)
                SELECT ?, ?, ?, ?, ?, ?, 'submitting', ?, ?, ?, ?, ?
                WHERE (SELECT COUNT(*) FROM video_tasks WHERE project_id = ?
                       AND created_at >= DATETIME('now', '+8 hours', 'start of day', '-8 hours')) < ?
                RETURNING CAST(strftime('%s', created_at) AS INTEGER) AS created_epoch""",
            (task_id, principal.project_id, principal.key_id, idempotency_hash, fingerprint,
             payload.model, clean.get("resolution"), has_video_input,
             upstream_model, bool(payload.draft), safety_identifier_hash,
             principal.project_id, request.app.state.settings.video_daily_limit),
        ).fetchone()
        if result is None:
            raise _error(429, "video_daily_limit", "Project reached its daily video submission limit")
        if callback_url is not None:
            register_callback(connection, task_id, callback_url)
        inherits_geometry = model.video.frame_ratio_adaptive and (
            payload.omni_reference_task_type in {"edit", "extend"}
            or any(isinstance(item, ImageContent) and item.role == "first_frame" for item in payload.content)
            or (has_video_input and payload.omni_reference_task_type in {None, "auto"})
        )
        for item in clean["content"]:
            kind = item["type"]
            if kind == "draft_task":
                draft_id = item["draft_task"]["id"]
                draft = _usable_draft(connection, principal, draft_id, payload.model, upstream_model)
                # Old drafts may lack this field. Reserve for video input in that case.
                has_video_input = draft["contains_video_input"] != 0
                draft_ratio = json.loads(draft["result_json"]).get("ratio")
                inherits_geometry = draft_ratio not in RATIOS - {"adaptive"}
                connection.execute(
                    "UPDATE video_tasks SET draft_task_id = ?, contains_video_input = ? WHERE id = ?",
                    (draft_id, draft["contains_video_input"], task_id),
                )
                item["draft_task"]["id"] = draft["upstream_id"]
            if kind not in ASSET_MEDIA_TYPES:
                continue
            url = item[kind]["url"]
            if is_preset_reference(url):
                item[kind]["url"] = translate_preset(
                    request.app.state.settings.ark_preset_assets, url, media_type=ASSET_MEDIA_TYPES[kind],
                )
            elif is_asset_reference(url):
                item[kind]["url"] = translate_reference(
                    connection, principal.project_id, url, media_type=ASSET_MEDIA_TYPES[kind],
                    upstream_project=request.app.state.settings.ark_asset_project,
                )
        estimate = spend_estimates.estimate_video(
            upstream_model, (clean.get("resolution", "720p"),), model.video.max_duration,
            has_video_input=has_video_input, output_duration=clean.get("duration"),
            adaptive_ratio=inherits_geometry, uses_tools=bool(payload.tools),
        )
        project_spend.reserve(
            connection, principal.project_id, task_id, estimate, now=result["created_epoch"],
            unpriced_addons=bool(payload.tools),
        )
    clean["model"] = upstream_model
    clean["safety_identifier"] = safety_identifier_hash
    upstream_id = None
    status = "submission_unknown"
    try:
        response = await request.app.state.ark.post(
            TASKS_PATH, json=clean, headers={**headers, "X-Client-Request-Id": task_id},
        )
        if response.is_success:
            candidate = _response_object(response).get("id")
            if isinstance(candidate, str) and UPSTREAM_ID.fullmatch(candidate):
                upstream_id, status = candidate, "queued"
        elif 400 <= response.status_code < 500 and response.status_code != 408:
            status = "submission_failed"
    except httpx.RequestError:
        pass
    with request.app.state.db.connect() as connection:
        try:
            connection.execute("UPDATE video_tasks SET status = ?, upstream_id = ? WHERE id = ?", (status, upstream_id, task_id))
        except sqlite3.IntegrityError:
            # The same provider task cannot be assigned to a second business Key or charged twice.
            upstream_id, status = None, "submission_unknown"
            connection.execute("UPDATE video_tasks SET status = ? WHERE id = ?", (status, task_id))
        if status == "submission_failed":
            project_spend.release(connection, task_id)
    if upstream_id is None:
        raise _submission_error(status, task_id)
    return {"id": task_id}


def _replay(row: sqlite3.Row, fingerprint: str) -> dict:
    if row["request_hash"] != fingerprint:
        raise _error(409, "idempotency_conflict", "Idempotency-Key was already used with a different request")
    if row["upstream_id"]:
        return {"id": row["id"]}
    if row["status"] == "submitting":
        raise _error(409, "video_submission_pending", "Submission has not been confirmed", task_id=row["id"])
    raise _submission_error(row["status"], row["id"])


def _provider_result(data: dict, status: str) -> tuple[dict, int | None]:
    result = {}
    resolution = data.get("resolution")
    if isinstance(resolution, str):
        if resolution == "4K":
            resolution = "4k"
        if resolution in RESOLUTIONS:
            result["resolution"] = resolution
    ratio = data.get("ratio")
    if isinstance(ratio, str) and ratio in RATIOS:
        result["ratio"] = ratio
    duration = data.get("duration")
    if type(duration) is int and 0 < duration <= 30:
        result["duration"] = duration
    for field, minimum, maximum in (
        ("seed", -1, MAX_SEED), ("priority", 0, 9), ("frames", 1, 3600), ("framespersecond", 1, 120),
        ("execution_expires_after", 3600, 259200),
    ):
        value = data.get(field)
        if type(value) is int and minimum <= value <= maximum:
            result[field] = value
    for field in ("created_at", "updated_at"):
        timestamp = _provider_time(data.get(field))
        if timestamp is not None:
            result[field] = timestamp
    for field in ("draft", "generate_audio", "watermark"):
        value = data.get(field)
        if type(value) is bool:
            result[field] = value
    for field, allowed in (
        ("output_format", {"mp4", "mov"}), ("omni_reference_task_type", VIDEO_TASK_TYPES),
        ("service_tier", {"default"}),
    ):
        value = data.get(field)
        if isinstance(value, str) and value in allowed:
            result[field] = value
    tools = data.get("tools")
    if isinstance(tools, list) and any(
        isinstance(tool, dict) and tool.get("type") == "web_search" for tool in tools
    ):
        result["tools"] = [{"type": "web_search"}]
    if status == "succeeded":
        content = data.get("content")
        if isinstance(content, dict):
            urls = {
                field: content[field] for field in ("video_url", "last_frame_url")
                if isinstance(content.get(field), str) and is_public_https(content[field])
            }
            if urls:
                result["content"] = urls
        usage = data.get("usage")
        if isinstance(usage, dict):
            valid_usage = {field: usage[field] for field in ("completion_tokens", "total_tokens")
                           if type(usage.get(field)) is int and 0 <= usage[field] <= billing.MAX_TOKENS}
            tool_usage = usage.get("tool_usage")
            searches = tool_usage.get("web_search") if isinstance(tool_usage, dict) else None
            if type(searches) is int and 0 <= searches <= billing.MAX_TOKENS:
                valid_usage["tool_usage"] = {"web_search": searches}
            if valid_usage:
                result["usage"] = valid_usage
            return result, valid_usage.get("completion_tokens")
    if status == "failed":
        result["error"] = {"code": "video_generation_failed", "message": "Seedance could not generate the video"}
        upstream_error = data.get("error")
        code = upstream_error.get("code") if isinstance(upstream_error, dict) else None
        if isinstance(code, str) and code in TASK_TYPE_ERRORS:
            result["error"].update(provider_code=code, message=TASK_TYPE_ERRORS[code])
    return result, None


def _provider_time(value: object) -> int | None:
    now = datetime.now(timezone.utc)
    return value if type(value) is int and 0 < value <= now.timestamp() + 60 else None


def _provider_settlement_time(data: dict, created_at: str) -> str | None:
    updated_at = _provider_time(data.get("updated_at"))
    if updated_at is None:
        return None
    updated = datetime.fromtimestamp(updated_at, tz=timezone.utc)
    created = datetime.fromisoformat(created_at).replace(tzinfo=timezone.utc)
    if updated < created - timedelta(minutes=1):
        return None
    return updated.strftime("%Y-%m-%d %H:%M:%S")


def _record_charge(database: Database, settled: sqlite3.Row) -> None:
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        billing.record_task(connection, settled)


def _task_safety_params(connection: sqlite3.Connection, row: sqlite3.Row) -> dict[str, str]:
    identifier = row["safety_identifier_hash"]
    if not identifier:
        # Tasks predating automatic identifiers can outlive their creating key.
        customer = connection.execute(
            "SELECT id FROM customer_accounts WHERE project_id = ?", (row["project_id"],),
        ).fetchone()
        owner = BusinessPrincipal(row["project_id"], row["key_id"], customer["id"] if customer else None)
        identifier = owner.ark_user_identifier()
    return {"safety_identifier": identifier}


async def _refresh_task(app: FastAPI, row: sqlite3.Row, headers: dict[str, str]) -> None:
    with app.state.db.connect() as connection:
        connection.execute("UPDATE video_tasks SET last_polled_at = CURRENT_TIMESTAMP WHERE id = ?", (row["id"],))
        params = _task_safety_params(connection, row)
    try:
        response = await app.state.ark.get(f"{TASKS_PATH}/{row['upstream_id']}", headers=headers, params=params)
    except httpx.RequestError:
        raise _error(502, "video_status_unavailable", "Seedance task status is temporarily unavailable") from None
    if response.status_code == 404:
        with app.state.db.connect() as connection:
            missing = connection.execute("""
                UPDATE video_task_cancellations SET upstream_missing = 1
                WHERE task_id = ? AND attempted = 1 RETURNING task_id
            """, (row["id"],)).fetchone()
        if missing is not None:
            # A missing Ark task after DELETE is not evidence of cancellation or success.
            return
    data = _response_object(response) if response.is_success else {}
    upstream_status = data.get("status")
    status = UPSTREAM_STATES.get(upstream_status) if isinstance(upstream_status, str) else None
    if status is None or ("id" in data and data["id"] != row["upstream_id"]):
        raise _error(502, "video_status_unavailable", "Seedance task status is temporarily unavailable")
    result, output_tokens = _provider_result(data, status)
    settled_at = None
    if status in TERMINAL_STATES:
        settled_at = _provider_settlement_time(data, row["created_at"])
        if status != "succeeded" and settled_at is None:
            settled_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with app.state.db.connect() as connection:
        connection.execute("UPDATE video_task_cancellations SET upstream_missing = 0 WHERE task_id = ? AND upstream_missing = 1",
                           (row["id"],))
        settled = connection.execute(
            """UPDATE video_tasks
               SET status = ?, result_json = ?, output_tokens = ?, settled_at = ?
               WHERE id = ? AND (status = 'queued' OR (status = 'running' AND ? <> 'queued')) RETURNING *""",
            (status, json.dumps(result), output_tokens, settled_at, row["id"], status),
        ).fetchone()
        if settled is not None and status in TERMINAL_STATES:
            project_spend.settle_video(connection, settled)
    if settled is not None and status == "succeeded":
        try:
            await asyncio.to_thread(_record_charge, app.state.db, settled)
        except Exception:
            # Settlement remains available. The billing reconciliation pass can replay it.
            logger.warning("Could not record the charge for video task %s", row["id"])


async def poll_unfinished(app: FastAPI) -> int:
    """Refresh a bounded batch without blocking customer polling or resubmitting tasks."""
    try:
        headers = _ark_headers(app)
    except HTTPException:
        return 0
    with app.state.db.connect() as connection:
        pending = connection.execute(
            "SELECT * FROM video_tasks WHERE status IN ('queued', 'running') AND upstream_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM video_task_cancellations WHERE task_id = video_tasks.id AND upstream_missing = 1) "
            "ORDER BY COALESCE(last_polled_at, created_at), created_at, id LIMIT 20"
        ).fetchall()

    async def refresh(row: sqlite3.Row) -> None:
        try:
            await _refresh_task(app, row, headers)
        except HTTPException:
            pass  # Leave the current state intact so the next pass can retry the lookup.

    for offset in range(0, len(pending), 4):
        await asyncio.gather(*(refresh(row) for row in pending[offset:offset + 4]))
    return len(pending)


@router.get(TASKS_PATH + "/{task_id}")
async def get_task(request: Request, principal: SeedancePrincipal, task_id: str):
    row = _task(request, principal, task_id)
    if row["status"] not in ACTIVE_STATES:
        return _public_task(row)
    await _refresh_task(request.app, row, _ark_headers(request.app))
    return _public_task(_task(request, principal, task_id))
