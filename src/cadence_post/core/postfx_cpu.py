"""真实感后期纯 NumPy CPU 回退渲染管线（当 Chrome/Node 不可用或显式指定 numpy_cpu 时启用）。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np

from cadence_post.core.ffmpeg_utils import find_ffmpeg, run_cmd
from cadence_post.types import PostFxSpec


def run_cpu_numpy_frames(
    in_dir: Path,
    out_dir: Path,
    *,
    width: int,
    height: int,
    n_frames: int,
    spec: PostFxSpec,
    is_image: bool,
) -> dict[str, Any]:
    """逐帧执行频率分离胶片颗粒、径向微色散与暗角（静态图跳过运动模糊）。"""
    t0 = time.perf_counter()
    ffmpeg = find_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = (xx / max(1.0, float(width - 1))) * 2.0 - 1.0
    ny = (yy / max(1.0, float(height - 1))) * 2.0 - 1.0
    rad = np.sqrt(0.5 * (nx * nx + ny * ny))

    if spec.optical_trio_enabled and spec.vignette_strength > 1e-4:
        vig_mask = np.clip(
            1.0 - float(spec.vignette_strength) * (rad ** float(spec.vignette_power)),
            0.15,
            1.0,
        )[..., None]
    else:
        vig_mask = None

    chrom_px = float(spec.chromatic_px) if spec.optical_trio_enabled else 0.0
    if chrom_px > 1e-4:
        dx = nx * 1.41421356 * chrom_px * 0.5
        dy = ny * 1.41421356 * chrom_px * 0.5
        rx = np.clip(np.round(xx - dx).astype(np.int32), 0, width - 1)
        ry = np.clip(np.round(yy - dy).astype(np.int32), 0, height - 1)
        bx = np.clip(np.round(xx + dx).astype(np.int32), 0, width - 1)
        by = np.clip(np.round(yy + dy).astype(np.int32), 0, height - 1)

    tmp_in_rgb = in_dir / "_cpu_in.rgb"
    tmp_out_rgb = out_dir / "_cpu_out.rgb"
    frame_size = width * height * 3
    prev_rgb: np.ndarray | None = None

    try:
        for idx in range(n_frames):
            png_in = in_dir / f"{idx:05d}.png"
            png_out = out_dir / f"{idx:05d}.png"
            run_cmd(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(png_in),
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    str(tmp_in_rgb),
                ]
            )
            arr = (
                np.fromfile(tmp_in_rgb, dtype=np.uint8)[:frame_size]
                .reshape((height, width, 3))
                .astype(np.float32)
                / 255.0
            )

            # 静态图自动跳过运动模糊，视频做轻量受控帧混合
            if spec.motion_blur_enabled and not is_image and prev_rgb is not None:
                blend = min(0.22, 0.28 * (float(spec.shutter_angle) / 360.0))
                diff = np.mean(np.abs(arr - prev_rgb), axis=2, keepdims=True)
                gate = np.clip((diff - 0.02) / 0.12, 0.0, 1.0) * blend
                work = arr * (1.0 - gate) + prev_rgb * gate
            else:
                work = arr
            prev_rgb = arr

            # 频率分离颗粒（3x3 低通 + 中间调钟形权重）
            if spec.film_grain_enabled and spec.grain_strength > 1e-5:
                padded = np.pad(work, ((1, 1), (1, 1), (0, 0)), mode="edge")
                low = (
                    padded[:-2, :-2]
                    + padded[:-2, 1:-1]
                    + padded[:-2, 2:]
                    + padded[1:-1, :-2]
                    + padded[1:-1, 1:-1]
                    + padded[1:-1, 2:]
                    + padded[2:, :-2]
                    + padded[2:, 1:-1]
                    + padded[2:, 2:]
                ) / 9.0
                high = work - low
                y_luma = (
                    0.2126 * low[..., 0] + 0.7152 * low[..., 1] + 0.0722 * low[..., 2]
                )
                bell = np.clip(4.0 * y_luma * (1.0 - y_luma), 0.15, 1.0)
                weight = (1.0 - float(spec.midtone_bias)) + float(spec.midtone_bias) * bell
                rng = np.random.default_rng((int(spec.seed) * 1315423911 + idx) & 0xFFFFFFFF)
                ln = rng.standard_normal((height, width), dtype=np.float32)
                cn = rng.standard_normal((height, width, 3), dtype=np.float32)
                cr = float(spec.chroma_ratio)
                grain = (ln[..., None] + cr * cn) / np.sqrt(1.0 + cr * cr)
                work = (
                    low
                    + high * (1.0 - float(spec.hf_soften))
                    + grain * (float(spec.grain_strength) * weight[..., None])
                )
                work = np.clip(work, 0.0, 1.0)

            # 光学三件套（径向红蓝微色散 + 暗角）
            if chrom_px > 1e-4:
                out_c = work.copy()
                out_c[..., 0] = work[ry, rx, 0]
                out_c[..., 2] = work[by, bx, 2]
                work = out_c
            if vig_mask is not None:
                work = np.clip(work * vig_mask, 0.0, 1.0)

            u8 = np.clip(np.round(work * 255.0), 0, 255).astype(np.uint8)
            u8.tofile(tmp_out_rgb)
            run_cmd(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-s",
                    f"{width}x{height}",
                    "-i",
                    str(tmp_out_rgb),
                    "-frames:v",
                    "1",
                    str(png_out),
                ]
            )
    finally:
        for f in (tmp_in_rgb, tmp_out_rgb):
            if f.exists():
                f.unlink()

    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": True,
        "backend": "numpy_cpu",
        "nFrames": n_frames,
        "totalMs": elapsed,
        "summary": {
            "applied": True,
            "backend": "numpy_cpu",
            "stages": [s["key"] for s in spec.to_stages(is_image=is_image)],
            "frames": n_frames,
            "elapsedMs": elapsed,
            "msPerFrame": round(elapsed / max(1, n_frames), 2),
        },
    }
