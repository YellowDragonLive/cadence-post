"""媒体探测、末帧非黑检查、音频样本相关性验证与实拍感体检评分。"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import numpy as np

from cadence_post.core.ffmpeg_utils import (
    find_ffmpeg,
    find_ffprobe,
    make_temp_file,
    run_cmd,
)
from cadence_post.types import MediaInfo, QualityScore, VerifyReport

IMAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
)


def _parse_ratio(raw: str | None) -> tuple[int, int, float]:
    """解析 ffprobe 有理数帧率字符串（如 '1000000/41667' 或 '24/1'）。"""
    if not raw or raw in ("0/0", "N/A"):
        return 0, 1, 0.0
    try:
        frac = Fraction(raw)
        if frac.denominator == 0 or frac <= 0:
            return 0, 1, 0.0
        return int(frac.numerator), int(frac.denominator), float(frac)
    except Exception:
        return 0, 1, 0.0


def _safe_unlink(path: Path) -> None:
    """尽最大努力清理临时文件，忽略已不存在错误。"""
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def probe_media(path: str | Path) -> MediaInfo:
    """探测视频、音频或静态图片的基础流信息（宽高、有理帧率、帧数与时长）。"""
    p = Path(path)
    if not p.is_file():
        return MediaInfo(path=str(p), exists=False)

    is_image = p.suffix.lower() in IMAGE_EXTENSIONS
    ffprobe = find_ffprobe()
    proc = run_cmd(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(p),
        ]
    )
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    width = int(v_stream.get("width") or 0) if v_stream else 0
    height = int(v_stream.get("height") or 0) if v_stream else 0
    pix_fmt = str(v_stream.get("pix_fmt") or "") if v_stream else ""

    fps_num, fps_den, fps = (0, 1, 0.0)
    if v_stream and not is_image:
        fps_num, fps_den, fps = _parse_ratio(v_stream.get("r_frame_rate"))
        if fps <= 0.0:
            fps_num, fps_den, fps = _parse_ratio(v_stream.get("avg_frame_rate"))

    fmt_dur = float(fmt.get("duration") or 0.0)
    v_dur = float(v_stream.get("duration") or 0.0) if v_stream else 0.0
    duration_sec = v_dur if v_dur > 0.0 else fmt_dur
    if is_image:
        duration_sec = 0.0

    nb_frames = 0
    if is_image:
        nb_frames = 1 if width > 0 and height > 0 else 0
    elif v_stream:
        raw_nb = v_stream.get("nb_frames")
        if raw_nb is not None and str(raw_nb).isdigit():
            nb_frames = int(raw_nb)
        elif duration_sec > 0.0 and fps > 0.0:
            nb_frames = int(round(duration_sec * fps))

    has_audio = a_stream is not None
    audio_dur = float(a_stream.get("duration") or fmt_dur or 0.0) if a_stream else 0.0
    audio_sr = int(a_stream.get("sample_rate") or 0) if a_stream else 0

    return MediaInfo(
        path=str(p),
        exists=True,
        is_image=is_image,
        width=width,
        height=height,
        fps_num=fps_num,
        fps_den=fps_den,
        fps=round(fps, 6),
        nb_frames=nb_frames,
        duration_sec=round(duration_sec, 6),
        has_audio=has_audio,
        audio_duration_sec=round(audio_dur, 6),
        audio_sample_rate=audio_sr,
        pix_fmt=pix_fmt,
    )


def probe_tail_luma(media_path: str | Path) -> float:
    """将输出末帧（或静态图）解码至 %TEMP% 灰度文件并返回平均亮度 YAVG（0~255）。"""
    p = Path(media_path)
    info = probe_media(p)
    if not info.exists or info.width <= 0 or info.height <= 0:
        raise FileNotFoundError(f"无法读取媒体画面: {p}")

    ffmpeg = find_ffmpeg()
    w_s, h_s = 160, 90
    frame_bytes = w_s * h_s
    tmp_raw = make_temp_file(suffix=".raw", prefix="cp_tail_")
    try:
        cmd = [ffmpeg, "-y", "-v", "error"]
        if not info.is_image and info.duration_sec > 0.25:
            cmd += ["-sseof", "-0.2"]
        cmd += [
            "-i",
            str(p),
            "-vf",
            f"scale={w_s}:{h_s}:flags=bilinear,format=gray",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            str(tmp_raw),
        ]
        run_cmd(cmd)
        data = np.fromfile(tmp_raw, dtype=np.uint8)
        if data.size < frame_bytes:
            raise RuntimeError(f"末帧解码字节不足: {data.size} < {frame_bytes}")
        tail = data[-(data.size // frame_bytes) * frame_bytes :]
        last_frame = tail[-frame_bytes:]
        return round(float(last_frame.mean()), 3)
    finally:
        _safe_unlink(tmp_raw)


def _decode_pcm_f32_temp(
    media_path: Path,
    *,
    sr: int = 1000,
    start_sec: float = 0.0,
) -> np.ndarray:
    """将音轨解码至 %TEMP% 单声道 f32le 临时文件并用 np.fromfile 读回（规避管道截断）。"""
    ffmpeg = find_ffmpeg()
    tmp_f32 = make_temp_file(suffix=".f32", prefix="cp_pcm_")
    try:
        cmd = [ffmpeg, "-y", "-v", "error"]
        if start_sec > 0.0:
            cmd += ["-ss", f"{start_sec:.6f}"]
        cmd += [
            "-i",
            str(media_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            str(tmp_f32),
        ]
        run_cmd(cmd)
        arr = np.fromfile(tmp_f32, dtype=np.float32)
        return arr.astype(np.float64, copy=False)
    finally:
        _safe_unlink(tmp_f32)


def audio_sample_correlation(
    media_a: str | Path,
    media_b: str | Path,
    *,
    sr: int = 1000,
    trim_edge_sec: float = 0.5,
    b_start_sec: float = 0.0,
    corr_max_sec: float | None = None,
) -> float:
    """计算两路音轨在避开首尾淡入淡出区段后的样本级 Pearson 互相关系数。"""
    sig_a = _decode_pcm_f32_temp(Path(media_a), sr=sr, start_sec=0.0)
    sig_b = _decode_pcm_f32_temp(Path(media_b), sr=sr, start_sec=max(0.0, float(b_start_sec)))
    n = min(len(sig_a), len(sig_b))
    if corr_max_sec is not None and float(corr_max_sec) > 0.2:
        n = min(n, int(round(float(corr_max_sec) * sr)))
    if n < 32:
        return 0.0

    a = sig_a[:n]
    b = sig_b[:n]
    edge = int(round(trim_edge_sec * sr))
    if n > 2 * edge + 64:
        a = a[edge : n - edge]
        b = b[edge : n - edge]

    a = a - np.mean(a)
    b = b - np.mean(b)
    denom = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    if denom <= 1e-12:
        return 0.0
    corr = float(np.sum(a * b) / denom)
    return round(float(np.clip(corr, -1.0, 1.0)), 6)


def verify_output(
    output_path: str | Path,
    *,
    ref_audio: str | Path | None = None,
    ref_audio_start_sec: float = 0.0,
    expected_duration: float | None = None,
    expected_frames: int | None = None,
    duration_tol_sec: float = 0.25,
    min_tail_luma: float = 5.0,
    min_audio_corr: float = 0.95,
    check_non_black_tail: bool = True,
    corr_max_sec: float | None = None,
) -> VerifyReport:
    """对成片执行全方位机械验收（文件存在、偶数尺寸、帧数/时长、末帧非黑与音频对齐）。"""
    out = Path(output_path)
    info = probe_media(out)
    reasons: list[str] = []

    if not info.exists:
        return VerifyReport(
            ok=False,
            output_path=str(out),
            exists=False,
            reasons=[f"输出文件不存在: {out}"],
        )

    if info.width <= 0 or info.height <= 0:
        reasons.append(f"无效视频分辨率: {info.width}x{info.height}")
    elif not info.is_image and (info.width % 2 != 0 or info.height % 2 != 0):
        reasons.append(f"视频宽高非偶数: {info.width}x{info.height}")

    if expected_frames is not None and info.nb_frames != int(expected_frames):
        reasons.append(f"帧数不匹配: 实测 {info.nb_frames} != 期望 {expected_frames}")

    if expected_duration is not None and not info.is_image:
        diff = abs(info.duration_sec - float(expected_duration))
        if diff > duration_tol_sec:
            reasons.append(
                f"时长偏差超限: 实测 {info.duration_sec:.3f}s vs 期望 {expected_duration:.3f}s"
            )

    tail_yavg: float | None = None
    if check_non_black_tail and info.width > 0 and info.height > 0:
        tail_yavg = probe_tail_luma(out)
        if tail_yavg < min_tail_luma:
            reasons.append(f"末帧疑似黑场: tail_yavg={tail_yavg:.2f} < {min_tail_luma}")

    audio_corr: float | None = None
    if ref_audio is not None and not info.is_image:
        if not info.has_audio:
            reasons.append("期望含音轨但成片无音频流")
        else:
            audio_corr = audio_sample_correlation(
                out,
                ref_audio,
                sr=1000,
                trim_edge_sec=0.5,
                b_start_sec=ref_audio_start_sec,
                corr_max_sec=corr_max_sec,
            )
            if audio_corr < min_audio_corr:
                reasons.append(
                    f"音轨样本互相关过低: {audio_corr:.4f} < {min_audio_corr:.4f}"
                )

    return VerifyReport(
        ok=len(reasons) == 0,
        output_path=str(out),
        exists=True,
        width=info.width,
        height=info.height,
        fps=info.fps,
        nb_frames=info.nb_frames,
        duration_sec=info.duration_sec,
        has_audio=info.has_audio,
        tail_yavg=tail_yavg,
        audio_corr=audio_corr,
        reasons=reasons,
    )


def evaluate_realism(video_path: str | Path) -> QualityScore:
    """抽样 180x320 灰度序列至 %TEMP% 临时文件，计算闪烁度、锐度与实拍感综合评分。"""
    p = Path(video_path)
    info = probe_media(p)
    if not info.exists or info.width <= 0 or info.height <= 0:
        raise FileNotFoundError(f"无法对无效媒体评分: {p}")

    w_s, h_s = 180, 320
    frame_bytes = w_s * h_s
    ffmpeg = find_ffmpeg()
    tmp_raw = make_temp_file(suffix=".raw", prefix="cp_score_")
    try:
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(p),
                "-vf",
                f"scale={w_s}:{h_s}:flags=bilinear,format=gray",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                str(tmp_raw),
            ]
        )
        raw = np.fromfile(tmp_raw, dtype=np.uint8)
        n_frames = raw.size // frame_bytes
        if n_frames <= 0:
            raise RuntimeError(f"灰度帧解码为空: {p}")
        frames = raw[: n_frames * frame_bytes].reshape((n_frames, h_s, w_s)).astype(np.float64)
    finally:
        _safe_unlink(tmp_raw)

    frame_means = frames.mean(axis=(1, 2))
    flicker_score = float(np.std(np.diff(frame_means))) if n_frames >= 3 else 0.0

    dx = np.abs(frames[:, :-1, 1:] - frames[:, :-1, :-1])
    dy = np.abs(frames[:, 1:, :-1] - frames[:, :-1, :-1])
    sharpness_score = float(0.5 * (dx.mean() + dy.mean()))
    luma_mean = float(frames.mean())

    realism_index = float(
        np.clip(
            50.0 + 4.5 * sharpness_score - 18.0 * flicker_score - 0.15 * abs(luma_mean - 122.0),
            0.0,
            100.0,
        )
    )
    return QualityScore(
        path=str(p),
        width=info.width,
        height=info.height,
        nb_frames=n_frames,
        duration_sec=info.duration_sec,
        flicker_score=round(flicker_score, 4),
        sharpness_score=round(sharpness_score, 4),
        luma_mean=round(luma_mean, 3),
        realism_index=round(realism_index, 3),
    )
