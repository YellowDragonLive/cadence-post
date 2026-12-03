"""多模态视觉审查接触表生成器：Before/After 对比、混剪切点防鬼影与 5 帧总览条。"""

from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Sequence

from cadence_post.core.ffmpeg_utils import (
    even_dim,
    ff_escape_filter_path,
    find_cjk_font,
    find_ffmpeg,
    make_temp_dir,
    run_cmd,
)
from cadence_post.core.probe_and_verify import probe_media


def _escape_lbl(text: str) -> str:
    return (
        text.replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def _default_sheet_path(src: Path) -> Path:
    sheet_dir = Path(tempfile.gettempdir()) / "cadence_post_sheets"
    sheet_dir.mkdir(parents=True, exist_ok=True)
    return sheet_dir / f"{src.stem}_sheet_{uuid.uuid4().hex[:6]}.png"


def _extract_indexed_frames(
    media_path: Path,
    frame_indices: Sequence[int],
    labels: Sequence[str],
    out_dir: Path,
    *,
    cell_w: int,
    cell_h: int,
    is_image: bool,
) -> list[Path]:
    """抽取指定帧号列表并缩放到统一宽高（附带左上角半透明文字角标）。"""
    ffmpeg = find_ffmpeg()
    font = find_cjk_font()
    font_esc = ff_escape_filter_path(font) if font is not None else ""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Path] = []

    if is_image:
        for i, lbl in enumerate(labels):
            dst = out_dir / f"tile_{i:03d}.png"
            vf = [
                f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease",
                f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:color=black",
            ]
            if font_esc:
                vf.append(
                    f"drawtext=fontfile='{font_esc}':text='{_escape_lbl(lbl)}':"
                    "x=8:y=8:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=4"
                )
            run_cmd([ffmpeg, "-y", "-v", "error", "-i", str(media_path), "-vf", ",".join(vf), "-frames:v", "1", str(dst)])
            results.append(dst)
        return results

    # 一次性按唯一帧号解码全部所需帧，避免重复打开长视频
    uniq = sorted(set(max(0, int(idx)) for idx in frame_indices))
    raw_dir = out_dir / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    sel_expr = "+".join(f"eq(n,{idx})" for idx in uniq)
    vf_extract = (
        f"select='{sel_expr}',"
        f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
        f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:color=black"
    )
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(media_path),
            "-vf",
            vf_extract,
            "-vsync",
            "0",
            "-start_number",
            "0",
            str(raw_dir / "%03d.png"),
        ]
    )
    extracted = sorted(raw_dir.glob("*.png"))
    if not extracted:
        raise RuntimeError(f"接触表抽帧失败（输出为空）: {media_path}")
    idx_to_file = {
        idx: extracted[min(pos, len(extracted) - 1)] for pos, idx in enumerate(uniq)
    }

    for i, (f_idx, lbl) in enumerate(zip(frame_indices, labels)):
        raw_png = idx_to_file[max(0, int(f_idx))]
        dst = out_dir / f"tile_{i:03d}.png"
        if font_esc:
            run_cmd(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(raw_png),
                    "-vf",
                    f"drawtext=fontfile='{font_esc}':text='{_escape_lbl(lbl)}':"
                    "x=8:y=8:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=4",
                    "-frames:v",
                    "1",
                    str(dst),
                ]
            )
        else:
            shutil.copyfile(raw_png, dst)
        results.append(dst)
    return results


def _compose_grid(
    tiles: Sequence[Path],
    cols: int,
    rows: int,
    out_png: Path,
    *,
    cell_w: int,
    cell_h: int,
    max_width: int,
) -> Path:
    """用 FFmpeg xstack 将多块图砖拼合为单张审查接触表 PNG（限制总宽 <= max_width）。"""
    ffmpeg = find_ffmpeg()
    n = len(tiles)
    cmd: list[str] = [ffmpeg, "-y", "-v", "error"]
    for t in tiles:
        cmd.extend(["-i", str(t)])

    coords: list[str] = []
    for idx in range(n):
        r = idx // cols
        c = idx % cols
        coords.append(f"{c * cell_w}_{r * cell_h}")

    total_w = cols * cell_w
    scale_suffix = ""
    if total_w > max_width:
        target_w = even_dim(max_width)
        scale_suffix = f",scale={target_w}:-2"

    if n == 1:
        fc = f"[0:v]null{scale_suffix}[vout]"
    else:
        ins = "".join(f"[{i}:v]" for i in range(n))
        fc = f"{ins}xstack=inputs={n}:layout={'|'.join(coords)}:fill=0x181818{scale_suffix}[vout]"

    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd.extend(["-filter_complex", fc, "-map", "[vout]", "-frames:v", "1", str(out_png)])
    run_cmd(cmd)
    return out_png


