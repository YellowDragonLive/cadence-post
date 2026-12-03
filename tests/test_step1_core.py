"""Neon-Step 1 验收测试：类型预设、FFmpeg 工具、探测校验器与节拍桥接。"""

from __future__ import annotations

from pathlib import Path

from cadence_post.core.beat_bridge import analyze_beats_numpy_fallback, extract_beat_grid
from cadence_post.core.ffmpeg_utils import even_dim, ff_escape_filter_path, find_cjk_font
from cadence_post.core.probe_and_verify import (
    evaluate_realism,
    probe_media,
    probe_tail_luma,
    verify_output,
)
from cadence_post.presets import POSTFX_PRESETS, resolve_postfx_spec


def test_postfx_sweetspot_defaults_and_image_skip_mb() -> None:
    spec = resolve_postfx_spec("sweetspot")
    assert spec.grain_strength == 0.016
    assert spec.seed == 42
    assert POSTFX_PRESETS["clean"].grain_strength == 0.008
    assert POSTFX_PRESETS["vintage"].grain_strength == 0.032

    video_stages = [s["key"] for s in spec.to_stages(is_image=False)]
    image_stages = [s["key"] for s in spec.to_stages(is_image=True)]
    assert video_stages == ["motion_blur", "film_grain", "optical_trio"]
    assert image_stages == ["film_grain", "optical_trio"]


def test_ff_escape_filter_path_and_even_dim() -> None:
    escaped = ff_escape_filter_path(Path(r"C:\Windows\Fonts\msyh.ttc"))
    assert "\\" not in escaped.replace("\\:", "")
    assert "C\\:/Windows/Fonts/msyh.ttc" in escaped
    assert even_dim(721) == 720
    assert even_dim(1) == 2
    # Windows 下通常能探测到微软雅黑或黑体
    font = find_cjk_font()
    if font is not None:
        assert font.is_file()


def test_probe_verify_and_realism(landscape_video_4s: Path, sample_png: Path) -> None:
    v_info = probe_media(landscape_video_4s)
    assert v_info.exists and not v_info.is_image
    assert v_info.width == 320 and v_info.height == 180
    assert abs(v_info.fps - 30.0) < 0.1
    assert v_info.nb_frames == 120
    assert v_info.has_audio

    img_info = probe_media(sample_png)
    assert img_info.exists and img_info.is_image
    assert img_info.width == 256 and img_info.height == 256

    tail_y = probe_tail_luma(landscape_video_4s)
    assert tail_y > 10.0

    rep = verify_output(landscape_video_4s, expected_duration=4.0, expected_frames=120)
    assert rep.ok, rep.reasons

    score = evaluate_realism(landscape_video_4s)
    assert score.nb_frames == 120
    assert 0.0 <= score.realism_index <= 100.0
    assert score.sharpness_score > 0.5


def test_beat_bridge_cadence_cut_and_numpy_fallback(beat_wav_16s: Path) -> None:
    # 1. 验证优先联动 cadence-cut 成功且 BPM 接近 120
    grid_cc = extract_beat_grid(beat_wav_16s, every_n_beats=4, prefer_cadence_cut=True)
    assert grid_cc.source == "cadence_cut"
    assert abs(grid_cc.bpm - 120.0) < 2.5
    assert len(grid_cc.beats_sec) >= 24
    assert len(grid_cc.downbeats_sec) >= 6
    assert len(grid_cc.beat_strengths) == len(grid_cc.beats_sec)

    # 2. 验证纯 NumPy 兜底独立函数同样精确检测 120 BPM
    grid_np = analyze_beats_numpy_fallback(beat_wav_16s, every_n_beats=4)
    assert grid_np.source == "numpy_fallback"
    assert abs(grid_np.bpm - 120.0) < 3.0
    assert len(grid_np.beats_sec) >= 24
    assert len(grid_np.downbeats_sec) >= 6
