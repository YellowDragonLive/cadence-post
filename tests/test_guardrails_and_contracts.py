"""6 大实战防坑不变量机械守卫与架构契约测试。"""

from __future__ import annotations

from pathlib import Path

from cadence_post.core.ffmpeg_utils import even_dim, ff_escape_filter_path
from cadence_post.presets import POSTFX_PRESETS, resolve_postfx_spec

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src" / "cadence_post"


def _iter_source_files() -> list[Path]:
    files: list[Path] = []
    for p in SRC_ROOT.rglob("*"):
        if not p.is_file():
            continue
        if p.name == "postfx_gl.js":
            continue
        if p.suffix in {".py", ".mjs", ".js"}:
            files.append(p)
    return sorted(files)


def test_invariant_1_sweetspot_grain_and_image_skip_mb() -> None:
    spec = resolve_postfx_spec("sweetspot")
    assert spec.grain_strength == 0.016
    assert spec.seed == 42
    assert POSTFX_PRESETS["clean"].grain_strength == 0.008
    assert POSTFX_PRESETS["vintage"].grain_strength == 0.032

    img_stages = [s["key"] for s in spec.to_stages(is_image=True)]
    assert "motion_blur" not in img_stages


def test_invariant_2_dynamic_ports_and_isolated_chrome_profile() -> None:
    driver_src = (SRC_ROOT / "assets" / "gpu_postfx_driver.mjs").read_text(encoding="utf-8")
    assert "9444" not in driver_src
    assert "9555" not in driver_src
    assert "server.listen(0, '127.0.0.1'" in driver_src
    assert "srv.listen(0, '127.0.0.1'" in driver_src
    assert "--user-data-dir=" in driver_src
    assert "toBlob" in driver_src
    assert "padStart(5, '0')" in driver_src


def test_invariant_3_multicam_no_fade_out_no_acrossfade_default_block_dissolve() -> None:
    mc_src = (SRC_ROOT / "core" / "multicam.py").read_text(encoding="utf-8")
    assert "allow_motion_dissolve" in mc_src
    assert "fade=t=out" not in mc_src
    assert "acrossfade" not in mc_src
    assert '"-an"' in mc_src or "'-an'" in mc_src


def test_invariant_4_forbid_alimiter_across_entire_source_tree() -> None:
    for f in _iter_source_files():
        txt = f.read_text(encoding="utf-8")
        assert "alimiter" not in txt.lower(), f"禁止在源码中使用 alimiter: {f}"

    st_src = (SRC_ROOT / "core" / "stylize.py").read_text(encoding="utf-8")
    assert "bass=" in st_src
    assert "acompressor=" in st_src


def test_invariant_5_compare_fps_normalize_and_even_dimensions() -> None:
    cmp_src = (SRC_ROOT / "core" / "compare.py").read_text(encoding="utf-8")
    assert "setpts=PTS-STARTPTS" in cmp_src
    assert "trim=end_frame=" in cmp_src
    assert "even_dim(" in cmp_src
    assert even_dim(719) == 718
    assert even_dim(1081) == 1080


def test_invariant_6_windows_ffmpeg_io_safety() -> None:
    escaped = ff_escape_filter_path(r"C:\Windows\Fonts\msyh.ttc")
    assert "C\\:/Windows/Fonts/msyh.ttc" in escaped

    pv_src = (SRC_ROOT / "core" / "probe_and_verify.py").read_text(encoding="utf-8")
    assert "np.fromfile" in pv_src
    assert "make_temp_file" in pv_src
    # 禁止走 rawvideo / f32le stdout '-' 管道
    assert '"-f",\n            "rawvideo",\n            "-pix_fmt",\n            "gray",\n            "-"' not in pv_src
    assert '"-"' not in pv_src


def test_code_hygiene_line_limits_and_no_todo() -> None:
    for f in _iter_source_files():
        lines = f.read_text(encoding="utf-8").splitlines()
        assert len(lines) < 500, f"源码行数超 500 上限 ({len(lines)} 行): {f}"
        for line in lines:
            assert "TODO" not in line, f"源码严禁遗留 TODO 占位符: {f}"
