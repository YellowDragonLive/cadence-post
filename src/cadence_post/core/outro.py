"""#8 短视频工业级自然收尾引擎（reverb_freeze / speed_ramp_freeze / seamless_loop）。

解决“中段副歌切片悬空硬切”痛点，严格遵循全仓零管道死锁与机械验收铁律：
  1) `reverb_freeze`     : 对齐末拍（或末帧极值）-> 2帧柔和快门微闪 -> 0.85s 五次阻尼微推定格(Y=0.36H防切头)
                           + 主伴奏利落收刀并叠入双抽头立体声空间混响余尾 (aecho + lowpass + afade)；
  2) `speed_ramp_freeze` : 末 1.2s 原片经五次曲线减速展开为 1.65x 慢动作 + 0.40s 微推凝固 + 柔和低通混响收尾；
  3) `seamless_loop`     : 零片头/片尾黑场 + 0.08s 首尾音频微平滑防咔哒，适配抖音/TikTok 无限复播闭环。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Literal

import numpy as np

from cadence_post.core.beat_bridge import load_beats_json
from cadence_post.core.ffmpeg_utils import (
    even_dim,
    find_ffmpeg,
    make_temp_file,
    run_cmd,
    video_encode_args,
)
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.types import OperationResult

OutroMode = Literal["live_reverb", "reverb_freeze", "speed_ramp_freeze", "seamless_loop"]


def _smoothstep5(u: float) -> float:
    x = min(1.0, max(0.0, float(u)))
    return x * x * x * (10.0 + x * (-15.0 + 6.0 * x))


def _zoom_anchor_frame(frame: np.ndarray, zoom: float, *, anchor_y_ratio: float = 0.36) -> np.ndarray:
    """以 (0.5W, anchor_y_ratio*H) 为锚点对单帧 RGB24 做双线性近邻高质量微推缩放（纯 NumPy 矢量化，防切头）。"""
    if zoom <= 1.0005:
        return frame
    h, w, _ = frame.shape
    cx = (w - 1) * 0.5
    cy = (h - 1) * anchor_y_ratio
    xs = np.clip(cx + (np.arange(w, dtype=np.float32) - cx) / zoom, 0.0, w - 1.0)
    ys = np.clip(cy + (np.arange(h, dtype=np.float32) - cy) / zoom, 0.0, h - 1.0)

    x0 = np.floor(xs).astype(np.int32)
    y0 = np.floor(ys).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wx = (xs - x0)[None, :, None]
    wy = (ys - y0)[:, None, None]

    top = frame[y0][:, x0] * (1.0 - wx) + frame[y0][:, x1] * wx
    bot = frame[y1][:, x0] * (1.0 - wx) + frame[y1][:, x1] * wx
    out = top * (1.0 - wy) + bot * wy
    return np.clip(out, 0.0, 255.0).astype(np.uint8)


def _apply_vignette_and_flash(
    frame: np.ndarray,
    *,
    flash_boost: float = 0.0,
    vignette_strength: float = 0.0,
    vig_mask: np.ndarray | None = None,
) -> np.ndarray:
    arr = frame.astype(np.float32)
    if flash_boost > 1e-4:
        arr = arr + 255.0 * flash_boost
    if vignette_strength > 1e-4 and vig_mask is not None:
        arr = arr * (1.0 - vignette_strength * vig_mask)
    return np.clip(arr, 0.0, 255.0).astype(np.uint8)


def _build_vignette_mask(h: int, w: int) -> np.ndarray:
    yy = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r2 = np.clip((xx * xx + yy * yy) * 0.5, 0.0, 1.0)
    return (r2 * r2)[:, :, None]


def _pick_snap_cut_frame(
    n_frames: int,
    fps: float,
    beats_json: str | Path | None,
) -> int:
    """若提供 beats_json 且末尾 0.55s 内存在拍点，对齐到该拍点帧；否则保留末帧。"""
    if not beats_json or n_frames < 12:
        return n_frames
    try:
        grid = load_beats_json(beats_json)
    except Exception:
        return n_frames
    dur = n_frames / max(fps, 1.0)
    lo_t = max(0.5, dur - 0.55)
    cands = [t for t in grid.beats_sec if lo_t <= t <= dur - 0.02]
    if not cands:
        return n_frames
    best_t = max(cands)
    return min(n_frames, max(int(round(best_t * fps)), max(12, n_frames - int(round(0.55 * fps)))))


def _build_reverb_tail_audio(
    audio_src: Path,
    out_wav: Path,
    *,
    cut_sec: float,
    tail_sec: float,
) -> Path:
    """复用 build_live_reverb_audio 在 cut_sec 收刀并生成 tail_sec 立体声大厅混响余尾。"""
    return build_live_reverb_audio(audio_src, out_wav, voice_end_sec=cut_sec, total_dur_sec=cut_sec + tail_sec)


def build_live_reverb_audio(
    audio_src: Path,
    out_wav: Path,
    *,
    voice_end_sec: float,
    total_dur_sec: float,
) -> Path:
    """保留 [0 .. voice_end_sec] 完整主唱吐字（绝不倒退切字），在 [voice_end_sec .. total_dur_sec] 平滑切入立体声大厅混响余尾。"""
    ffmpeg = find_ffmpeg()
    cut_s = max(0.5, min(float(voice_end_sec), float(total_dur_sec) - 0.15))
    tail_dur = max(0.20, float(total_dur_sec) - cut_s)
    slice_start = max(0.0, cut_s - 0.42)
    slice_dur = max(0.10, cut_s - slice_start)
    # 主干末尾给 0.14s 柔和衔接而非 35ms 断头刀，防止掐断尾音泛音
    main_fade_st = max(0.0, cut_s - 0.14)
    fade_st = tail_dur * 0.15
    fade_d = max(0.15, tail_dur - fade_st)
    fc = (
        f"[0:a]apad=pad_dur=3.0,asplit=2[asrc1][asrc2];"
        f"[asrc1]atrim=0:{cut_s:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={main_fade_st:.6f}:d=0.14:curve=qsin[amain];"
        f"[asrc2]atrim={slice_start:.6f}:{cut_s:.6f},asetpts=PTS-STARTPTS,"
        f"apad=pad_dur={tail_dur + 1.2:.4f},"
        f"aecho=0.82:0.86:70|150|255|390|560|780:0.60|0.52|0.44|0.36|0.28|0.20,"
        f"aecho=0.80:0.78:47|113|211:0.44|0.34|0.24,"
        f"lowpass=f=3600,"
        f"atrim={slice_dur:.6f}:{slice_dur + tail_dur:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=in:st=0:d=0.04,afade=t=out:st={fade_st:.6f}:d={fade_d:.6f}:curve=qsin[atail];"
        f"[amain][atail]concat=n=2:v=0:a=1[aout]"
    )
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(audio_src),
            "-filter_complex",
            fc,
            "-map",
            "[aout]",
            "-ac",
            "2",
            "-ar",
            "44100",
            "-acodec",
            "pcm_s16le",
            str(out_wav),
        ]
    )
    return out_wav


def apply_outro(
    video_path: str | Path,
    out_path: str | Path,
    *,
    mode: OutroMode = "live_reverb",
    audio_path: str | Path | None = None,
    beats_json: str | Path | None = None,
    freeze_sec: float = 0.85,
    voice_end_sec: float | None = None,
    verify: bool = True,
) -> OperationResult:
    """对成片施加短视频工业级自然收尾（reverb_freeze / speed_ramp_freeze / seamless_loop）。"""
    t0 = time.perf_counter()
    src = Path(video_path)
    info = probe_media(src)
    if not info.exists or info.is_image or info.width <= 0:
        raise ValueError(f"无效视频输入: {src}")

    w = even_dim(info.width)
    h = even_dim(info.height)
    fps = info.fps if info.fps > 1.0 else 24.0
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg()
    enc_args, active_encoder = video_encode_args(crf=18, preset="medium")
    audio_src = Path(audio_path) if audio_path is not None else (src if info.has_audio else None)
    has_aud = audio_src is not None and probe_media(audio_src).has_audio

    if mode == "live_reverb":
        # 全 3D 活体余韵收尾：画面 100% -c:v copy 零死图冻结，音轨在 voice_end_sec 后平滑切入立体声大厅混响
        dur = info.duration_sec if info.duration_sec > 0.0 else (info.nb_frames / fps)
        cut_s = float(voice_end_sec) if (voice_end_sec is not None and 0.5 < float(voice_end_sec) < dur - 0.15) else max(0.5, dur - max(0.4, float(freeze_sec)))
        tmp_lr = make_temp_file(suffix=".wav", prefix="cp_live_rev_") if has_aud else None
        try:
            cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src)]
            if has_aud and audio_src is not None and tmp_lr is not None:
                build_live_reverb_audio(audio_src, tmp_lr, voice_end_sec=cut_s, total_dur_sec=dur)
                cmd.extend(["-i", str(tmp_lr), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(dst)])
            else:
                cmd.extend(["-c:v", "copy", "-an", "-movflags", "+faststart", str(dst)])
            run_cmd(cmd)
        finally:
            if tmp_lr is not None:
                try:
                    tmp_lr.unlink(missing_ok=True)
                except OSError:
                    pass
        rep = (
            verify_output(
                dst,
                ref_audio=audio_src if has_aud else None,
                expected_frames=info.nb_frames if info.nb_frames > 0 else None,
                expected_duration=dur,
                duration_tol_sec=0.30,
                check_non_black_tail=True,
                min_audio_corr=0.85,
                corr_max_sec=max(0.5, cut_s - 0.15),
            )
            if verify
            else None
        )
        return OperationResult(
            ok=(rep.ok if rep else dst.is_file()),
            command="outro",
            output_path=str(dst),
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            message=f"短视频全活体余韵收尾完成（mode=live_reverb, voice_end={cut_s:.2f}s, total={dur:.2f}s）",
            verify=rep,
            detail={"mode": mode, "cut_sec": round(cut_s, 3), "tail_sec": round(dur - cut_s, 3), "total_duration_sec": round(dur, 3)},
        )

    if mode == "seamless_loop":
        # 零黑场莫比乌斯循环：画面零损直通，音频首尾施加 0.08s 极短无咔哒平滑
        dur = info.duration_sec if info.duration_sec > 0.0 else (info.nb_frames / fps)
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src)]
        if has_aud and audio_src is not None:
            cmd.extend(["-i", str(audio_src)])
            f_out = max(0.0, dur - 0.08)
            a_fc = (
                f"[1:a]apad=pad_dur=2.0,atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d=0.04,afade=t=out:st={f_out:.6f}:d=0.08[aout]"
            )
            cmd.extend(
                [
                    "-filter_complex",
                    a_fc,
                    "-map",
                    "0:v:0",
                    "-map",
                    "[aout]",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
        else:
            cmd.extend(["-c:v", "copy", "-an", "-movflags", "+faststart", str(dst)])
        run_cmd(cmd)
        rep = (
            verify_output(
                dst,
                ref_audio=audio_src if has_aud else None,
                expected_frames=info.nb_frames if info.nb_frames > 0 else None,
                expected_duration=dur,
                duration_tol_sec=0.30,
                check_non_black_tail=True,
                min_audio_corr=0.88,
            )
            if verify
            else None
        )
        return OperationResult(
            ok=(rep.ok if rep else dst.is_file()),
            command="outro",
            output_path=str(dst),
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            message="短视频无缝循环收尾完成（零黑场 + 无咔哒音频首尾平滑）",
            verify=rep,
            detail={"mode": mode, "duration_sec": round(dur, 3)},
        )

    # 解码原片 RGB24 至 %TEMP% 临时文件
    tmp_in = make_temp_file(suffix=".rgb", prefix="cp_outro_in_")
    tmp_out = make_temp_file(suffix=".rgb", prefix="cp_outro_out_")
    tmp_wav = make_temp_file(suffix=".wav", prefix="cp_outro_aud_") if has_aud else None
    try:
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(src),
                "-vf",
                f"scale={w}:{h}",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                str(tmp_in),
            ]
        )
        frame_bytes = w * h * 3
        raw = np.fromfile(tmp_in, dtype=np.uint8)
        n_src = len(raw) // frame_bytes
        if n_src < 4:
            raise RuntimeError(f"视频帧数过少，无法执行收尾处理: {n_src}")
        frames = raw[: n_src * frame_bytes].reshape((n_src, h, w, 3))
        vig_mask = _build_vignette_mask(h, w)

        if mode == "reverb_freeze":
            cut_f = _pick_snap_cut_frame(n_src, fps, beats_json)
            cut_sec = cut_f / fps
            f_cnt = max(4, int(round(max(0.25, float(freeze_sec)) * fps)))
            tail_sec = f_cnt / fps
            anchor_frame = frames[cut_f - 1]
            with tmp_out.open("wb") as fout:
                fout.write(frames[:cut_f].tobytes())
                for k in range(f_cnt):
                    u = k / float(max(1, f_cnt - 1))
                    w_s = _smoothstep5(u)
                    zoom = 1.0 + 0.062 * w_s
                    flash = 0.14 * (1.0 - k / 2.0) if k < 2 else 0.0
                    vig = 0.22 * w_s
                    zf = _zoom_anchor_frame(anchor_frame, zoom, anchor_y_ratio=0.36)
                    zf = _apply_vignette_and_flash(zf, flash_boost=flash, vignette_strength=vig, vig_mask=vig_mask)
                    fout.write(zf.tobytes())
            total_frames = cut_f + f_cnt
        else:
            # speed_ramp_freeze: 末段 1.2s 五次曲线平滑慢放展开至 1.65x + 0.40s 微推凝固
            ramp_src_f = min(max(6, int(round(1.2 * fps))), max(4, int(round(n_src * 0.35))))
            ramp_start = n_src - ramp_src_f
            ramp_out_f = max(ramp_src_f + 4, int(round(ramp_src_f * 1.65)))
            hold_f = max(4, int(round(0.40 * fps)))
            cut_sec = n_src / fps
            tail_sec = (ramp_out_f - ramp_src_f + hold_f) / fps
            with tmp_out.open("wb") as fout:
                if ramp_start > 0:
                    fout.write(frames[:ramp_start].tobytes())
                for k in range(ramp_out_f):
                    u = k / float(max(1, ramp_out_f - 1))
                    # 减速曲线：前半段接近原速，后半段平滑缓停
                    prog = 1.0 - (1.0 - u) ** 1.85
                    src_idx = min(n_src - 1, ramp_start + int(round(prog * (ramp_src_f - 1))))
                    zoom = 1.0 + 0.03 * _smoothstep5(u)
                    zf = _zoom_anchor_frame(frames[src_idx], zoom, anchor_y_ratio=0.36)
                    fout.write(zf.tobytes())
                anchor_frame = frames[n_src - 1]
                for k in range(hold_f):
                    u = k / float(max(1, hold_f - 1))
                    w_s = _smoothstep5(u)
                    zf = _zoom_anchor_frame(anchor_frame, 1.03 + 0.035 * w_s, anchor_y_ratio=0.36)
                    zf = _apply_vignette_and_flash(zf, vignette_strength=0.20 * w_s, vig_mask=vig_mask)
                    fout.write(zf.tobytes())
            total_frames = ramp_start + ramp_out_f + hold_f

        total_dur = total_frames / fps
        cmd = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-r",
            f"{fps:.4f}",
            "-i",
            str(tmp_out),
        ]
        if has_aud and audio_src is not None and tmp_wav is not None:
            _build_reverb_tail_audio(audio_src, tmp_wav, cut_sec=cut_sec, tail_sec=tail_sec)
            cmd.extend(
                [
                    "-i",
                    str(tmp_wav),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    *enc_args,
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    f"{total_dur:.6f}",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
        else:
            cmd.extend(
                [
                    "-map",
                    "0:v:0",
                    "-an",
                    *enc_args,
                    "-pix_fmt",
                    "yuv420p",
                    "-t",
                    f"{total_dur:.6f}",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
        run_cmd(cmd)
    finally:
        for tp in (tmp_in, tmp_out, tmp_wav):
            if tp is not None:
                try:
                    if tp.exists():
                        tp.unlink()
                except OSError:
                    pass

    rep = (
        verify_output(
            dst,
            ref_audio=audio_src if has_aud else None,
            expected_frames=total_frames,
            expected_duration=total_dur,
            duration_tol_sec=0.30,
            check_non_black_tail=True,
            min_audio_corr=0.85,
            corr_max_sec=max(0.5, cut_sec - 0.15),
        )
        if verify
        else None
    )
    return OperationResult(
        ok=(rep.ok if rep else dst.is_file()),
        command="outro",
        output_path=str(dst),
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        message=f"短视频自然收尾完成（mode={mode}, cut={cut_sec:.2f}s, tail=+{tail_sec:.2f}s, total={total_dur:.2f}s）",
        verify=rep,
        detail={
            "mode": mode,
            "cut_sec": round(cut_sec, 3),
            "tail_sec": round(tail_sec, 3),
            "total_frames": total_frames,
            "total_duration_sec": round(total_dur, 3),
            "video_encoder": active_encoder,
        },
    )


def build_natural_tail_audio(
    audio_src: Path,
    out_wav: Path,
    *,
    target_dur_sec: float,
    fade_sec: float = 0.30,
) -> None:
    """标杆同款原声自然收口：零人工假混响，仅在完整乐句尾拍末尾施加丝滑 qsin 微淡出。"""
    ffmpeg = find_ffmpeg()
    dur = max(0.3, float(target_dur_sec))
    fd = max(0.08, min(float(fade_sec), dur * 0.35))
    st = max(0.0, dur - fd)
    fc = (
        f"[0:a]aformat=channel_layouts=stereo,apad=pad_dur=2.0,atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={st:.6f}:d={fd:.6f}:curve=qsin[aout]"
    )
    run_cmd([ffmpeg, "-y", "-v", "error", "-i", str(audio_src), "-filter_complex", fc, "-map", "[aout]", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out_wav)])

