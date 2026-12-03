"""跨回合轻量磁盘会话记忆（参照 film-production-reviewer 状态落盘范式）。

用于支持 Agent 在多轮追问中直接通过 `--last` 接续上一轮胜出原片或成片，
例如：先 `triage` 选出最优片 -> 紧接着 `finish --last -a bgm.mp3` -> 再 `finish --last --grain 0.008`。
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence


def get_state_file() -> Path:
    """返回会话记忆 JSON 文件路径（支持 CADENCE_POST_STATE_FILE 环境变量隔离测试）。"""
    env_path = os.environ.get("CADENCE_POST_STATE_FILE", "").strip()
    if env_path:
        return Path(env_path)
    base = os.environ.get("LOCALAPPDATA", "").strip()
    if base:
        return Path(base) / "cadence-post" / "last_session.json"
    return Path(tempfile.gettempdir()) / "cadence-post" / "last_session.json"


def load_session() -> dict[str, Any]:
    """读取上一轮会话记忆；不存在或损坏时返回空字典。"""
    path = get_state_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_session(
    *,
    command: str,
    source: str | Path | None = None,
    output: str | Path | None = None,
    audio: str | Path | None = None,
    search_dirs: Sequence[str | Path] | None = None,
    contact_sheet: str | Path | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """原子写入最新一轮会话记忆，保留未覆盖的历史上下文（如配乐或搜索目录）。"""
    prev = load_session()
    state: dict[str, Any] = {
        "last_command": command,
        "last_source": str(Path(source).resolve()) if source else prev.get("last_source", ""),
        "last_output": str(Path(output).resolve()) if output else prev.get("last_output", ""),
        "last_audio": str(Path(audio).resolve()) if audio else prev.get("last_audio", ""),
        "last_dirs": (
            [str(Path(d).resolve()) for d in search_dirs]
            if search_dirs
            else prev.get("last_dirs", [])
        ),
        "last_contact_sheet": (
            str(Path(contact_sheet).resolve())
            if contact_sheet
            else prev.get("last_contact_sheet", "")
        ),
        "updated_at_iso": datetime.now().isoformat(timespec="seconds"),
    }
    if extra:
        state["extra"] = extra

    path = get_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return state


def pick_last_target(
    subcommand: str,
    *,
    prefer_output: bool = False,
    prefer_source: bool = False,
) -> Path:
    """根据当前子命令语义，智能从上一轮会话记忆中选取原片或成片路径。

    智能防踩坑规则：
    - `triage` 刚选出胜出者，或 `finish`/`postfx` 刚做完后期时，再次执行 `finish`/`postfx`/`dub`
      默认取 `last_source`（胜出原片或干净原片，避免把对比拼接片或已加噪片二次叠加）；
    - `stylize`/`verify`/`sheet`/`score` 默认接力取 `last_output`（刚产出的成片）。
    """
    state = load_session()
    if not state:
        raise FileNotFoundError(
            "未找到可用的上一轮会话记忆（last_session.json 为空），请先显式指定素材路径运行一次命令。"
        )

    last_cmd = str(state.get("last_command", ""))
    src_str = str(state.get("last_source", "") or "")
    out_str = str(state.get("last_output", "") or "")

    candidates: list[str]
    if prefer_source:
        candidates = [src_str, out_str]
    elif prefer_output:
        candidates = [out_str, src_str]
    elif subcommand in ("finish", "postfx", "dub") and last_cmd in ("triage", "finish", "postfx"):
        candidates = [src_str, out_str]
    else:
        candidates = [out_str, src_str]

    for cand in candidates:
        if cand and Path(cand).is_file():
            return Path(cand)

    raise FileNotFoundError(
        f"上一轮会话记录中的素材已不存在（last_source='{src_str}', last_output='{out_str}'），请重新指定输入路径。"
    )
