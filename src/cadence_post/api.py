"""cadence-post 顶层 Python SDK 纯函数门面。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Sequence

from cadence_post.core.beat_bridge import extract_beat_grid
from cadence_post.core.compare import compare_videos
from cadence_post.core.dub import dub_video
from cadence_post.core.multicam import mix_multicam
from cadence_post.core.postfx_gpu import apply_postfx, batch_postfx
from cadence_post.core.probe_and_verify import (
    evaluate_realism,
    probe_media,
    verify_output,
)
from cadence_post.core.stylize import stylize_video
from cadence_post.types import (
    BeatGrid,
    MediaInfo,
    OperationResult,
    PostFxSpec,
    QualityScore,
    StylizeSpec,
    TriggerWindow,
    VerifyReport,
)


def probe(path: str | Path) -> MediaInfo:
    """探测视频、音频或静态图片的流元数据。"""
    return probe_media(path)


def verify(
    output_path: str | Path,
    *,
    ref_audio: str | Path | None = None,
    ref_audio_start_sec: float = 0.0,
    expected_duration: float | None = None,
    expected_frames: int | None = None,
    check_non_black_tail: bool = True,
) -> VerifyReport:
    """机械验收成片（尺寸偶数、帧数/时长、末帧非黑与 1kHz 音轨互相关）。"""
    return verify_output(
        output_path,
        ref_audio=ref_audio,
        ref_audio_start_sec=ref_audio_start_sec,
        expected_duration=expected_duration,
        expected_frames=expected_frames,
        check_non_black_tail=check_non_black_tail,
    )


def score_realism(video_path: str | Path) -> QualityScore:
    """计算视频的闪烁度、锐度、亮度均值与综合实拍感评分。"""
    return evaluate_realism(video_path)


def extract_beats(
    media_path: str | Path,
    *,
    every_n_beats: int = 4,
    prefer_cadence_cut: bool = True,
) -> BeatGrid:
    """提取 BPM、节拍与强拍时间网格（优先联动 cadence-cut，缺依赖时回退 NumPy）。"""
    return extract_beat_grid(
        media_path,
        every_n_beats=every_n_beats,
        prefer_cadence_cut=prefer_cadence_cut,
    )


def dub(
    video_path: str | Path,
    audio_path: str | Path,
    out_path: str | Path,
    *,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.30,
    verify: bool = True,
) -> OperationResult:
    """画面 -c:v copy 零损配乐。"""
    return dub_video(
        video_path,
        audio_path,
        out_path,
        audio_start_sec=audio_start_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        verify=verify,
    )


def postfx(
    input_path: str | Path,
    out_path: str | Path | None = None,
    *,
    preset: str | PostFxSpec = "sweetspot",
    backend: Literal["auto", "webgl2_gpu", "numpy_cpu"] = "auto",
    no_motion_blur: bool = False,
    grain_strength: float | None = None,
    verify: bool = True,
    **overrides: Any,
) -> OperationResult:
    """单文件 GPU/CPU 真实感后期（默认 sweetspot grain=0.016，静态图自动跳过 motion_blur）。"""
    return apply_postfx(
        input_path,
        out_path,
        preset=preset,
        backend=backend,
        no_motion_blur=no_motion_blur,
        grain_strength=grain_strength,
        verify=verify,
        **overrides,
    )


def compare(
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
    verify: bool = True,
) -> OperationResult:
    """2~4 路防坑多路同播对比并输出实拍感选片推荐排序。"""
    return compare_videos(
        videos,
        out_path,
        layout=layout,
        fps=fps,
        target_duration_sec=target_duration_sec,
        fit_mode=fit_mode,
        cell_size=cell_size,
        labels=labels,
        show_labels=show_labels,
        with_realism_badge=with_realism_badge,
        shared_audio=shared_audio,
        verify=verify,
    )


def stylize(
    video_path: str | Path,
    out_path: str | Path,
    *,
    preset: str | StylizeSpec = "film_weave",
    external_triggers: Sequence[TriggerWindow] | None = None,
    audio_path: str | Path | None = None,
    verify: bool = True,
    **overrides: Any,
) -> OperationResult:
    """胶片微晃（Film Weave）与动作/能量分级色差风格化。"""
    return stylize_video(
        video_path,
        out_path,
        preset=preset,
        external_triggers=external_triggers,
        audio_path=audio_path,
        verify=verify,
        **overrides,
    )


__all__ = [
    "batch_postfx",
    "compare",
    "dub",
    "extract_beats",
    "mix_multicam",
    "postfx",
    "probe",
    "score_realism",
    "stylize",
    "verify",
]
