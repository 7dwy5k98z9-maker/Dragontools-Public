"""Persisted resolution choices for the ComfyUI HDR stage."""

PERFORMANCE = "performance"
BALANCED = "balanced"
MAXIMUM = "maximum"

HDR_PROCESSING_MODES = {
    PERFORMANCE: "Performance – HDR nach Downscaling",
    BALANCED: "Balanced – HDR in Zwischenauflösung",
    MAXIMUM: "Maximum Quality – HDR vor Downscaling",
}
HDR_PROCESSING_HEIGHTS = (1080, 1440, 2160)
DEFAULT_HDR_PROCESSING_HEIGHT = 1440


def hdr_processing_mode(options):
    value = str(options.get("comfyui_hdr_resolution_mode") or "").strip().casefold()
    return value if value in HDR_PROCESSING_MODES else PERFORMANCE


def hdr_processing_height(value):
    return next((height for height in HDR_PROCESSING_HEIGHTS if str(height) == str(value)), DEFAULT_HDR_PROCESSING_HEIGHT)
