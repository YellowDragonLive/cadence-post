"""多平台听觉收尾路由与 B 站长片 / 抖音短流收尾引擎。

职责：
  1) `resolve_outro_profile`：按画幅比例、时长与原曲真结尾标记 (`has_tail_decay`) 自动分流；
  2) `douyin_snap`：抖音短流/AI 参考短片利落收口（仅末段极短 qsin 防咔哒）；
  3) `musical_log_fade`：B 站长片渐渐变小丝滑音乐级渐隐（前半丰满、后半柔和远去归零）；
  4) `stage_reverb_throw`：B 站长片末拍重音 + 双级素数抽头宽立体声剧场大厅混响余韵。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

from cadence_post.core.ffmpeg_utils import find_ffmpeg, make_temp_file, run_cmd
from cadence_post.core.probe_and_verify import verify_output
from cadence_post.types import MediaInfo, OperationResult

OutroProfile = Literal["auto", "douyin_loop", "douyin_snap", "bilibili_stage", "ai_ref"]
StageAudioStyle = Literal["log_fade", "reverb_throw"]
OutroMode = Literal[
    "live_reverb",
    "reverb_freeze",
    "speed_ramp_freeze",
    "seamless_loop",
    "douyin_snap",
    "musical_log_fade",
    "stage_reverb_throw",
]

STAGE_OUTRO_MODES = ("douyin_snap", "musical_log_fade", "stage_reverb_throw")


def read_beats_tail_decay_flag(beats_json: str | Path | None) -> bool:
    """读取 beats_json 顶层 has_tail_decay 布尔标记，异常或缺失时安全返回 False。"""
    if not beats_json:
        return False
    p = Path(beats_json)
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return False
    return isinstance(data, dict) and data.get("has_tail_decay") is True


def resolve_outro_profile(
    profile: str,
    *,
    width: int,
    height: int,
    duration_sec: float,
    has_tail_decay: bool = False,
    stage_audio_style: StageAudioStyle = "log_fade",
    curtain_sec: float = 4.0,
) -> dict[str, Any]:
    """根据平台档位、画幅与时长，解析最终收尾 mode 与尾声窗长。"""
    target = str(profile).strip().lower()
    if target == "auto":
        aspect = float(width) / float(max(1, int(height)))
        target = "bilibili_stage" if (aspect >= 1.2 and float(duration_sec) >= 45.0) else "douyin_snap"

    if target == "douyin_loop":
        return {"profile": "douyin_loop", "mode": "seamless_loop", "curtain_sec": 0.0, "use_native_tail": False}
    if target == "douyin_snap":
        return {"profile": "douyin_snap", "mode": "douyin_snap", "curtain_sec": 0.28, "use_native_tail": False}
    if target == "ai_ref":
        return {"profile": "ai_ref", "mode": "douyin_snap", "curtain_sec": 0.08, "use_native_tail": False}
    if target == "bilibili_stage":
        if has_tail_decay:
            return {"profile": "bilibili_stage", "mode": "douyin_snap", "curtain_sec": 0.35, "use_native_tail": True}
        if stage_audio_style == "reverb_throw":
            return {
                "profile": "bilibili_stage",
                "mode": "stage_reverb_throw",
                "curtain_sec": float(curtain_sec),
                "use_native_tail": False,
            }
        return {
            "profile": "bilibili_stage",
            "mode": "musical_log_fade",
            "curtain_sec": float(curtain_sec),
            "use_native_tail": False,
        }
    raise ValueError(f"未知 outro_profile: {profile}")


def _run_audio_filter(audio_src: Path, out_wav: Path, fc: str) -> Path:
    """运行 FFmpeg 滤镜图并输出标准 44100Hz 立体声 pcm_s16le WAV。"""
    ffmpeg = find_ffmpeg()
    run_cmd(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-i",
            str(audio_src),
            "-filter_complex",
            fc,
            "-map",
            "[aout]",
            "-ac",
            "2",
            "-ar",
            "44100",
            "-acodec",
            "pcm_s16le",
            str(out_wav),
        ]
    )
    return out_wav


def build_douyin_snap_audio(
    audio_src: Path,
    out_wav: Path,
    *,
    total_dur_sec: float,
    snap_fade_sec: float = 0.25,
) -> Path:
    """保留完整音轨至末尾，仅最后 snap_fade_sec 做 qsin 利落收音防咔哒。"""
    dur = max(0.3, float(total_dur_sec))
    max_fd = min(0.35, dur * 0.25)
    fd = max(0.06, min(float(snap_fade_sec), max_fd))
    st = max(0.0, dur - fd)
    fc = (
        f"[0:a]aformat=channel_layouts=stereo,apad=pad_dur=2.0,atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={st:.6f}:d={fd:.6f}:curve=qsin[aout]"
    )
    return _run_audio_filter(audio_src, out_wav, fc)


def build_musical_log_fade_audio(
    audio_src: Path,
    out_wav: Path,
    *,
    total_dur_sec: float,
    curtain_sec: float = 4.0,
) -> Path:
    """保留 [0 .. fade_st] 饱满原声，在末段施加半正弦音乐级丝滑渐隐（零相位失真、严格单调远去）。"""
    dur = max(0.6, float(total_dur_sec))
    eff_curtain = min(max(0.8, float(curtain_sec)), max(0.8, dur * 0.45))
    fade_st = max(0.5, dur - eff_curtain)
    eff_curtain = max(0.2, dur - fade_st)
    # hsin 半正弦淡出：20% 处增益 ~0.90 丰满过渡，50% 处 ~0.50 清晰可闻，85% 处 ~0.05 丝滑归零
    fc = (
        f"[0:a]aformat=channel_layouts=stereo,apad=pad_dur=2.0,atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={fade_st:.6f}:d={eff_curtain:.6f}:curve=hsin[aout]"
    )
    return _run_audio_filter(audio_src, out_wav, fc)


def build_stage_reverb_throw_audio(
    audio_src: Path,
    out_wav: Path,
    *,
    voice_end_sec: float,
    total_dur_sec: float,
) -> Path:
    """主干饱满至 voice_end_sec，末拍能量经双级素数抽头剧场大厅混响铺满尾声。"""
    dur = max(1.0, float(total_dur_sec))
    cut_s = max(0.5, min(float(voice_end_sec), dur - 0.5))
    tail_dur = max(0.5, dur - cut_s)
    main_fd = min(0.26, cut_s * 0.4)
    main_fade_st = max(0.0, cut_s - main_fd)
    slice_start = max(0.0, cut_s - 0.65)
    slice_dur = max(0.10, cut_s - slice_start)
    tail_fade_st = tail_dur * 0.22
    tail_fade_d = max(0.20, tail_dur * 0.78)
    fc = (
        f"[0:a]aformat=channel_layouts=stereo,apad=pad_dur=3.0,asplit=2[asrc1][asrc2];"
        f"[asrc1]atrim=0:{cut_s:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={main_fade_st:.6f}:d={main_fd:.6f}:curve=qsin[amain];"
        f"[asrc2]atrim={slice_start:.6f}:{cut_s:.6f},asetpts=PTS-STARTPTS,"
        f"apad=pad_dur={tail_dur + 1.5:.4f},"
        f"aecho=0.84:0.88:67|139|233|359|509|701|947:0.56|0.48|0.40|0.33|0.26|0.19|0.13,"
        f"aecho=0.80:0.82:53|127|241|389:0.42|0.34|0.25|0.16,"
        f"lowpass=f=4200,"
        f"atrim={slice_dur:.6f}:{slice_dur + tail_dur:.6f},asetpts=PTS-STARTPTS,"
        f"afade=t=in:st=0:d=0.05,"
        f"afade=t=out:st={tail_fade_st:.6f}:d={tail_fade_d:.6f}:curve=qsin[atail];"
        f"[amain][atail]concat=n=2:v=0:a=1[aout]"
    )
    return _run_audio_filter(audio_src, out_wav, fc)


def apply_profile_or_stage_outro(
    src: Path,
    dst: Path,
    info: MediaInfo,
    *,
    mode: OutroMode,
    audio_src: Path | None,
    has_aud: bool,
    voice_end_sec: float | None,
    curtain_sec: float,
    resolved_profile: str | None,
    use_native_tail: bool,
    verify: bool,
    t0: float,
) -> OperationResult:
    """画面 100% -c:v copy 零损直通，按多平台/舞台收尾模式合成听觉尾声并机械验收。"""
    ffmpeg = find_ffmpeg()
    fps = info.fps if info.fps > 1.0 else 24.0
    dur = info.duration_sec if info.duration_sec > 0.0 else (info.nb_frames / fps)

    if mode == "douyin_snap":
        eff_curtain = max(0.06, min(float(curtain_sec), min(0.35, dur * 0.25)))
        cut_s = max(0.5, dur - eff_curtain)
    elif mode == "musical_log_fade":
        eff_curtain = min(max(0.8, float(curtain_sec)), max(0.8, dur * 0.45))
        cut_s = max(0.5, dur - eff_curtain)
        eff_curtain = max(0.2, dur - cut_s)
    elif mode == "stage_reverb_throw":
        if voice_end_sec is not None and 0.5 < float(voice_end_sec) < dur - 0.5:
            cut_s = float(voice_end_sec)
            eff_curtain = max(0.5, dur - cut_s)
        else:
            eff_curtain = min(max(0.8, float(curtain_sec)), max(0.8, dur * 0.45))
            cut_s = max(0.5, dur - eff_curtain)
            eff_curtain = max(0.5, dur - cut_s)
    else:
        raise ValueError(f"apply_profile_or_stage_outro 不支持的 mode: {mode}")

    tmp_wav = make_temp_file(suffix=".wav", prefix=f"cp_{mode}_") if has_aud else None
    try:
        cmd = [ffmpeg, "-y", "-v", "error", "-i", str(src)]
        if has_aud and audio_src is not None and tmp_wav is not None:
            if mode == "douyin_snap":
                build_douyin_snap_audio(audio_src, tmp_wav, total_dur_sec=dur, snap_fade_sec=eff_curtain)
            elif mode == "musical_log_fade":
                build_musical_log_fade_audio(audio_src, tmp_wav, total_dur_sec=dur, curtain_sec=eff_curtain)
            else:
                build_stage_reverb_throw_audio(audio_src, tmp_wav, voice_end_sec=cut_s, total_dur_sec=dur)
            cmd.extend(
                [
                    "-i",
                    str(tmp_wav),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(dst),
                ]
            )
        else:
            cmd.extend(["-c:v", "copy", "-an", "-movflags", "+faststart", str(dst)])
        run_cmd(cmd)
    finally:
        if tmp_wav is not None:
            try:
                tmp_wav.unlink(missing_ok=True)
            except OSError:
                pass

    safe_main_end = min(cut_s, dur)
    rep = (
        verify_output(
            dst,
            ref_audio=audio_src if has_aud else None,
            expected_frames=info.nb_frames if info.nb_frames > 0 else None,
            expected_duration=dur,
            duration_tol_sec=0.30,
            check_non_black_tail=True,
            min_audio_corr=0.85,
            corr_max_sec=max(0.5, safe_main_end - 0.15),
        )
        if verify
        else None
    )
    return OperationResult(
        ok=(rep.ok if rep else dst.is_file()),
        command="outro",
        output_path=str(dst),
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        message=(
            f"多平台听觉收尾完成（mode={mode}, profile={resolved_profile or 'manual'}, "
            f"cut={cut_s:.2f}s, curtain={eff_curtain:.2f}s, total={dur:.2f}s）"
        ),
        verify=rep,
        detail={
            "mode": mode,
            "profile": resolved_profile,
            "curtain_sec": round(eff_curtain, 3),
            "cut_sec": round(cut_s, 3),
            "use_native_tail": bool(use_native_tail),
            "total_duration_sec": round(dur, 3),
        },
    )
