"""Reserve and measure online inference at the pinned Ark list prices."""

from collections.abc import Iterable
import json
import sqlite3

from .billing import MAX_TOKENS, TOKEN_UNIT
from .general_billing import IMAGE_SIZE, MEDIUM_IMAGE_PIXELS, SMALL_IMAGE_PIXELS, image_output_pixels
from .volcengine_prices import GENERAL_METERS, GENERAL_PRICES, PUBLIC_PRICES


# Maximum input and reasoning tokens for each pinned Ark text model.
TEXT_LIMITS = {
    "doubao-seed-2-1-lite-260915": (1_048_576, 262_144),
    "doubao-seed-2-1-pro-260915": (1_048_576, 262_144),
    "glm-5-4-261123": (1_048_576, 131_072),
}
DEFAULT_ANSWER_TOKENS = 4096

# Fixed output dimensions from https://docs.volcengine.com/docs/ark/create-video-generation-task-api?lang=zh
VIDEO_RATIO_PIXELS = {
    "480p": {"16:9": 854 * 480, "4:3": 752 * 560, "1:1": 640**2, "21:9": 992 * 432},
    "720p": {"16:9": 1280 * 720, "4:3": 1112 * 834, "1:1": 960**2, "21:9": 1470 * 630},
    "1080p": {"16:9": 1920 * 1080, "4:3": 1664 * 1248, "1:1": 1440**2, "21:9": 2206 * 946},
    "4k": {"16:9": 3840 * 2160, "4:3": 3326 * 2494, "1:1": 2880**2, "21:9": 4398 * 1886},
}
# Existing project budget reservation values. Playground quotes use the selected ratio.
VIDEO_PIXELS = {"480p": 992 * 432, "720p": 1470 * 630, "1080p": 2206 * 946, "4k": 3326 * 2494}
VIDEO_FPS = 24
VIDEO_PIXELS_PER_TOKEN = 1024


def video_pixel_range(resolution: str, ratio: str | None, *, seedance_20: bool) -> tuple[int, int]:
    counts = VIDEO_RATIO_PIXELS[resolution]
    if seedance_20 and resolution == "480p":
        counts = {**counts, "16:9": 864 * 496}
    if ratio in (None, "adaptive"):
        return min(counts.values()), max(counts.values())
    landscape = {"9:16": "16:9", "3:4": "4:3"}.get(ratio, ratio)
    return counts[landscape], counts[landscape]


def _ceil_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def _text_micros(model: str, prompt_tokens: int, cached_tokens: int, completion_tokens: int) -> int:
    input_rate = GENERAL_PRICES["text", model, "input_tokens"].price_micros
    cache_rate = GENERAL_PRICES["text", model, "cached_input_tokens"].price_micros
    output_rate = GENERAL_PRICES["text", model, "output_tokens"].price_micros
    total = (prompt_tokens - cached_tokens) * input_rate + cached_tokens * cache_rate + completion_tokens * output_rate
    return _ceil_div(total, TOKEN_UNIT)


def estimate_text(
    upstream_model: str, *, max_tokens: int | None = None, max_completion_tokens: int | None = None,
    thinking_disabled: bool = False,
) -> int | None:
    limits = TEXT_LIMITS.get(upstream_model)
    if limits is None:
        return None
    input_limit, reasoning_limit = limits
    # Ark caps answer and reasoning together only for max_completion_tokens. Without the
    # upstream tokenizer, reserve the documented input limit at the uncached rate.
    output_limit = max_completion_tokens
    if output_limit is None:
        output_limit = max_tokens if max_tokens is not None else DEFAULT_ANSWER_TOKENS
        if not thinking_disabled:
            output_limit += reasoning_limit
    return _text_micros(upstream_model, input_limit, 0, output_limit)


