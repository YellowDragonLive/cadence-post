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

