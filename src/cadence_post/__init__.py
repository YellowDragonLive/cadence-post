"""cadence-post: GPU 真实感后期精加工、无损配乐、防坑对比与强拍混剪引擎。"""

from __future__ import annotations

from cadence_post.presets import (
    POSTFX_PRESETS,
    STYLIZE_PRESETS,
    resolve_postfx_spec,
    resolve_stylize_spec,
)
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

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "BeatGrid",
    "MediaInfo",
    "OperationResult",
    "PostFxSpec",
    "POSTFX_PRESETS",
    "QualityScore",
    "StylizeSpec",
    "STYLIZE_PRESETS",
    "TriggerWindow",
    "VerifyReport",
    "resolve_postfx_spec",
    "resolve_stylize_spec",
]
