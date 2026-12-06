"""Regressions for metadata-only remuxes of encoded and cropped HDR video."""
from fractions import Fraction

import pytest

from dragontools.worker.dv81_generation_service import _mkv_video_options, _verify_preserved_inventory


@pytest.mark.parametrize("enabled", [False, True])
def test_mkv_video_options_preserve_set_and_unset_track_flags(enabled):
    flags = {
        "default": "default-track-flag", "forced": "forced-display-flag",
        "comment": "commentary-flag",
        "hearing_impaired": "hearing-impaired-flag", "visual_impaired": "visual-impaired-flag",
        "descriptions": "text-descriptions-flag",
    }
    options = _mkv_video_options({"disposition": dict.fromkeys(flags, int(enabled))})
    for flag in flags.values():
        assert options[options.index("--" + flag) + 1] == f"0:{int(enabled)}"


@pytest.mark.parametrize("original,dub,value", [(1, 0, "0:1"), (0, 1, "0:0"), (0, 0, None)])
def test_original_language_flag_preserves_original_dubbed_and_unspecified(original, dub, value):
    options = _mkv_video_options({"disposition": {"original": original, "dub": dub}})
    if value is None:
        assert "--original-flag" not in options
    else:
        assert options[options.index("--original-flag") + 1] == value


@pytest.mark.parametrize("width,height,sar", [(3360, 1080, "4320:4319"), (1920, 1080, "1:1"), (720, 576, "16:15")])
def test_mkv_display_dimensions_preserve_exact_pixel_aspect_ratio(width, height, sar):
    options = _mkv_video_options(dict(width=width, height=height, sample_aspect_ratio=sar))
    dimensions = options[options.index("--display-dimensions") + 1].split(":", 1)[1]
    dw, dh = map(int, dimensions.split("x"))
    assert Fraction(dw * height, dh * width) == Fraction(sar.replace(":", "/"))


def test_metadata_verifier_still_rejects_lost_original_flag():
    before = dict(codec_type="video", disposition={"original": 1})
    after = {**before, "disposition": {"original": 0}}
    with pytest.raises(ValueError, match="Angaben der Videospur verändert"):
        _verify_preserved_inventory({"streams": [before]}, {"streams": [after]}, expect_dv=False)
