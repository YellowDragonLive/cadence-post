"""Neon-Step 2 验收测试：防坑多路对比器与实拍感评分单调性。"""

from __future__ import annotations

from pathlib import Path

from cadence_post.core.compare import compare_videos
from cadence_post.core.ffmpeg_utils import find_ffmpeg, run_cmd
from cadence_post.core.probe_and_verify import evaluate_realism, probe_media


def test_compare_mixed_fps_portrait_landscape_odd_size(
    landscape_video_4s: Path,
    portrait_vfr_video_4s: Path,
    tmp_path: Path,
) -> None:
    out_h = tmp_path / "cmp_hstack.mp4"
    res_h = compare_videos(
        [landscape_video_4s, portrait_vfr_video_4s],
        out_h,
        layout="hstack",
        fps=24,
        cell_size=(321, 181),  # 故意传奇数尺寸，校验自动偶数对齐
        labels=["横屏30fps", "竖屏VFR"],
        with_realism_badge=True,
    )
    assert res_h.ok, res_h.verify
    info_h = probe_media(out_h)
    assert abs(info_h.fps - 24.0) < 0.05
    assert info_h.width % 2 == 0 and info_h.height % 2 == 0
    assert info_h.width == 640 and info_h.height == 180
    assert info_h.nb_frames == 96

    out_v = tmp_path / "cmp_vstack.mp4"
    res_v = compare_videos(
        [landscape_video_4s, portrait_vfr_video_4s],
        out_v,
        layout="vstack",
        fps=24,
        cell_size=(240, 180),
        show_labels=False,
    )
    assert res_v.ok, res_v.verify
    info_v = probe_media(out_v)
    assert info_v.width == 240 and info_v.height == 360
    assert info_v.nb_frames == 96

    out_g = tmp_path / "cmp_grid3.mp4"
    res_g = compare_videos(
        [landscape_video_4s, portrait_vfr_video_4s, landscape_video_4s],
        out_g,
        layout="grid",
        fps=24,
        cell_size=(160, 120),
    )
    assert res_g.ok, res_g.verify
    info_g = probe_media(out_g)
    assert info_g.width == 320 and info_g.height == 240


def test_realism_score_monotonicity_and_ranking(
    landscape_video_4s: Path,
    tmp_path: Path,
) -> None:
    # 人工构造重度高斯模糊 + 亮度正弦闪烁退化样本
    degraded = tmp_path / "degraded_flicker_blur.mp4"
    ffmpeg = find_ffmpeg()
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(landscape_video_4s),
            "-vf",
            "gblur=sigma=4.0,eq=brightness='0.22*sin(2*PI*t*7)':eval=frame",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-an",
            str(degraded),
        ]
    )

    s_clean = evaluate_realism(landscape_video_4s)
    s_bad = evaluate_realism(degraded)
    assert s_clean.sharpness_score > s_bad.sharpness_score
    assert s_bad.flicker_score > s_clean.flicker_score
    assert s_clean.realism_index > s_bad.realism_index

    cmp_out = tmp_path / "cmp_rank.mp4"
    res = compare_videos(
        [degraded, landscape_video_4s],
        cmp_out,
        labels=["退化样本", "清晰稳定"],
        with_realism_badge=True,
    )
    assert res.ok
    rankings = res.detail["rankings"]
    assert rankings[0]["label"] == "清晰稳定"
    assert rankings[0]["realism_index"] > rankings[1]["realism_index"]
