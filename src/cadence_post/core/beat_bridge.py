"""节拍桥接器：优先直读上游 `cadence_beats.v1` JSON（零跨仓源码耦合、零重复解码），未提供时回退内置纯 NumPy 底鼓相位检测。"""

from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

from cadence_post.core.ffmpeg_utils import find_ffmpeg, make_temp_file, run_cmd
from cadence_post.types import BeatGrid


def _read_wav_mono(wav_path: Path) -> tuple[np.ndarray, int]:
    """用标准库读取 16-bit PCM WAV 并归一化到 [-1.0, 1.0]。"""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    if sampwidth == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float64) / 2147483648.0
    else:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float64) / 128.0 - 1.0

    if channels > 1:
        data = data.reshape((-1, channels)).mean(axis=1)
    return data, sr


def _extract_wav_mono_temp(media_path: Path, *, sr: int = 22050) -> Path:
    """将任意音视频媒体抽取为 %TEMP% 22050Hz 单声道 WAV 文件。"""
    tmp_wav = make_temp_file(suffix=".wav", prefix="cp_beat_")
    ffmpeg = find_ffmpeg()
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(media_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-acodec",
            "pcm_s16le",
            str(tmp_wav),
        ]
    )
    return tmp_wav


def _compute_beat_strengths(
    samples: np.ndarray,
    sr: int,
    beats_sec: list[float],
) -> list[float]:
    """计算每个拍点局部窗口 [-40ms, +80ms] 的归一化 RMS 能量强度 [0, 1]。"""
    if not beats_sec or samples.size == 0:
        return []
    pre = int(round(0.04 * sr))
    post = int(round(0.08 * sr))
    raw_rms: list[float] = []
    n = samples.size
    for t in beats_sec:
        center = int(round(t * sr))
        s = max(0, center - pre)
        e = min(n, center + post)
        if e <= s:
            raw_rms.append(0.0)
        else:
            seg = samples[s:e]
            raw_rms.append(float(np.sqrt(np.mean(seg * seg))))
    arr = np.asarray(raw_rms, dtype=np.float64)
    ref = float(np.percentile(arr, 95)) if arr.size >= 4 else float(np.max(arr))
    if ref <= 1e-9:
        return [0.0 for _ in raw_rms]
    norm = np.clip(arr / ref, 0.0, 1.0)
    return [round(float(v), 4) for v in norm]


