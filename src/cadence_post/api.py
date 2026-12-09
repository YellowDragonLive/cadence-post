"""cadence-post 顶层 Python SDK 纯函数门面（v0.2.0 Agent-Native）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, Sequence

from cadence_post.core.beat_bridge import extract_beat_grid
from cadence_post.core.compare import compare_videos
from cadence_post.core.contact_sheet import generate_contact_sheet
from cadence_post.core.dub import dub_video
from cadence_post.core.extend import extend_video
from cadence_post.core.locator import resolve_input, scan_media
from cadence_post.core.multicam import mix_multicam
from cadence_post.core.outro import OutroMode, OutroProfile, StageAudioStyle, apply_outro
from cadence_post.core.pingpong import PingPongPreset, pingpong_master
from cadence_post.core.postfx_gpu import apply_postfx, batch_postfx
from cadence_post.core.probe_and_verify import (
    evaluate_realism,
    probe_media,
    verify_output,
)
from cadence_post.core.stylize import stylize_video
from cadence_post.core.workflows import finish_video, triage_candidates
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


def scan(
    directory: str | Path,
    *,
    kind: Literal["video", "audio", "image", "all"] = "video",
    latest: int = 10,
    query: str | None = None,
    probe: bool = True,
) -> list[dict[str, Any]]:
    """按修改时间倒序扫描目录内的素材清单与短尾号。"""
    return scan_media(
        directory,
        kind=kind,
        latest=latest,
        query=query,
        probe=probe,
    )


def resolve(
    target: str | Path,
    *,
    search_dirs: Sequence[str | Path] | None = None,
    kind: str = "any",
) -> Path:
    """支持短尾号与模糊子串定位真实素材路径。"""
    return resolve_input(target, search_dirs=search_dirs, kind=kind)


def sheet(
    video_or_image: str | Path,
    out_png: str | Path | None = None,
    *,
    ref_before: str | Path | None = None,
    cut_frames: Sequence[int] | None = None,
    fps: float | None = None,
    max_width: int = 1600,
) -> Path:
    """生成用于多模态视觉自检的轻量抽帧接触表 PNG。"""
    return generate_contact_sheet(
        video_or_image,
        out_png,
        ref_before=ref_before,
        cut_frames=cut_frames,
        fps=fps,
        max_width=max_width,
    )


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
    beats_json: str | Path | None = None,
) -> BeatGrid:
    """提取 BPM、节拍与强拍时间网格（优先读取 `--beats-json`，否则使用内置纯 NumPy 检测）。"""
    return extract_beat_grid(
        media_path,
        every_n_beats=every_n_beats,
        beats_json=beats_json,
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
    audio_input: str | Path | None = None,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.30,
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
        audio_input=audio_input,
        audio_start_sec=audio_start_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        verify=verify,
        **overrides,
    )


def finish(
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
    """AI 成片回流一条龙：模糊定位 + WebGL2 GPU 后期 + 一步直混配乐 + 对比接触表。"""
    return finish_video(
        video_input,
        out_path,
        audio_input=audio_input,
        audio_start_sec=audio_start_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        preset=preset,
        backend=backend,
        no_motion_blur=no_motion_blur,
        grain_strength=grain_strength,
        search_dirs=search_dirs,
        make_sheet=make_sheet,
        verify=verify,
        **overrides,
    )


def triage(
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
    """抽卡候选目录/多片巡检：自动打分排序、同播对比与接触表。"""
    return triage_candidates(
        inputs_or_dir,
        out_compare_path,
        latest=latest,
        audio_input=audio_input,
        layout=layout,
        with_realism_badge=with_realism_badge,
        make_sheet=make_sheet,
        search_dirs=search_dirs,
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


def extend(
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
    """四段式无缝循环延展（正放 + Boomerang 倒放 + 镜像近景变奏 + L1 Match-Cut 接回终局定格）。"""
    return extend_video(
        video_path,
        out_path,
        target_duration_sec=target_duration_sec,
        fps=fps,
        audio_path=audio_path,
        audio_start_sec=audio_start_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        mirror_zoom=mirror_zoom,
        zoom_ratio=zoom_ratio,
        verify=verify,
    )


def outro(
    video_path: str | Path,
    out_path: str | Path,
    *,
    mode: OutroMode = "live_reverb",
    audio_path: str | Path | None = None,
    beats_json: str | Path | None = None,
    freeze_sec: float = 0.85,
    voice_end_sec: float | None = None,
    profile: OutroProfile | str | None = None,
    stage_audio_style: StageAudioStyle = "log_fade",
    curtain_sec: float = 4.0,
    verify: bool = True,
) -> OperationResult:
    """多平台与短视频自然收尾（支持 profile 自动分流、B 站舞台渐隐/大厅混响与抖音瞬卡/循环）。"""
    return apply_outro(
        video_path,
        out_path,
        mode=mode,
        audio_path=audio_path,
        beats_json=beats_json,
        freeze_sec=freeze_sec,
        voice_end_sec=voice_end_sec,
        profile=profile,
        stage_audio_style=stage_audio_style,
        curtain_sec=curtain_sec,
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


def pingpong(
    video_path: str | Path,
    out_path: str | Path,
    *,
    audio_path: str | Path | None = None,
    single_out: str | Path | None = None,
    loop_sec: float | None = None,
    preset: PingPongPreset | str = "golden_sunset",
    size: tuple[int, int] = (1080, 1920),
    fps: int = 30,
    crf: int = 16,
    encoder: str = "auto",
    verify: bool = True,
) -> OperationResult:
    """1080p 电影级后期精修与去重单帧正放/倒放（Ping-Pong）零缝无限循环母带。"""
    return pingpong_master(
        video_path,
        out_path,
        audio_path=audio_path,
        single_out=single_out,
        loop_sec=loop_sec,
        preset=preset,
        size=size,
        fps=fps,
        crf=crf,
        encoder=encoder,
        verify=verify,
    )


__all__ = [
    "batch_postfx",
    "compare",
    "dub",
    "extend",
    "extract_beats",
    "finish",
    "mix_multicam",
    "outro",
    "pingpong",
    "postfx",
    "probe",
    "resolve",
    "scan",
    "score_realism",
    "sheet",
    "stylize",
    "triage",
    "verify",
]
