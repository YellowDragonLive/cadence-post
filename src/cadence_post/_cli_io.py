"""CLI 辅助工具：统一参数标志、接触表挂载、结构化输出与 Agent 错误自愈信封。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from cadence_post import api
from cadence_post.core.session_state import load_session, pick_last_target, save_session


def parse_size(raw: str) -> tuple[int, int]:
    """解析 'WxH' 尺寸字符串（如 '720x1280'）。"""
    parts = raw.lower().replace("×", "x").split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"尺寸格式应为 WxH，当前收到: '{raw}'")
    return int(parts[0]), int(parts[1])


def add_agent_flags(
    parser: argparse.ArgumentParser,
    *,
    with_dir: bool = True,
    with_sheet: bool = True,
    with_last: bool = False,
) -> None:
    """为子命令统一挂载 --dir 模糊搜索、--sheet/--no-sheet、--last 与 --json 标志。"""
    if with_dir:
        parser.add_argument(
            "--dir",
            dest="search_dirs",
            action="append",
            default=None,
            help="素材模糊定位搜索目录（可重复传入多个，支持短尾号如 507）",
        )
    if with_sheet:
        parser.add_argument(
            "--sheet",
            action=argparse.BooleanOptionalAction,
            default=True,
            help="出片后是否自动生成轻量视觉审查接触表 PNG（默认开启）",
        )
    if with_last:
        parser.add_argument(
            "--last",
            action="store_true",
            help="自动接续上一轮会话记忆中的胜出原片或成片（免重复传路径）",
        )
        parser.add_argument(
            "--use-last-output",
            action="store_true",
            help="配合 --last 强制使用上一轮产出成片而非原片",
        )
        parser.add_argument(
            "--use-last-source",
            action="store_true",
            help="配合 --last 强制使用上一轮原片/胜出片",
        )
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON 信封")


def resolve_or_last(
    raw_value: str | None,
    *,
    subcommand: str,
    use_last: bool,
    prefer_output: bool = False,
    prefer_source: bool = False,
    search_dirs: Sequence[str] | None = None,
    kind: str = "any",
) -> Path:
    """优先解析显式路径/短尾号；若传 --last（或省略输入且有 --last）则从会话记忆取文件。"""
    if raw_value:
        return api.resolve(raw_value, search_dirs=search_dirs, kind=kind)
    if use_last:
        return pick_last_target(
            subcommand,
            prefer_output=prefer_output,
            prefer_source=prefer_source,
        )
    raise ValueError(f"子命令 '{subcommand}' 缺少输入素材路径；请传入路径/短尾号或附加 `--last` 接续上一轮。")


def resolve_audio_or_last(
    raw_audio: str | None,
    *,
    use_last: bool,
    search_dirs: Sequence[str] | None = None,
) -> Path | None:
    """解析显式音频；若 --last 且未传音频，尝试沿用上一轮会话记忆中的配乐。"""
    if raw_audio:
        return api.resolve(raw_audio, search_dirs=search_dirs, kind="any")
    if use_last:
        prev_audio = str(load_session().get("last_audio", "") or "")
        if prev_audio and Path(prev_audio).is_file():
            return Path(prev_audio)
    return None


def record_session(
    *,
    command: str,
    res: Any,
    source: str | Path | None = None,
    audio: str | Path | None = None,
    search_dirs: Sequence[str] | None = None,
) -> None:
    """在命令执行成功后静默更新磁盘会话记忆，支撑下一轮 --last 追问。"""
    if not getattr(res, "ok", False):
        return
    detail = getattr(res, "detail", None) or {}
    winner = detail.get("recommended_winner")
    if isinstance(winner, dict):
        winner = winner.get("path")
    effective_src = winner if winner else source
    save_session(
        command=command,
        source=effective_src,
        output=getattr(res, "output_path", None) or None,
        audio=audio,
        search_dirs=search_dirs,
        contact_sheet=detail.get("contact_sheet"),
    )


def dispatch_extend_cmd(
    args: argparse.Namespace,
    *,
    sdirs: Sequence[str] | None,
    want_sheet: bool,
    use_last: bool,
    pref_out: bool,
    pref_src: bool,
) -> tuple[Any, int]:
    """执行 extend 子命令（支持 --tiktok 延展后一步直出炫技大师版）。"""
    from cadence_post.core.ffmpeg_utils import make_temp_file

    v_p = resolve_or_last(
        args.video,
        subcommand="extend",
        use_last=use_last,
        prefer_output=pref_out,
        prefer_source=pref_src,
        search_dirs=sdirs,
        kind="video",
    )
    au = resolve_audio_or_last(args.audio, use_last=use_last, search_dirs=sdirs)
    outro_mode = str(getattr(args, "outro", "none") or "none")
    beats_json = getattr(args, "beats_json", None)
    freeze_sec = float(getattr(args, "freeze_sec", 0.85) or 0.85)
    out_target = args.out
    tmp_pre_outro = make_temp_file(suffix=".mp4", prefix="cp_ext_outro_") if outro_mode != "none" else None
    stage_out = tmp_pre_outro if tmp_pre_outro is not None else out_target
    try:
        if args.tiktok:
            tmp_ext = make_temp_file(suffix=".mp4", prefix="cp_ext_tk_")
            try:
                ext_res = api.extend(
                    v_p,
                    tmp_ext,
                    target_duration_sec=args.duration,
                    fps=args.fps,
                    audio_path=None,
                    mirror_zoom=not args.no_mirror,
                    verify=False,
                )
                res = api.stylize(
                    tmp_ext,
                    stage_out,
                    preset="tiktok_master",
                    audio_path=au,
                    beats_json=beats_json,
                    velocity_curve=not args.no_velocity,
                    ghost_clone=not args.no_ghost,
                    hud_spectrum=not args.no_spectrum,
                    hud_frame=not args.no_frame_hud,
                    fade_in_black=(outro_mode != "seamless_loop"),
                    fade_out_black=args.fade_out_black,
                    fade_out_audio=(outro_mode == "none"),
                    verify=(outro_mode == "none"),
                )
                res.detail["extend_plan"] = ext_res.detail.get("plan")
            finally:
                try:
                    if tmp_ext.exists():
                        tmp_ext.unlink()
                except OSError:
                    pass
        else:
            res = api.extend(
                v_p,
                stage_out,
                target_duration_sec=args.duration,
                fps=args.fps,
                audio_path=au,
                audio_start_sec=args.audio_start,
                fade_out_sec=0.0 if outro_mode != "none" else args.fade_out,
                mirror_zoom=not args.no_mirror,
                verify=(outro_mode == "none"),
            )
        if outro_mode != "none":
            if tmp_pre_outro is None or not tmp_pre_outro.is_file():
                raise RuntimeError("extend 前级中间视频未生成，无法串联短视频收尾")
            ext_plan = res.detail.get("extend_plan") or res.detail.get("plan")
            res = api.outro(
                tmp_pre_outro,
                out_target,
                mode=outro_mode,  # type: ignore[arg-type]
                audio_path=None,
                beats_json=beats_json,
                freeze_sec=freeze_sec,
            )
            if ext_plan is not None:
                res.detail["extend_plan"] = ext_plan
    finally:
        if tmp_pre_outro is not None:
            try:
                if tmp_pre_outro.exists():
                    tmp_pre_outro.unlink()
            except OSError:
                pass
    attach_contact_sheet(res, enabled=want_sheet)
    record_session(command="extend", res=res, source=v_p, audio=au, search_dirs=sdirs)
    return res, (0 if res.ok else 1)


def dispatch_stylize_cmd(
    args: argparse.Namespace,
    *,
    sdirs: Sequence[str] | None,
    want_sheet: bool,
    use_last: bool,
    pref_out: bool,
    pref_src: bool,
) -> tuple[Any, int]:
    """执行 stylize 子命令（覆盖 Film Weave / 动作触发 / TikTok 炫技大师）。"""
    from cadence_post.core.ffmpeg_utils import make_temp_file
    from cadence_post.types import TriggerWindow

    v_p = resolve_or_last(
        args.video,
        subcommand="stylize",
        use_last=use_last,
        prefer_output=pref_out,
        prefer_source=pref_src,
        search_dirs=sdirs,
        kind="video",
    )
    au = resolve_audio_or_last(args.audio, use_last=use_last, search_dirs=sdirs)
    outro_mode = str(getattr(args, "outro", "none") or "none")
    beats_json = getattr(args, "beats_json", None)
    freeze_sec = float(getattr(args, "freeze_sec", 0.85) or 0.85)
    voice_end_sec = getattr(args, "voice_end_sec", None)
    ext_triggers = None
    if args.triggers_json:
        raw_list = json.loads(Path(args.triggers_json).read_text(encoding="utf-8"))
        ext_triggers = [TriggerWindow(**item) for item in raw_list]
    is_tk = str(args.preset).strip().lower() == "tiktok_master"
    overrides: dict[str, Any] = {}
    if is_tk:
        overrides.update(
            {
                "beats_json": beats_json,
                "velocity_curve": not args.no_velocity,
                "ghost_clone": not args.no_ghost,
                "hud_spectrum": not args.no_spectrum,
                "hud_frame": not args.no_frame_hud,
                "clean_aesthetic": bool(getattr(args, "clean", False)),
                "fade_in_black": (outro_mode != "seamless_loop"),
                "fade_out_black": args.fade_out_black,
                "fade_out_audio": (outro_mode == "none"),
            }
        )
    if args.max_shift is not None:
        overrides["max_shift_px"] = args.max_shift
    if args.punch:
        overrides["punch_enabled"] = True
    if args.audio_accent:
        overrides["audio_accent_enabled"] = True

    if outro_mode in ("live_reverb", "natural_tail"):
        # 单遍直出：先准备自然收口/大厅混响音轨，再单次跑 stylize 避免二次有损转码
        from cadence_post.core.outro import build_live_reverb_audio, build_natural_tail_audio
        from cadence_post.core.probe_and_verify import probe_media

        v_info = probe_media(v_p)
        aud_src = au if au is not None else (v_p if v_info.has_audio else None)
        tmp_lr_wav = make_temp_file(suffix=".wav", prefix="cp_sty_out_") if aud_src is not None else None
        try:
            eff_au = au
            cut_s = float(voice_end_sec) if (voice_end_sec is not None and 0.5 < float(voice_end_sec) < v_info.duration_sec - 0.15) else max(0.5, v_info.duration_sec - max(0.4, freeze_sec))
            if aud_src is not None and tmp_lr_wav is not None:
                if outro_mode == "natural_tail":
                    build_natural_tail_audio(aud_src, tmp_lr_wav, target_dur_sec=v_info.duration_sec, fade_sec=0.30)
                else:
                    build_live_reverb_audio(aud_src, tmp_lr_wav, voice_end_sec=cut_s, total_dur_sec=v_info.duration_sec)
                eff_au = tmp_lr_wav
            res = api.stylize(
                v_p,
                args.out,
                preset=args.preset,
                external_triggers=ext_triggers,
                audio_path=eff_au,
                verify=True,
                **overrides,
            )
            res.detail["outro_mode"] = outro_mode
            if outro_mode == "live_reverb":
                res.detail["cut_sec"] = round(cut_s, 3)
                res.detail["tail_sec"] = round(max(0.0, v_info.duration_sec - cut_s), 3)
        finally:
            if tmp_lr_wav is not None:
                try:
                    tmp_lr_wav.unlink(missing_ok=True)
                except OSError:
                    pass
        attach_contact_sheet(res, enabled=want_sheet)
        record_session(command="stylize", res=res, source=v_p, audio=au, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    tmp_mid = make_temp_file(suffix=".mp4", prefix="cp_sty_outro_") if outro_mode != "none" else None
    try:
        res = api.stylize(
            v_p,
            tmp_mid if tmp_mid is not None else args.out,
            preset=args.preset,
            external_triggers=ext_triggers,
            audio_path=au,
            verify=(outro_mode == "none"),
            **overrides,
        )
        if outro_mode != "none":
            if tmp_mid is None or not tmp_mid.is_file():
                raise RuntimeError("stylize 前级中间视频未生成，无法串联短视频收尾")
            sty_detail = dict(res.detail)
            res = api.outro(
                tmp_mid,
                args.out,
                mode=outro_mode,  # type: ignore[arg-type]
                audio_path=None,
                beats_json=beats_json,
                freeze_sec=freeze_sec,
            )
            res.detail["stylize"] = sty_detail
    finally:
        if tmp_mid is not None:
            try:
                if tmp_mid.exists():
                    tmp_mid.unlink()
            except OSError:
                pass
    attach_contact_sheet(res, enabled=want_sheet)
    record_session(command="stylize", res=res, source=v_p, audio=au, search_dirs=sdirs)
    return res, (0 if res.ok else 1)


def infer_fix_hint(exc: BaseException) -> str:
    """根据异常类型与信息推断可供 AI Agent 直接自愈的操作建议。"""
    msg = str(exc)
    if isinstance(exc, FileNotFoundError):
        return "请先运行 `cadence-post scan <目录> --json` 获取准确短尾号，或补充 `--dir <素材目录>` 参数。"
    if isinstance(exc, NotADirectoryError):
        return "请确认传入的路径为真实存在的本地目录。"
    if "dissolve" in msg:
        return "运动主体默认禁用 dissolve，请改用 `--mode hard` 或 `--mode hblur`；若确为静态空镜可加 `--allow-motion-dissolve`。"
    if "2~4" in msg or "至少需要 2" in msg:
        return "请传入 2~4 条有效视频，或先用 `scan <目录> --kind video --json` 检查目录内候选视频数量。"
    if "音轨" in msg:
        return "请检查输入媒体是否包含有效音轨，或显式通过 `-a / --audio` 指定独立音频文件。"
    if "webgl2_gpu" in msg:
        return "本机未检测到可用 Chrome/Node WebGL2 环境，可改用 `--backend numpy_cpu` 或 `--backend auto`。"
    return "请运行 `cadence-post <子命令> --help` 核对参数格式后重试。"


def emit_output(payload: Any, *, as_json: bool) -> None:
    """将执行结果按 JSON 信封或人类可读摘要输出到 stdout。"""
    data = payload.to_dict() if hasattr(payload, "to_dict") else payload
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return

    if isinstance(data, dict):
        ok = data.get("ok")
        msg = data.get("message") or ""
        out_p = data.get("output_path") or ""
        prefix = "[OK]" if ok else ("[FAIL]" if ok is False else "[INFO]")
        print(f"{prefix} {msg}".strip())
        if out_p:
            print(f"  输出: {out_p}")
        detail = data.get("detail") or {}
        if detail.get("contact_sheet"):
            print(f"  视觉审查表: {detail['contact_sheet']}")
        rankings = detail.get("rankings")
        if rankings:
            print("  选片推荐排序:")
            for r in rankings:
                print(
                    f"    #{r['rank']} {r['label']} | 实拍感={r['realism_index']:.2f} "
                    f"(锐度={r['sharpness_score']:.2f}, 闪烁={r['flicker_score']:.3f})"
                )
        if "realism_index" in data:
            print(
                f"  实拍感={data['realism_index']:.2f} | 锐度={data['sharpness_score']:.2f} "
                f"| 闪烁={data['flicker_score']:.3f} | 均亮={data['luma_mean']:.1f}"
            )
        if "reasons" in data and data["reasons"]:
            print("  问题项: " + "; ".join(data["reasons"]))
    elif isinstance(data, list):
        for idx, item in enumerate(data, start=1):
            if "short_id" in item:
                print(
                    f"[{item['short_id']}] {item['name']} "
                    f"({item.get('width', 0)}x{item.get('height', 0)}, "
                    f"{item.get('duration_sec', 0):.2f}s, {item.get('aspect_tag', '')})"
                )
            else:
                r = item.get("rank", idx)
                print(
                    f"#{r} {Path(item['path']).name}: "
                    f"实拍感={item['realism_index']:.2f} "
                    f"(锐度={item['sharpness_score']:.2f}, 闪烁={item['flicker_score']:.3f})"
                )


def emit_error(exc: BaseException, *, as_json: bool) -> int:
    """在 --json 模式下输出合法结构化错误信封，否则写 stderr。"""
    if as_json:
        envelope = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "fix_hint": infer_fix_hint(exc),
        }
        print(json.dumps(envelope, ensure_ascii=False, indent=2))
    else:
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        print(f"  提示: {infer_fix_hint(exc)}", file=sys.stderr)
    return 2 if isinstance(exc, (argparse.ArgumentError, SystemExit)) else 1


def attach_contact_sheet(
    res: Any,
    *,
    enabled: bool,
    ref_before: Path | None = None,
    cut_frames: Sequence[int] | None = None,
) -> None:
    """若开启 --sheet 且成片已产出，自动生成视觉审查接触表并注入 detail.contact_sheet。"""
    if not enabled or res.detail.get("contact_sheet"):
        return
    out_p = Path(res.output_path) if res.output_path else None
    if out_p is None or not out_p.is_file():
        return
    sheet_png = api.sheet(
        out_p,
        ref_before=ref_before,
        cut_frames=cut_frames,
    )
    res.detail["contact_sheet"] = str(sheet_png)
