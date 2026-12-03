"""Neon-Step 5 & 6 验收测试：素材模糊定位、视觉审查接触表、组合工作流、CLI 信封、启动器与 Skill。"""

from __future__ import annotations

import shutil
from pathlib import Path

from cadence_post.core.contact_sheet import generate_contact_sheet
from cadence_post.core.locator import resolve_input, scan_media
from cadence_post.core.probe_and_verify import probe_media
from cadence_post.core.workflows import finish_video, triage_candidates


def test_locator_scan_media_and_short_id_resolve(
    landscape_video_4s: Path,
    beat_wav_16s: Path,
    tmp_path: Path,
) -> None:
    d = tmp_path / "downloads"
    d.mkdir()
    long_vid = d / "v02c76g10004dc1iqifog65put5k.507.mp4"
    shutil.copyfile(landscape_video_4s, long_vid)
    shutil.copyfile(beat_wav_16s, d / "bgm_cool_909.wav")

    scanned = scan_media(d, kind="video", latest=5)
    assert len(scanned) == 1
    assert scanned[0]["short_id"] == "507"
    assert scanned[0]["aspect_tag"] == "landscape"

    resolved_v = resolve_input("507", search_dirs=[d], kind="video")
    assert resolved_v == long_vid.resolve()

    resolved_a = resolve_input("909", search_dirs=[d], kind="audio")
    assert resolved_a.name == "bgm_cool_909.wav"


def test_contact_sheet_three_modes(
    postfx_clip_12f: Path,
    landscape_video_4s: Path,
    tmp_path: Path,
) -> None:
    # 1. Before / After 模式 (3列 x 2行)
    s_ba = generate_contact_sheet(
        postfx_clip_12f,
        tmp_path / "sheet_ba.png",
        ref_before=postfx_clip_12f,
    )
    assert s_ba.is_file() and s_ba.stat().st_size > 2000
    info_ba = probe_media(s_ba)
    assert info_ba.width <= 1600
    assert info_ba.width > info_ba.height

    # 2. Cut-points 鬼影审查模式
    s_cut = generate_contact_sheet(
        landscape_video_4s,
        tmp_path / "sheet_cut.png",
        cut_frames=[30, 60, 90],
    )
    assert s_cut.is_file() and s_cut.stat().st_size > 2000

    # 3. 常规 5 帧模式
    s_std = generate_contact_sheet(
        landscape_video_4s,
        tmp_path / "sheet_std.png",
    )
    assert s_std.is_file() and s_std.stat().st_size > 2000


def test_finish_video_single_pass_with_audio_and_sheet(
    landscape_video_4s: Path,
    beat_wav_16s: Path,
    tmp_path: Path,
) -> None:
    d = tmp_path / "raw_dir"
    d.mkdir()
    src_v = d / "render_clip.881.mp4"
    shutil.copyfile(landscape_video_4s, src_v)

    out_mp4 = tmp_path / "finished_881.mp4"
    res = finish_video(
        "881",
        out_mp4,
        audio_input=beat_wav_16s,
        audio_start_sec=1.5,
        preset="sweetspot",
        backend="numpy_cpu",
        search_dirs=[d],
        make_sheet=True,
    )
    assert res.ok, res.verify
    assert res.command == "finish"
    assert res.verify is not None and res.verify.nb_frames == 120
    assert (res.verify.audio_corr or 0.0) > 0.98
    assert out_mp4.is_file()
    sheet_path = Path(res.detail["contact_sheet"])
    assert sheet_path.is_file() and sheet_path.stat().st_size > 2000
    sheet_path.unlink(missing_ok=True)


def test_triage_candidates_directory_auto_pick(
    landscape_video_4s: Path,
    portrait_vfr_video_4s: Path,
    tmp_path: Path,
) -> None:
    cand_dir = tmp_path / "gacha"
    cand_dir.mkdir()
    shutil.copyfile(landscape_video_4s, cand_dir / "take_a.101.mp4")
    shutil.copyfile(portrait_vfr_video_4s, cand_dir / "take_b.102.mp4")

    cmp_out = tmp_path / "triage_cmp.mp4"
    res = triage_candidates(cand_dir, cmp_out, latest=3, make_sheet=True)
    assert res.ok, res.verify
    assert res.command == "triage"
    assert res.detail["recommended_winner"] is not None
    assert len(res.detail["rankings"]) == 2
    sheet_path = Path(res.detail["contact_sheet"])
    assert sheet_path.is_file() and sheet_path.stat().st_size > 2000
    sheet_path.unlink(missing_ok=True)
