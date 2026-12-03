"""#2 防坑多路同播对比器：帧率/PTS 归一 + 偶数分辨率对齐 + 实拍感选片排序。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Literal, Sequence

from cadence_post.core.ffmpeg_utils import (
    even_dim,
    ff_escape_filter_path,
    find_cjk_font,
    find_ffmpeg,
    run_cmd,
)
from cadence_post.core.probe_and_verify import (
    evaluate_realism,
    probe_media,
    verify_output,
)
from cadence_post.types import OperationResult, QualityScore


def _escape_drawtext(text: str) -> str:
    """转义 FFmpeg drawtext 的冒号、单引号与百分号。"""
    return (
        text.replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _rank_candidates(
    paths: list[Path],
    labels: list[str],
) -> list[dict[str, Any]]:
    """对所有候选视频计算实拍感指标并按 realism_index 降序排列。"""
    scored: list[tuple[QualityScore, str]] = []
    for p, lbl in zip(paths, labels):
        scored.append((evaluate_realism(p), lbl))
    scored.sort(key=lambda item: item[0].realism_index, reverse=True)
    rankings: list[dict[str, Any]] = []
    for rank_idx, (qs, lbl) in enumerate(scored, start=1):
        entry = qs.to_dict()
        entry["rank"] = rank_idx
        entry["label"] = lbl
        rankings.append(entry)
    return rankings


def compare_videos(
    videos: Sequence[str | Path],
    out_path: str | Path,
    *,
    layout: Literal["hstack", "vstack", "grid"] = "hstack",
    fps: int = 24,
    target_duration_sec: float | None = None,
    fit_mode: Literal["contain", "cover"] = "contain",
    cell_size: tuple[int, int] | None = None,
    labels: Sequence[str] | None = None,
    show_labels: bool = True,
    with_realism_badge: bool = False,
    shared_audio: str | Path | None = None,
    score_candidates: bool = True,
    verify: bool = True,
) -> OperationResult:
    """将 2~4 路异构帧率/分辨率视频统一对齐后同屏对比输出，并附带实拍感选片推荐。"""
    t0 = time.perf_counter()
    paths = [Path(v) for v in videos]
    n = len(paths)
    if n < 2 or n > 4:
        raise ValueError(f"compare 仅支持 2~4 路视频输入，当前收到 {n} 路")

    if layout not in ("hstack", "vstack", "grid"):
        raise ValueError(f"不支持的布局 '{layout}'，可选 hstack / vstack / grid")
    if fit_mode not in ("contain", "cover"):
        raise ValueError(f"不支持的缩放模式 '{fit_mode}'，可选 contain / cover")

    infos = [probe_media(p) for p in paths]
    for p, inf in zip(paths, infos):
        if not inf.exists or inf.is_image or inf.width <= 0 or inf.duration_sec <= 0.0:
            raise ValueError(f"无效对比输入视频: {p}")

    # 默认标签："01 <stem[-8:]>"
    if labels is not None:
        if len(labels) != n:
            raise ValueError(f"labels 数量 ({len(labels)}) 必须与视频数量 ({n}) 一致")
        resolved_labels = [str(lbl) for lbl in labels]
    else:
        resolved_labels = [f"{i + 1:02d} {p.stem[-8:]}" for i, p in enumerate(paths)]

    # 1. 选片实拍感评分与推荐排序
    rankings: list[dict[str, Any]] = []
    score_by_path: dict[str, dict[str, Any]] = {}
    if score_candidates or with_realism_badge:
        rankings = _rank_candidates(paths, resolved_labels)
        score_by_path = {item["path"]: item for item in rankings}

    # 2. 确定偶数单格宽高 (cell_w, cell_h)
    if cell_size is not None:
        cell_w = even_dim(cell_size[0])
        cell_h = even_dim(cell_size[1])
    else:
        cell_w = even_dim(infos[0].width)
        cell_h = even_dim(infos[0].height)

    # 3. 确定严格整数帧数与归一化时间轴（规避 AI 视频非整数帧率抖动）
    fps_int = max(1, int(fps))
    min_dur = min(inf.duration_sec for inf in infos)
    use_dur = min_dur if target_duration_sec is None else min(min_dur, float(target_duration_sec))
    target_frames = max(2, int(round(use_dur * fps_int)))
    actual_dur = target_frames / float(fps_int)

    font_path = find_cjk_font() if show_labels else None
    font_esc = ff_escape_filter_path(font_path) if font_path is not None else ""

    filter_parts: list[str] = []
    v_tags: list[str] = []
    for idx, (p, lbl) in enumerate(zip(paths, resolved_labels)):
        chain: list[str] = [
            "setpts=PTS-STARTPTS",
            f"fps={fps_int}",
            f"trim=end_frame={target_frames}",
            f"setpts=N/({fps_int}*TB)",
        ]
        if fit_mode == "contain":
            chain.append(
                f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease"
            )
            chain.append(
                f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:color=black"
            )
        else:
            chain.append(
                f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=increase"
            )
            chain.append(f"crop={cell_w}:{cell_h}")
        chain.extend(["setsar=1", "format=yuv420p"])

        if show_labels and font_esc:
            badge_text = lbl
            if with_realism_badge and str(p) in score_by_path:
                ri = score_by_path[str(p)]["realism_index"]
                badge_text = f"{lbl} | {ri:.1f}"
            txt_esc = _escape_drawtext(badge_text)
            chain.append(
                f"drawtext=fontfile='{font_esc}':text='{txt_esc}':"
                "x=10:y=10:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=5"
            )

        tag = f"[v{idx}]"
        filter_parts.append(f"[{idx}:v]{','.join(chain)}{tag}")
        v_tags.append(tag)

    # 4. 拼接多路布局（保证最终宽高为偶数）
    if layout == "hstack" or (layout == "grid" and n == 2):
        filter_parts.append(f"{''.join(v_tags)}hstack=inputs={n}[vout]")
        out_w, out_h = cell_w * n, cell_h
    elif layout == "vstack":
        filter_parts.append(f"{''.join(v_tags)}vstack=inputs={n}[vout]")
        out_w, out_h = cell_w, cell_h * n
    else:
        # 2x2 网格：xstack 兼容 3 路（第 4 格留黑）或 4 路
        coords = ["0_0", "w0_0", "0_h0", "w0_h0"][:n]
        filter_parts.append(
            f"{''.join(v_tags)}xstack=inputs={n}:layout={'|'.join(coords)}:fill=black[vout]"
        )
        out_w, out_h = cell_w * 2, cell_h * 2

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg()

    cmd: list[str] = [ffmpeg, "-y", "-v", "error"]
    for p in paths:
        cmd.extend(["-i", str(p)])

    audio_idx: int | None = None
    if shared_audio is not None:
        sa_path = Path(shared_audio)
        sa_info = probe_media(sa_path)
        if not sa_info.exists or not sa_info.has_audio:
            raise ValueError(f"shared_audio 无效或不含音轨: {sa_path}")
        cmd.extend(["-i", str(sa_path)])
        audio_idx = n
    elif infos[0].has_audio:
        audio_idx = 0

    if audio_idx is not None:
        filter_parts.append(
            f"[{audio_idx}:a]atrim=0:{actual_dur:.6f},asetpts=PTS-STARTPTS[aout]"
        )

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
        ]
    )
    if audio_idx is not None:
        cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")

    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )
    run_cmd(cmd)

    rep = None
    ok = dst.is_file()
    if verify:
        rep = verify_output(
            dst,
            expected_frames=target_frames,
            expected_duration=actual_dur,
            duration_tol_sec=0.25,
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=ok,
        command="compare",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=f"已完成 {n} 路 {layout} 同播对比（{out_w}x{out_h} @ {fps_int}fps, {target_frames} 帧）",
        verify=rep,
        detail={
            "layout": layout,
            "fps": fps_int,
            "target_frames": target_frames,
            "cell_size": [cell_w, cell_h],
            "output_size": [out_w, out_h],
            "labels": resolved_labels,
            "rankings": rankings,
        },
    )
