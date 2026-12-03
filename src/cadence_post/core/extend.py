"""#6 短视频四段式无缝循环延展引擎（如 11s AI 短片 -> 20s 完整高潮）。

四段式无缝架构：
  1) 正放主段 [0, pivot_end)                    —— 完整保留起势与前段动作
  2) 0 跳帧倒放回流 [boom_start, pivot_end-1]   —— Boomerang 零像素跳变回退
  3) 镜像翻转 + 1.07x 近景变奏 [boom_start+1, match_src) —— 模拟多机位消除重复疲劳
  4) L1 同构姿态匹配 [match_dst, N_src)         —— 隐藏切点并完整保留终局招牌定格

严格遵循全局不变量：
  - 灰度帧分析一律落盘 %TEMP% 临时文件后由 np.fromfile 读取（严禁 stdout '-' 管道）；
  - 编码统一走 video_encode_args()（优先 h264_nvenc 硬编，自动回退 libx264）；
  - 全程按整数帧精确推导，输出帧数恒等于 round(target_duration_sec * fps)，无片尾黑屏。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from cadence_post.core.dub import dub_video
from cadence_post.core.ffmpeg_utils import (
    even_dim,
    find_ffmpeg,
    make_temp_file,
    run_cmd,
    video_encode_args,
)
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.types import OperationResult


@dataclass(frozen=True)
class ExtendPlan:
    """四段式无缝延展的精确整数帧编排方案。"""

    src_frames: int
    target_frames: int
    fps: int
    pivot_end: int
    boom_start: int
    match_src: int
    match_dst: int
    match_l1: float
    segments: tuple[tuple[str, int, int, bool, bool], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "src_frames": self.src_frames,
            "target_frames": self.target_frames,
            "fps": self.fps,
            "pivot_end": self.pivot_end,
            "boom_start": self.boom_start,
            "match_src": self.match_src,
            "match_dst": self.match_dst,
            "match_l1": round(self.match_l1, 3),
            "segments": [
                {
                    "name": name,
                    "start_frame": s,
                    "end_frame": e,
                    "length": e - s,
                    "reverse": rev,
                    "mirror_zoom": mz,
                }
                for name, s, e, rev, mz in self.segments
            ],
        }


def _decode_gray_thumbs(video_path: Path, fps: int, w: int = 90, h: int = 160) -> np.ndarray:
    """将视频解码为小尺寸灰度帧序列（落盘 %TEMP% 临时文件再 np.fromfile 读取）。"""
    tmp_raw = make_temp_file(suffix=".raw", prefix="cp_ext_gray_")
    ffmpeg = find_ffmpeg()
    try:
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(video_path),
                "-vf",
                f"fps={fps},scale={w}:{h}",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                str(tmp_raw),
            ]
        )
        raw = np.fromfile(tmp_raw, dtype=np.uint8)
    finally:
        try:
            if tmp_raw.exists():
                tmp_raw.unlink()
        except OSError:
            pass

    frame_bytes = w * h
    n_frames = len(raw) // frame_bytes
    if n_frames <= 0:
        raise RuntimeError(f"无法解码视频灰度缩略帧: {video_path}")
    return raw[: n_frames * frame_bytes].reshape(n_frames, h, w).astype(np.float32)


def plan_four_segment_extend(
    thumbs: np.ndarray,
    *,
    fps: int,
    target_frames: int,
    mirror_zoom: bool = True,
) -> ExtendPlan:
    """根据帧间 L1 姿态相似度矩阵自动规划严格守恒总帧数的四段式延展方案。"""
    n_src = int(thumbs.shape[0])
    if target_frames <= n_src:
        segs = (("main_trim", 0, target_frames, False, False),)
        return ExtendPlan(
            src_frames=n_src,
            target_frames=target_frames,
            fps=fps,
            pivot_end=target_frames,
            boom_start=0,
            match_src=target_frames,
            match_dst=0,
            match_l1=0.0,
            segments=segs,
        )

    # 目标额外补足帧数
    extra = target_frames - n_src
    # 设定主段高潮折返点：保留约 82% 原片（约 9.1s / 11s），同时确保尾段有足够终局定格
    tail_min = max(fps, int(round(n_src * 0.14)))
    pivot_end = max(int(round(n_src * 0.65)), min(n_src - tail_min, int(round(n_src * 0.83))))

    # 向量化在 [src_lo, src_hi] 与 [dst_lo, dst_hi] 搜索 L1 差异最小的同构姿态对 (match_src -> match_dst)
    # 约束：总帧数 = pivot_end + (pivot_end - boom_start) + (match_src - boom_start) + (n_src - match_dst)
    # 化简得：2 * (pivot_end - boom_start) + (match_src - pivot_end) + (n_src - match_dst) == target_frames
    # 若单次 4 段无法覆盖超长目标（如 6s -> 25s），回退到多段 Boomerang 循环
    min_boom_len = max(int(round(fps * 1.2)), min(int(round(n_src * 0.18)), pivot_end // 2))
    max_boom_len = max(min_boom_len + 1, int(round(pivot_end * 0.68)))

    best_score = float("inf")
    best_tuple: tuple[int, int, int, float] | None = None

    src_lo = max(pivot_end - 8, int(round(n_src * 0.72)))
    src_hi = min(n_src - max(6, fps // 2), pivot_end + 10)
    dst_lo = max(int(round(n_src * 0.25)), fps)
    dst_hi = max(dst_lo + 1, min(pivot_end - max(12, fps), int(round(n_src * 0.72))))

    # 降采样搜索步长（每 2 帧探一次，毫秒级完成）
    src_cands = list(range(src_lo, max(src_lo + 1, src_hi + 1), 2))
    dst_cands = list(range(dst_lo, max(dst_lo + 1, dst_hi + 1), 2))

    # 预先展平计算 L1 矩阵
    flat = thumbs.reshape(n_src, -1)
    for m_src in src_cands:
        f_src = flat[min(m_src, n_src - 1)]
        for m_dst in dst_cands:
            if m_dst >= m_src - max(12, fps):
                continue
            # 由守恒方程反推 boom_start：
            # seg1=pivot_end, seg2=(pivot_end-boom_start), seg3=(m_src-boom_start), seg4=(n_src-m_dst)
            # 总和 = 2*pivot_end - 2*boom_start + m_src + n_src - m_dst = target_frames
            two_boom_start = 2 * pivot_end + m_src + n_src - m_dst - target_frames
            m_src_adj = m_src
            if two_boom_start % 2 != 0:
                m_src_adj = min(n_src - 1, m_src + 1)
                two_boom_start = 2 * pivot_end + m_src_adj + n_src - m_dst - target_frames
            if two_boom_start % 2 != 0:
                continue
            b_start = two_boom_start // 2
            boom_len = pivot_end - b_start
            seg3_len = m_src_adj - b_start
            if not (min_boom_len <= boom_len <= max_boom_len):
                continue
            if b_start < fps // 2 or seg3_len < min_boom_len:
                continue
            l1 = float(np.mean(np.abs(f_src - flat[m_dst])))
            # 轻微偏好倒放段落在 2.2s ~ 3.5s 黄金体感区
            ideal_boom = fps * 2.75
            score = l1 + 0.04 * abs(boom_len - ideal_boom)
            if score < best_score:
                best_score = score
                best_tuple = (b_start, m_src_adj, m_dst, l1)

    if best_tuple is not None:
        b_start, m_src, m_dst, l1 = best_tuple
        segs = (
            ("seg1_main", 0, pivot_end, False, False),
            ("seg2_boomerang", b_start, pivot_end, True, False),
            ("seg3_mirror_zoom", b_start, m_src, False, mirror_zoom),
            ("seg4_match_tail", m_dst, n_src, False, False),
        )
        return ExtendPlan(
            src_frames=n_src,
            target_frames=target_frames,
            fps=fps,
            pivot_end=pivot_end,
            boom_start=b_start,
            match_src=m_src,
            match_dst=m_dst,
            match_l1=l1,
            segments=segs,
        )

    # 兜底：若源视频过短（如 4s 延展到 20s），自动插入多轮对称 Boomerang + 镜像段精确凑齐 target_frames
    loop_lo = max(2, int(round(n_src * 0.25)))
    loop_hi = max(loop_lo + 4, int(round(n_src * 0.85)))
    loop_len = loop_hi - loop_lo
    seg_list: list[tuple[str, int, int, bool, bool]] = [("seg1_main", 0, loop_hi, False, False)]
    acc = loop_hi
    tail_len = n_src - loop_lo
    need_mid = max(0, target_frames - acc - tail_len)
    flip_idx = 0
    while need_mid > 0:
        chunk = min(loop_len, need_mid)
        rev = (flip_idx % 2 == 0)
        mz = (flip_idx % 2 == 1) and mirror_zoom
        s_f = loop_hi - chunk if rev else loop_lo
        e_f = loop_hi if rev else loop_lo + chunk
        seg_list.append((f"seg_mid_{flip_idx}", s_f, e_f, rev, mz))
        acc += chunk
        need_mid -= chunk
        flip_idx += 1
    rem = target_frames - acc
    tail_start = max(0, n_src - rem)
    seg_list.append(("seg_tail", tail_start, n_src, False, False))
    return ExtendPlan(
        src_frames=n_src,
        target_frames=target_frames,
        fps=fps,
        pivot_end=loop_hi,
        boom_start=loop_lo,
        match_src=loop_hi,
        match_dst=tail_start,
        match_l1=0.0,
        segments=tuple(seg_list),
    )


def extend_video(
    video_path: str | Path,
    out_path: str | Path,
    *,
    target_duration_sec: float = 20.0,
    fps: int = 24,
    audio_path: str | Path | None = None,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.40,
    mirror_zoom: bool = True,
    zoom_ratio: float = 1.07,
    verify: bool = True,
) -> OperationResult:
    """将短视频（如 11s）通过四段式无缝循环延展至目标时长（如 20.00s），可选一次性贴乐。"""
    t0 = time.perf_counter()
    src = Path(video_path)
    info = probe_media(src)
    if not info.exists or info.is_image or info.width <= 0:
        raise ValueError(f"无效视频输入: {src}")

    fps_int = max(1, int(fps))
    w_out = even_dim(info.width)
    h_out = even_dim(info.height)
    target_frames = max(fps_int, int(round(float(target_duration_sec) * fps_int)))
    actual_dur = target_frames / float(fps_int)

    thumbs = _decode_gray_thumbs(src, fps_int)
    plan = plan_four_segment_extend(
        thumbs,
        fps=fps_int,
        target_frames=target_frames,
        mirror_zoom=mirror_zoom,
    )

    n_segs = len(plan.segments)
    filter_parts: list[str] = []
    base = (
        f"[0:v]setpts=PTS-STARTPTS,fps={fps_int},"
        f"scale={w_out}:{h_out}:flags=lanczos,setsar=1,format=yuv420p"
    )
    if n_segs == 1:
        filter_parts.append(f"{base}[b0]")
    else:
        outs = "".join(f"[b{i}]" for i in range(n_segs))
        filter_parts.append(f"{base},split={n_segs}{outs}")

    seg_tags: list[str] = []
    zr = max(1.01, float(zoom_ratio))
    for i, (_name, s_f, e_f, rev, mz) in enumerate(plan.segments):
        ops = [f"trim=start_frame={s_f}:end_frame={e_f}", "setpts=PTS-STARTPTS"]
        if rev:
            ops.append("reverse")
            ops.append("setpts=PTS-STARTPTS")
        if mz:
            ops.append(
                f"hflip,crop=iw/{zr:.3f}:ih/{zr:.3f}:(iw-ow)/2:(ih-oh)*0.34,"
                f"scale={w_out}:{h_out}:flags=lanczos,setsar=1"
            )
        ops.append(f"setpts=N/({fps_int}*TB)")
        filter_parts.append(f"[b{i}]{','.join(ops)}[s{i}]")
        seg_tags.append(f"[s{i}]")

    if n_segs == 1:
        filter_parts.append(f"[s0]trim=end_frame={target_frames},setpts=N/({fps_int}*TB),format=yuv420p[vout]")
    else:
        filter_parts.append(
            f"{''.join(seg_tags)}concat=n={n_segs}:v=1:a=0,"
            f"trim=end_frame={target_frames},setpts=N/({fps_int}*TB),format=yuv420p[vout]"
        )

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    enc_args, active_encoder = video_encode_args(crf=17, preset="medium")
    ffmpeg = find_ffmpeg()

    audio_src = Path(audio_path) if audio_path is not None else None
    tmp_silent = make_temp_file(suffix=".mp4", prefix="cp_ext_silent_") if audio_src else dst

    try:
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(src),
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[vout]",
                "-an",
                *enc_args,
                "-movflags",
                "+faststart",
                str(tmp_silent),
            ]
        )
        if audio_src is not None:
            dub_res = dub_video(
                tmp_silent,
                audio_src,
                dst,
                audio_start_sec=audio_start_sec,
                fade_in_sec=fade_in_sec,
                fade_out_sec=fade_out_sec,
                verify=False,
            )
            if not dub_res.ok:
                raise RuntimeError("延展视频贴乐失败")
    finally:
        if audio_src is not None and tmp_silent != dst:
            try:
                if tmp_silent.exists():
                    tmp_silent.unlink()
            except OSError:
                pass

    rep = None
    ok = dst.is_file()
    if verify:
        rep = verify_output(
            dst,
            ref_audio=audio_src,
            ref_audio_start_sec=audio_start_sec,
            expected_frames=target_frames,
            expected_duration=actual_dur,
            duration_tol_sec=0.25,
            min_audio_corr=0.95,
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=ok,
        command="extend",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=(
            f"无缝延展完成（{plan.src_frames} 帧 -> {target_frames} 帧 / {actual_dur:.2f}s @ {fps_int}fps，"
            f"Match-Cut L1={plan.match_l1:.2f}）"
        ),
        verify=rep,
        detail={
            "plan": plan.to_dict(),
            "video_encoder": active_encoder,
            "audio_attached": str(audio_src) if audio_src else "",
        },
    )
