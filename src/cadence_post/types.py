"""cadence-post 核心强类型数据结构定义。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class MediaInfo:
    """媒体文件基础探测结果（兼容视频、音频与静态图片）。"""

    path: str
    exists: bool
    is_image: bool = False
    width: int = 0
    height: int = 0
    fps_num: int = 0
    fps_den: int = 1
    fps: float = 0.0
    nb_frames: int = 0
    duration_sec: float = 0.0
    has_audio: bool = False
    audio_duration_sec: float = 0.0
    audio_sample_rate: int = 0
    pix_fmt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VerifyReport:
    """成片机械验收报告（覆盖时长、帧数、偶数宽高、末帧非黑与音频相关性）。"""

    ok: bool
    output_path: str
    exists: bool
    width: int = 0
    height: int = 0
    fps: float = 0.0
    nb_frames: int = 0
    duration_sec: float = 0.0
    has_audio: bool = False
    tail_yavg: float | None = None
    audio_corr: float | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class QualityScore:
    """画面实拍感体检评分（闪烁度、锐度、亮度均值与综合得分）。"""

    path: str
    width: int
    height: int
    nb_frames: int
    duration_sec: float
    flicker_score: float
    sharpness_score: float
    luma_mean: float
    realism_index: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TriggerWindow:
    """外部动作/节奏触发时间窗（如骨骼踢腿、甩臂或镜头切换窗口）。"""

    start_sec: float
    end_sec: float
    intensity: float = 1.0
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BeatGrid:
    """节拍网格信息（优先来自 cadence-cut，缺失时由内置 NumPy 检测器提供）。"""

    bpm: float
    phase_sec: float
    beats_sec: list[float] = field(default_factory=list)
    downbeats_sec: list[float] = field(default_factory=list)
    beat_strengths: list[float] = field(default_factory=list)
    source: str = "numpy_fallback"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PostFxSpec:
    """WebGL2 / CPU 真实感后期三件套参数规范（默认锁定肉眼盲测甜点档 0.016）。"""

    preset: str = "sweetspot"
    motion_blur_enabled: bool = True
    shutter_angle: float = 216.0
    mb_samples: int = 9
    mb_temporal_blend: float = 0.12
    mb_jitter: float = 0.15
    mb_max_flow: float = 36.0
    film_grain_enabled: bool = True
    grain_strength: float = 0.016
    grain_size: float = 1.25
    hf_soften: float = 0.04
    chroma_ratio: float = 0.25
    midtone_bias: float = 0.75
    optical_trio_enabled: bool = True
    vignette_strength: float = 0.26
    vignette_power: float = 2.2
    chromatic_px: float = 1.4
    chromatic_jitter: float = 0.0
    halation_strength: float = 0.18
    halation_threshold: float = 0.76
    halation_radius: float = 10.0
    seed: int = 42

    def to_stages(self, *, is_image: bool = False) -> list[dict[str, Any]]:
        """生成供 PostFxGL.create(w, h, stages) 消费的阶段列表（静态图自动跳过光流运动模糊）。"""
        stages: list[dict[str, Any]] = []
        if self.motion_blur_enabled and not is_image and self.shutter_angle > 0.0:
            stages.append(
                {
                    "key": "motion_blur",
                    "seed": int(self.seed),
                    "params": {
                        "shutter_angle": float(self.shutter_angle),
                        "samples": int(self.mb_samples),
                        "temporal_blend": float(self.mb_temporal_blend),
                        "jitter": float(self.mb_jitter),
                        "max_flow": float(self.mb_max_flow),
                        "mode": "optical_flow",
                    },
                }
            )
        if self.film_grain_enabled and self.grain_strength > 0.0:
            stages.append(
                {
                    "key": "film_grain",
                    "seed": int(self.seed),
                    "params": {
                        "strength": float(self.grain_strength),
                        "hf_soften": float(self.hf_soften),
                        "grain_size": float(self.grain_size),
                        "chroma_ratio": float(self.chroma_ratio),
                        "midtone_bias": float(self.midtone_bias),
                    },
                }
            )
        if self.optical_trio_enabled:
            stages.append(
                {
                    "key": "optical_trio",
                    "seed": int(self.seed),
                    "params": {
                        "vignette_strength": float(self.vignette_strength),
                        "vignette_power": float(self.vignette_power),
                        "chromatic_px": float(self.chromatic_px),
                        "chromatic_jitter": float(self.chromatic_jitter),
                        "halation_strength": float(self.halation_strength),
                        "halation_threshold": float(self.halation_threshold),
                        "halation_radius": float(self.halation_radius),
                    },
                }
            )
        return stages

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StylizeSpec:
    """胶片微晃、能量色差与节拍/动作触发特效参数规范。"""

    preset: str = "film_weave"
    weave_enabled: bool = True
    weave_zoom: float = 1.02
    weave_amp_px: float = 2.0
    chromatic_enabled: bool = True
    base_shift_px: int = 1
    max_shift_px: int = 5
    beat_threshold: float = 0.40
    accent_every_n_beats: int = 4
    punch_enabled: bool = False
    punch_zoom: float = 1.04
    punch_anchor_y: float = 0.36
    audio_accent_enabled: bool = False
    bass_gain_db: float = 5.0
    bass_freq_hz: float = 100.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class OperationResult:
    """所有后期流水线操作统一返回结构（可直接序列化为 JSON）。"""

    ok: bool
    command: str
    output_path: str
    elapsed_ms: int
    message: str = ""
    verify: VerifyReport | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
