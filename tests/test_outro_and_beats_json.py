"""测试 cadence-post 短视频自然收尾引擎 (reverb_freeze / speed_ramp_freeze / seamless_loop) 与 cadence_beats.v1 读取。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from cadence_post import api
from cadence_post.core.beat_bridge import load_beats_json
from cadence_post.core.ffmpeg_utils import find_ffmpeg


def _make_test_clip(path: Path, *, dur: float = 3.0) -> Path:
    ff = find_ffmpeg()
    subprocess.run(
        [
            ff,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=320x480:rate=24:duration={dur}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={dur}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )
    return path


def test_load_beats_json_v1(tmp_path: Path) -> None:
    bp = tmp_path / "beats.json"
    bp.write_text(
        json.dumps(
            {
                "schema": "cadence_beats.v1",
                "bpm": 106.0,
                "phase_sec": 0.12,
                "beats_sec": [0.12, 0.68, 1.25, 1.81, 2.38, 2.95],
                "downbeats_sec": [0.12, 2.38],
            }
        ),
        encoding="utf-8",
    )
    grid = load_beats_json(bp)
    assert grid.bpm == 106.0
    assert grid.source == "beats_json"
    assert len(grid.beats_sec) == 6
    assert grid.downbeats_sec == [0.12, 2.38]


def test_outro_all_three_modes(tmp_path: Path) -> None:
    src = _make_test_clip(tmp_path / "src.mp4", dur=3.0)
    bp = tmp_path / "beats.json"
    bp.write_text(
        json.dumps({"schema": "cadence_beats.v1", "bpm": 120.0, "beats_sec": [0.5, 1.0, 1.5, 2.0, 2.5, 2.85]}),
        encoding="utf-8",
    )

    r1 = api.outro(src, tmp_path / "out_reverb.mp4", mode="reverb_freeze", beats_json=bp, freeze_sec=0.80)
    assert r1.ok and r1.verify is not None and r1.verify.ok
    assert r1.detail["tail_sec"] >= 0.75
    # 实测核验混响尾音中后段 [cut+0.25s .. cut+0.68s] 具备真实非静音衰减能量
    from cadence_post.core.probe_and_verify import _decode_pcm_f32_temp
    import numpy as np

    pcm = _decode_pcm_f32_temp(tmp_path / "out_reverb.mp4", sr=4000, start_sec=float(r1.detail["cut_sec"]) + 0.25)
    mid_tail = pcm[: int(0.42 * 4000)]
    rms = float(np.sqrt(np.mean(mid_tail * mid_tail))) if mid_tail.size > 0 else 0.0
    assert rms > 1e-3, f"混响尾音后半段疑似静音 (RMS={rms:.6f})"

    r2 = api.outro(src, tmp_path / "out_ramp.mp4", mode="speed_ramp_freeze")
    assert r2.ok and r2.verify is not None and r2.verify.ok
    assert r2.detail["total_duration_sec"] > 3.5

    r3 = api.outro(src, tmp_path / "out_loop.mp4", mode="seamless_loop")
    assert r3.ok and r3.verify is not None and r3.verify.ok


def test_stylize_cli_film_weave_and_clean_natural_tail(tmp_path: Path) -> None:
    """回归验证 stylize CLI 在 film_weave 与 tiktok_master --clean --outro natural_tail 下均零崩溃且混入收口音轨。"""
    from cadence_post.cli import main as cli_main
    from cadence_post.core.probe_and_verify import probe_media

    src = _make_test_clip(tmp_path / "src_cli.mp4", dur=2.5)
    out_fw = tmp_path / "out_fw.mp4"
    out_tk = tmp_path / "out_tk_clean.mp4"

    rc1 = cli_main(["stylize", str(src), "-o", str(out_fw), "--preset", "film_weave", "--outro", "natural_tail", "--no-sheet", "--json"])
    assert rc1 == 0 and out_fw.is_file() and probe_media(out_fw).has_audio

    rc2 = cli_main(["stylize", str(src), "-o", str(out_tk), "--preset", "tiktok_master", "--clean", "--outro", "natural_tail", "--no-sheet", "--json"])
    assert rc2 == 0 and out_tk.is_file() and probe_media(out_tk).has_audio


def test_resolve_outro_profile_matrix() -> None:
    """校验多平台 auto 路由、原生真结尾拦截与各档位映射契约。"""
    from cadence_post.core.outro_stage import resolve_outro_profile

    # 竖屏 9:16 15s -> douyin_snap
    r_dy = resolve_outro_profile("auto", width=720, height=1280, duration_sec=15.0)
    assert r_dy["profile"] == "douyin_snap"
    assert r_dy["mode"] == "douyin_snap"
    assert r_dy["use_native_tail"] is False

    # 横屏 16:9 50s -> bilibili_stage (默认 log_fade)
    r_bili = resolve_outro_profile("auto", width=1920, height=1080, duration_sec=50.0)
    assert r_bili["profile"] == "bilibili_stage"
    assert r_bili["mode"] == "musical_log_fade"
    assert r_bili["use_native_tail"] is False

    # 横屏 16:9 50s + reverb_throw -> stage_reverb_throw
    r_rev = resolve_outro_profile(
        "auto", width=1920, height=1080, duration_sec=50.0, stage_audio_style="reverb_throw", curtain_sec=3.5
    )
    assert r_rev["profile"] == "bilibili_stage"
    assert r_rev["mode"] == "stage_reverb_throw"
    assert r_rev["curtain_sec"] == 3.5

    # 原曲自带真结尾 has_tail_decay=True -> 强制轻柔原声收口
    r_nat = resolve_outro_profile("bilibili_stage", width=1920, height=1080, duration_sec=60.0, has_tail_decay=True)
    assert r_nat["profile"] == "bilibili_stage"
    assert r_nat["mode"] == "douyin_snap"
    assert r_nat["curtain_sec"] == 0.35
    assert r_nat["use_native_tail"] is True

    # douyin_loop / ai_ref
    assert resolve_outro_profile("douyin_loop", width=720, height=1280, duration_sec=15.0)["mode"] == "seamless_loop"
    r_ai = resolve_outro_profile("ai_ref", width=720, height=1280, duration_sec=10.0)
    assert r_ai["mode"] == "douyin_snap" and r_ai["curtain_sec"] == 0.08


def test_stage_outro_modes_and_waveform_energy(tmp_path: Path) -> None:
    """验证 douyin_snap / musical_log_fade / stage_reverb_throw 端到端合成与实测波形衰减曲线。"""
    import numpy as np

    from cadence_post.core.probe_and_verify import _decode_pcm_f32_temp

    src = _make_test_clip(tmp_path / "src_5s.mp4", dur=5.0)
    sr = 4000

    def _seg_rms(path: Path, t0: float, dur: float) -> float:
        pcm = _decode_pcm_f32_temp(path, sr=sr, start_sec=t0)
        seg = pcm[: max(1, int(dur * sr))]
        return float(np.sqrt(np.mean(seg * seg))) if seg.size > 0 else 0.0

    # 1. douyin_snap
    out_snap = tmp_path / "out_snap.mp4"
    r_snap = api.outro(src, out_snap, mode="douyin_snap")
    assert r_snap.ok and r_snap.verify is not None and r_snap.verify.ok
    assert r_snap.detail["mode"] == "douyin_snap"

    # 2. musical_log_fade: 末 2.0s 三段 RMS 严格单调递减且中段清晰可闻
    out_fade = tmp_path / "out_log_fade.mp4"
    r_fade = api.outro(src, out_fade, mode="musical_log_fade", curtain_sec=2.0)
    assert r_fade.ok and r_fade.verify is not None and r_fade.verify.ok
    cut_fade = float(r_fade.detail["cut_sec"])
    curt_fade = float(r_fade.detail["curtain_sec"])
    rms_early = _seg_rms(out_fade, cut_fade + curt_fade * 0.15, 0.20)
    rms_mid = _seg_rms(out_fade, cut_fade + curt_fade * 0.45, 0.20)
    rms_late = _seg_rms(out_fade, cut_fade + curt_fade * 0.80, 0.20)
    assert rms_early > rms_mid > rms_late > 1e-4, (
        f"musical_log_fade 末段应严格单调递减且平滑归零: early={rms_early:.5f}, mid={rms_mid:.5f}, late={rms_late:.5f}"
    )
    assert rms_mid > rms_early * 0.25, f"musical_log_fade 中段掉光过快: early={rms_early:.5f}, mid={rms_mid:.5f}"

    # 3. stage_reverb_throw: 中段具真实混响余韵且末尾显著衰减
    out_rev = tmp_path / "out_stage_rev.mp4"
    r_rev = api.outro(src, out_rev, mode="stage_reverb_throw", curtain_sec=2.0)
    assert r_rev.ok and r_rev.verify is not None and r_rev.verify.ok
    cut_rev = float(r_rev.detail["cut_sec"])
    rms_rev_mid = _seg_rms(out_rev, cut_rev + 0.40, 0.70)
    rms_rev_end = _seg_rms(out_rev, cut_rev + 1.65, 0.25)
    assert rms_rev_mid > 1e-3, f"stage_reverb_throw 中段疑似静音 (RMS={rms_rev_mid:.6f})"
    assert rms_rev_mid > rms_rev_end * 1.5, (
        f"stage_reverb_throw 末尾未显著衰减: mid={rms_rev_mid:.5f}, end={rms_rev_end:.5f}"
    )


def test_outro_native_tail_and_cli_stage_reverb(tmp_path: Path) -> None:
    """验证 beats_json has_tail_decay=true 原声收口与 CLI outro --profile 端到端通过。"""
    import cadence_post
    from cadence_post.cli import main as cli_main

    assert hasattr(cadence_post, "outro")

    src = _make_test_clip(tmp_path / "src_cli_stage.mp4", dur=5.0)
    bp = tmp_path / "beats_tail.json"
    bp.write_text(
        json.dumps({"schema": "cadence_beats.v1", "bpm": 120.0, "beats_sec": [0.5, 1.0], "has_tail_decay": True}),
        encoding="utf-8",
    )

    out_nat = tmp_path / "out_native_tail.mp4"
    r_nat = api.outro(src, out_nat, profile="bilibili_stage", beats_json=bp, curtain_sec=2.0)
    assert r_nat.ok and r_nat.verify is not None and r_nat.verify.ok
    assert r_nat.detail["use_native_tail"] is True
    assert r_nat.detail["mode"] == "douyin_snap"

    # profile="none" 兼容直通，不抛 ValueError 并按原 mode 执行
    out_none = tmp_path / "out_profile_none.mp4"
    r_none = api.outro(src, out_none, mode="douyin_snap", profile="none")
    assert r_none.ok and r_none.verify is not None and r_none.verify.ok
    assert r_none.detail["mode"] == "douyin_snap"
    assert r_none.detail["profile"] is None

    out_cli = tmp_path / "out_cli_rev.mp4"
    rc = cli_main(
        [
            "outro",
            str(src),
            "-o",
            str(out_cli),
            "--profile",
            "bilibili_stage",
            "--stage-audio",
            "reverb_throw",
            "--curtain-sec",
            "2.0",
            "--no-sheet",
            "--json",
        ]
    )
    assert rc == 0 and out_cli.is_file()


