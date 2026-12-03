"""#1 无损配乐模块：画面 -c:v copy 零损封装 + 长裁切/短补齐 + 淡入淡出。"""

from __future__ import annotations

import time
from pathlib import Path

from cadence_post.core.ffmpeg_utils import find_ffmpeg, run_cmd
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.types import OperationResult


def build_dub_audio_filter(
    vdur: float,
    adur: float,
    *,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.30,
) -> tuple[str, str, float]:
    """构造无损配乐音频滤镜链（长裁切+afade / 短自动apad），返回 (filter_chain, branch, avail_sec)。"""
    start_sec = max(0.0, float(audio_start_sec))
    avail_audio = max(0.0, float(adur) - start_sec)
    if avail_audio <= 0.05:
        raise ValueError(
            f"音频起点偏移 {start_sec:.2f}s 已超出音轨总长 {adur:.2f}s"
        )

    filters: list[str] = []
    if avail_audio >= vdur:
        end_sec = start_sec + vdur
        filters.append(f"atrim=start={start_sec:.6f}:end={end_sec:.6f}")
        filters.append("asetpts=PTS-STARTPTS")
        if fade_in_sec > 0.0 and vdur > fade_in_sec + 0.05:
            filters.append(f"afade=t=in:st=0:d={fade_in_sec:.4f}")
        if fade_out_sec > 0.0 and vdur > fade_out_sec + 0.05:
            st = max(0.0, vdur - fade_out_sec)
            filters.append(f"afade=t=out:st={st:.4f}:d={fade_out_sec:.4f}")
        branch = "trim"
    else:
        filters.append(f"atrim=start={start_sec:.6f}")
        filters.append("asetpts=PTS-STARTPTS")
        if fade_in_sec > 0.0 and avail_audio > fade_in_sec + 0.05:
            filters.append(f"afade=t=in:st=0:d={fade_in_sec:.4f}")
        if fade_out_sec > 0.0 and avail_audio > fade_out_sec + 0.05:
            st = max(0.0, avail_audio - fade_out_sec)
            filters.append(f"afade=t=out:st={st:.4f}:d={fade_out_sec:.4f}")
        filters.append(f"apad=whole_dur={vdur:.6f}")
        filters.append(f"atrim=0:{vdur:.6f}")
        branch = "apad"

    return ",".join(filters), branch, avail_audio


def dub_video(
    video_path: str | Path,
    audio_path: str | Path,
    out_path: str | Path,
    *,
    audio_start_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.30,
    audio_bitrate: str = "192k",
    verify: bool = True,
) -> OperationResult:
    """将指定音频无损混流到视频（画面全程 -c:v copy，零重编码损失）。"""
    t0 = time.perf_counter()
    v_src = Path(video_path)
    a_src = Path(audio_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    v_info = probe_media(v_src)
    if not v_info.exists or v_info.is_image or v_info.width <= 0 or v_info.duration_sec <= 0.0:
        raise ValueError(f"无效输入视频文件: {v_src}")

    a_info = probe_media(a_src)
    if not a_info.exists or not a_info.has_audio:
        raise ValueError(f"音频源缺失可用音轨: {a_src}")

    vdur = float(v_info.duration_sec)
    adur = float(a_info.audio_duration_sec or a_info.duration_sec)
    start_sec = max(0.0, float(audio_start_sec))
    chain, branch, avail_audio = build_dub_audio_filter(
        vdur,
        adur,
        audio_start_sec=start_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
    )

    filter_complex = f"[1:a]{chain}[aout]"
    ffmpeg = find_ffmpeg()
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(v_src),
            "-i",
            str(a_src),
            "-filter_complex",
            filter_complex,
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            str(audio_bitrate),
            "-movflags",
            "+faststart",
            str(dst),
        ]
    )

    rep = None
    ok = dst.is_file()
    if verify:
        # 若短音频过短 (<1.4s)，样本相关窗口受淡入淡出影响，放宽仅当有效长 >1.4s 时检相关
        check_ref = a_src if avail_audio >= 1.4 else None
        rep = verify_output(
            dst,
            ref_audio=check_ref,
            ref_audio_start_sec=start_sec,
            expected_frames=v_info.nb_frames,
            expected_duration=vdur,
            duration_tol_sec=0.25,
            min_audio_corr=0.95,
        )
        ok = rep.ok

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return OperationResult(
        ok=ok,
        command="dub",
        output_path=str(dst),
        elapsed_ms=elapsed_ms,
        message=f"无损配乐完成（模式: {branch}，画面 copy 零重编码）",
        verify=rep,
        detail={
            "branch": branch,
            "video_duration_sec": vdur,
            "audio_available_sec": round(avail_audio, 4),
            "audio_start_sec": start_sec,
        },
    )
