"""Public model aliases and the capabilities used for discovery and Key permissions."""
from dataclasses import asdict, dataclass


TEXT_MODELS = {
    "doubao-seed-2.1-lite": "doubao-seed-2-1-lite-260915",
    "doubao-seed-2.1-pro": "doubao-seed-2-1-pro-260915",
    "glm-5.4": "glm-5-4-261123",
}
IMAGE_MODELS = {
    "doubao-seedream-5.5": "doubao-seedream-5-5-261028",
    "doubao-seedream-5.0-pro": "doubao-seedream-5-0-pro-260628",
}

VARIANT_RESOLUTIONS = ("480p", "720p")
STANDARD_RESOLUTIONS = (*VARIANT_RESOLUTIONS, "1080p", "4k")
DRAFT_MODEL = "doubao-seedance-2.5"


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


def project_models(video_enabled: bool) -> list[dict]:
    models = [
        {"id": alias, "object": "model", "owned_by": "volcengine", "type": kind}
        for kind, entries in (("text", TEXT_MODELS), ("image", IMAGE_MODELS))
        for alias in entries
    ]
    if video_enabled:
        models.extend({"id": alias, "object": "model", "owned_by": "volcengine", "type": "video",
                       "video": asdict(model.video)} for alias, model in SEEDANCE_MODELS.items())
    return models
