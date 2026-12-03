"""Neon-Step 3/4 验收测试：多机位强拍混剪、Film Weave/动作触发风格化、WebGL2 后处理与 CLI。"""

from __future__ import annotations

from pathlib import Path

import pytest

from cadence_post.core.multicam import mix_multicam
from cadence_post.core.probe_and_verify import probe_media
from cadence_post.core.stylize import stylize_video
from cadence_post.types import TriggerWindow


def test_multicam_dissolve_guardrail(multicam_sources: tuple[Path, Path], tmp_path: Path) -> None:
    cam_a, cam_b = multicam_sources
    with pytest.raises(ValueError, match="dissolve"):
        mix_multicam(
            [cam_a, cam_b],
            tmp_path / "blocked_dissolve.mp4",
            mode="dissolve",
        )


def test_multicam_hard_and_hblur_exact_360_frames(
    multicam_sources: tuple[Path, Path],
    beat_wav_16s: Path,
    tmp_path: Path,
) -> None:
    cam_a, cam_b = multicam_sources

    out_hard = tmp_path / "mix_hard.mp4"
    res_hard = mix_multicam(
        [cam_a, cam_b],
        out_hard,
        audio_path=beat_wav_16s,
        target_duration_sec=15.0,
        fps=24,
        target_size=(360, 640),
        mode="hard",
        every_n_beats=4,
    )
    assert res_hard.ok, res_hard.verify
    assert res_hard.verify is not None
    assert res_hard.verify.nb_frames == 360
    assert (res_hard.verify.tail_yavg or 0.0) > 10.0
    assert (res_hard.verify.audio_corr or 0.0) > 0.98
    assert len(res_hard.detail["cut_centers_frames"]) >= 4

    out_hblur = tmp_path / "mix_hblur.mp4"
    res_hblur = mix_multicam(
        [cam_a, cam_b],
        out_hblur,
        audio_path=beat_wav_16s,
        target_duration_sec=15.0,
        fps=24,
        target_size=(360, 640),
        mode="hblur",
        trans_frames=4,
        every_n_beats=4,
    )
    assert res_hblur.ok, res_hblur.verify
    assert res_hblur.verify is not None
    assert res_hblur.verify.nb_frames == 360
    assert (res_hblur.verify.tail_yavg or 0.0) > 10.0
    assert (res_hblur.verify.audio_corr or 0.0) > 0.98


def test_stylize_film_weave_and_external_triggers(
    landscape_video_4s: Path,
    tmp_path: Path,
) -> None:
    out_weave = tmp_path / "stylized_weave.mp4"
    res_w = stylize_video(
        landscape_video_4s,
        out_weave,
        preset="film_weave",
    )
    assert res_w.ok, res_w.verify
    assert res_w.detail["trigger_count"] >= 2
    assert res_w.detail["peak_shift_cap_px"] <= 5
    assert res_w.detail["audio_accent_applied"] is False

    out_trig = tmp_path / "stylized_triggers.mp4"
    triggers = [
        TriggerWindow(start_sec=0.5, end_sec=0.85, intensity=0.9, label="kick"),
        TriggerWindow(start_sec=1.8, end_sec=2.15, intensity=1.0, label="spin"),
    ]
    res_t = stylize_video(
        landscape_video_4s,
        out_trig,
        preset="beat_punch",
        external_triggers=triggers,
        max_shift_px=12,  # 故意传超大值，校验 <=5px 硬上限护栏
    )
    assert res_t.ok, res_t.verify
    assert res_t.detail["trigger_count"] == 2
    assert res_t.detail["peak_shift_cap_px"] == 5
    assert res_t.detail["audio_accent_applied"] is True
    info_t = probe_media(out_trig)
    assert info_t.nb_frames == 120
