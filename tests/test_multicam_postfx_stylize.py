"""Neon-Step 3/4 验收测试：多机位强拍混剪、Film Weave/动作触发风格化、WebGL2 后处理与 CLI。"""

from __future__ import annotations

from pathlib import Path

import pytest

from cadence_post.cli import main as cli_main
from cadence_post.core.multicam import mix_multicam
from cadence_post.core.postfx_gpu import apply_postfx, batch_postfx, find_chrome, find_node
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


def test_postfx_static_image_skips_motion_blur_and_cpu_backend(
    sample_png: Path,
    tmp_path: Path,
) -> None:
    out_png = tmp_path / "img_fx.png"
    res = apply_postfx(
        sample_png,
        out_png,
        preset="sweetspot",
        backend="numpy_cpu",
        write_report=True,
    )
    assert res.ok, res.verify
    assert res.detail["is_image"] is True
    assert "motion_blur" not in res.detail["stages"]
    assert res.detail["stages"] == ["film_grain", "optical_trio"]
    assert res.detail["grain_strength"] == 0.016
    assert out_png.is_file()
    assert Path(res.detail["report_path"]).is_file()


def test_postfx_webgl2_gpu_end_to_end_real_chrome(
    postfx_clip_12f: Path,
    tmp_path: Path,
) -> None:
    assert find_chrome() is not None, "本机应具备 Chrome/Edge 以验证 WebGL2 GPU 真跑"
    assert find_node() is not None, "本机应具备 Node.js 以运行 WebGL2 驱动"

    out_mp4 = tmp_path / "gpu_postfx_12f.mp4"
    res = apply_postfx(
        postfx_clip_12f,
        out_mp4,
        preset="sweetspot",
        backend="webgl2_gpu",
        write_report=True,
    )
    assert res.ok, res.verify
    assert res.detail["backend"] == "webgl2_gpu"
    assert res.detail["stages"] == ["motion_blur", "film_grain", "optical_trio"]
    assert res.verify is not None
    assert res.verify.nb_frames == 12
    assert (res.verify.audio_corr or 0.0) > 0.98
    drv = res.detail["driver"]
    assert drv["backend"] == "webgl2_gpu"
    assert drv["summary"]["applied"] is True
    assert drv["summary"]["frames"] == 12
    assert drv["httpPort"] not in (9444, 9555)
    assert drv["cdpPort"] not in (9444, 9555)


def test_batch_postfx_dry_run_and_cli_smoke(
    fixtures_dir: Path,
    landscape_video_4s: Path,
    beat_wav_16s: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dry_res = batch_postfx(fixtures_dir, dry_run=True)
    assert dry_res.ok
    assert dry_res.detail["dry_run"] is True
    assert dry_res.detail["count"] >= 2

    # CLI score / verify / dub --json 冒烟
    rc_score = cli_main(["score", str(landscape_video_4s), "--json"])
    assert rc_score == 0
    out_txt = capsys.readouterr().out
    assert "realism_index" in out_txt

    rc_verify = cli_main(["verify", str(landscape_video_4s), "--expected-frames", "120", "--json"])
    assert rc_verify == 0

    dub_out = tmp_path / "cli_dub.mp4"
    rc_dub = cli_main(["dub", str(landscape_video_4s), str(beat_wav_16s), "-o", str(dub_out), "--json"])
    assert rc_dub == 0
    assert dub_out.is_file()
