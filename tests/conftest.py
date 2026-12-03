"""cadence-post 测试公共夹具：动态合成标准音视频与图片测试素材。"""

from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest


def _ffmpeg_exe() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    from cadence_post.core.ffmpeg_utils import find_ffmpeg

    return find_ffmpeg()


def _run_ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(
        [_ffmpeg_exe(), "-y", "-v", "error", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"测试夹具合成失败: {proc.stderr}")


def _write_beat_wav(path: Path, duration_sec: float, bpm: float = 120.0, sr: int = 22050) -> Path:
    n = int(round(duration_sec * sr))
    t = np.arange(n, dtype=np.float64) / float(sr)
    # 柔和旋律底噪便于样本相关性区分
    sig = 0.18 * np.sin(2.0 * np.pi * 330.0 * t) + 0.12 * np.sin(2.0 * np.pi * 495.0 * t)
    period = 60.0 / bpm
    beat_idx = 0
    while beat_idx * period < duration_sec - 0.05:
        bt = beat_idx * period
        accent = 1.0 if beat_idx % 4 == 0 else 0.72
        mask = (t >= bt) & (t < bt + 0.14)
        dt = t[mask] - bt
        kick = accent * 0.65 * np.sin(2.0 * np.pi * 72.0 * dt) * np.exp(-dt * 22.0)
        sig[mask] += kick
        beat_idx += 1
    sig = np.clip(sig, -0.95, 0.95)
    pcm = (sig * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


@pytest.fixture(scope="session")
def fixtures_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("cadence_post_fixtures")


@pytest.fixture(scope="session")
def beat_wav_16s(fixtures_dir: Path) -> Path:
    return _write_beat_wav(fixtures_dir / "beat_120bpm_16s.wav", duration_sec=16.0, bpm=120.0)


@pytest.fixture(scope="session")
def beat_wav_2s(fixtures_dir: Path) -> Path:
    return _write_beat_wav(fixtures_dir / "beat_120bpm_2s.wav", duration_sec=2.0, bpm=120.0)


@pytest.fixture(scope="session")
def landscape_video_4s(fixtures_dir: Path, beat_wav_16s: Path) -> Path:
    out = fixtures_dir / "landscape_320x180_30fps_4s.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=30:duration=4.0",
            "-i",
            str(beat_wav_16s),
            "-t",
            "4.0",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-shortest",
            str(out),
        ]
    )
    return out


@pytest.fixture(scope="session")
def portrait_vfr_video_4s(fixtures_dir: Path) -> Path:
    """模拟 AI 视频常见的非整数帧率 1000000/41667 (23.9998fps) 竖屏流。"""
    out = fixtures_dir / "portrait_180x320_nonintfps_4s.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=180x320:rate=1000000/41667:duration=4.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            str(out),
        ]
    )
    return out


@pytest.fixture(scope="session")
def postfx_clip_12f(fixtures_dir: Path, beat_wav_16s: Path) -> Path:
    """用于 Chrome WebGL2 GPU 冒烟测试的紧凑 24fps 12 帧（0.5s）带音轨视频。"""
    out = fixtures_dir / "postfx_320x180_12f.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24:duration=0.5",
            "-i",
            str(beat_wav_16s),
            "-t",
            "0.5",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(out),
        ]
    )
    return out


@pytest.fixture(scope="session")
def multicam_sources(fixtures_dir: Path, beat_wav_16s: Path) -> tuple[Path, Path]:
    """生成横屏(30fps)与竖屏(24fps)双机位 16s 素材（带同一首 120BPM 音轨）。"""
    cam_a = fixtures_dir / "cam_a_landscape_16s.mp4"
    cam_b = fixtures_dir / "cam_b_portrait_16s.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=480x270:rate=30:duration=16.0",
            "-i",
            str(beat_wav_16s),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-shortest",
            str(cam_a),
        ]
    )
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "smptehdbars=size=270x480:rate=24:duration=16.0",
            "-i",
            str(beat_wav_16s),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-shortest",
            str(cam_b),
        ]
    )
    return cam_a, cam_b


@pytest.fixture(scope="session")
def sample_png(fixtures_dir: Path) -> Path:
    out = fixtures_dir / "sample_256x256.png"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=256x256:rate=1:duration=1",
            "-frames:v",
            "1",
            str(out),
        ]
    )
    return out
