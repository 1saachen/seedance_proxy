"""Read-only model prices and request estimates for the customer workspace."""

import sqlite3
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import billing, general_billing, general_models, model_access, model_api, official_price_import, spend_estimates
from .accounts import CurrentCustomer
from .model_catalog import SeedanceModel
from .volcengine_prices import GENERAL_METERS


router = APIRouter(prefix="/api/customer", tags=["Customer billing"])


class EstimateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str = Field(min_length=1, max_length=80)


class TextEstimate(EstimateInput):
    modality: Literal["text"]
    input_tokens: int = Field(alias="inputTokens", ge=0, le=1_048_576)
    output_tokens: int = Field(alias="outputTokens", ge=1, le=327_680)


class ImageEstimate(EstimateInput):
    modality: Literal["image"]
    input_images: int = Field(default=0, alias="inputImages", ge=0, le=10)
    size: str | None = Field(default=None, pattern=r"^(?:1K|1\.5K|2K|[1-9][0-9]{0,5}x[1-9][0-9]{0,5})$")

    @model_validator(mode="after")
    def check_dimensions(self):
        if self.size and "x" in self.size:
            general_models.validate_image_dimensions(self.model, self.size)
        return self


class VideoEstimate(EstimateInput):
    modality: Literal["video"]
    duration: int
    resolution: Literal["480p", "720p", "1080p", "4k"]
    ratio: Literal["16:9", "9:16", "4:3", "3:4", "1:1", "21:9", "adaptive"] | None = None
    has_video_input: bool = Field(alias="hasVideoInput")
    task_type: Literal["reference", "edit", "extend"] | None = Field(default=None, alias="taskType")
    inherits_geometry: bool = Field(default=False, alias="inheritsGeometry")


def _result(status: str, detail: str, low: int | None = None, high: int | None = None) -> dict:
    return {"status": status, "minMicros": low, "maxMicros": high, "currency": "CNY", "detail": detail}


def _invalid_parameters() -> HTTPException:
    return HTTPException(422, {"code": "invalid_request", "message": "请检查模型和生成参数。"})


def _missing_price() -> dict:
    return _result("unavailable", "当前模型所需计价档位尚未配置生效价。")


def _general_estimate(
    connection: sqlite3.Connection, payload: TextEstimate | ImageEstimate, upstream: str, now: int, payable_bps: int,
) -> dict:
    if isinstance(payload, TextEstimate):
        quantities = {"input_tokens": payload.input_tokens, "output_tokens": payload.output_tokens}
        detail = f"按未命中缓存的输入 {payload.input_tokens:,} Token、含思考的总输出 {payload.output_tokens:,} Token 估算。"
    else:
        size = payload.size or "2K"
        # Ark's ordinary image generation defaults to 2K. Named sizes below use a
        # representative square output for selecting the expected pixel price tier.
        # https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh
        preset_side = {"1K": 1024, "1.5K": 1536, "2K": 2048}.get(size)
        if preset_side is None:
            width, height = map(int, size.split("x"))
            pixels = width * height
            dimension = size
        else:
            pixels = preset_side**2
            dimension = f"{size} 常见的 {preset_side}×{preset_side} 像素档"
        quantities = general_billing.image_quantities(GENERAL_METERS["image"][upstream], payload.input_images, [pixels])
        detail = f"按 {payload.input_images} 张参考图、生成 1 张 {dimension} 的图片估算，结算按实际输出像素分档。"
    _, numerator = general_billing.price_components(connection, payload.modality, upstream, now, quantities, {})
    if numerator is None:
        return _missing_price()
    _, amount = billing.charge_amounts(numerator, payable_bps)
    return _result("estimated", detail, amount, amount)