def _image_micros(model: str, input_count: int, output_pixels: Iterable[int | None]) -> int:
    meters = GENERAL_METERS["image"][model]
    if "additional_input_image" in meters:
        input_meter = "additional_input_image"
        input_count = max(0, input_count - 1)
    else:
        input_meter = "input_image"
    total = input_count * GENERAL_PRICES["image", model, input_meter].price_micros
    for pixels in output_pixels:
        if pixels is None:
            total += max(GENERAL_PRICES["image", model, meter].price_micros for meter in meters if meter != input_meter)
            continue
        if pixels <= SMALL_IMAGE_PIXELS:
            meter = "output_image_up_to_2_61m"
        elif input_meter == "additional_input_image":
            meter = "output_image_over_2_61m"
        elif pixels <= MEDIUM_IMAGE_PIXELS:
            meter = "output_image_2_61m_to_4_63m"
        else:
            meter = "output_image_4_63m_to_8_30m"
        total += GENERAL_PRICES["image", model, meter].price_micros
    return total


def estimate_image(upstream_model: str, input_count: int, *, size: str | None = None) -> int | None:
    if upstream_model not in GENERAL_METERS["image"]:
        return None
    # Only single-image generation is allowed by the relay. Model-selected dimensions
    # can vary, so reserve the highest output tier without an exact W×H request.
    match = IMAGE_SIZE.fullmatch(size) if size is not None else None
    pixels = int(match[1]) * int(match[2]) if match is not None else None
    return _image_micros(upstream_model, input_count, (pixels,))


def estimate_video(
    upstream_model: str, resolutions: Iterable[str], max_duration: int, *, has_video_input: bool,
    output_duration: int | None = None, adaptive_ratio: bool = False, uses_tools: bool = False,
) -> int | None:
    # Adaptive generation that selects a listed ratio is estimated like a fixed ratio.
    # Callers set adaptive_ratio only when output inherits geometry from a source file.
    if adaptive_ratio or uses_tools:
        return None
    seconds = output_duration if output_duration is not None and output_duration > 0 else max_duration
    # Ark prices the sum of reference and output duration. Reserve the entire reference
    # duration allowance (30s for 2.5, 15s for 2.0), including any minimum-token effect.
    # Allow an extra second because Ark reports rounded-down output duration.
    seconds += 1 + (max_duration if has_video_input else 0)
    estimates = []
    for resolution in resolutions:
        rate = PUBLIC_PRICES.get((upstream_model, resolution, has_video_input))
        if rate is None or resolution not in VIDEO_PIXELS:
            return None
        tokens = _ceil_div(seconds * VIDEO_PIXELS[resolution] * VIDEO_FPS, VIDEO_PIXELS_PER_TOKEN)
        estimates.append(_ceil_div(tokens * rate, TOKEN_UNIT))
    return max(estimates, default=None)


def _known_count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


def known_general_micros(row: sqlite3.Row) -> int | None:
    model = row["upstream_model"]
    if row["modality"] == "text" and model in TEXT_LIMITS:
        prompt = _known_count(row["prompt_tokens"])
        output = _known_count(row["completion_tokens"])
        cached = _known_count(row["cached_prompt_tokens"])
        if prompt is None or output is None or (cached is not None and cached > prompt):
            return None
        # If Ark omitted caching details, price all reported prompt tokens as uncached.
        return _text_micros(model, prompt, cached or 0, output)
    if row["modality"] == "image" and model in GENERAL_METERS["image"]:
        inputs = _known_count(row["input_images"])
        generated = _known_count(row["generated_images"])
        pixels = image_output_pixels(row["image_sizes_json"], generated)
        if inputs is not None and pixels is not None:
            return _image_micros(model, inputs, pixels)
    return None


def known_video_micros(row: sqlite3.Row) -> int | None:
    tokens = _known_count(row["output_tokens"])
    has_video_input = row["contains_video_input"]
    if tokens is None or has_video_input not in (0, 1):
        return None
    try:
        result = json.loads(row["result_json"])
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(result, dict) or not isinstance(resolution := result.get("resolution"), str):
        return None
    usage = result.get("usage")
    tool_usage = usage.get("tool_usage") if isinstance(usage, dict) else None
    if (isinstance(tool_usage, dict) and tool_usage.get("web_search")) or (result.get("tools") and tool_usage is None):
        return None
    rate = PUBLIC_PRICES.get((row["upstream_model"], resolution.lower(), bool(has_video_input)))
    return _ceil_div(tokens * rate, TOKEN_UNIT) if rate is not None else None
