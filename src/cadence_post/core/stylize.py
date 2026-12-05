"""#5 胶片微晃（Film Weave）、动作/能量分级色差与安全重音增强模块。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Sequence

from cadence_post.core.beat_bridge import extract_beat_grid
from cadence_post.core.ffmpeg_utils import (
    even_dim,
    ff_escape_filter_path,
    find_ffmpeg,
    make_temp_file,
    run_cmd,
    video_encode_args,
)
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.presets import resolve_stylize_spec
from cadence_post.types import OperationResult, StylizeSpec, TriggerWindow


def _build_chromatic_events(
    *,
    spec: StylizeSpec,
    peak_cap: int,
    base_px: int,
    duration_sec: float,
    external_triggers: Sequence[TriggerWindow] | None,
    audio_source: Path | None,
) -> tuple[list[tuple[float, float, int]], list[TriggerWindow]]:
    """构造色差峰值窗口列表 [(t_start, t_end, shift_px), ...] 及标准 TriggerWindow 列表。"""
    events: list[tuple[float, float, int]] = []
    used_windows: list[TriggerWindow] = []

    if external_triggers:
        for tw in sorted(external_triggers, key=lambda x: x.start_sec):
            s = max(0.0, float(tw.start_sec))
            e = min(duration_sec, max(s + 0.04, float(tw.end_sec)))
            if s >= duration_sec:
                continue
            inten = max(0.2, min(1.0, float(tw.intensity)))
            amp = max(base_px + 1, min(peak_cap, int(round(base_px + (peak_cap - base_px) * inten))))
            events.append((s, e, amp))
            used_windows.append(TriggerWindow(s, e, inten, tw.label))
        return events, used_windows

    if audio_source is not None:
        grid = extract_beat_grid(audio_source, every_n_beats=spec.accent_every_n_beats)
        down_set = {round(t, 3) for t in grid.downbeats_sec}
        strengths = grid.beat_strengths or [0.7] * len(grid.beats_sec)
        for t_sec, strength in zip(grid.beats_sec, strengths):
            if t_sec < 0.05 or t_sec > duration_sec - 0.08:
                continue
            is_accent = round(t_sec, 3) in down_set
            if not is_accent and strength < spec.beat_threshold:
                continue
            amp = peak_cap if is_accent else min(peak_cap, max(base_px + 1, base_px + 2))
            e = min(duration_sec - 0.01, t_sec + 0.12)
            events.append((t_sec, e, amp))
            used_windows.append(
                TriggerWindow(t_sec, e, 1.0 if is_accent else float(strength), "downbeat" if is_accent else "beat")
            )
    return events, used_windows


def _write_sendcmd_script(
    cmd_path: Path,
    events: list[tuple[float, float, int]],
    base_px: int,
) -> None:
    """将色差脉冲序列写入 sendcmd 脚本（先合并防交叠，确保回落干净）。"""
    lines: list[str] = []
    # 按时间整理开关时刻，若紧邻则以前后窗口顺序写入
    last_t = -1.0
    for s, e, amp in events:
        t_on = max(last_t + 0.005, s)
        t_off = max(t_on + 0.02, e)
        lines.append(f"{t_on:.4f} rgbashift@cshift rh {amp}, bh -{amp};")
        lines.append(f"{t_off:.4f} rgbashift@cshift rh {base_px}, bh -{base_px};")
        last_t = t_off
    cmd_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def stylize_video(
    video_path: str | Path,
    out_path: str | Path,
    *,
    preset: str | StylizeSpec = "film_weave",
    external_triggers: Sequence[TriggerWindow] | None = None,
    audio_path: str | Path | None = None,
    verify: bool = True,
    **spec_overrides: Any,
) -> OperationResult:
    """为视频施加互质正弦 Film Weave 微晃、动作/能量分级色差或 TikTok 炫技大师预设。"""
    if isinstance(preset, str) and preset.strip().lower() == "tiktok_master":
        from cadence_post.core.tiktok_master import apply_tiktok_master

        return apply_tiktok_master(
            video_path,
            out_path,
            audio_path=audio_path,
            beats_json=spec_overrides.get("beats_json"),
            velocity_curve=bool(spec_overrides.get("velocity_curve", True)),
            ghost_clone=bool(spec_overrides.get("ghost_clone", True)),
            hud_spectrum=bool(spec_overrides.get("hud_spectrum", True)),
            hud_frame=bool(spec_overrides.get("hud_frame", True)),
            clean_aesthetic=bool(spec_overrides.get("clean_aesthetic", False)),
            fade_in_black=bool(spec_overrides.get("fade_in_black", True)),
            fade_out_black=bool(spec_overrides.get("fade_out_black", False)),
            fade_out_audio=bool(spec_overrides.get("fade_out_audio", True)),
            verify=verify,
        )

    t0 = time.perf_counter()
    src = Path(video_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    info = probe_media(src)
    if not info.exists or info.is_image or info.width <= 0 or info.duration_sec <= 0.0:
        raise ValueError(f"无效输入视频文件: {src}")

    import dataclasses

    valid_keys = {f.name for f in dataclasses.fields(StylizeSpec)}
    filtered_ov = {k: v for k, v in spec_overrides.items() if k in valid_keys}
    spec = resolve_stylize_spec(preset, **filtered_ov)
    w = even_dim(info.width)
    h = even_dim(info.height)
    dur = float(info.duration_sec)

    # 决定节拍参考音频源
    audio_src: Path | None = None
    if audio_path is not None:
        a_inf = probe_media(audio_path)
        if a_inf.exists and a_inf.has_audio:
            audio_src = Path(audio_path)
    elif info.has_audio:
        audio_src = src

    peak_cap = min(int(spec.max_shift_px), 5 if w <= 720 else 7)
    base_px = max(0, min(int(spec.base_shift_px), peak_cap))

    events, used_windows = _build_chromatic_events(
        spec=spec,
        peak_cap=peak_cap,
        base_px=base_px,
        duration_sec=dur,
        external_triggers=external_triggers,
        audio_source=audio_src,
    )

    v_chains: list[str] = []
    if w != info.width or h != info.height:
        v_chains.append(f"scale={w}:{h}")

    # 1. Film Weave 互质正弦胶片微晃
    if spec.weave_enabled:
        zoom = max(1.005, float(spec.weave_zoom))
        sw = max(w + 6, even_dim(w * zoom))
        sh = max(h + 6, even_dim(h * zoom))
        mx = (sw - w) / 2.0
        my = (sh - h) / 2.0
        ax = min(float(spec.weave_amp_px), max(0.5, mx - 0.5))
        ay = min(float(spec.weave_amp_px), max(0.5, my - 0.5))
        osc_x = "0.55*sin(2*PI*0.73*t)+0.30*sin(2*PI*2.17*t+1.1)+0.15*sin(2*PI*5.31*t+2.3)"
        osc_y = "0.55*sin(2*PI*0.51*t+0.7)+0.30*sin(2*PI*1.83*t+1.9)+0.15*sin(2*PI*4.27*t+0.4)"
        v_chains.append(f"scale={sw}:{sh}:flags=lanczos")
        v_chains.append(
            f"crop={w}:{h}:x='{mx:.2f}+{ax:.2f}*({osc_x})':y='{my:.2f}+{ay:.2f}*({osc_y})'"
        )

    # 2. 可选上半身/面部锚点冲击缩放（anchor_y = 0.36 防切头）
    if spec.punch_enabled and used_windows:
        pz = max(1.01, float(spec.punch_zoom))
        ay_frac = max(0.15, min(0.65, float(spec.punch_anchor_y)))
        cond_terms = [f"between(t,{tw.start_sec:.3f},{tw.end_sec:.3f})" for tw in used_windows[:16]]
        cond = "+".join(cond_terms)
        # 在触发窗口内裁切出 1/pz 大小的子框（以 anchor_y 为垂直锚点）再放回 w x h
        z_expr = f"if(gt({cond},0),{pz:.4f},1.0)"
        v_chains.append(
            f"crop=w='iw/({z_expr})':h='ih/({z_expr})':"
            f"x='(iw-ow)/2':y='(ih-oh)*{ay_frac:.2f}'"
        )
        v_chains.append(f"scale={w}:{h}:eval=frame:flags=lanczos")

    # 3. 动作/能量分级色差（硬上限 <=5px @ <=720p）
    tmp_cmd_file: Path | None = None
    try:
        if spec.chromatic_enabled:
            if events:
                tmp_cmd_file = make_temp_file(suffix=".cmd", prefix="cp_cshift_")
                _write_sendcmd_script(tmp_cmd_file, events, base_px)
                cmd_esc = ff_escape_filter_path(tmp_cmd_file)
                v_chains.append(f"sendcmd=f='{cmd_esc}'")
            v_chains.append(f"rgbashift@cshift=rh={base_px}:bh=-{base_px}")

        v_chains.append("format=yuv420p")

        ffmpeg = find_ffmpeg()
        cmd: list[str] = [ffmpeg, "-y", "-v", "error", "-i", str(src)]
        use_ext_audio = audio_src is not None and audio_src != src
        if use_ext_audio:
            cmd.extend(["-i", str(audio_src)])
        filter_parts: list[str] = [f"[0:v]{','.join(v_chains)}[vout]"]

        # 4. 安全重音母带与外部收口音轨混入：禁用高前视延迟限制器
        a_in = "1:a" if use_ext_audio else "0:a"
        has_out_audio = use_ext_audio or info.has_audio
        use_accent_audio = bool(spec.audio_accent_enabled and has_out_audio)
        if use_accent_audio:
            a_chain = (
                f"bass=g={float(spec.bass_gain_db):.2f}:f={float(spec.bass_freq_hz):.1f},"
                "acompressor=threshold=0.8:ratio=6:attack=10:release=150,volume=0.9"
            )
            filter_parts.append(f"[{a_in}]{a_chain}[aout]")

        cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]"])
        if has_out_audio:
            if use_accent_audio:
                cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-shortest"])
            elif use_ext_audio:
                cmd.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"])
            else:
                cmd.extend(["-map", "0:a:0", "-c:a", "copy"])
        else:
            cmd.append("-an")

        enc_args, active_encoder = video_encode_args(crf=18, preset="medium")
        cmd.extend(enc_args)
        cmd.extend(["-movflags", "+faststart", str(dst)])
        run_cmd(cmd)
    finally:
        if tmp_cmd_file is not None:
            try:
                if tmp_cmd_file.exists():
                    tmp_cmd_file.unlink()
            except OSError:
                pass

    rep = None
    ok = dst.is_file()
    if verify:
        rep = verify_output(
            dst,
            ref_audio=audio_src if use_ext_audio else None,
            expected_frames=info.nb_frames,
            expected_duration=dur,
            duration_tol_sec=0.25,
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=ok,
        command="stylize",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=f"风格化处理完成（preset={spec.preset}, 触发色差脉冲 {len(events)} 次）",
        verify=rep,
        detail={
            "preset": spec.preset,
            "peak_shift_cap_px": peak_cap,
            "base_shift_px": base_px,
            "trigger_count": len(events),
            "triggers": [tw.to_dict() for tw in used_windows],
            "audio_accent_applied": use_accent_audio,
            "video_encoder": active_encoder,
        },
    )
