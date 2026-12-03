"""Neon-Step 5 & 6 验收测试：素材模糊定位、视觉审查接触表、组合工作流、CLI 信封、启动器与 Skill。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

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


def test_cli_json_error_envelope_and_mix_sheet(
    multicam_sources: tuple[Path, Path],
    beat_wav_16s: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import json
    from cadence_post.cli import main as cli_main

    # 1. --json 异常结构化信封验证（找不到素材 / 参数错误均须返回合法 JSON 含 fix_hint）
    rc_err = cli_main(["finish", "nonexistent_999999", "--dir", str(tmp_path), "--json"])
    assert rc_err != 0
    err_json = json.loads(capsys.readouterr().out)
    assert err_json["ok"] is False
    assert err_json["error_type"] == "FileNotFoundError"
    assert "fix_hint" in err_json and len(err_json["fix_hint"]) > 5

    rc_arg = cli_main(["mix", "only_one", "--mode", "dissolve", "-o", str(tmp_path / "x.mp4"), "--json"])
    assert rc_arg != 0
    arg_json = json.loads(capsys.readouterr().out)
    assert arg_json["ok"] is False
    assert "error_type" in arg_json and "fix_hint" in arg_json

    # 2. mix --sheet 自动生成切点 (c-2, c, c+2) 审查接触表
    cam_a, cam_b = multicam_sources
    mix_out = tmp_path / "cli_mix_sheet.mp4"
    rc_mix = cli_main(
        [
            "mix",
            str(cam_a),
            str(cam_b),
            "--audio",
            str(beat_wav_16s),
            "--duration",
            "6",
            "--mode",
            "hard",
            "-o",
            str(mix_out),
            "--sheet",
            "--json",
        ]
    )
    assert rc_mix == 0
    mix_payload = json.loads(capsys.readouterr().out)
    assert mix_payload["ok"] is True
    sheet_png = Path(mix_payload["detail"]["contact_sheet"])
    assert sheet_png.is_file() and sheet_png.stat().st_size > 2000
    sheet_png.unlink(missing_ok=True)


def test_windows_cmd_launcher_pure_ascii_crlf_and_real_exec(
    landscape_video_4s: Path,
    tmp_path: Path,
) -> None:
    import json
    import os
    import subprocess

    repo_root = Path(__file__).resolve().parent.parent
    cmd_path = repo_root / "bin" / "cadence-post.cmd"
    assert cmd_path.is_file()

    # 字节级红线校验：100% 纯 ASCII (<=127) + 全量 Windows CRLF (0D 0A)，严禁孤立 LF
    raw = cmd_path.read_bytes()
    assert len(raw) > 50
    assert all(b <= 127 for b in raw), "bin/cadence-post.cmd 含非 ASCII 字节！"
    assert b"\r\n" in raw, "bin/cadence-post.cmd 必须使用 CRLF 换行！"
    assert b"\n" not in raw.replace(b"\r\n", b""), "bin/cadence-post.cmd 存在孤立 LF 换行！"

    # 在清空 PYTHONPATH 的独立子进程中真跑 cmd.exe 调用 scan --json
    scan_dir = tmp_path / "cmd_scan"
    scan_dir.mkdir()
    shutil.copyfile(landscape_video_4s, scan_dir / "sample_clip.507.mp4")

    clean_env = dict(os.environ)
    clean_env.pop("PYTHONPATH", None)
    proc = subprocess.run(
        ["cmd.exe", "/c", str(cmd_path), "scan", str(scan_dir), "--kind", "video", "--json"],
        env=clean_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    parsed = json.loads(proc.stdout)
    assert isinstance(parsed, list) and len(parsed) == 1
    assert parsed[0]["short_id"] == "507"


def test_skill_md_synced_with_global_agents_dir() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    local_skill = repo_root / "skill" / "SKILL.md"
    global_skill = Path.home() / ".agents" / "skills" / "cadence-post" / "SKILL.md"
    assert local_skill.is_file()
    assert global_skill.is_file()
    txt_local = local_skill.read_text(encoding="utf-8")
    txt_global = global_skill.read_text(encoding="utf-8")
    assert txt_local == txt_global
    assert "name: cadence-post" in txt_local
    assert "contact_sheet" in txt_local
