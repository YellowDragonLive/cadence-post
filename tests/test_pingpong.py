"""cadence-post pingpong（1080p 电影调色 + 去重单帧正放/倒放零缝无限循环）单测与边界测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import cadence_post as cp
from cadence_post.cli import main as cli_main
from cadence_post.core.ffmpeg_utils import find_ffmpeg, find_ffprobe, run_cmd
from cadence_post.core.pingpong import (
    PINGPONG_GRADE_PRESETS,
    _count_video_packets,
    build_dedup_pingpong_filter,
    build_grade_filter,
)


def _make_synth_clip(
    tmp_path: Path,
    *,
    vid_dur: float = 1.5,
    aud_dur: float = 1.5,
    fps: int = 24,
    name: str = "clip",
) -> tuple[Path, Path]:
    ff = find_ffmpeg()
    vid = tmp_path / f"{name}_raw.mp4"
    aud = tmp_path / f"{name}_bgm.wav"
    run_cmd(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=360x640:rate={fps}:duration={vid_dur}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(vid),
        ]
    )
    run_cmd(
        [
            ff,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={aud_dur}",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(aud),
        ]
    )
    return vid, aud


def test_dedup_pingpong_filter_bounds_and_validation() -> None:
    fc = build_dedup_pingpong_filter(300)
    assert "trim=start_frame=1:end_frame=299" in fc
    assert "reverse[rev]" in fc
    assert "concat=n=2:v=1:a=0" in fc

    with pytest.raises(ValueError):
        build_dedup_pingpong_filter(3)


def test_grade_filter_presets_and_even_dim() -> None:
    for preset in PINGPONG_GRADE_PRESETS:
        vf = build_grade_filter(
            src_dur_sec=10.04,
            target_loop_sec=10.0,
            preset=preset,
            width=719,
            height=1281,
            fps=30,
        )
        assert "setpts=" in vf and "(PTS-STARTPTS)" in vf
        assert "scale=718:1280:flags=lanczos" in vf
        assert "setsar=1" in vf
        assert "fps=30" in vf

    with pytest.raises(ValueError):
        build_grade_filter(src_dur_sec=10.0, target_loop_sec=10.0, preset="invalid_preset")
    with pytest.raises(ValueError):
        build_grade_filter(src_dur_sec=0.0, target_loop_sec=10.0)
    with pytest.raises(ValueError):
        build_grade_filter(src_dur_sec=10.0, target_loop_sec=10.0, width=0, height=1920)


def test_api_pingpong_default_30fps_exact_2n_minus_2_frames(tmp_path: Path) -> None:
    """回归阻断项 #1：默认 30fps（1.5s=45f -> 2N-2=88f）落盘严守 88 帧，绝不因微秒截断丢尾帧。"""
    vid, aud = _make_synth_clip(tmp_path, vid_dur=1.5, aud_dur=1.5, fps=24, name="fps30")
    out_pp = tmp_path / "out_pp_30fps.mp4"
    out_1x = tmp_path / "out_1x_30fps.mp4"

    res = cp.pingpong(
        vid,
        out_pp,
        audio_path=aud,
        single_out=out_1x,
        loop_sec=1.5,
        preset="golden_sunset",
        size=(360, 640),
        fps=30,
        encoder="libx264",
        verify=True,
    )
    assert res.ok, f"pingpong failed: {res.to_dict()}"
    assert out_pp.is_file() and out_1x.is_file()
    ffprobe = find_ffprobe()
    actual_1x = _count_video_packets(ffprobe, out_1x)
    actual_pp = _count_video_packets(ffprobe, out_pp)
    assert actual_1x == 45
    assert actual_pp == 88
    assert res.detail["pingpong_frames"] == 88
    assert res.verify is not None and res.verify.ok


def test_api_pingpong_short_audio_padded_never_truncates_video(tmp_path: Path) -> None:
    """回归阻断项 #2：音频短于 loop_sec 时自动 apad 补齐，绝不腰斩视频帧数。"""
    vid, short_aud = _make_synth_clip(tmp_path, vid_dur=1.5, aud_dur=0.5, fps=24, name="short_aud")
    out_pp = tmp_path / "out_short_aud.mp4"

    res = cp.pingpong(
        vid,
        out_pp,
        audio_path=short_aud,
        loop_sec=1.5,
        preset="none",
        size=(360, 640),
        fps=30,
        encoder="libx264",
        verify=True,
    )
    assert res.ok, f"short audio pingpong failed: {res.to_dict()}"
    assert _count_video_packets(find_ffprobe(), out_pp) == 88


def test_api_pingpong_rejects_silent_video_as_audio(tmp_path: Path) -> None:
    """传入无音轨视频作 -a 时立即前置抛出清晰 ValueError。"""
    vid, _ = _make_synth_clip(tmp_path, vid_dur=1.0, aud_dur=1.0, fps=20, name="no_aud")
    with pytest.raises(ValueError, match="音轨"):
        cp.pingpong(vid, tmp_path / "fail.mp4", audio_path=vid, size=(360, 640), fps=20)


def test_cli_pingpong_json_and_contact_sheet(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    vid, aud = _make_synth_clip(tmp_path, vid_dur=0.8, aud_dur=0.8, fps=20, name="cli")
    out_pp = tmp_path / "cli_pp.mp4"
    rc = cli_main(
        [
            "pingpong",
            str(vid),
            "-a",
            str(aud),
            "-o",
            str(out_pp),
            "--preset",
            "neutral_film",
            "--size",
            "360x640",
            "--fps",
            "15",
            "--encoder",
            "libx264",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["command"] == "pingpong"
    assert Path(payload["output_path"]).is_file()
    assert payload["detail"].get("contact_sheet")
    assert Path(payload["detail"]["contact_sheet"]).is_file()
