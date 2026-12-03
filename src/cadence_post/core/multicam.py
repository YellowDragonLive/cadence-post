"""#3 同曲多机位强拍混剪：24fps 整数帧恒等推导 + hard/hblur + 静音先剪后统一配乐。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Literal, Sequence

from cadence_post.core.beat_bridge import extract_beat_grid
from cadence_post.core.dub import dub_video
from cadence_post.core.ffmpeg_utils import (
    even_dim,
    find_ffmpeg,
    make_temp_file,
    run_cmd,
)
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.types import OperationResult


def _select_cut_centers(
    raw_centers: Sequence[int],
    *,
    total_frames: int,
    fps: int,
    trans_frames: int,
    min_edge_sec: float = 0.8,
) -> list[int]:
    """筛选距首尾 >= 0.8s 且互不重叠的合法切点中心帧列表。"""
    edge_guard = max(trans_frames + 1, int(round(min_edge_sec * fps)))
    min_gap = max(trans_frames * 2 + 2, int(round(min_edge_sec * fps)))
    selected: list[int] = []
    for c in sorted({int(x) for x in raw_centers}):
        if c <= edge_guard or c >= total_frames - edge_guard:
            continue
        if selected and (c - selected[-1]) < min_gap:
            continue
        selected.append(c)
    return selected


def mix_multicam(
    videos: Sequence[str | Path],
    out_path: str | Path,
    *,
    audio_path: str | Path | None = None,
    target_duration_sec: float = 15.0,
    fps: int = 24,
    target_size: tuple[int, int] = (720, 1280),
    mode: Literal["hard", "hblur", "dissolve"] = "hard",
    trans_frames: int = 4,
    every_n_beats: int = 4,
    cut_frames: Sequence[int] | None = None,
    camera_order: Sequence[int] | None = None,
    allow_motion_dissolve: bool = False,
    fade_in_sec: float = 0.4,
    audio_fade_in_sec: float = 0.15,
    audio_fade_out_sec: float = 0.35,
    verify: bool = True,
) -> OperationResult:
    """将多路同轴异构分辨率/帧率机位按强拍交替混剪，并保持严格整数帧输出与零断拍配乐。"""
    t0 = time.perf_counter()

    # 不变量 #3 机械护栏：默认禁止运动主体 dissolve 防半透明鬼影
    if mode == "dissolve" and not allow_motion_dissolve:
        raise ValueError(
            "运动主体默认禁用 dissolve 以防半透明双影鬼影；请改用 mode='hard' 或 'hblur'，"
            "如确属静态空镜请显式传 allow_motion_dissolve=True"
        )
    if mode not in ("hard", "hblur", "dissolve"):
        raise ValueError(f"不支持的切镜模式 '{mode}'，可选 hard / hblur / dissolve")

    cam_paths = [Path(v) for v in videos]
    if len(cam_paths) < 2:
        raise ValueError(f"多机位混剪至少需要 2 路机位输入，当前仅 {len(cam_paths)} 路")

    for p in cam_paths:
        inf = probe_media(p)
        if not inf.exists or inf.is_image or inf.width <= 0:
            raise ValueError(f"无效机位视频输入: {p}")

    fps_int = max(1, int(fps))
    trans_n = max(2, int(trans_frames))
    total_frames = max(trans_n * 3, int(round(float(target_duration_sec) * fps_int)))
    actual_duration = total_frames / float(fps_int)
    w_out = even_dim(target_size[0])
    h_out = even_dim(target_size[1])

    audio_src = Path(audio_path) if audio_path is not None else cam_paths[0]
    a_info = probe_media(audio_src)
    if not a_info.exists or not a_info.has_audio:
        raise ValueError(f"多机位配乐源缺失音轨: {audio_src}")

    # 1. 获取强拍中心帧序列
    beat_source = "manual_cut_frames"
    bpm = 0.0
    if cut_frames is not None:
        raw_centers = [int(c) for c in cut_frames]
    else:
        grid = extract_beat_grid(audio_src, every_n_beats=every_n_beats)
        beat_source = grid.source
        bpm = grid.bpm
        raw_centers = [int(round(t * fps_int)) for t in grid.downbeats_sec]

    centers = _select_cut_centers(
        raw_centers,
        total_frames=total_frames,
        fps=fps_int,
        trans_frames=trans_n,
        min_edge_sec=0.8,
    )

    # 2. 确定每段 [s, e) 整数帧区间与归属机位索引
    n_cams = len(cam_paths)
    if mode == "hard" or not centers:
        bounds = [0] + centers + [total_frames]
        segments = [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]
        offs: list[int] = []
    else:
        offs = [c - trans_n // 2 for c in centers]
        k_segs = len(centers) + 1
        segments = []
        for i in range(k_segs):
            s = 0 if i == 0 else offs[i - 1]
            e = offs[i] + trans_n if i < k_segs - 1 else total_frames
            segments.append((s, e))

    seg_cams: list[int] = []
    for idx in range(len(segments)):
        if camera_order:
            cam_i = int(camera_order[idx % len(camera_order)]) % n_cams
        else:
            cam_i = idx % n_cams
        seg_cams.append(cam_i)

    # 统计每路机位被引用次数，做 split 避免滤镜标签单次消费报错
    cam_counts = [seg_cams.count(i) for i in range(n_cams)]
    cam_next_slot = [0] * n_cams

    filter_parts: list[str] = []
    for i in range(n_cams):
        base_chain = (
            f"[{i}:v]setpts=PTS-STARTPTS,fps={fps_int},"
            f"trim=end_frame={total_frames},setpts=N/({fps_int}*TB),"
            f"scale={w_out}:{h_out}:force_original_aspect_ratio=increase,"
            f"crop={w_out}:{h_out},setsar=1,settb=1/{fps_int},format=yuv420p"
        )
        cnt = cam_counts[i]
        if cnt == 0:
            continue
        if cnt == 1:
            filter_parts.append(f"{base_chain}[cam{i}_0]")
        else:
            outs = "".join(f"[cam{i}_{slot}]" for slot in range(cnt))
            filter_parts.append(f"{base_chain},split={cnt}{outs}")

    seg_tags: list[str] = []
    for seg_idx, ((s_frame, e_frame), cam_i) in enumerate(zip(segments, seg_cams)):
        slot = cam_next_slot[cam_i]
        cam_next_slot[cam_i] += 1
        in_tag = f"[cam{cam_i}_{slot}]"
        out_tag = f"[seg{seg_idx}]"
        filter_parts.append(
            f"{in_tag}trim=start_frame={s_frame}:end_frame={e_frame},"
            f"setpts=N/({fps_int}*TB),settb=1/{fps_int}{out_tag}"
        )
        seg_tags.append(out_tag)

    # 3. 串联硬切或 xfade 甩镜转场（全程禁止片尾 fade=t=out 黑屏）
    if len(seg_tags) == 1:
        cur_tag = seg_tags[0]
    elif mode == "hard":
        filter_parts.append(
            f"{''.join(seg_tags)}concat=n={len(seg_tags)}:v=1:a=0[v_joined]"
        )
        cur_tag = "[v_joined]"
    else:
        xfade_name = "hblur" if mode == "hblur" else "dissolve"
        dur_str = f"{trans_n / float(fps_int):.6f}"
        prev_tag = seg_tags[0]
        for k, off_frame in enumerate(offs):
            next_tag = seg_tags[k + 1]
            out_xf = "[v_joined]" if k == len(offs) - 1 else f"[xf{k}]"
            off_str = f"{off_frame / float(fps_int):.6f}"
            filter_parts.append(
                f"{prev_tag}{next_tag}xfade=transition={xfade_name}:"
                f"duration={dur_str}:offset={off_str}{out_xf}"
            )
            prev_tag = out_xf
        cur_tag = "[v_joined]"

    # 强制精确帧数与片头柔和淡入（无片尾黑场）
    tail_chain = [f"fps={fps_int}", f"trim=end_frame={total_frames}", f"setpts=N/({fps_int}*TB)"]
    if fade_in_sec > 0.0:
        tail_chain.append(f"fade=t=in:st=0:d={float(fade_in_sec):.3f}")
    tail_chain.append("format=yuv420p")
    filter_parts.append(f"{cur_tag}{','.join(tail_chain)}[vout]")

    # 4. 第一遍：先 -an 剪静音画面；第二遍：一次性无损贴完整音轨
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_silent = make_temp_file(suffix=".mp4", prefix="cp_mcam_silent_")
    ffmpeg = find_ffmpeg()

    try:
        cmd: list[str] = [ffmpeg, "-y", "-v", "error"]
        for p in cam_paths:
            cmd.extend(["-i", str(p)])
        cmd.extend(
            [
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "[vout]",
                "-an",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "medium",
                "-crf",
                "18",
                str(tmp_silent),
            ]
        )
        run_cmd(cmd)

        dub_res = dub_video(
            tmp_silent,
            audio_src,
            dst,
            audio_start_sec=0.0,
            fade_in_sec=audio_fade_in_sec,
            fade_out_sec=audio_fade_out_sec,
            verify=False,
        )
        if not dub_res.ok:
            raise RuntimeError("多机位混剪二次贴音封装失败")
    finally:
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
            expected_frames=total_frames,
            expected_duration=actual_duration,
            duration_tol_sec=0.25,
            min_audio_corr=0.95,
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=ok,
        command="mix",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=f"多机位混剪完成（mode={mode}, {len(segments)} 段, {total_frames} 帧 @ {fps_int}fps）",
        verify=rep,
        detail={
            "mode": mode,
            "fps": fps_int,
            "total_frames": total_frames,
            "target_size": [w_out, h_out],
            "cut_centers_frames": centers,
            "segments_frames": [list(seg) for seg in segments],
            "camera_sequence": seg_cams,
            "beat_source": beat_source,
            "bpm": bpm,
        },
    )
