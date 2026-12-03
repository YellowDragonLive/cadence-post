"""FFmpeg/FFprobe 定位、滤镜路径转义、字体探测与安全子进程执行工具。"""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Sequence

_CJK_FONT_CANDIDATES: tuple[str, ...] = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/Deng.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def _locate_binary(name: str) -> str:
    """在 PATH 与常见 WinGet 安装目录中查找可执行文件。"""
    found = shutil.which(name)
    if found:
        return found

    if os.name == "nt":
        exe = f"{name}.exe"
        local_app = Path(os.environ.get("LOCALAPPDATA", ""))
        winget_root = local_app / "Microsoft" / "WinGet" / "Packages"
        if winget_root.is_dir():
            for match in winget_root.glob(f"*FFmpeg*/**/bin/{exe}"):
                if match.is_file():
                    return str(match)
        for fallback in (
            Path("C:/ffmpeg/bin") / exe,
            Path("C:/Program Files/ffmpeg/bin") / exe,
        ):
            if fallback.is_file():
                return str(fallback)

    raise FileNotFoundError(f"未找到系统命令 '{name}'，请确认已安装 FFmpeg 并加入 PATH。")


def find_ffmpeg() -> str:
    """返回可用的 ffmpeg 可执行路径。"""
    return _locate_binary("ffmpeg")


def find_ffprobe() -> str:
    """返回可用的 ffprobe 可执行路径。"""
    return _locate_binary("ffprobe")


def ff_escape_filter_path(path: str | Path) -> str:
    """将文件路径安全转义为 FFmpeg 滤镜参数格式（兼容 Windows 盘符冒号）。

    规则：反斜杠转 POSIX 正斜杠 -> 转义冒号 `:` 为 `\\:` -> 转义单引号 `'` 为 `\\'`。
    """
    posix = Path(path).resolve().as_posix()
    escaped = posix.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return escaped


def find_cjk_font() -> Path | None:
    """按优先级探测本机存在的 CJK 字体文件，找不到时返回 None。"""
    for candidate in _CJK_FONT_CANDIDATES:
        p = Path(candidate)
        if p.is_file():
            return p
    return None


def even_dim(value: int | float) -> int:
    """强制将像素宽高向下对齐至不小于 2 的偶数，防止 H.264 编码器拒编。"""
    return max(2, (int(round(value)) // 2) * 2)


@functools.lru_cache(maxsize=1)
def has_nvenc() -> bool:
    """探测本机 FFmpeg 与 NVIDIA GPU 是否支持 h264_nvenc 硬件编码。"""
    try:
        ffmpeg = find_ffmpeg()
        proc = subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=black:s=256x256:d=0.04",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def resolve_video_encoder(encoder: str = "auto") -> str:
    """解析实际启用的 H.264 编码器（优先 h264_nvenc，失败自动回退 libx264）。"""
    choice = (encoder or "auto").strip().lower()
    if choice == "auto":
        env_choice = os.environ.get("CADENCE_POST_ENCODER", "auto").strip().lower()
        if env_choice in ("h264_nvenc", "libx264"):
            choice = env_choice
    if choice == "libx264":
        return "libx264"
    if choice == "h264_nvenc":
        return "h264_nvenc" if has_nvenc() else "libx264"
    return "h264_nvenc" if has_nvenc() else "libx264"


def video_encode_args(
    *,
    crf: int = 16,
    preset: str = "medium",
    encoder: str = "auto",
) -> tuple[list[str], str]:
    """生成 H.264 视频编码参数列表及实际命中的编码器名称。"""
    active = resolve_video_encoder(encoder)
    if active == "h264_nvenc":
        return (
            [
                "-c:v",
                "h264_nvenc",
                "-preset",
                "p4",
                "-tune",
                "hq",
                "-rc",
                "constqp",
                "-qp",
                str(int(crf)),
                "-pix_fmt",
                "yuv420p",
            ],
            "h264_nvenc",
        )
    return (
        [
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(int(crf)),
            "-pix_fmt",
            "yuv420p",
        ],
        "libx264",
    )


def make_temp_dir(prefix: str = "cadence_post_") -> Path:
    """在系统临时目录下创建唯一工作目录。"""
    root = Path(tempfile.gettempdir()) / f"{prefix}{uuid.uuid4().hex[:10]}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def make_temp_file(suffix: str = ".tmp", prefix: str = "cp_") -> Path:
    """在系统临时目录下生成唯一临时文件路径（不预先占用句柄，适配 Windows）。"""
    return Path(tempfile.gettempdir()) / f"{prefix}{uuid.uuid4().hex[:12]}{suffix}"


def run_cmd(
    args: Sequence[str],
    *,
    timeout_sec: float = 600.0,
    check: bool = True,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """以 UTF-8 安全模式运行外部子进程，避免编码崩坏或静默失败。"""
    cmd = [str(a) for a in args]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        check=False,
    )
    if check and proc.returncode != 0:
        tail_err = (proc.stderr or proc.stdout or "").strip()[-1500:]
        raise RuntimeError(
            f"命令执行失败 (exit={proc.returncode}): {' '.join(cmd[:6])} ...\n{tail_err}"
        )
    return proc
