"""Neon-Step 2 验收测试：无损配乐 dub 与 framemd5 / 1kHz 互相关校验。"""

from __future__ import annotations

from pathlib import Path

from cadence_post.core.dub import dub_video
from cadence_post.core.ffmpeg_utils import find_ffmpeg, run_cmd
from cadence_post.core.probe_and_verify import audio_sample_correlation, probe_media


def _video_framemd5(video_path: Path) -> str:
    """提取纯视频流逐帧 MD5（验证 -c:v copy 零损封装）。"""
    ffmpeg = find_ffmpeg()
    proc = run_cmd([ffmpeg, "-v", "error", "-i", str(video_path), "-map", "0:v:0", "-f", "framemd5", "-"])
    return "\n".join(line for line in proc.stdout.splitlines() if not line.startswith("#"))


def test_dub_long_audio_trim_and_framemd5_lossless(
    landscape_video_4s: Path,
    beat_wav_16s: Path,
    tmp_path: Path,
) -> None:
    out_mp4 = tmp_path / "dub_trim.mp4"
    res = dub_video(
        landscape_video_4s,
        beat_wav_16s,
        out_mp4,
        audio_start_sec=2.0,
        fade_in_sec=0.1,
        fade_out_sec=0.3,
        verify=True,
    )
    assert res.ok, res.verify
    assert res.detail["branch"] == "trim"
    assert res.verify is not None
    assert res.verify.nb_frames == 120
    assert (res.verify.tail_yavg or 0.0) > 10.0
    assert (res.verify.audio_corr or 0.0) > 0.98

    # 画面像素必须 100% 零损透传
    assert _video_framemd5(out_mp4) == _video_framemd5(landscape_video_4s)


def test_dub_short_audio_apad_branch(
    landscape_video_4s: Path,
    beat_wav_2s: Path,
    tmp_path: Path,
) -> None:
    out_mp4 = tmp_path / "dub_apad.mp4"
    res = dub_video(
        landscape_video_4s,
        beat_wav_2s,
        out_mp4,
        audio_start_sec=0.0,
        fade_in_sec=0.05,
        fade_out_sec=0.25,
        verify=True,
    )
    assert res.ok, res.verify
    assert res.detail["branch"] == "apad"
    info = probe_media(out_mp4)
    assert info.nb_frames == 120
    assert info.has_audio
    # 前段 2s 有效音频与参考音频样本互相关 > 0.98
    corr = audio_sample_correlation(out_mp4, beat_wav_2s, sr=1000, trim_edge_sec=0.35)
    assert corr > 0.98
