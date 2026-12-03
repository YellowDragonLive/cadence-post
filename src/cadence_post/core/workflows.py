"""Agent-Native 高频组合工作流：一步完片 (finish) 与抽卡巡检对比 (triage)。"""

from __future__ import annotations

import tempfile
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, Sequence

from cadence_post.core.compare import compare_videos
from cadence_post.core.contact_sheet import generate_contact_sheet
from cadence_post.core.locator import resolve_input, scan_media
from cadence_post.core.postfx_gpu import apply_postfx
from cadence_post.types import OperationResult, PostFxSpec


def finish_video(
    video_input: str | Path,
    out_path: str | Path | None = None,
    *,
    audio_input: str | Path | None = None,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.30,
    preset: str | PostFxSpec = "sweetspot",
    backend: Literal["auto", "webgl2_gpu", "numpy_cpu"] = "auto",
    no_motion_blur: bool = False,
    grain_strength: float | None = None,
    search_dirs: Sequence[str | Path] | None = None,
    make_sheet: bool = True,
    verify: bool = True,
    **overrides: Any,
) -> OperationResult:
    """AI 成片回流一条龙：模糊定位 + WebGL2 GPU 后期 + 一步直混配乐（零中间视频）+ 对比接触表。"""
    t0 = time.perf_counter()
    v_path = resolve_input(video_input, search_dirs=search_dirs, kind="any")
    a_path = (
        resolve_input(audio_input, search_dirs=search_dirs, kind="any")
        if audio_input is not None
        else None
    )

    if out_path is None:
        dst = v_path.with_name(f"{v_path.stem}_finished{v_path.suffix}")
    else:
        dst = Path(out_path)

    fx_res = apply_postfx(
        v_path,
        dst,
        preset=preset,
        backend=backend,
        no_motion_blur=no_motion_blur,
        grain_strength=grain_strength,
        audio_input=a_path,
        audio_start_sec=audio_start_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        verify=verify,
        **overrides,
    )

    detail = dict(fx_res.detail)
    detail["input_resolved"] = str(v_path)
    if a_path is not None:
        detail["audio_resolved"] = str(a_path)
        detail["audio_start_sec"] = float(audio_start_sec)

    if make_sheet and dst.is_file():
        sheet_png = generate_contact_sheet(dst, ref_before=v_path)
        detail["contact_sheet"] = str(sheet_png)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return replace(
        fx_res,
        command="finish",
        elapsed_ms=elapsed_ms,
        message=(
            f"一条龙完片完成（input={v_path.name}, "
            f"audio={a_path.name if a_path else 'keep'}, backend={detail.get('backend')}）"
        ),
        detail=detail,
    )


def triage_candidates(
    inputs_or_dir: Sequence[str | Path] | str | Path,
    out_compare_path: str | Path | None = None,
    *,
    latest: int = 3,
    audio_input: str | Path | None = None,
    layout: Literal["hstack", "vstack", "grid"] = "hstack",
    with_realism_badge: bool = True,
    make_sheet: bool = True,
    search_dirs: Sequence[str | Path] | None = None,
) -> OperationResult:
    """抽卡候选目录/多片巡检：自动打分排序选出冠军片，生成带评分角标同播对比与接触表。"""
    t0 = time.perf_counter()
    cand_paths: list[Path] = []
    scan_records: list[dict[str, Any]] = []

    if isinstance(inputs_or_dir, (str, Path)) and Path(inputs_or_dir).is_dir():
        target_count = max(2, min(4, int(latest)))
        scan_records = scan_media(
            inputs_or_dir,
            kind="video",
            latest=target_count,
            probe=True,
        )
        cand_paths = [Path(item["path"]) for item in scan_records]
    elif isinstance(inputs_or_dir, (str, Path)):
        raise ValueError(f"triage 传入单个参数时必须是有效目录: {inputs_or_dir}")
    else:
        for raw in list(inputs_or_dir)[:4]:
            cand_paths.append(resolve_input(raw, search_dirs=search_dirs, kind="video"))

    if len(cand_paths) < 2:
        raise ValueError(f"triage 至少需要 2 条候选视频，当前仅命中 {len(cand_paths)} 条")

    a_path = (
        resolve_input(audio_input, search_dirs=search_dirs, kind="any")
        if audio_input is not None
        else None
    )

    if out_compare_path is None:
        triage_dir = Path(tempfile.gettempdir()) / "cadence_post_triage"
        triage_dir.mkdir(parents=True, exist_ok=True)
        cmp_out = triage_dir / f"triage_{uuid.uuid4().hex[:6]}.mp4"
    else:
        cmp_out = Path(out_compare_path)

    cmp_res = compare_videos(
        cand_paths,
        cmp_out,
        layout=layout,
        with_realism_badge=with_realism_badge,
        shared_audio=a_path,
        score_candidates=True,
        verify=True,
    )

    detail = dict(cmp_res.detail)
    rankings = detail.get("rankings") or []
    winner = rankings[0] if rankings else None
    detail["recommended_winner"] = winner
    detail["candidates"] = [str(p) for p in cand_paths]
    if scan_records:
        detail["scanned"] = scan_records
    if make_sheet and cmp_out.is_file():
        sheet_png = generate_contact_sheet(cmp_out)
        detail["contact_sheet"] = str(sheet_png)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    win_name = Path(winner["path"]).name if winner else ""
    win_score = winner["realism_index"] if winner else 0.0
    return replace(
        cmp_res,
        command="triage",
        elapsed_ms=elapsed_ms,
        message=f"抽卡巡检完成（共 {len(cand_paths)} 条，推荐冠军: {win_name} [{win_score:.2f}]）",
        detail=detail,
    )
