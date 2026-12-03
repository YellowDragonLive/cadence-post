"""Agent 素材定位雷达：按修改时间倒序扫描目录，并支持短尾号与模糊子串解析。"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Sequence

from cadence_post.core.probe_and_verify import IMAGE_EXTENSIONS, probe_media

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
)
AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}
)

_TAIL_NUM_RE = re.compile(r"(?:[._-]|^)(\d{2,6})$")


def _extract_short_id(path: Path) -> str:
    """优先提取文件主干末尾数字尾号（如 '.507.mp4' -> '507'），否则取末尾 6 字符。"""
    m = _TAIL_NUM_RE.search(path.stem)
    if m:
        return m.group(1)
    return path.stem[-6:] if len(path.stem) >= 6 else path.stem


def _classify_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    return "other"


def _allowed_exts(kind: str) -> frozenset[str]:
    k = str(kind or "all").strip().lower()
    if k == "video":
        return VIDEO_EXTENSIONS
    if k == "audio":
        return AUDIO_EXTENSIONS
    if k == "image":
        return IMAGE_EXTENSIONS
    if k in ("all", "any"):
        return VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | IMAGE_EXTENSIONS
    raise ValueError(f"不支持的媒体类别 kind='{kind}'，可选 video / audio / image / all")


def _aspect_tag(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "unknown"
    if height > width:
        return "portrait"
    if width > height:
        return "landscape"
    return "square"


def scan_media(
    directory: str | Path,
    *,
    kind: Literal["video", "audio", "image", "all"] = "video",
    latest: int = 10,
    query: str | None = None,
    probe: bool = True,
) -> list[dict[str, Any]]:
    """按修改时间倒序扫描目录内的媒体文件，返回带短尾号与规格的清单。"""
    root = Path(directory)
    if not root.is_dir():
        raise NotADirectoryError(f"扫描目录不存在: {root}")

    exts = _allowed_exts(kind)
    q = query.strip().lower() if query else None

    candidates: list[tuple[float, Path]] = []
    for p in root.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() not in exts:
            continue
        if "_sheet_" in p.stem:
            continue
        if q and q not in p.name.lower():
            continue
        st = p.stat()
        candidates.append((st.st_mtime, p))

    candidates.sort(key=lambda item: item[0], reverse=True)
    limit = max(1, int(latest))
    results: list[dict[str, Any]] = []
    for mtime, p in candidates[:limit]:
        st = p.stat()
        entry: dict[str, Any] = {
            "short_id": _extract_short_id(p),
            "name": p.name,
            "path": str(p.resolve()),
            "ext": p.suffix.lower(),
            "kind": _classify_kind(p),
            "size_bytes": int(st.st_size),
            "mtime_iso": datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
        }
        if probe:
            info = probe_media(p)
            entry.update(
                {
                    "width": info.width,
                    "height": info.height,
                    "fps": info.fps,
                    "nb_frames": info.nb_frames,
                    "duration_sec": info.duration_sec,
                    "has_audio": info.has_audio,
                    "aspect_tag": _aspect_tag(info.width, info.height),
                }
            )
        results.append(entry)
    return results


def resolve_input(
    target: str | Path,
    *,
    search_dirs: Sequence[str | Path] | None = None,
    kind: str = "any",
) -> Path:
    """解析媒体输入：存在直接返回绝对路径；否则在搜索目录按尾号/模糊子串匹配最新文件。"""
    raw = str(target).strip()
    if not raw:
        raise ValueError("输入路径或查询关键字不能为空")

    direct = Path(raw)
    if direct.exists() and direct.is_file():
        return direct.resolve()

    dirs: list[Path] = []
    if search_dirs:
        dirs.extend(Path(d) for d in search_dirs)
    env_dirs = os.environ.get("CADENCE_POST_DIRS", "").strip()
    if env_dirs:
        dirs.extend(Path(d) for d in env_dirs.split(os.pathsep) if d.strip())
    dirs.append(Path.cwd())

    # 去重保序且仅保留真实目录
    unique_dirs: list[Path] = []
    seen: set[Path] = set()
    for d in dirs:
        try:
            rd = d.resolve()
        except OSError:
            continue
        if rd.is_dir() and rd not in seen:
            seen.add(rd)
            unique_dirs.append(rd)

    exts = _allowed_exts(kind)
    q_lower = raw.lower()
    hits: list[tuple[int, float, Path]] = []
    for d in unique_dirs:
        for p in d.iterdir():
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            short_id = _extract_short_id(p).lower()
            name_lower = p.name.lower()
            if short_id == q_lower or p.stem.lower().endswith(f".{q_lower}"):
                score = 2
            elif q_lower in name_lower:
                score = 1
            else:
                continue
            hits.append((score, p.stat().st_mtime, p.resolve()))

    if not hits:
        searched = ", ".join(str(d) for d in unique_dirs) or "<none>"
        raise FileNotFoundError(
            f"未能定位素材 '{target}'（搜索目录: {searched}，类别: {kind}）"
        )

    hits.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return hits[0][2]
