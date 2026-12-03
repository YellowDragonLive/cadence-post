"""#1 GPU/CPU 真实感后期三件套调度器（单文件/批量、视频/静态图智能分流）。"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Literal

from cadence_post.core.dub import build_dub_audio_filter
from cadence_post.core.ffmpeg_utils import (
    even_dim,
    find_ffmpeg,
    make_temp_dir,
    run_cmd,
)
from cadence_post.core.postfx_cpu import run_cpu_numpy_frames
from cadence_post.core.probe_and_verify import (
    IMAGE_EXTENSIONS,
    probe_media,
    verify_output,
)
from cadence_post.presets import resolve_postfx_spec
from cadence_post.types import OperationResult, PostFxSpec

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
)

_CHROME_CANDIDATES: tuple[str, ...] = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


def find_chrome() -> str | None:
    """探测本机可用于 Headless WebGL2 的 Chrome / Edge 可执行路径。"""
    env_chrome = os.environ.get("CADENCE_POST_CHROME", "").strip()
    if env_chrome and Path(env_chrome).is_file():
        return env_chrome

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = list(_CHROME_CANDIDATES)
    if local_app:
        candidates.insert(0, str(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe"))

    for path_str in candidates:
        if Path(path_str).is_file():
            return path_str

    for cmd in ("google-chrome", "chromium", "chrome", "msedge"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def find_node() -> str | None:
    """探测 Node.js (>=18) 可执行路径。"""
    return shutil.which("node")


def _assets_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "assets"


def _run_webgl2_driver(
    in_dir: Path,
    out_dir: Path,
    profile_dir: Path,
    *,
    width: int,
    height: int,
    n_frames: int,
    spec: PostFxSpec,
    is_image: bool,
    chrome_path: str,
    node_path: str,
    work_dir: Path,
) -> dict[str, Any]:
    """调用 Node + Chrome Headless 动态端口 WebGL2 驱动器执行 GPU 逐帧处理。"""
    driver_mjs = _assets_dir() / "gpu_postfx_driver.mjs"
    if not driver_mjs.is_file():
        raise FileNotFoundError(f"缺失 WebGL2 驱动脚本: {driver_mjs}")

    cfg_path = work_dir / "driver_config.json"
    drv_report_path = work_dir / "driver_report.json"
    payload = {
        "inDir": str(in_dir),
        "outDir": str(out_dir),
        "profileDir": str(profile_dir),
        "chromePath": chrome_path,
        "width": int(width),
        "height": int(height),
        "nFrames": int(n_frames),
        "stages": spec.to_stages(is_image=is_image),
        "defaults": {
            "motion_blur": {"shutter_angle": float(spec.shutter_angle)},
            "film_grain": {"strength": float(spec.grain_strength)},
            "optical_trio": {"vignette_strength": float(spec.vignette_strength)},
        },
        "reportPath": str(drv_report_path),
    }
    cfg_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = run_cmd([node_path, str(driver_mjs), "--config", str(cfg_path)], timeout_sec=600.0)
    if drv_report_path.is_file():
        return json.loads(drv_report_path.read_text(encoding="utf-8"))
    return json.loads((proc.stdout or "{}").strip().splitlines()[-1])


def apply_postfx(
    input_path: str | Path,
    out_path: str | Path | None = None,
    *,
    preset: str | PostFxSpec = "sweetspot",
    backend: Literal["auto", "webgl2_gpu", "numpy_cpu"] = "auto",
    no_motion_blur: bool = False,
    grain_strength: float | None = None,
    audio_input: str | Path | None = None,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.30,
    write_report: bool = True,
    verify: bool = True,
    **spec_overrides: Any,
) -> OperationResult:
    """对单条视频或单张静态图应用真实感后期（静态图自动跳过 motion_blur，视频保留原音轨）。"""
    t0 = time.perf_counter()
    src = Path(input_path)
    info = probe_media(src)
    if not info.exists or info.width <= 0:
        raise ValueError(f"无法读取有效输入媒体: {src}")

    is_image = info.is_image
    overrides = dict(spec_overrides)
    if no_motion_blur:
        overrides["motion_blur_enabled"] = False
    if grain_strength is not None:
        overrides["grain_strength"] = float(grain_strength)
    spec = resolve_postfx_spec(preset, **overrides)

    if out_path is None:
        suffix = ".png" if is_image else src.suffix
        dst = src.with_name(f"{src.stem}_postfx{suffix}")
    else:
        dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    w = info.width if is_image else even_dim(info.width)
    h = info.height if is_image else even_dim(info.height)
    fps = info.fps if info.fps > 0.0 else 24.0

    chrome_exe = find_chrome()
    node_exe = find_node()
    if backend == "webgl2_gpu":
        if not chrome_exe or not node_exe:
            raise RuntimeError("已指定 backend='webgl2_gpu'，但本机缺少 Chrome/Edge 或 Node.js")
        chosen_backend = "webgl2_gpu"
    elif backend == "numpy_cpu":
        chosen_backend = "numpy_cpu"
    else:
        chosen_backend = "webgl2_gpu" if (chrome_exe and node_exe) else "numpy_cpu"

    work_dir = make_temp_dir(prefix="cadence_post_fx_")
    in_dir = work_dir / "in"
    out_dir = work_dir / "out"
    profile_dir = make_temp_dir(prefix="cadence_post_chrome_")
    in_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg = find_ffmpeg()
    ref_audio_path: Path | None = None
    ref_audio_start: float = 0.0
    try:
        if is_image:
            run_cmd(
                [ffmpeg, "-y", "-v", "error", "-i", str(src), "-frames:v", "1", str(in_dir / "00000.png")]
            )
            n_frames = 1
        else:
            vf_arg = f"scale={w}:{h}" if (w != info.width or h != info.height) else "null"
            run_cmd(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(src),
                    "-vf",
                    vf_arg,
                    "-start_number",
                    "0",
                    str(in_dir / "%05d.png"),
                ]
            )
            n_frames = len(list(in_dir.glob("*.png")))
            if n_frames <= 0:
                raise RuntimeError(f"视频解帧失败，输出帧数为 0: {src}")

        if chosen_backend == "webgl2_gpu":
            assert chrome_exe is not None and node_exe is not None
            try:
                drv_report = _run_webgl2_driver(
                    in_dir,
                    out_dir,
                    profile_dir,
                    width=w,
                    height=h,
                    n_frames=n_frames,
                    spec=spec,
                    is_image=is_image,
                    chrome_path=chrome_exe,
                    node_path=node_exe,
                    work_dir=work_dir,
                )
            except Exception:
                if backend == "webgl2_gpu":
                    raise
                chosen_backend = "numpy_cpu"
                drv_report = run_cpu_numpy_frames(
                    in_dir, out_dir, width=w, height=h, n_frames=n_frames, spec=spec, is_image=is_image
                )
        else:
            drv_report = run_cpu_numpy_frames(
                in_dir, out_dir, width=w, height=h, n_frames=n_frames, spec=spec, is_image=is_image
            )

        if is_image:
            out_png = out_dir / "00000.png"
            if dst.suffix.lower() == ".png":
                shutil.copyfile(out_png, dst)
            else:
                run_cmd([ffmpeg, "-y", "-v", "error", "-i", str(out_png), str(dst)])
        else:
            fps_arg = (
                f"{info.fps_num}/{info.fps_den}"
                if info.fps_num > 0 and info.fps_den > 0
                else f"{fps:.6f}"
            )
            vdur = float(info.duration_sec or (n_frames / max(1.0, fps)))
            mux_cmd: list[str] = [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-framerate",
                fps_arg,
                "-start_number",
                "0",
                "-i",
                str(out_dir / "%05d.png"),
            ]
            audio_branch = "copy" if info.has_audio else "none"
            ref_audio_path: Path | None = src if info.has_audio else None
            ref_audio_start = 0.0
            avail_audio = 0.0

            if audio_input is not None:
                a_src = Path(audio_input)
                a_info = probe_media(a_src)
                if not a_info.exists or not a_info.has_audio:
                    raise ValueError(f"音频源缺失可用音轨: {a_src}")
                adur = float(a_info.audio_duration_sec or a_info.duration_sec)
                a_chain, audio_branch, avail_audio = build_dub_audio_filter(
                    vdur,
                    adur,
                    audio_start_sec=audio_start_sec,
                    fade_in_sec=fade_in_sec,
                    fade_out_sec=fade_out_sec,
                )
                mux_cmd.extend(
                    [
                        "-i",
                        str(a_src),
                        "-filter_complex",
                        f"[1:a]{a_chain}[aout]",
                        "-map",
                        "0:v:0",
                        "-map",
                        "[aout]",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                    ]
                )
                ref_audio_path = a_src if min(vdur, avail_audio) >= 1.4 else None
                ref_audio_start = max(0.0, float(audio_start_sec))
            else:
                mux_cmd.extend(
                    [
                        "-i",
                        str(src),
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0?",
                        "-c:a",
                        "copy",
                    ]
                )

            mux_cmd.extend(
                [
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-preset",
                    "medium",
                    "-crf",
                    "16",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
            run_cmd(mux_cmd)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        shutil.rmtree(profile_dir, ignore_errors=True)

    rep = None
    ok = dst.is_file()
    if verify:
        rep = verify_output(
            dst,
            ref_audio=ref_audio_path if not is_image else None,
            ref_audio_start_sec=ref_audio_start,
            expected_frames=1 if is_image else n_frames,
            min_audio_corr=0.95 if audio_input is not None else 0.98,
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    stages_used = [s["key"] for s in spec.to_stages(is_image=is_image)]
    report_path = dst.with_name(f"{dst.stem}_postfx_report.json")
    detail = {
        "backend": chosen_backend,
        "is_image": is_image,
        "preset": spec.preset,
        "grain_strength": spec.grain_strength,
        "stages": stages_used,
        "n_frames": n_frames,
        "driver": drv_report,
        "report_path": str(report_path) if write_report else "",
    }
    if write_report:
        report_payload = {
            "ok": ok,
            "input_path": str(src),
            "output_path": str(dst),
            "elapsed_ms": elapsed_ms,
            "spec": spec.to_dict(),
            **detail,
        }
        report_path.write_text(
            json.dumps(report_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return OperationResult(
        ok=ok,
        command="postfx",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=f"真实感后期完成（backend={chosen_backend}, grain={spec.grain_strength}, stages={stages_used}）",
        verify=rep,
        detail=detail,
    )


def batch_postfx(
    input_dir: str | Path,
    out_dir: str | Path | None = None,
    *,
    extensions: tuple[str, ...] | None = None,
    preset: str | PostFxSpec = "sweetspot",
    backend: Literal["auto", "webgl2_gpu", "numpy_cpu"] = "auto",
    no_motion_blur: bool = False,
    grain_strength: float | None = None,
    dry_run: bool = False,
    recursive: bool = False,
    verify: bool = True,
) -> OperationResult:
    """扫描目录批量应用真实感后期（支持 --dry-run 预览与扩展名过滤）。"""
    t0 = time.perf_counter()
    src_root = Path(input_dir)
    if not src_root.is_dir():
        raise NotADirectoryError(f"输入目录不存在: {src_root}")

    allowed = (
        {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions}
        if extensions
        else set(VIDEO_EXTENSIONS | IMAGE_EXTENSIONS)
    )

    iterator = src_root.rglob("*") if recursive else src_root.iterdir()
    targets = sorted(
        p
        for p in iterator
        if p.is_file()
        and p.suffix.lower() in allowed
        and "_postfx" not in p.stem
    )

    dst_root = Path(out_dir) if out_dir is not None else src_root / "postfx_out"
    if dry_run:
        return OperationResult(
            ok=True,
            command="postfx",
            output_path=str(dst_root),
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            message=f"dry-run 扫描到 {len(targets)} 个待处理文件",
            detail={
                "dry_run": True,
                "count": len(targets),
                "files": [str(p) for p in targets],
            },
        )

    dst_root.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    all_ok = True
    for src_file in targets:
        out_name = (
            f"{src_file.stem}_postfx.png"
            if src_file.suffix.lower() in IMAGE_EXTENSIONS
            else f"{src_file.stem}_postfx{src_file.suffix}"
        )
        res = apply_postfx(
            src_file,
            dst_root / out_name,
            preset=preset,
            backend=backend,
            no_motion_blur=no_motion_blur,
            grain_strength=grain_strength,
            verify=verify,
        )
        all_ok = all_ok and res.ok
        results.append(res.to_dict())

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=all_ok,
        command="postfx",
        output_path=str(dst_root),
        elapsed_ms=elapsed_ms,
        message=f"批量真实感后期完成：共 {len(results)} 个文件",
        detail={"dry_run": False, "count": len(results), "items": results},
    )
