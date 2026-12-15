"""Tests for conversion profiles, filename rules, and skip logic."""

from backend.config import (
    ConversionProfile,
    PhotoConversionOptions,
    VideoConversionOptions,
    build_output_filename,
    get_builtin_profiles,
    video_already_has_target_suffix,
)
from backend.media_engine import evaluate_profile_skip_reason


def test_builtin_profiles_defaults() -> None:
    profiles = {p.id: p for p in get_builtin_profiles()}
    assert set(profiles.keys()) == {
        "immichslim_default",
        "4k_archival",
        "max_space_saver",
        "universal_compatibility",
    }

    d = profiles["immichslim_default"]
    assert d.photo.target_format == "heic"
    assert d.photo.quality == 85
    assert d.photo.max_resolution == "original"
    assert d.video.target_codec == "h265"
    assert d.video.max_resolution == "1080p"
    assert d.video.encoder_engine == "videotoolbox"
    assert d.video.vt_quality == 65
    assert d.video.hdr_mode == "preserve_10bit"
    assert d.video.audio_mode == "copy"
    assert d.video.suffix_mode == "codec_dynamic"
    assert d.live_photo.policy == "keep"

    ms = profiles["max_space_saver"]
    assert ms.photo.target_format == "avif"
    assert ms.photo.max_resolution == "12mp"
    assert ms.video.target_codec == "av1"
    assert ms.video.max_fps == 30
    assert ms.live_photo.policy == "strip"


def test_filename_builders_and_suffix_skip() -> None:
    profiles = {p.id: p for p in get_builtin_profiles()}
    default_p = profiles["immichslim_default"]
    av1_p = profiles["max_space_saver"]
    h264_p = profiles["universal_compatibility"]

    assert build_output_filename("IMG_1234.JPG", "photo", default_p) == "IMG_1234.heic"
    assert (
        build_output_filename("20201206_190341000_iOS.mov", "video", default_p)
        == "20201206_190341000_iOS_h265.mp4"
    )
    assert build_output_filename("clip.MOV", "video", av1_p) == "clip_av1.mp4"
    assert build_output_filename("clip.MOV", "video", h264_p) == "clip_h264.mp4"

    # Already has target suffix -> skip
    assert video_already_has_target_suffix("clip_h265.mp4", default_p.video) is True
    assert video_already_has_target_suffix("clip_H265.MP4", default_p.video) is True
    assert video_already_has_target_suffix("clip.mov", default_p.video) is False
    assert evaluate_profile_skip_reason("clip_h265.mp4", "video", default_p) is not None


def test_photo_skip_and_raw_policy() -> None:
    prof = ConversionProfile(
        id="test",
        name="Test",
        photo=PhotoConversionOptions(target_format="heic", raw_policy="skip"),
        video=VideoConversionOptions(),
    )
    assert evaluate_profile_skip_reason("photo.heic", "photo", prof) is not None
    assert evaluate_profile_skip_reason("photo.jpg", "photo", prof) is None
    assert evaluate_profile_skip_reason("raw.dng", "photo", prof) is not None

    prof.photo.raw_policy = "convert"
    assert evaluate_profile_skip_reason("raw.dng", "photo", prof) is None
