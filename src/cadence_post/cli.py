"""cadence-post 统一命令行工具（v0.2.0 Agent-Native：11 个子命令 + 结构化 JSON 信封）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from cadence_post import api
from cadence_post._cli_io import (
    add_agent_flags,
    attach_contact_sheet,
    dispatch_extend_cmd,
    dispatch_stylize_cmd,
    emit_error,
    emit_output,
    parse_size,
    record_session,
    resolve_audio_or_last,
    resolve_or_last,
)
from cadence_post.core.session_state import load_session
from cadence_post.types import TriggerWindow


class _JsonAwareParser(argparse.ArgumentParser):
    """在检测到 --json 时将参数错误转为异常，由上层输出合法 JSON 错误信封。"""

    def error(self, message: str) -> None:
        raise argparse.ArgumentError(None, message)


def build_parser() -> argparse.ArgumentParser:
    parser = _JsonAwareParser(
        prog="cadence-post",
        description="cadence-post v0.2.0: Agent-Native GPU 真实感后期、无损配乐、防坑对比与强拍混剪引擎",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # 1. scan
    p_scan = sub.add_parser("scan", help="按修改时间倒序扫描目录，返回短尾号与媒体规格")
    p_scan.add_argument("directory", help="待扫描目录路径")
    p_scan.add_argument("--kind", choices=["video", "audio", "image", "all"], default="video")
    p_scan.add_argument("--latest", type=int, default=10, help="最多返回最新 N 条 (默认 10)")
    p_scan.add_argument("--query", default=None, help="文件名模糊子串过滤")
    p_scan.add_argument("--no-probe", action="store_true", help="仅列基础文件信息，跳过 ffprobe")
    add_agent_flags(p_scan, with_dir=False, with_sheet=False)

    # 2. finish (一条龙：配乐 + GPU/CPU 真实感后期 + 验收 + Before/After 接触表)
    p_fin = sub.add_parser("finish", help="一步完片连招：模糊定位 + WebGL2 后期 + 零中间视频配乐 + 接触表")
    p_fin.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_fin.add_argument("-a", "--audio", default=None, help="可选新配乐路径或短尾号")
    p_fin.add_argument("-o", "--out", default=None, help="输出成片路径")
    p_fin.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_fin.add_argument("--fade-in", type=float, default=0.0, help="音频淡入秒数")
    p_fin.add_argument("--fade-out", type=float, default=0.30, help="音频淡出秒数")
    p_fin.add_argument("--preset", choices=["sweetspot", "clean", "vintage"], default="sweetspot")
    p_fin.add_argument("--backend", choices=["auto", "webgl2_gpu", "numpy_cpu"], default="auto")
    p_fin.add_argument("--grain", type=float, default=None, help="覆盖胶片颗粒强度 (默认 0.016)")
    p_fin.add_argument("--no-mb", action="store_true", help="禁用运动模糊阶段")
    p_fin.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_fin, with_dir=True, with_sheet=True, with_last=True)

    # 3. triage (抽卡目录/多片巡检：打分排序 + 同播对比 + 接触表)
    p_tri = sub.add_parser("triage", help="抽卡候选巡检：自动打分排序、同播对比与接触表")
    p_tri.add_argument("inputs", nargs="+", help="目录路径或 2~4 条视频路径/短尾号")
    p_tri.add_argument("-o", "--out", default=None, help="输出对比视频路径")
    p_tri.add_argument("--latest", type=int, default=3, help="目录模式下自动取最新 N 条 (默认 3)")
    p_tri.add_argument("-a", "--audio", default=None, help="共享配乐路径或短尾号")
    p_tri.add_argument("--layout", choices=["hstack", "vstack", "grid"], default="hstack")
    p_tri.add_argument("--no-badge", action="store_true", help="关闭角标实拍感评分")
    add_agent_flags(p_tri, with_dir=True, with_sheet=True)

    # 4. sheet
    p_sh = sub.add_parser("sheet", help="独立为任意视频或图片生成轻量视觉审查接触表 PNG")
    p_sh.add_argument("target", nargs="?", default=None, help="目标视频/图片路径或短尾号（配合 --last 可省略）")
    p_sh.add_argument("-o", "--out", default=None, help="输出 PNG 路径")
    p_sh.add_argument("--before", default=None, help="Before 对比原片路径或短尾号")
    p_sh.add_argument("--cut-frames", nargs="+", type=int, default=None, help="切点中心帧号列表")
    add_agent_flags(p_sh, with_dir=True, with_sheet=False, with_last=True)

    # 5. dub
    p_dub = sub.add_parser("dub", help="画面 -c:v copy 零损配乐")
    p_dub.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_dub.add_argument("audio", nargs="?", default=None, help="音频或含音轨视频路径/短尾号（亦可走 -a）")
    p_dub.add_argument("-a", "--audio-file", dest="audio_opt", default=None, help="可选配乐路径（配合 --last 推荐）")
    p_dub.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_dub.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_dub.add_argument("--fade-in", type=float, default=0.0, help="音频淡入秒数")
    p_dub.add_argument("--fade-out", type=float, default=0.30, help="音频淡出秒数")
    p_dub.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_dub, with_dir=True, with_sheet=True, with_last=True)

    # 6. postfx
    p_fx = sub.add_parser("postfx", help="WebGL2 GPU/CPU 真实感后期三件套（单文件/批量目录）")
    p_fx.add_argument("target", nargs="?", default=None, help="输入视频、静态图、短尾号或目录（配合 --last 可省略）")
    p_fx.add_argument("-o", "--out", default=None, help="输出文件或目录路径")
    p_fx.add_argument("--preset", choices=["sweetspot", "clean", "vintage"], default="sweetspot")
    p_fx.add_argument("--backend", choices=["auto", "webgl2_gpu", "numpy_cpu"], default="auto")
    p_fx.add_argument("--grain", type=float, default=None, help="覆盖胶片颗粒强度 (默认 0.016)")
    p_fx.add_argument("--no-mb", action="store_true", help="禁用运动模糊阶段")
    p_fx.add_argument("--ext", nargs="+", default=None, help="批量模式下过滤扩展名（如 .mp4 .png）")
    p_fx.add_argument("--recursive", action="store_true", help="批量模式下递归子目录")
    p_fx.add_argument("--dry-run", action="store_true", help="批量模式下仅预览扫描结果")
    p_fx.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_fx, with_dir=True, with_sheet=True, with_last=True)

    # 7. compare
    p_cmp = sub.add_parser("compare", help="2~4 路异构视频防坑同播对比与选片排序")
    p_cmp.add_argument("videos", nargs="+", help="2~4 路待对比视频路径或短尾号")
    p_cmp.add_argument("-o", "--out", required=True, help="输出对比视频路径")
    p_cmp.add_argument("--layout", choices=["hstack", "vstack", "grid"], default="hstack")
    p_cmp.add_argument("--fps", type=int, default=24, help="统一对齐帧率 (默认 24)")
    p_cmp.add_argument("--duration", type=float, default=None, help="截断时长（秒）")
    p_cmp.add_argument("--fit", choices=["contain", "cover"], default="contain")
    p_cmp.add_argument("--size", type=parse_size, default=None, help="单格尺寸 WxH")
    p_cmp.add_argument("--labels", nargs="+", default=None, help="各路自定义角标文字")
    p_cmp.add_argument("--no-labels", action="store_true", help="关闭左上角角标")
    p_cmp.add_argument("--badge", action="store_true", help="在角标附带实拍感评分")
    p_cmp.add_argument("--audio", default=None, help="共享配乐文件路径或短尾号")
    add_agent_flags(p_cmp, with_dir=True, with_sheet=True)

    # 8. mix
    p_mix = sub.add_parser("mix", help="同曲多机位强拍混剪（24fps 整数帧恒等推导）")
    p_mix.add_argument("videos", nargs="+", help="2 路或多路机位视频路径或短尾号")
    p_mix.add_argument("-o", "--out", required=True, help="输出混剪视频路径")
    p_mix.add_argument("--audio", default=None, help="配乐音频源（默认取第 1 路音轨）")
    p_mix.add_argument("--duration", type=float, default=15.0, help="目标时长（秒，默认 15.0）")
    p_mix.add_argument("--fps", type=int, default=24, help="输出帧率（默认 24）")
    p_mix.add_argument("--size", type=parse_size, default=(720, 1280), help="目标分辨率 WxH")
    p_mix.add_argument("--mode", choices=["hard", "hblur", "dissolve"], default="hard")
    p_mix.add_argument("--trans-frames", type=int, default=4, help="转场重叠帧数 (默认 4)")
    p_mix.add_argument("--every-n-beats", type=int, default=4, help="每隔几拍切镜 (默认 4)")
    p_mix.add_argument("--cut-frames", nargs="+", type=int, default=None, help="显式切点帧列表")
    p_mix.add_argument("--allow-motion-dissolve", action="store_true", help="显式放行 dissolve")
    add_agent_flags(p_mix, with_dir=True, with_sheet=True)

    # 9. stylize
    p_st = sub.add_parser("stylize", help="Film Weave 胶片微晃、动作色差或 TikTok 炫技大师")
    p_st.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_st.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_st.add_argument(
        "--preset",
        choices=["film_weave", "beat_punch", "action_trigger", "tiktok_master", "none"],
        default="film_weave",
    )
    p_st.add_argument("-a", "--audio", default=None, help="节拍参考/配乐音频源")
    p_st.add_argument("--max-shift", type=int, default=None, help="最大色差像素 (<=5 @720p)")
    p_st.add_argument("--punch", action="store_true", help="启用上半身锚点冲击缩放")
    p_st.add_argument("--audio-accent", action="store_true", help="启用安全重音母带 (bass+acompressor)")
    p_st.add_argument("--triggers-json", default=None, help="外部动作触发窗口 JSON 文件路径")
    p_st.add_argument("--no-velocity", action="store_true", help="tiktok_master 下关闭曲线变速")
    p_st.add_argument("--no-ghost", action="store_true", help="tiktok_master 下关闭赛博残影分身")
    p_st.add_argument("--no-spectrum", action="store_true", help="tiktok_master 下关闭底部频谱条")
    p_st.add_argument("--no-frame-hud", action="store_true", help="tiktok_master 下关闭四角取景框")
    p_st.add_argument("--fade-out-black", action="store_true", help="显式开启片尾画面淡黑（默认关闭）")
    add_agent_flags(p_st, with_dir=True, with_sheet=True, with_last=True)

    # 9b. extend (短视频四段式无缝循环延展，支持 --tiktok 一键直出炫技版)
    p_ext = sub.add_parser("extend", help="短视频四段式无缝循环延展（如 11s->20s，可 --tiktok 炫技）")
    p_ext.add_argument("video", nargs="?", default=None, help="输入短视频路径或短尾号（配合 --last 可省略）")
    p_ext.add_argument("-o", "--out", required=True, help="输出延展视频路径")
    p_ext.add_argument("--duration", type=float, default=20.0, help="目标时长秒数 (默认 20.0)")
    p_ext.add_argument("--fps", type=int, default=24, help="输出帧率 (默认 24)")
    p_ext.add_argument("-a", "--audio", default=None, help="可选配乐或参考视频（自动抽音轨）")
    p_ext.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_ext.add_argument("--fade-out", type=float, default=0.40, help="音频结尾淡出秒数")
    p_ext.add_argument("--no-mirror", action="store_true", help="关闭第 3 段镜像近景变奏")
    p_ext.add_argument("--tiktok", action="store_true", help="延展后一步直出 tiktok_master 炫技版")
    p_ext.add_argument("--no-velocity", action="store_true", help="配合 --tiktok 关闭曲线变速")
    p_ext.add_argument("--no-ghost", action="store_true", help="配合 --tiktok 关闭赛博残影分身")
    p_ext.add_argument("--no-spectrum", action="store_true", help="配合 --tiktok 关闭底部频谱条")
    p_ext.add_argument("--no-frame-hud", action="store_true", help="配合 --tiktok 关闭四角取景框")
    p_ext.add_argument("--fade-out-black", action="store_true", help="显式开启片尾画面淡黑")
    add_agent_flags(p_ext, with_dir=True, with_sheet=True, with_last=True)

    # 10. score
    p_sc = sub.add_parser("score", help="计算视频实拍感评分并排序选片")
    p_sc.add_argument("videos", nargs="*", help="1 个或多个待评估视频路径/短尾号（配合 --last 可省略）")
    add_agent_flags(p_sc, with_dir=True, with_sheet=False, with_last=True)

    # 11. verify
    p_vf = sub.add_parser("verify", help="机械验收成片（末帧非黑、帧数/时长与音轨相关性）")
    p_vf.add_argument("output", nargs="?", default=None, help="待验收成片路径或短尾号（配合 --last 可省略）")
    p_vf.add_argument("--ref-audio", default=None, help="参考音频路径或短尾号")
    p_vf.add_argument("--expected-duration", type=float, default=None)
    p_vf.add_argument("--expected-frames", type=int, default=None)
    p_vf.add_argument("--no-tail-check", action="store_true")
    add_agent_flags(p_vf, with_dir=True, with_sheet=False, with_last=True)

    # 12. session
    p_ses = sub.add_parser("session", help="查看上一轮会话记忆（供 --last 追问与 Agent 恢复状态）")
    add_agent_flags(p_ses, with_dir=False, with_sheet=False)

    return parser


def _dispatch(args: argparse.Namespace) -> tuple[Any, int]:
    sdirs = getattr(args, "search_dirs", None)
    want_sheet = bool(getattr(args, "sheet", False))
    use_last = bool(getattr(args, "last", False))
    pref_out = bool(getattr(args, "use_last_output", False))
    pref_src = bool(getattr(args, "use_last_source", False))

    if args.subcommand == "session":
        return {"ok": True, "command": "session", "state": load_session()}, 0

    if args.subcommand == "scan":
        items = api.scan(
            args.directory,
            kind=args.kind,
            latest=args.latest,
            query=args.query,
            probe=not args.no_probe,
        )
        return items, 0

    if args.subcommand == "finish":
        v_p = resolve_or_last(
            args.video,
            subcommand="finish",
            use_last=use_last,
            prefer_output=pref_out,
            prefer_source=pref_src,
            search_dirs=sdirs,
            kind="any",
        )
        au_p = resolve_audio_or_last(args.audio, use_last=use_last, search_dirs=sdirs)
        res = api.finish(
            v_p,
            args.out,
            audio_input=au_p,
            audio_start_sec=args.audio_start,
            fade_in_sec=args.fade_in,
            fade_out_sec=args.fade_out,
            preset=args.preset,
            backend=args.backend,
            no_motion_blur=args.no_mb,
            grain_strength=args.grain,
            search_dirs=sdirs,
            make_sheet=want_sheet,
            verify=not args.no_verify,
        )
        record_session(command="finish", res=res, source=v_p, audio=au_p, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "triage":
        target: Any = args.inputs[0] if len(args.inputs) == 1 else args.inputs
        res = api.triage(
            target,
            args.out,
            latest=args.latest,
            audio_input=args.audio,
            layout=args.layout,
            with_realism_badge=not args.no_badge,
            make_sheet=want_sheet,
            search_dirs=sdirs,
        )
        au_p = api.resolve(args.audio, search_dirs=sdirs, kind="any") if args.audio else None
        record_session(command="triage", res=res, audio=au_p, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "sheet":
        tgt = resolve_or_last(
            args.target,
            subcommand="sheet",
            use_last=use_last,
            prefer_output=pref_out,
            prefer_source=pref_src,
            search_dirs=sdirs,
            kind="any",
        )
        bef = api.resolve(args.before, search_dirs=sdirs, kind="any") if args.before else None
        out_png = api.sheet(tgt, args.out, ref_before=bef, cut_frames=args.cut_frames)
        return {"ok": True, "command": "sheet", "output_path": str(out_png), "message": "视觉审查接触表已生成"}, 0

    if args.subcommand == "dub":
        v_p = resolve_or_last(
            args.video,
            subcommand="dub",
            use_last=use_last,
            prefer_output=pref_out,
            prefer_source=pref_src,
            search_dirs=sdirs,
            kind="video",
        )
        raw_audio = args.audio_opt or args.audio
        a_p = resolve_audio_or_last(raw_audio, use_last=use_last, search_dirs=sdirs)
        if a_p is None:
            raise ValueError("dub 子命令缺少配乐路径；请传入 audio 或 -a 参数。")
        res = api.dub(
            v_p,
            a_p,
            args.out,
            audio_start_sec=args.audio_start,
            fade_in_sec=args.fade_in,
            fade_out_sec=args.fade_out,
            verify=not args.no_verify,
        )
        attach_contact_sheet(res, enabled=want_sheet)
        record_session(command="dub", res=res, source=v_p, audio=a_p, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "postfx":
        if args.target and Path(args.target).is_dir():
            raw_t = Path(args.target)
            res = api.batch_postfx(
                raw_t,
                args.out,
                extensions=tuple(args.ext) if args.ext else None,
                preset=args.preset,
                backend=args.backend,
                no_motion_blur=args.no_mb,
                grain_strength=args.grain,
                dry_run=args.dry_run,
                recursive=args.recursive,
                verify=not args.no_verify,
            )
        else:
            tgt = resolve_or_last(
                args.target,
                subcommand="postfx",
                use_last=use_last,
                prefer_output=pref_out,
                prefer_source=pref_src,
                search_dirs=sdirs,
                kind="any",
            )
            res = api.postfx(
                tgt,
                args.out,
                preset=args.preset,
                backend=args.backend,
                no_motion_blur=args.no_mb,
                grain_strength=args.grain,
                verify=not args.no_verify,
            )
            attach_contact_sheet(res, enabled=want_sheet, ref_before=tgt)
            record_session(command="postfx", res=res, source=tgt, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "compare":
        v_list = [api.resolve(v, search_dirs=sdirs, kind="video") for v in args.videos]
        sa = api.resolve(args.audio, search_dirs=sdirs, kind="any") if args.audio else None
        res = api.compare(
            v_list,
            args.out,
            layout=args.layout,
            fps=args.fps,
            target_duration_sec=args.duration,
            fit_mode=args.fit,
            cell_size=args.size,
            labels=args.labels,
            show_labels=not args.no_labels,
            with_realism_badge=args.badge,
            shared_audio=sa,
        )
        attach_contact_sheet(res, enabled=want_sheet)
        record_session(command="compare", res=res, source=v_list[0], audio=sa, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "mix":
        v_list = [api.resolve(v, search_dirs=sdirs, kind="video") for v in args.videos]
        au = api.resolve(args.audio, search_dirs=sdirs, kind="any") if args.audio else None
        res = api.mix_multicam(
            v_list,
            args.out,
            audio_path=au,
            target_duration_sec=args.duration,
            fps=args.fps,
            target_size=args.size,
            mode=args.mode,
            trans_frames=args.trans_frames,
            every_n_beats=args.every_n_beats,
            cut_frames=args.cut_frames,
            allow_motion_dissolve=args.allow_motion_dissolve,
        )
        attach_contact_sheet(res, enabled=want_sheet, cut_frames=res.detail.get("cut_centers_frames"))
        record_session(command="mix", res=res, source=v_list[0], audio=au, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "extend":
        return dispatch_extend_cmd(
            args,
            sdirs=sdirs,
            want_sheet=want_sheet,
            use_last=use_last,
            pref_out=pref_out,
            pref_src=pref_src,
        )

    if args.subcommand == "stylize":
        return dispatch_stylize_cmd(
            args,
            sdirs=sdirs,
            want_sheet=want_sheet,
            use_last=use_last,
            pref_out=pref_out,
            pref_src=pref_src,
        )

    if args.subcommand == "score":
        if args.videos:
            v_list = [api.resolve(v, search_dirs=sdirs, kind="video") for v in args.videos]
        else:
            v_list = [
                resolve_or_last(
                    None,
                    subcommand="score",
                    use_last=use_last,
                    prefer_output=pref_out,
                    prefer_source=pref_src,
                    search_dirs=sdirs,
                    kind="video",
                )
            ]
        if len(v_list) == 1:
            return api.score_realism(v_list[0]), 0
        items = [api.score_realism(v).to_dict() for v in v_list]
        items.sort(key=lambda x: x["realism_index"], reverse=True)
        for idx, item in enumerate(items, start=1):
            item["rank"] = idx
        return items, 0

    if args.subcommand == "verify":
        out_p = resolve_or_last(
            args.output,
            subcommand="verify",
            use_last=use_last,
            prefer_output=pref_out,
            prefer_source=pref_src,
            search_dirs=sdirs,
            kind="any",
        )
        ref_a = resolve_audio_or_last(args.ref_audio, use_last=use_last, search_dirs=sdirs)
        rep = api.verify(
            out_p,
            ref_audio=ref_a,
            expected_duration=args.expected_duration,
            expected_frames=args.expected_frames,
            check_non_black_tail=not args.no_tail_check,
        )
        return rep, (0 if rep.ok else 1)

    return {"ok": False, "error": f"未知子命令: {args.subcommand}"}, 1


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in raw_argv
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
        as_json = bool(getattr(args, "json", as_json))
        payload, rc = _dispatch(args)
        emit_output(payload, as_json=as_json)
        return rc
    except SystemExit as exc:
        # --help 正常退出返回 0
        code = int(exc.code) if isinstance(exc.code, int) else 0
        if code == 0:
            return 0
        return emit_error(exc, as_json=as_json)
    except Exception as exc:
        return emit_error(exc, as_json=as_json)


if __name__ == "__main__":
    sys.exit(main())
