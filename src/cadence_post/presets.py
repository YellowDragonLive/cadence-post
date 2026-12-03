"""cadence-post 内置预设档位（锁定甜点参数与安全默认值）。"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from cadence_post.types import PostFxSpec, StylizeSpec

# 真实感后期预设：默认锁定盲测定稿甜点档 sweetspot (film_grain.strength = 0.016)
POSTFX_PRESETS: dict[str, PostFxSpec] = {
    "sweetspot": PostFxSpec(
        preset="sweetspot",
        motion_blur_enabled=True,
        shutter_angle=216.0,
        mb_samples=9,
        mb_temporal_blend=0.12,
        film_grain_enabled=True,
        grain_strength=0.016,
        grain_size=1.25,
        hf_soften=0.04,
        optical_trio_enabled=True,
        vignette_strength=0.26,
        vignette_power=2.2,
        chromatic_px=1.4,
        halation_strength=0.18,
        seed=42,
    ),
    "clean": PostFxSpec(
        preset="clean",
        motion_blur_enabled=True,
        shutter_angle=180.0,
        mb_samples=7,
        mb_temporal_blend=0.08,
        film_grain_enabled=True,
        grain_strength=0.008,
        grain_size=1.15,
        hf_soften=0.02,
        optical_trio_enabled=True,
        vignette_strength=0.16,
        vignette_power=2.2,
        chromatic_px=0.8,
        halation_strength=0.10,
        seed=42,
    ),
    "vintage": PostFxSpec(
        preset="vintage",
        motion_blur_enabled=True,
        shutter_angle=216.0,
        mb_samples=9,
        mb_temporal_blend=0.14,
        film_grain_enabled=True,
        grain_strength=0.032,
        grain_size=1.40,
        hf_soften=0.06,
        optical_trio_enabled=True,
        vignette_strength=0.34,
        vignette_power=2.0,
        chromatic_px=2.2,
        halation_strength=0.26,
        seed=42,
    ),
}

# 节拍与动作风格化预设：默认主推 film_weave（互质微晃 + 能量克制色差）
STYLIZE_PRESETS: dict[str, StylizeSpec] = {
    "film_weave": StylizeSpec(
        preset="film_weave",
        weave_enabled=True,
        weave_zoom=1.02,
        weave_amp_px=2.0,
        chromatic_enabled=True,
        base_shift_px=1,
        max_shift_px=5,
        beat_threshold=0.40,
        accent_every_n_beats=4,
        punch_enabled=False,
        punch_zoom=1.04,
        punch_anchor_y=0.36,
        audio_accent_enabled=False,
    ),
    "beat_punch": StylizeSpec(
        preset="beat_punch",
        weave_enabled=True,
        weave_zoom=1.02,
        weave_amp_px=2.0,
        chromatic_enabled=True,
        base_shift_px=1,
        max_shift_px=5,
        beat_threshold=0.40,
        accent_every_n_beats=4,
        punch_enabled=True,
        punch_zoom=1.05,
        punch_anchor_y=0.36,
        audio_accent_enabled=True,
        bass_gain_db=5.0,
        bass_freq_hz=100.0,
    ),
    "action_trigger": StylizeSpec(
        preset="action_trigger",
        weave_enabled=True,
        weave_zoom=1.02,
        weave_amp_px=1.8,
        chromatic_enabled=True,
        base_shift_px=1,
        max_shift_px=5,
        beat_threshold=0.35,
        accent_every_n_beats=4,
        punch_enabled=False,
        punch_zoom=1.04,
        punch_anchor_y=0.36,
        audio_accent_enabled=False,
    ),
    "none": StylizeSpec(
        preset="none",
        weave_enabled=False,
        chromatic_enabled=False,
        punch_enabled=False,
        audio_accent_enabled=False,
    ),
}


def resolve_postfx_spec(
    preset: str | PostFxSpec = "sweetspot",
    **overrides: Any,
) -> PostFxSpec:
    """解析 PostFx 预设并合并显式覆盖项。"""
    if isinstance(preset, PostFxSpec):
        base = preset
    else:
        key = str(preset or "sweetspot").strip().lower()
        if key not in POSTFX_PRESETS:
            valid = ", ".join(sorted(POSTFX_PRESETS))
            raise ValueError(f"未知 PostFx 预设 '{preset}'，可选值: {valid}")
        base = POSTFX_PRESETS[key]

    clean_overrides = {k: v for k, v in overrides.items() if v is not None}
    if not clean_overrides:
        return base
    return replace(base, **clean_overrides)


def resolve_stylize_spec(
    preset: str | StylizeSpec = "film_weave",
    **overrides: Any,
) -> StylizeSpec:
    """解析风格化特效预设并合并显式覆盖项。"""
    if isinstance(preset, StylizeSpec):
        base = preset
    else:
        key = str(preset or "film_weave").strip().lower()
        if key not in STYLIZE_PRESETS:
            valid = ", ".join(sorted(STYLIZE_PRESETS))
            raise ValueError(f"未知 Stylize 预设 '{preset}'，可选值: {valid}")
        base = STYLIZE_PRESETS[key]

    clean_overrides = {k: v for k, v in overrides.items() if v is not None}
    if not clean_overrides:
        return base
    return replace(base, **clean_overrides)
