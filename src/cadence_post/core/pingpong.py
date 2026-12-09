"""1080p 电影级后期精修与去重单帧正放/倒放（Ping-Pong）零缝无限循环母带模块。

设计不变量：
1. 零重型深度学习依赖，纯 FFmpeg 确定性管线，严守 cadence-post 轻量架构定位；
2. 真·零顿挫 Ping-Pong：单圈 N 帧（0..N-1）+ 倒放 N-2 帧（N-2..1），严格裁掉中缝（N-1）与
   尾缝（0）的重复单帧，彻底消除普通倒放拼接的 2 帧停顿感，落盘严格守恒 2N - 2 帧；
3. 强制偶数分辨率 even_dim、setsar=1 与 BT.709 色彩标记；音频走先裁切淡化再 -14 LUFS 标准化
   后 apad 精确对齐视频时长（禁用 -shortest 防 30fps 微秒截断丢尾帧）。
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Literal

from cadence_post.core.ffmpeg_utils import (
    even_dim,
    find_ffmpeg,
    find_ffprobe,
    make_temp_dir,
    run_cmd,
    video_encode_args,
)
from cadence_post.core.probe_and_verify import probe_media, verify_output
from cadence_post.types import OperationResult

PingPongPreset = Literal["golden_sunset", "birch_autumn", "neutral_film", "none"]

PINGPONG_GRADE_PRESETS: dict[str, str] = {
    # 日落逆光专用：压实暗部去灰、提亮肤色中间调、柔化太阳高光防死白、微暖橘青电影平衡
    "golden_sunset": (
        "curves=all='0/0 0.12/0.105 0.48/0.515 0.85/0.865 1/0.985',"
        "colorbalance=rs=-0.012:gs=-0.004:bs=0.016:rm=0.010:gm=0.005:bm=-0.008:rh=0.022:gh=0.010:bh=-0.018,"
        "eq=contrast=1.035:brightness=0.010:saturation=1.06,"
        "unsharp=3:3:0.36:3:3:0.12,"
        "vignette=PI/7.0:eval=init"
    ),
    # 秋日逆光树林专用
    "birch_autumn": (
        "curves=all='0/0 0.14/0.125 0.50/0.525 0.86/0.89 1/1',"
        "colorbalance=rs=-0.015:gs=-0.005:bs=0.015:rm=0.012:gm=0.004:bm=-0.010:rh=0.032:gh=0.015:bh=-0.022,"
        "eq=contrast=1.03:brightness=0.012:saturation=1.06,"
        "unsharp=3:3:0.38:3:3:0.12,"
        "vignette=PI/6.8:eval=init"
    ),
    # 通用清透胶片
    "neutral_film": (
        "curves=all='0/0 0.14/0.125 0.50/0.518 0.88/0.90 1/1',"
        "eq=contrast=1.025:brightness=0.008:saturation=1.04,"
        "unsharp=3:3:0.34:3:3:0.10,"
        "vignette=PI/7.5:eval=init"
    ),
    # 仅做超分与去重倒放，不改原片色调
    "none": "",
}


def build_grade_filter(
    *,
    src_dur_sec: float,
    target_loop_sec: float,
    preset: PingPongPreset | str = "golden_sunset",
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
) -> str:
    """构造精确时长对齐 + 偶数分辨率超分 + setsar=1 + 轻度去噪 + 电影调色滤镜链。"""
    key = str(preset or "golden_sunset").strip().lower()
    if key not in PINGPONG_GRADE_PRESETS:
        raise ValueError(f"不支持的调色预设: {preset}（可选: {list(PINGPONG_GRADE_PRESETS)}）")
    if src_dur_sec <= 0 or target_loop_sec <= 0:
        raise ValueError("源视频时长与目标单圈时长必须大于 0")
    if fps <= 0:
        raise ValueError("目标帧率必须大于 0")
    if width < 2 or height < 2:
        raise ValueError(f"目标分辨率宽高必须不小于 2，当前为 {width}x{height}")

    w_even = even_dim(width)
    h_even = even_dim(height)
    pts_factor = target_loop_sec / src_dur_sec
    parts = [
        f"setpts={pts_factor:.6f}*(PTS-STARTPTS)",
        f"fps={fps}",
        f"scale={w_even}:{h_even}:flags=lanczos+accurate_rnd+full_chroma_int",
        "setsar=1",
        "hqdn3d=1.1:1.1:2.2:2.2",
    ]
    grade_chain = PINGPONG_GRADE_PRESETS[key]
    if grade_chain:
        parts.append(grade_chain)
    parts.append(f"trim=duration={target_loop_sec:.6f},setpts=PTS-STARTPTS")
    return ",".join(parts)


def build_dedup_pingpong_filter(total_frames: int) -> str:
    """构造去重单帧的真·零顿挫 Ping-Pong（正放+倒放）滤镜链。

    单圈有效帧为 [0 .. N-1]（共 N 帧）：
    - 正放段保留 [0 .. N-1]；
    - 倒放段仅裁取半开区间 [1, N-1) 即索引 [1 .. N-2] 后反转，去掉会与中缝重复的 N-1 帧
      以及会与下一圈首帧重复的 0 帧；
    - 拼接总帧数为 2*N - 2 帧，中缝与跨圈尾缝均为恒定 1 帧步进。
    """
    if total_frames < 4:
        raise ValueError(f"Ping-Pong 至少需要 4 帧，当前仅 {total_frames} 帧")
    return (
        "[0:v]split=2[fwd][rev_src];"
        f"[rev_src]trim=start_frame=1:end_frame={total_frames - 1},setpts=PTS-STARTPTS,reverse[rev];"
        "[fwd][rev]concat=n=2:v=1:a=0,format=yuv420p[v]"
    )


def _count_video_packets(ffprobe: str, video_path: Path) -> int:
    proc = run_cmd(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_packets",
            "-show_entries",
            "stream=nb_read_packets",
            "-of",
            "csv=p=0",
            str(video_path),
        ]
    )
    raw = (proc.stdout or "").strip()
    if not raw.isdigit():
        raise RuntimeError(f"无法解析视频总帧数 ({video_path.name}): {raw!r}")
    return int(raw)


def _prepare_master_audios(
    ffmpeg: str,
    audio_path: Path,
    *,
    src_audio_dur: float,
    loop_sec: float,
    pingpong_sec: float,
    tmp_dir: Path,
) -> tuple[Path, Path]:
    """制作 -14 LUFS 母带级单圈音轨与双圈平滑交叉淡化音轨（apad 精确对齐视频时长防丢尾帧）。"""
    eff_1x = min(src_audio_dur, loop_sec) if src_audio_dur > 0 else loop_sec
    fade_in = min(0.012, eff_1x * 0.25)
    fade_out = min(0.015, eff_1x * 0.25)
    fade_out_st = max(0.0, eff_1x - fade_out)

    # 先裁切淡化再 loudnorm（避免尾部补齐静音拉高响度），最后 apad+atrim 严格对齐 loop_sec
    aud_1x = tmp_dir / "audio_1x.wav"
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-af",
            (
                f"atrim=0:{loop_sec:.6f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d={fade_in:.4f},afade=t=out:st={fade_out_st:.6f}:d={fade_out:.4f},"
                "loudnorm=I=-14:TP=-1.0:LRA=9,"
                f"aresample=48000,apad=whole_dur={loop_sec:.6f},atrim=0:{loop_sec:.6f},asetpts=PTS-STARTPTS"
            ),
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(aud_1x),
        ]
    )

    # 两圈平滑交叉淡化后，同样以 apad+atrim 严格对齐 pingpong_sec（杜绝 30fps 微秒截断或高帧率欠长）
    aud_2x = tmp_dir / "audio_2x.wav"
    xfade_d = min(0.025, loop_sec * 0.2)
    fade_out_2x = min(0.018, pingpong_sec * 0.1)
    fade_out_2x_st = max(0.0, pingpong_sec - fade_out_2x)
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(aud_1x),
            "-i",
            str(aud_1x),
            "-filter_complex",
            (
                f"[0:a][1:a]acrossfade=d={xfade_d:.4f}:c1=tri:c2=tri,"
                f"apad=whole_dur={pingpong_sec:.6f},atrim=0:{pingpong_sec:.6f},asetpts=PTS-STARTPTS,"
                f"afade=t=out:st={fade_out_2x_st:.6f}:d={fade_out_2x:.4f}"
            ),
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(aud_2x),
        ]
    )
    return aud_1x, aud_2x


def pingpong_master(
    video_path: str | Path,
    out_path: str | Path,
    *,
    audio_path: str | Path | None = None,
    single_out: str | Path | None = None,
    loop_sec: float | None = None,
    preset: PingPongPreset | str = "golden_sunset",
    size: tuple[int, int] = (1080, 1920),
    fps: int = 30,
    crf: int = 16,
    encoder: str = "auto",
    verify: bool = True,
) -> OperationResult:
    """将单圈 AI 成片升级为 1080p 电影级画质并封装为去重帧正放/倒放零缝无限循环成片。"""
    t0 = time.perf_counter()
    src_v = Path(video_path).expanduser().resolve()
    if not src_v.is_file():
        raise FileNotFoundError(f"输入视频不存在: {src_v}")

    v_info = probe_media(src_v)
    if v_info.is_image:
        raise ValueError(f"pingpong 仅支持动态视频输入，不支持静态图片: {src_v}")
    src_v_dur = float(v_info.duration_sec or 0.0)
    if src_v_dur <= 0:
        raise ValueError(f"无法读取输入视频时长: {src_v}")

    src_a: Path | None = None
    src_a_dur = 0.0
    if audio_path is not None:
        src_a = Path(audio_path).expanduser().resolve()
        if not src_a.is_file():
            raise FileNotFoundError(f"输入音频不存在: {src_a}")
        a_info = probe_media(src_a)
        if not a_info.has_audio:
            raise ValueError(f"输入音频缺失可用音轨: {src_a}")
        src_a_dur = float(a_info.audio_duration_sec or a_info.duration_sec or 0.0)

    dst_pp = Path(out_path).expanduser().resolve()
    dst_pp.parent.mkdir(parents=True, exist_ok=True)
    dst_1x = Path(single_out).expanduser().resolve() if single_out else None
    if dst_1x is not None:
        if dst_1x == dst_pp:
            raise ValueError("single_out 不能与主输出 out_path 指向同一文件")
        dst_1x.parent.mkdir(parents=True, exist_ok=True)

    if size[0] < 2 or size[1] < 2:
        raise ValueError(f"目标分辨率宽高必须不小于 2，当前为 {size[0]}x{size[1]}")

    ffmpeg = find_ffmpeg()
    ffprobe = find_ffprobe()
    target_loop = float(loop_sec) if loop_sec is not None else (
        round(src_a_dur or src_v_dur, 3) if src_a is not None else round(src_v_dur, 3)
    )
    w_out, h_out = even_dim(size[0]), even_dim(size[1])
    enc_args, active_enc = video_encode_args(crf=crf, preset="slow", encoder=encoder)
    color_args = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]

    tmp_dir = make_temp_dir("cp_pingpong_")
    try:
        # 1. 精修单圈纯画面母带
        vf_grade = build_grade_filter(
            src_dur_sec=src_v_dur,
            target_loop_sec=target_loop,
            preset=preset,
            width=w_out,
            height=h_out,
            fps=fps,
        )
        vid_1x_mute = tmp_dir / "graded_1x_mute.mp4"
        run_cmd(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src_v),
                "-vf",
                vf_grade,
                "-an",
                *enc_args,
                *color_args,
                "-movflags",
                "+faststart",
                str(vid_1x_mute),
            ]
        )

        # 立即校验单圈实际帧数 >= 4，避免无效音频处理或脏写 single_out
        actual_frames = _count_video_packets(ffprobe, vid_1x_mute)
        pp_fc = build_dedup_pingpong_filter(actual_frames)
        actual_1x_sec = actual_frames / float(fps)
        expected_pp_frames = 2 * actual_frames - 2
        pingpong_sec = expected_pp_frames / float(fps)

        # 2. 母带级音频准备（严格对齐 actual_1x_sec 与 pingpong_sec）
        aud_1x: Path | None = None
        aud_2x: Path | None = None
        if src_a is not None:
            aud_1x, aud_2x = _prepare_master_audios(
                ffmpeg,
                src_a,
                src_audio_dur=src_a_dur,
                loop_sec=actual_1x_sec,
                pingpong_sec=pingpong_sec,
                tmp_dir=tmp_dir,
            )

        # 3. 可选保留单圈 1080p 精修母片（音频已精确对齐，禁用 -shortest 防截尾帧）
        if dst_1x is not None:
            if aud_1x is not None:
                run_cmd(
                    [
                        ffmpeg,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(vid_1x_mute),
                        "-i",
                        str(aud_1x),
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-c:v",
                        "copy",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "256k",
                        "-movflags",
                        "+faststart",
                        str(dst_1x),
                    ]
                )
            else:
                shutil.copy2(vid_1x_mute, dst_1x)

        # 4. 生成去重单帧正放+倒放零缝无限循环成片（禁用 -shortest，严守 2N - 2 帧）
        cmd_pp: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(vid_1x_mute)]
        if aud_2x is not None:
            cmd_pp.extend(["-i", str(aud_2x)])
        cmd_pp.extend(["-filter_complex", pp_fc, "-map", "[v]"])
        if aud_2x is not None:
            cmd_pp.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "256k"])
        else:
            cmd_pp.append("-an")
        cmd_pp.extend([*enc_args, *color_args, "-movflags", "+faststart", str(dst_pp)])
        run_cmd(cmd_pp)

        out_info = probe_media(dst_pp)
        actual_pp_frames = _count_video_packets(ffprobe, dst_pp)
        verify_rep = (
            verify_output(
                dst_pp,
                expected_duration=pingpong_sec,
                expected_frames=expected_pp_frames,
                duration_tol_sec=0.10,
                check_non_black_tail=True,
            )
            if verify
            else None
        )
        ok = (actual_pp_frames == expected_pp_frames) and (True if verify_rep is None else verify_rep.ok)
        msg = (
            f"1080p({w_out}x{h_out}@{fps}fps) {preset} 去重倒放循环完成："
            f"{actual_pp_frames}/{expected_pp_frames} 帧 ({round(float(out_info.duration_sec or pingpong_sec), 3)}s, {active_enc})"
        )
        return OperationResult(
            ok=ok,
            command="pingpong",
            output_path=str(dst_pp),
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            message=msg,
            detail={
                "source_video": str(src_v),
                "source_audio": str(src_a) if src_a else None,
                "single_out": str(dst_1x) if dst_1x else None,
                "preset": str(preset),
                "encoder": active_enc,
                "resolution": f"{w_out}x{h_out}@{fps}fps",
                "single_loop_sec": round(actual_1x_sec, 3),
                "single_loop_frames": actual_frames,
                "pingpong_sec": round(float(out_info.duration_sec or pingpong_sec), 3),
                "pingpong_frames": actual_pp_frames,
                "expected_pingpong_frames": expected_pp_frames,
                "size_mb": round(dst_pp.stat().st_size / (1024 * 1024), 2),
            },
            verify=verify_rep,
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
