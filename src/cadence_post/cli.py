"""cadence-post 统一命令行工具（7 个子命令 + 可选 --json 结构化输出）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from cadence_post import api
from cadence_post.types import TriggerWindow


def _parse_size(raw: str) -> tuple[int, int]:
    """解析 'WxH' 尺寸字符串（如 '720x1280'）。"""
    parts = raw.lower().replace("×", "x").split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"尺寸格式应为 WxH，当前收到: '{raw}'")
    return int(parts[0]), int(parts[1])


def _emit(payload: Any, *, as_json: bool) -> None:
    if hasattr(payload, "to_dict"):
        data = payload.to_dict()
    else:
        data = payload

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
        rankings = (data.get("detail") or {}).get("rankings")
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
        for item in data:
            print(
                f"#{item['rank']} {Path(item['path']).name}: "
                f"实拍感={item['realism_index']:.2f} "
                f"(锐度={item['sharpness_score']:.2f}, 闪烁={item['flicker_score']:.3f})"
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cadence-post",
        description="cadence-post: GPU 真实感后期、无损配乐、防坑对比与强拍多机位混剪引擎",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # 1. dub
    p_dub = sub.add_parser("dub", help="画面 -c:v copy 零损配乐")
    p_dub.add_argument("video", help="输入视频路径")
    p_dub.add_argument("audio", help="音频或含音轨视频路径")
    p_dub.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_dub.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_dub.add_argument("--fade-in", type=float, default=0.0, help="音频淡入秒数")
    p_dub.add_argument("--fade-out", type=float, default=0.30, help="音频淡出秒数")
    p_dub.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    p_dub.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    # 2. postfx (单文件或目录批量)
    p_fx = sub.add_parser("postfx", help="WebGL2 GPU/CPU 真实感后期三件套（单文件/批量目录）")
    p_fx.add_argument("target", help="输入视频、静态图或目录路径")
    p_fx.add_argument("-o", "--out", default=None, help="输出文件或目录路径")
    p_fx.add_argument("--preset", choices=["sweetspot", "clean", "vintage"], default="sweetspot")
    p_fx.add_argument("--backend", choices=["auto", "webgl2_gpu", "numpy_cpu"], default="auto")
    p_fx.add_argument("--grain", type=float, default=None, help="覆盖胶片颗粒强度 (默认 0.016)")
    p_fx.add_argument("--no-mb", action="store_true", help="禁用运动模糊阶段")
    p_fx.add_argument("--ext", nargs="+", default=None, help="批量模式下过滤扩展名（如 .mp4 .png）")
    p_fx.add_argument("--recursive", action="store_true", help="批量模式下递归子目录")
    p_fx.add_argument("--dry-run", action="store_true", help="批量模式下仅预览扫描结果")
    p_fx.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    p_fx.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    # 3. compare
    p_cmp = sub.add_parser("compare", help="2~4 路异构视频防坑同播对比与选片排序")
    p_cmp.add_argument("videos", nargs="+", help="2~4 路待对比视频路径")
    p_cmp.add_argument("-o", "--out", required=True, help="输出对比视频路径")
    p_cmp.add_argument("--layout", choices=["hstack", "vstack", "grid"], default="hstack")
    p_cmp.add_argument("--fps", type=int, default=24, help="统一对齐帧率 (默认 24)")
    p_cmp.add_argument("--duration", type=float, default=None, help="截断时长（秒）")
    p_cmp.add_argument("--fit", choices=["contain", "cover"], default="contain")
    p_cmp.add_argument("--size", type=_parse_size, default=None, help="单格尺寸 WxH")
    p_cmp.add_argument("--labels", nargs="+", default=None, help="各路自定义角标文字")
    p_cmp.add_argument("--no-labels", action="store_true", help="关闭左上角角标")
    p_cmp.add_argument("--badge", action="store_true", help="在角标附带实拍感评分")
    p_cmp.add_argument("--audio", default=None, help="共享配乐文件路径")
    p_cmp.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    # 4. mix
    p_mix = sub.add_parser("mix", help="同曲多机位强拍混剪（24fps 整数帧恒等推导）")
    p_mix.add_argument("videos", nargs="+", help="2 路或多路机位视频")
    p_mix.add_argument("-o", "--out", required=True, help="输出混剪视频路径")
    p_mix.add_argument("--audio", default=None, help="配乐音频源（默认取第 1 路音轨）")
    p_mix.add_argument("--duration", type=float, default=15.0, help="目标时长（秒，默认 15.0）")
    p_mix.add_argument("--fps", type=int, default=24, help="输出帧率（默认 24）")
    p_mix.add_argument("--size", type=_parse_size, default=(720, 1280), help="目标分辨率 WxH")
    p_mix.add_argument("--mode", choices=["hard", "hblur", "dissolve"], default="hard")
    p_mix.add_argument("--trans-frames", type=int, default=4, help="转场重叠帧数 (默认 4)")
    p_mix.add_argument("--every-n-beats", type=int, default=4, help="每隔几拍切镜 (默认 4)")
    p_mix.add_argument("--cut-frames", nargs="+", type=int, default=None, help="显式切点帧列表")
    p_mix.add_argument("--allow-motion-dissolve", action="store_true", help="显式放行 dissolve")
    p_mix.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    # 5. stylize
    p_st = sub.add_parser("stylize", help="Film Weave 胶片微晃与动作/能量分级色差")
    p_st.add_argument("video", help="输入视频路径")
    p_st.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_st.add_argument(
        "--preset",
        choices=["film_weave", "beat_punch", "action_trigger", "none"],
        default="film_weave",
    )
    p_st.add_argument("--audio", default=None, help="节拍参考音频源")
    p_st.add_argument("--max-shift", type=int, default=None, help="最大色差像素 (<=5 @720p)")
    p_st.add_argument("--punch", action="store_true", help="启用上半身锚点冲击缩放")
    p_st.add_argument("--audio-accent", action="store_true", help="启用安全重音母带 (bass+acompressor)")
    p_st.add_argument("--triggers-json", default=None, help="外部动作触发窗口 JSON 文件路径")
    p_st.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    # 6. score
    p_sc = sub.add_parser("score", help="计算视频实拍感评分并排序选片")
    p_sc.add_argument("videos", nargs="+", help="1 个或多个待评估视频路径")
    p_sc.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    # 7. verify
    p_vf = sub.add_parser("verify", help="机械验收成片（末帧非黑、帧数/时长与音轨相关性）")
    p_vf.add_argument("output", help="待验收成片路径")
    p_vf.add_argument("--ref-audio", default=None, help="参考音频路径")
    p_vf.add_argument("--expected-duration", type=float, default=None)
    p_vf.add_argument("--expected-frames", type=int, default=None)
    p_vf.add_argument("--no-tail-check", action="store_true")
    p_vf.add_argument("--json", action="store_true", help="输出 JSON 结构化结果")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    as_json = bool(getattr(args, "json", False))

    if args.subcommand == "dub":
        res = api.dub(
            args.video,
            args.audio,
            args.out,
            audio_start_sec=args.audio_start,
            fade_in_sec=args.fade_in,
            fade_out_sec=args.fade_out,
            verify=not args.no_verify,
        )
        _emit(res, as_json=as_json)
        return 0 if res.ok else 1

    if args.subcommand == "postfx":
        tgt = Path(args.target)
        if tgt.is_dir():
            res = api.batch_postfx(
                tgt,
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
            res = api.postfx(
                tgt,
                args.out,
                preset=args.preset,
                backend=args.backend,
                no_motion_blur=args.no_mb,
                grain_strength=args.grain,
                verify=not args.no_verify,
            )
        _emit(res, as_json=as_json)
        return 0 if res.ok else 1

    if args.subcommand == "compare":
        res = api.compare(
            args.videos,
            args.out,
            layout=args.layout,
            fps=args.fps,
            target_duration_sec=args.duration,
            fit_mode=args.fit,
            cell_size=args.size,
            labels=args.labels,
            show_labels=not args.no_labels,
            with_realism_badge=args.badge,
            shared_audio=args.audio,
        )
        _emit(res, as_json=as_json)
        return 0 if res.ok else 1

    if args.subcommand == "mix":
        res = api.mix_multicam(
            args.videos,
            args.out,
            audio_path=args.audio,
            target_duration_sec=args.duration,
            fps=args.fps,
            target_size=args.size,
            mode=args.mode,
            trans_frames=args.trans_frames,
            every_n_beats=args.every_n_beats,
            cut_frames=args.cut_frames,
            allow_motion_dissolve=args.allow_motion_dissolve,
        )
        _emit(res, as_json=as_json)
        return 0 if res.ok else 1

    if args.subcommand == "stylize":
        ext_triggers = None
        if args.triggers_json:
            raw_list = json.loads(Path(args.triggers_json).read_text(encoding="utf-8"))
            ext_triggers = [TriggerWindow(**item) for item in raw_list]
        overrides: dict[str, Any] = {}
        if args.max_shift is not None:
            overrides["max_shift_px"] = args.max_shift
        if args.punch:
            overrides["punch_enabled"] = True
        if args.audio_accent:
            overrides["audio_accent_enabled"] = True
        res = api.stylize(
            args.video,
            args.out,
            preset=args.preset,
            external_triggers=ext_triggers,
            audio_path=args.audio,
            **overrides,
        )
        _emit(res, as_json=as_json)
        return 0 if res.ok else 1

    if args.subcommand == "score":
        if len(args.videos) == 1:
            qs = api.score_realism(args.videos[0])
            _emit(qs, as_json=as_json)
            return 0
        items = [api.score_realism(v).to_dict() for v in args.videos]
        items.sort(key=lambda x: x["realism_index"], reverse=True)
        for idx, item in enumerate(items, start=1):
            item["rank"] = idx
        _emit(items, as_json=as_json)
        return 0

    if args.subcommand == "verify":
        rep = api.verify(
            args.output,
            ref_audio=args.ref_audio,
            expected_duration=args.expected_duration,
            expected_frames=args.expected_frames,
            check_non_black_tail=not args.no_tail_check,
        )
        _emit(rep, as_json=as_json)
        return 0 if rep.ok else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
