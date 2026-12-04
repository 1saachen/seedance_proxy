from app.spend_estimates import (
    estimate_image, estimate_text, estimate_video, known_general_micros, known_video_micros,
)


TEXT = "doubao-seed-2-1-lite-260915"
IMAGE = "doubao-seedream-5-5-261028"
IMAGE_PRO = "doubao-seedream-5-0-pro-260628"
VIDEO = "doubao-seedance-2-5-260628"


def test_text_estimates_include_thinking_unless_combined_limit_or_disabled():
    assert estimate_text(TEXT, max_completion_tokens=100) == 839_131
    assert estimate_text(TEXT, max_tokens=100, thinking_disabled=True) == 839_131
    assert estimate_text(TEXT, max_tokens=100) == 1_546_920
    assert estimate_text(TEXT, thinking_disabled=True) == 849_920
    assert estimate_text("glm-5-4-261123", max_tokens=100) == 12_061_424
    assert estimate_text("glm-5-4-261123", max_completion_tokens=100) == 8_391_408
    assert estimate_text("unknown") is None


def test_image_estimates_conservatively_price_the_output_and_reference_images():
    assert estimate_image(IMAGE, 2, size="1024x1024") == 230_000
    assert estimate_image(IMAGE, 2, size="2K") == 620_000
    assert estimate_image(IMAGE, 0, size="3840x2160") == 520_000
    assert estimate_image(IMAGE_PRO, 2, size="1024x1024") == 320_000
    assert estimate_image("unknown", 0) is None


def test_video_estimate_uses_reference_allowance_and_declines_unpriced_options():
    args = {"upstream_model": VIDEO, "resolutions": ("480p",), "max_duration": 30, "output_duration": 4}
    assert estimate_video(**args, has_video_input=False) == 3_515_400
    assert estimate_video(**args, has_video_input=True) == 14_764_680
    assert estimate_video(**args, has_video_input=True, adaptive_ratio=True) is None
    assert estimate_video(**args, has_video_input=False, uses_tools=True) is None


def test_known_text_cost_uses_the_uncached_rate_when_cache_metering_is_missing():
    row = {"modality": "text", "upstream_model": TEXT, "prompt_tokens": 100, "cached_prompt_tokens": None,
           "completion_tokens": 40}
    assert known_general_micros(row) == 188
    assert known_general_micros({**row, "cached_prompt_tokens": 20}) == 176
    assert known_general_micros({**row, "completion_tokens": None}) is None


def test_known_video_cost_preserves_hold_for_incomplete_or_unpriced_evidence():
    row = {"upstream_model": VIDEO, "output_tokens": 100, "result_json": '{"resolution":"480p"}',
           "contains_video_input": 0}
    assert known_video_micros(row) == 7_000
    assert known_video_micros({**row, "contains_video_input": None}) is None
    assert known_video_micros({**row, "output_tokens": None}) is None
    assert known_video_micros({**row, "result_json": '{}'}) is None
    assert known_video_micros({
        **row, "result_json": '{"resolution":"480p","usage":{"tool_usage":{"web_search":1}}}',
    }) is None