def generate_contact_sheet(
    video_or_image: str | Path,
    out_png: str | Path | None = None,
    *,
    ref_before: str | Path | None = None,
    cut_frames: Sequence[int] | None = None,
    fps: float | None = None,
    max_width: int = 1600,
) -> Path:
    """生成轻量多模态视觉审查接触表 PNG（支持 Before/After、切点鬼影三连帧与 5 帧总览）。"""
    src = Path(video_or_image)
    info = probe_media(src)
    if not info.exists or info.width <= 0:
        raise FileNotFoundError(f"无法为无效媒体生成接触表: {src}")

    dst = Path(out_png) if out_png is not None else _default_sheet_path(src)
    nb = max(1, info.nb_frames)
    is_portrait = info.height > info.width
    work = make_temp_dir(prefix="cp_sheet_")

    try:
        # 模式 1：Before vs After 同帧对比（3列 x 2行，静态图 1列 x 2行）
        if ref_before is not None:
            b_path = Path(ref_before)
            b_info = probe_media(b_path)
            b_nb = max(1, b_info.nb_frames)
            cols = 1 if (info.is_image or b_info.is_image) else 3
            cell_w = even_dim(min(480, max(240, max_width // cols)))
            cell_h = even_dim(cell_w * info.height / max(1, info.width))

            if cols == 1:
                b_idxs, a_idxs = [0], [0]
            else:
                b_idxs = [0, int(round(0.50 * (b_nb - 1))), int(round(0.95 * (b_nb - 1)))]
                a_idxs = [0, int(round(0.50 * (nb - 1))), int(round(0.95 * (nb - 1)))]

            b_tiles = _extract_indexed_frames(
                b_path,
                b_idxs,
                [f"BEFORE #{x}" for x in b_idxs],
                work / "before",
                cell_w=cell_w,
                cell_h=cell_h,
                is_image=b_info.is_image,
            )
            a_tiles = _extract_indexed_frames(
                src,
                a_idxs,
                [f"AFTER #{x}" for x in a_idxs],
                work / "after",
                cell_w=cell_w,
                cell_h=cell_h,
                is_image=info.is_image,
            )
            return _compose_grid(
                b_tiles + a_tiles,
                cols=cols,
                rows=2,
                out_png=dst,
                cell_w=cell_w,
                cell_h=cell_h,
                max_width=max_width,
            )

        # 模式 2：多机位切点鬼影三连帧 (c-2, c, c+2) + 末帧
        if cut_frames:
            cols = 3
            cell_w = even_dim(min(440, max_width // cols))
            cell_h = even_dim(cell_w * info.height / max(1, info.width))
            pick_idxs: list[int] = []
            pick_lbls: list[str] = []
            for k, c in enumerate(list(cut_frames)[:4], start=1):
                f_prev = max(0, int(c) - 2)
                f_mid = max(0, min(nb - 1, int(c)))
                f_next = min(nb - 1, int(c) + 2)
                pick_idxs.extend([f_prev, f_mid, f_next])
                pick_lbls.extend([f"CUT{k} {f_prev}", f"CUT{k} @{f_mid}", f"CUT{k} {f_next}"])
            pick_idxs.append(nb - 1)
            pick_lbls.append(f"TAIL #{nb - 1}")
            tiles = _extract_indexed_frames(
                src,
                pick_idxs,
                pick_lbls,
                work / "cuts",
                cell_w=cell_w,
                cell_h=cell_h,
                is_image=False,
            )
            rows = (len(tiles) + cols - 1) // cols
            return _compose_grid(
                tiles,
                cols=cols,
                rows=rows,
                out_png=dst,
                cell_w=cell_w,
                cell_h=cell_h,
                max_width=max_width,
            )

        # 模式 3：常规 5 帧总览审查条（竖屏 5x1，横屏 3x2）
        cols = 5 if is_portrait else 3
        cell_w = even_dim(min(420, max_width // cols))
        cell_h = even_dim(cell_w * info.height / max(1, info.width))
        if info.is_image:
            idxs = [0]
            lbls = ["IMAGE"]
            cols = 1
        else:
            idxs = [
                0,
                int(round(0.25 * (nb - 1))),
                int(round(0.50 * (nb - 1))),
                int(round(0.75 * (nb - 1))),
                nb - 1,
            ]
            lbls = [f"0% #{idxs[0]}", f"25% #{idxs[1]}", f"50% #{idxs[2]}", f"75% #{idxs[3]}", f"TAIL #{idxs[4]}"]
        tiles = _extract_indexed_frames(
            src,
            idxs,
            lbls,
            work / "std",
            cell_w=cell_w,
            cell_h=cell_h,
            is_image=info.is_image,
        )
        rows = (len(tiles) + cols - 1) // cols
        return _compose_grid(
            tiles,
            cols=cols,
            rows=rows,
            out_png=dst,
            cell_w=cell_w,
            cell_h=cell_h,
            max_width=max_width,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
