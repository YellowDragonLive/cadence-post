"""v0.3.0 短视频四段式无缝延展（extend）与 TikTok 炫技大师（tiktok_master）测试。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from cadence_post import api
from cadence_post.cli import main as cli_main
from cadence_post.core.extend import plan_four_segment_extend
from cadence_post.core.tiktok_master import velocity_curve_source_frame


def test_plan_four_segment_extend_exact_frame_conservation() -> None:
    # 模拟 11s @ 24fps = 264 帧的平滑周期变化视频，目标延展至 20s = 480 帧
    rng = np.random.default_rng(42)
    base = rng.uniform(40, 200, size=(1, 16, 9)).astype(np.float32)
    t = np.linspace(0.0, 2.0 * np.pi, 264, dtype=np.float32)[:, None, None]
    thumbs = np.clip(base + 30.0 * np.sin(t), 0, 255)

    plan = plan_four_segment_extend(thumbs, fps=24, target_frames=480, mirror_zoom=True)
    total = sum(e - s for _name, s, e, _rev, _mz in plan.segments)
    assert total == 480
    assert len(plan.segments) == 4
    assert plan.segments[1][3] is True  # 第 2 段倒放 Boomerang
    assert plan.segments[2][4] is True  # 第 3 段镜像近景变奏


def test_velocity_curve_preserves_endpoints_and_bounds() -> None:
    anchors = [0.0, 0.5, 1.0, 1.5, 2.0]
    assert velocity_curve_source_frame(0, 24.0, anchors, 47) == 0
    assert velocity_curve_source_frame(47, 24.0, anchors, 47) == 47
    mid = velocity_curve_source_frame(6, 24.0, anchors, 47)  # 0.25s（拍中点）
    assert 0 <= mid <= 47


def test_extend_video_and_tiktok_master_end_to_end(
    landscape_video_4s: Path,
    beat_wav_16s: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CADENCE_POST_STATE_FILE", str(tmp_path / "ses_v03.json"))

    # 1) 4s 短片无缝延展至 8.0s (192 帧 @ 24fps) + 配乐
    ext_out = tmp_path / "ext_8s.mp4"
    res_ext = api.extend(
        landscape_video_4s,
        ext_out,
        target_duration_sec=8.0,
        fps=24,
        audio_path=beat_wav_16s,
    )
    assert res_ext.ok is True
    assert res_ext.verify is not None
    assert res_ext.verify.nb_frames == 192
    assert res_ext.verify.tail_yavg > 20.0
    assert res_ext.verify.audio_corr >= 0.95

    # 2) CLI `extend --tiktok` 一步延展 + 曲线变速/残影/频谱 HUD + 非黑尾 + 接触表
    tk_out = tmp_path / "ext_tiktok_6s.mp4"
    rc = cli_main(
        [
            "extend",
            str(landscape_video_4s),
            "-a",
            str(beat_wav_16s),
            "--duration",
            "6",
            "--fps",
            "24",
            "--tiktok",
            "-o",
            str(tk_out),
            "--sheet",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["detail"]["preset"] == "tiktok_master"
    assert payload["detail"]["velocity_curve"] is True
    assert payload["detail"]["ghost_clone"] is True
    assert payload["detail"]["hud_spectrum"] is True
    assert payload["verify"]["nb_frames"] == 144
    assert payload["verify"]["tail_yavg"] > 20.0
    sheet_png = Path(payload["detail"]["contact_sheet"])
    assert sheet_png.is_file() and sheet_png.stat().st_size > 2000
    sheet_png.unlink(missing_ok=True)