def _video_estimate(
    connection: sqlite3.Connection, payload: VideoEstimate, model: SeedanceModel, now: int, payable_bps: int,
) -> dict:
    if payload.inherits_geometry or payload.task_type in {"edit", "extend"} or (
        model.video.frame_ratio_adaptive and payload.has_video_input and payload.task_type is None
    ):
        return _result("unavailable", "输出宽高随参考素材确定，生成前暂无法估算。")
    rate = connection.execute("""
        SELECT unit_price_micros_per_million FROM video_prices
        WHERE upstream_model = ? AND resolution = ? AND contains_video_input = ? AND effective_at <= ?
        ORDER BY effective_at DESC LIMIT 1
    """, (model.upstream_id, payload.resolution, payload.has_video_input, now)).fetchone()
    if rate is None:
        return _missing_price()

    low_pixels, high_pixels = spend_estimates.video_pixel_range(
        payload.resolution, payload.ratio, seedance_20=payload.model.startswith("doubao-seedance-2.0"),
    )
    seconds = model.video.max_duration if payload.duration == -1 else payload.duration
    fps = spend_estimates.VIDEO_FPS
    divisor = spend_estimates.VIDEO_PIXELS_PER_TOKEN

    def estimated_amount(pixels: int, duration: int) -> int:
        tokens = (duration * pixels * fps + divisor - 1) // divisor
        return billing.charge_amounts(tokens * rate[0], payable_bps)[1]

    if payload.has_video_input:
        # The provider can apply a minimum token usage with reference video. Use the
        # model's full reference duration allowance and one second of output rounding.
        max_seconds = model.video.max_duration + seconds + 1
        detail = f"按参考视频总时长 {model.video.max_duration} 秒、输出 {seconds} 秒并预留 1 秒取整估算。实际用量含适用的最低 Token。"
        return _result("estimated", detail, None, estimated_amount(high_pixels, max_seconds))
    if payload.duration == -1:
        return _result("estimated", f"自动时长按模型最长输出 {seconds} 秒估算。", None, estimated_amount(high_pixels, seconds))
    ratio_label = "自动比例" if payload.ratio in (None, "adaptive") else payload.ratio
    detail = f"按 {seconds} 秒、{payload.resolution}、{ratio_label}、每秒 {fps} 帧估算。"
    return _result("estimated", detail, estimated_amount(low_pixels, seconds), estimated_amount(high_pixels, seconds))


def _project_payable_bps(connection: sqlite3.Connection, project_id: str, as_of: int) -> int | None:
    terms = connection.execute("""
        SELECT enabled, payable_bps FROM project_billing_terms
        WHERE project_id = ? AND effective_at <= ? ORDER BY effective_at DESC LIMIT 1
    """, (project_id, as_of)).fetchone()
    return terms["payable_bps"] if terms is not None and terms["enabled"] else None


@router.get("/prices")
def model_prices(request: Request, customer: CurrentCustomer) -> dict:
    now = int(time.time())
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        try:
            return official_price_import.project_catalog(
                connection, now, model_api.VIDEO_PRICE_MODELS,
                include_video=model_access.has_seedance_access(connection, customer.project_id),
                payable_bps=_project_payable_bps(connection, customer.project_id, now),
            )
        except official_price_import.CatalogIncompleteError:
            raise HTTPException(503, {"code": "price_catalog_unavailable", "message": "模型清单暂时无法加载。"}) from None


@router.post("/price-estimate")
def price_estimate(
    payload: Annotated[TextEstimate | ImageEstimate | VideoEstimate, Body(discriminator="modality")],
    request: Request, customer: CurrentCustomer,
) -> dict:
    now = int(time.time())
    with request.app.state.db.connect() as connection:
        connection.execute("BEGIN")
        if isinstance(payload, VideoEstimate):
            model_access.require_project_access(connection, customer.project_id)
            model = model_api.SEEDANCE_MODELS.get(payload.model)
            if model is None or payload.resolution not in model.video.resolutions:
                raise _invalid_parameters()
            if payload.duration != -1 and not 4 <= payload.duration <= model.video.max_duration:
                raise _invalid_parameters()
            if payload.task_type and not (model.video.frame_ratio_adaptive and payload.has_video_input):
                raise _invalid_parameters()
            if payload.task_type in {"edit", "extend"} and payload.ratio not in {None, "adaptive"}:
                raise _invalid_parameters()
            if payload.task_type == "edit" and payload.duration != -1:
                raise _invalid_parameters()
        else:
            registry = general_models.TEXT_MODELS if isinstance(payload, TextEstimate) else general_models.IMAGE_MODELS
            upstream = registry.get(payload.model)
            if upstream is None:
                raise _invalid_parameters()
        payable_bps = _project_payable_bps(connection, customer.project_id, now)
        if payable_bps is None:
            return _result("unbilled", "当前项目未启用客户计费。")
        if isinstance(payload, VideoEstimate):
            return _video_estimate(connection, payload, model, now, payable_bps)
        return _general_estimate(connection, payload, upstream, now, payable_bps)
