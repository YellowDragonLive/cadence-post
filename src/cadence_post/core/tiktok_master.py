"""#7 TikTok 卡点炫技大师引擎（tiktok_master）。

整合实战卡点指南与参考样片（b4fc...mp4）的核心爆款算子：
  1) 鼓点曲线变速（Velocity Curve：拍点 0.58x 慢放定格 -> 拍间 1.42x 加速冲刺，总时长严格守恒）
  2) 赛博残影分身（Ghost Clone：两拍重音窗口内叠加水平微偏移半透明分身）
  3) 可选底部音频可视化频谱条 + 四角电影取景框 HUD（纯 NumPy 矢量化绘制，零 PIL 依赖）
  4) 相位锁定双层冲击缩放（Y=0.36H 上半身锚点防切头）+ 阻尼高频震屏 + RGB 色差 + 呼吸闪白 + 暗角调色
  5) 母带高低频激励（bass + treble + acompressor，杜绝前视限幅 0.49s 延迟）
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Sequence

import numpy as np

from cadence_post.core.beat_bridge import extract_beat_grid
from cadence_post.core.ffmpeg_utils import (
    even_dim,
    find_ffmpeg,
    make_temp_file,
    run_cmd,
    video_encode_args,
)
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.types import OperationResult


def velocity_curve_source_frame(
    frame_idx: int,
    fps: float,
    beat_anchors_sec: Sequence[float],
    max_frame: int,
    strength: float = 0.135,
) -> int:
    """在相邻鼓点锚点间执行「慢放定格 -> 加速冲刺」非线性时间映射且严格守恒总时长。"""
    t = frame_idx / max(fps, 1.0)
    max_t = max_frame / max(fps, 1.0)
    if len(beat_anchors_sec) < 2 or (max_t - t) < 2.0:
        return min(max_frame, max(0, frame_idx))
    for i in range(len(beat_anchors_sec) - 1):
        t0, t1 = beat_anchors_sec[i], beat_anchors_sec[i + 1]
        if t0 <= t <= t1:
            span = max(t1 - t0, 1e-6)
            u = (t - t0) / span
            u_warped = u - float(strength) * float(np.sin(np.pi * u))
            t_src = t0 + u_warped * span
            return min(max_frame, max(0, int(round(t_src * fps))))
    return min(max_frame, max(0, frame_idx))


def _compute_spectrum_bars(audio_path: Path, n_frames: int, fps: float, n_bars: int = 36) -> np.ndarray:
    """从音频一次性计算每帧 36 根平滑对数频谱柱高度（范围 [0.05, 1.0]）。"""
    tmp_pcm = make_temp_file(suffix=".pcm", prefix="cp_spec_")
    sr = 22050
    ffmpeg = find_ffmpeg()
    try:
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(audio_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(sr),
                "-f",
                "s16le",
                str(tmp_pcm),
            ]
        )
        samples = np.fromfile(tmp_pcm, dtype=np.int16).astype(np.float32) / 32768.0
    finally:
        try:
            if tmp_pcm.exists():
                tmp_pcm.unlink()
        except OSError:
            pass

    if samples.size < 512:
        return np.full((n_frames, n_bars), 0.15, dtype=np.float32)

    win = 1024
    hann = np.hanning(win).astype(np.float32)
    freqs = np.fft.rfftfreq(win, d=1.0 / sr)
    edges = np.geomspace(50.0, 7500.0, n_bars + 1)
    bin_slices: list[tuple[int, int]] = []
    for b in range(n_bars):
        lo = int(np.searchsorted(freqs, edges[b]))
        hi = max(lo + 1, int(np.searchsorted(freqs, edges[b + 1])))
        bin_slices.append((lo, min(hi, len(freqs))))

    out = np.zeros((n_frames, n_bars), dtype=np.float32)
    for fi in range(n_frames):
        center = int(round((fi + 0.5) * sr / max(fps, 1.0)))
        s0 = max(0, center - win // 2)
        seg = samples[s0 : s0 + win]
        if seg.size < win:
            seg = np.pad(seg, (0, win - seg.size))
        mag = np.abs(np.fft.rfft(seg * hann))
        for b, (lo, hi) in enumerate(bin_slices):
            out[fi, b] = float(np.sqrt(np.mean(mag[lo:hi] ** 2) + 1e-8))

    p95 = float(np.percentile(out, 95)) + 1e-6
    out = np.clip(out / p95, 0.05, 1.0)
    # 时间轴轻量平滑防频谱跳闪
    for fi in range(1, n_frames):
        out[fi] = 0.55 * out[fi] + 0.45 * out[fi - 1]
    return out


def _draw_hud_inplace(
    frame: np.ndarray,
    *,
    bars: np.ndarray | None,
    draw_frame_box: bool,
) -> None:
    """在 RGB24 帧上矢量化绘制四角电影取景框与底部绿金律动频谱条。"""
    h, w, _ = frame.shape
    if draw_frame_box:
        m = max(12, min(w, h) // 36)
        arm = max(18, min(w, h) // 18)
        t = max(2, min(w, h) // 360)
        color = np.array([220, 230, 225], dtype=np.uint8)
        # 左上 / 右上 / 左下 / 右下 L 型取景角标
        for y0, y1, x0, x1 in (
            (m, m + t, m, m + arm),
            (m, m + arm, m, m + t),
            (m, m + t, w - m - arm, w - m),
            (m, m + arm, w - m - t, w - m),
            (h - m - t, h - m, m, m + arm),
            (h - m - arm, h - m, m, m + t),
            (h - m - t, h - m, w - m - arm, w - m),
            (h - m - arm, h - m, w - m - t, w - m),
        ):
            frame[y0:y1, x0:x1] = (frame[y0:y1, x0:x1].astype(np.uint16) * 2 + color * 3) // 5

    if bars is not None:
        n_b = len(bars)
        margin_x = int(w * 0.11)
        usable_w = max(n_b * 3, w - 2 * margin_x)
        step = usable_w / float(n_b)
        bar_w = max(2, int(step * 0.58))
        max_h = max(16, int(h * 0.052))
        y_base = h - max(18, int(h * 0.032))
        for i, val in enumerate(bars):
            bh = max(3, int(round(float(val) * max_h)))
            x0 = margin_x + int(round(i * step))
            x1 = min(w - 2, x0 + bar_w)
            y0 = max(2, y_base - bh)
            # 能量越高越偏暖金，低频偏青绿（对齐参考样片 b4fc...mp4 视觉风格）
            ratio = float(val)
            col = np.array(
                [
                    int(130 + 115 * ratio),
                    int(215 - 30 * ratio),
                    int(150 - 75 * ratio),
                ],
                dtype=np.uint16,
            )
            roi = frame[y0:y_base, x0:x1].astype(np.uint16)
            frame[y0:y_base, x0:x1] = ((roi * 2 + col * 5) // 7).astype(np.uint8)


def _apply_numpy_stage(
    src_video: Path,
    audio_src: Path | None,
    *,
    w: int,
    h: int,
    fps: float,
    beat_times: Sequence[float],
    beat_period: float,
    t0_beat: float,
    velocity_curve: bool,
    ghost_clone: bool,
    hud_spectrum: bool,
    hud_frame: bool,
) -> tuple[Path, int]:
    """执行曲线变速 + 赛博残影分身 + 频谱/取景框 HUD，输出临时 raw RGB24 文件。"""
    tmp_in = make_temp_file(suffix=".rgb", prefix="cp_tk_in_")
    tmp_out = make_temp_file(suffix=".rgb", prefix="cp_tk_out_")
    ffmpeg = find_ffmpeg()
    try:
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(src_video),
                "-vf",
                f"fps={fps:.4f},scale={w}:{h}:flags=lanczos",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                str(tmp_in),
            ]
        )
        raw = np.fromfile(tmp_in, dtype=np.uint8)
    finally:
        try:
            if tmp_in.exists():
                tmp_in.unlink()
        except OSError:
            pass

    fbytes = w * h * 3
    n_frames = len(raw) // fbytes
    if n_frames <= 0:
        raise RuntimeError(f"解码 RGB24 原始帧失败: {src_video}")
    frames = raw[: n_frames * fbytes].reshape(n_frames, h, w, 3)

    spec_bars = (
        _compute_spectrum_bars(audio_src, n_frames, fps)
        if (hud_spectrum and audio_src is not None)
        else None
    )
    bar2_p = max(0.35, beat_period * 2.0)
    ghost_shift = max(8, w // 48)

    with open(tmp_out, "wb") as fp:
        for fi in range(n_frames):
            src_i = (
                velocity_curve_source_frame(fi, fps, beat_times, n_frames - 1)
                if velocity_curve
                else fi
            )
            cur = frames[src_i].copy()

            if ghost_clone:
                t = fi / max(fps, 1.0)
                dt2 = (t - t0_beat) % bar2_p
                if t > max(0.8, t0_beat) and dt2 < 0.16:
                    alpha = 0.28 * float(np.exp(-dt2 * 12.0))
                    prev_i = max(0, src_i - 2)
                    ghost = frames[prev_i]
                    shifted = np.empty_like(ghost)
                    shifted[:, ghost_shift:] = ghost[:, :-ghost_shift]
                    shifted[:, :ghost_shift] = ghost[:, :ghost_shift]
                    cur = np.clip(
                        cur.astype(np.float32) * (1.0 - alpha) + shifted.astype(np.float32) * alpha,
                        0,
                        255,
                    ).astype(np.uint8)

            if spec_bars is not None or hud_frame:
                _draw_hud_inplace(
                    cur,
                    bars=spec_bars[fi] if spec_bars is not None else None,
                    draw_frame_box=hud_frame,
                )
            fp.write(memoryview(cur))

    return tmp_out, n_frames


def apply_tiktok_master(
    video_path: str | Path,
    out_path: str | Path,
    *,
    audio_path: str | Path | None = None,
    beats_json: str | Path | None = None,
    velocity_curve: bool = True,
    ghost_clone: bool = True,
    hud_spectrum: bool = True,
    hud_frame: bool = True,
    clean_aesthetic: bool = False,
    fade_in_black: bool = True,
    fade_out_black: bool = False,
    fade_out_audio: bool = True,
    verify: bool = True,
) -> OperationResult:
    """应用 TikTok 卡点炫技大师或纯净电影感母带（clean_aesthetic 关闭干扰 HUD/频闪，保留轻呼吸律动）。"""
    t0 = time.perf_counter()
    if clean_aesthetic:
        velocity_curve = ghost_clone = hud_spectrum = hud_frame = False
    src = Path(video_path)
    info = probe_media(src)
    if not info.exists or info.is_image or info.width <= 0:
        raise ValueError(f"无效视频输入: {src}")

    w = even_dim(info.width)
    h = even_dim(info.height)
    fps = info.fps if info.fps > 1.0 else 24.0
    dur = info.duration_sec if info.duration_sec > 0.0 else (info.nb_frames / fps)

    audio_src = Path(audio_path) if audio_path is not None else (src if info.has_audio else None)
    if beats_json is not None and str(beats_json).strip():
        grid = extract_beat_grid(audio_src or src, every_n_beats=4, beats_json=beats_json)
        beat_p = 60.0 / max(grid.bpm, 60.0)
        t0_beat = grid.phase_sec
        beat_times = grid.beats_sec
        bpm = grid.bpm
    elif audio_src is not None and probe_media(audio_src).has_audio:
        grid = extract_beat_grid(audio_src, every_n_beats=4)
        beat_p = 60.0 / max(grid.bpm, 60.0)
        t0_beat = grid.phase_sec
        beat_times = grid.beats_sec
        bpm = grid.bpm
    else:
        beat_p = 0.5
        t0_beat = 0.0
        beat_times = [k * 0.5 for k in range(int(dur / 0.5) + 2)]
        bpm = 120.0

    bar2_p = beat_p * 2.0
    bar4_p = beat_p * 4.0
    drop_t0 = t0_beat + bar2_p
    gate_t = max(0.4, t0_beat)
    rgb_px = 6 if w <= 720 else 8

    need_np = velocity_curve or ghost_clone or hud_spectrum or hud_frame
    tmp_raw: Path | None = None
    n_frames = info.nb_frames

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    enc_args, active_encoder = video_encode_args(crf=18, preset="medium")
    ffmpeg = find_ffmpeg()

    try:
        if need_np:
            tmp_raw, n_frames = _apply_numpy_stage(
                src,
                audio_src,
                w=w,
                h=h,
                fps=fps,
                beat_times=beat_times,
                beat_period=beat_p,
                t0_beat=t0_beat,
                velocity_curve=velocity_curve,
                ghost_clone=ghost_clone,
                hud_spectrum=hud_spectrum,
                hud_frame=hud_frame,
            )
            dur = n_frames / fps

        # FFmpeg 相位锁定双层冲击缩放(Y=0.36H) + 阻尼震屏 + RGB 色差 + 呼吸闪白 + 暗角
        dt1 = f"mod(mod(in_time-{t0_beat:.4f}\\,{beat_p:.4f})+{beat_p:.4f}\\,{beat_p:.4f})"
        dt2 = f"mod(mod(in_time-{t0_beat:.4f}\\,{bar2_p:.4f})+{bar2_p:.4f}\\,{bar2_p:.4f})"
        dt4 = f"mod(mod(in_time-{drop_t0:.4f}\\,{bar4_p:.4f})+{bar4_p:.4f}\\,{bar4_p:.4f})"
        dt1_t = f"mod(mod(t-{t0_beat:.4f},{beat_p:.4f})+{beat_p:.4f},{beat_p:.4f})"
        dt2_t = f"mod(mod(t-{t0_beat:.4f},{bar2_p:.4f})+{bar2_p:.4f},{bar2_p:.4f})"
        dt4_t = f"mod(mod(t-{drop_t0:.4f},{bar4_p:.4f})+{bar4_p:.4f},{bar4_p:.4f})"

        if clean_aesthetic:
            v_ops = [
                f"zoompan=z='1.0+0.038*exp(-{dt1}*10.0)*gt(in_time,{gate_t:.3f})':x='iw/2-(iw/zoom/2)':y='ih*0.36-(ih*0.36/zoom)':d=1:s={w}x{h}:fps={fps:.4f}",
                f"rgbashift=rh=-2:bh=2:rv=0:bv=0:enable='gt(t,{drop_t0:.3f})*lt({dt4_t},0.09)'",
                f"eq=contrast=1.06:saturation=1.08:brightness='0.032*exp(-{dt4_t}*10)*gt(t,{drop_t0:.3f})':eval=frame",
                "vignette=PI/6",
            ]
        else:
            v_ops = [
                (
                    f"zoompan=z='1.0+0.12*exp(-{dt1}*9.5)*gt(in_time,{gate_t:.3f})"
                    f"+0.05*exp(-{dt4}*8.0)*gt(in_time,{drop_t0:.3f})':"
                    f"x='iw/2-(iw/zoom/2)+10*sin(in_time*95)*exp(-{dt2}*14)*gt(in_time,{drop_t0:.3f})':"
                    f"y='ih*0.36-(ih*0.36/zoom)+7*cos(in_time*115)*exp(-{dt2}*14)*gt(in_time,{drop_t0:.3f})':"
                    f"d=1:s={w}x{h}:fps={fps:.4f}"
                ),
                f"rgbashift=rh={-rgb_px}:bh={rgb_px}:rv=2:bv=-2:enable='gt(t,{drop_t0:.3f})*lt({dt2_t},0.13)'",
                (
                    f"eq=contrast=1.10:saturation=1.14:"
                    f"brightness='0.14*exp(-{dt1_t}*15)*gt(t,{drop_t0:.3f})"
                    f"+0.09*exp(-{dt4_t}*12)*gt(t,{drop_t0:.3f})':eval=frame"
                ),
                "vignette=PI/5",
            ]
        if fade_in_black:
            v_ops.append("fade=t=in:st=0:d=0.30")
        if fade_out_black and dur > 0.6:
            v_ops.append(f"fade=t=out:st={max(0.0, dur - 0.35):.3f}:d=0.35")
        v_ops.append("format=yuv420p")

        cmd: list[str] = [ffmpeg, "-y", "-v", "error"]
        if tmp_raw is not None:
            cmd.extend(
                [
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-s",
                    f"{w}x{h}",
                    "-r",
                    f"{fps:.4f}",
                    "-i",
                    str(tmp_raw),
                ]
            )
        else:
            cmd.extend(["-i", str(src)])

        fc_parts = [f"[0:v]{','.join(v_ops)}[vout]"]
        if audio_src is not None and probe_media(audio_src).has_audio:
            cmd.extend(["-i", str(audio_src)])
            fade_st = max(0.0, dur - 0.40)
            a_tail = f",afade=t=out:st={fade_st:.6f}:d=0.40" if fade_out_audio else ""
            a_ops = (
                f"[1:a]atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,"
                f"bass=g=4:f=95:w=0.6,treble=g=3.5:f=6000:w=0.6,"
                f"acompressor=threshold=0.85:ratio=4:attack=10:release=120{a_tail}[aout]"
            )
            fc_parts.append(a_ops)
            cmd.extend(
                [
                    "-filter_complex",
                    ";".join(fc_parts),
                    "-map",
                    "[vout]",
                    "-map",
                    "[aout]",
                    *enc_args,
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    f"{dur:.6f}",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
        else:
            cmd.extend(
                [
                    "-filter_complex",
                    ";".join(fc_parts),
                    "-map",
                    "[vout]",
                    "-an",
                    *enc_args,
                    "-t",
                    f"{dur:.6f}",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
        run_cmd(cmd)
    finally:
        if tmp_raw is not None:
            try:
                if tmp_raw.exists():
                    tmp_raw.unlink()
            except OSError:
                pass

    rep = None
    ok = dst.is_file()
    if verify:
        rep = verify_output(
            dst,
            ref_audio=audio_src if (audio_src and probe_media(audio_src).has_audio) else None,
            expected_frames=n_frames,
            expected_duration=dur,
            duration_tol_sec=0.30,
            check_non_black_tail=not fade_out_black,
            min_audio_corr=0.88,  # EQ + acompressor 会略微改变波形相关，0.88 为安全下界
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=ok,
        command="stylize",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=(
            f"TikTok 炫技大师渲染完成（bpm={bpm:.1f}, velocity={velocity_curve}, "
            f"ghost={ghost_clone}, hud={hud_spectrum}/{hud_frame}）"
        ),
        verify=rep,
        detail={
            "preset": "tiktok_master",
            "bpm": round(bpm, 2),
            "phase_sec": round(t0_beat, 4),
            "velocity_curve": velocity_curve,
            "ghost_clone": ghost_clone,
            "hud_spectrum": hud_spectrum,
            "hud_frame": hud_frame,
            "fade_out_black": fade_out_black,
            "video_encoder": active_encoder,
        },
    )