def analyze_beats_numpy_fallback(
    wav_path: str | Path,
    *,
    every_n_beats: int = 4,
) -> BeatGrid:
    """纯 NumPy 45–150Hz 底鼓带通滤波包络 + 自相关周期搜索 + 相位网格拟合。"""
    samples, sr = _read_wav_mono(Path(wav_path))
    duration = samples.size / float(sr) if sr > 0 else 0.0
    if samples.size < sr // 2 or duration < 0.6:
        return BeatGrid(bpm=120.0, phase_sec=0.0, source="numpy_fallback")

    # 1. rfft 45-150Hz 带通滤波突出底鼓瞬态
    spec = np.fft.rfft(samples)
    freqs = np.fft.rfftfreq(samples.size, d=1.0 / sr)
    band = (freqs >= 45.0) & (freqs <= 150.0)
    kick = np.fft.irfft(spec * band, n=samples.size)

    # 2. 100Hz 能量包络与正半波谱通量（onset）
    hop = max(1, int(round(sr / 100.0)))
    env_fps = sr / float(hop)
    n_frames = samples.size // hop
    if n_frames < 20:
        return BeatGrid(bpm=120.0, phase_sec=0.0, source="numpy_fallback")

    framed = kick[: n_frames * hop].reshape((n_frames, hop))
    env = np.sqrt(np.mean(framed * framed, axis=1))
    onset = np.maximum(0.0, np.diff(env, prepend=env[0]))
    onset = onset - float(np.mean(onset))

    # 3. 维纳-辛钦 FFT 自相关在 60~180 BPM 搜索周期
    n_fft = 1 << int(np.ceil(np.log2(max(2, n_frames * 2))))
    f_on = np.fft.rfft(onset, n=n_fft)
    acf = np.fft.irfft(f_on * np.conj(f_on), n=n_fft)[:n_frames]
    lags = np.arange(1, n_frames)
    acf = acf[1:] / np.maximum(1.0, (n_frames - lags))

    min_lag = max(2, int(round((60.0 / 180.0) * env_fps)))
    max_lag = min(len(acf) - 1, int(round((60.0 / 60.0) * env_fps)))
    if max_lag <= min_lag:
        best_bpm = 120.0
    else:
        win = acf[min_lag : max_lag + 1].copy()
        # 温和人体律动先验（偏好 85~155 BPM 区间，抑制倍频/半频误判）
        cand_lags = np.arange(min_lag, max_lag + 1, dtype=np.float64)
        cand_bpms = 60.0 * env_fps / cand_lags
        prior = np.exp(-0.5 * ((np.log2(cand_bpms / 118.0)) / 0.45) ** 2)
        best_idx = int(np.argmax(win * prior))
        best_lag = int(cand_lags[best_idx])
        best_bpm = float(60.0 * env_fps / best_lag)

    period_sec = 60.0 / max(40.0, best_bpm)

    # 4. 64 相位网格搜索对齐真实起拍
    raw_onset = np.maximum(0.0, np.diff(env, prepend=env[0]))
    best_phase = 0.0
    best_score = -1.0
    for k in range(64):
        phi = (k / 64.0) * period_sec
        times = np.arange(phi, duration, period_sec)
        idx = np.clip(np.round(times * env_fps).astype(int), 0, n_frames - 1)
        score = float(np.sum(raw_onset[idx]))
        if score > best_score:
            best_score = score
            best_phase = float(phi)

    beats_arr = np.arange(best_phase, duration - 0.02, period_sec)
    beats_sec = [round(float(t), 4) for t in beats_arr]
    strengths = _compute_beat_strengths(samples, sr, beats_sec)

    # 5. 选择 4 拍中最强模作为小节首拍 bar_mod
    bar_mod = 0
    if len(strengths) >= 4:
        mod_scores = [sum(strengths[m::4]) for m in range(4)]
        bar_mod = int(np.argmax(mod_scores))
    step = max(1, int(every_n_beats))
    downbeats_sec = [beats_sec[i] for i in range(bar_mod, len(beats_sec), step)]

    return BeatGrid(
        bpm=round(best_bpm, 2),
        phase_sec=round(best_phase, 4),
        beats_sec=beats_sec,
        downbeats_sec=downbeats_sec,
        beat_strengths=strengths,
        source="numpy_fallback",
    )


def load_beats_json(
    beats_json_path: str | Path,
    *,
    every_n_beats: int = 4,
) -> BeatGrid:
    """直接读取上游 `cadence-cut --export-beats` 产出的 `cadence_beats.v1` JSON。"""
    p = Path(beats_json_path)
    if not p.is_file():
        raise FileNotFoundError(f"拍点网格 JSON 文件不存在: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    beats_sec = [round(float(t), 4) for t in (data.get("beats_sec") or [])]
    downbeats_raw = data.get("downbeats_sec")
    if downbeats_raw:
        downbeats_sec = [round(float(t), 4) for t in downbeats_raw]
    else:
        step = max(1, int(every_n_beats))
        bar_mod = int(data.get("bar_mod") or 0) % step if beats_sec else 0
        downbeats_sec = [beats_sec[i] for i in range(bar_mod, len(beats_sec), step)]
    bpm = round(float(data.get("bpm") or 120.0), 2)
    phase_sec = round(float(data.get("phase_sec") if data.get("phase_sec") is not None else (beats_sec[0] if beats_sec else 0.0)), 4)
    strengths = [round(float(v), 4) for v in (data.get("beat_strengths") or [1.0] * len(beats_sec))]
    return BeatGrid(
        bpm=bpm,
        phase_sec=phase_sec,
        beats_sec=beats_sec,
        downbeats_sec=downbeats_sec,
        beat_strengths=strengths,
        source="beats_json",
    )


def extract_beat_grid(
    media_path: str | Path,
    *,
    every_n_beats: int = 4,
    beats_json: str | Path | None = None,
) -> BeatGrid:
    """提取媒体的精确 BPM、节拍时间点与强拍网格（优先读取 `--beats-json`，否则使用内置纯 NumPy 检测）。"""
    if beats_json is not None and str(beats_json).strip():
        return load_beats_json(beats_json, every_n_beats=every_n_beats)

    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"媒体文件不存在: {src}")

    tmp_wav = _extract_wav_mono_temp(src, sr=22050)
    try:
        return analyze_beats_numpy_fallback(tmp_wav, every_n_beats=every_n_beats)
    finally:
        try:
            if tmp_wav.exists():
                tmp_wav.unlink()
        except OSError:
            pass
