"""cadence-post 统一命令行工具（v0.2.0 Agent-Native：11 个子命令 + 结构化 JSON 信封）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from cadence_post import api
from cadence_post._cli_io import (
    attach_contact_sheet,
    dispatch_extend_cmd,
    dispatch_stylize_cmd,
    emit_error,
    emit_output,
    record_session,
    resolve_audio_or_last,
    resolve_or_last,
)
from cadence_post._cli_parser import _JsonAwareParser, build_parser
from cadence_post.core.session_state import load_session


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

    if args.subcommand == "outro":
        v_p = resolve_or_last(
            args.video,
            subcommand="outro",
            use_last=use_last,
            prefer_output=pref_out,
            prefer_source=pref_src,
            search_dirs=sdirs,
            kind="video",
        )
        au = resolve_audio_or_last(args.audio, use_last=use_last, search_dirs=sdirs)
        res = api.outro(
            v_p,
            args.out,
            mode=args.mode,
            audio_path=au,
            beats_json=args.beats_json,
            freeze_sec=args.freeze_sec,
            voice_end_sec=args.voice_end_sec,
            profile=args.profile,
            stage_audio_style=args.stage_audio,
            curtain_sec=args.curtain_sec,
            verify=not args.no_verify,
        )
        attach_contact_sheet(res, enabled=want_sheet)
        record_session(command="outro", res=res, source=v_p, audio=au, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

    if args.subcommand == "pingpong":
        v_p = resolve_or_last(
            args.video,
            subcommand="pingpong",
            use_last=use_last,
            prefer_output=pref_out,
            prefer_source=pref_src,
            search_dirs=sdirs,
            kind="video",
        )
        au = resolve_audio_or_last(args.audio, use_last=use_last, search_dirs=sdirs)
        res = api.pingpong(
            v_p,
            args.out,
            audio_path=au,
            single_out=args.single_out,
            loop_sec=args.loop_sec,
            preset=args.preset,
            size=args.size,
            fps=args.fps,
            crf=args.crf,
            encoder=args.encoder,
            verify=not args.no_verify,
        )
        attach_contact_sheet(res, enabled=want_sheet, ref_before=v_p)
        record_session(command="pingpong", res=res, source=v_p, audio=au, search_dirs=sdirs)
        return res, (0 if res.ok else 1)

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
