# cadence-post

**Agent-Native GPU photorealistic post-processing, lossless dubbing, anti-pitfall comparison & beat-synced multicam mixing weapon library (Python SDK / CLI / Global Agent Skill).**  
**面向 AI Agent 原生调用（Agent-Native）的 WebGL2 GPU 真实感后期精加工、无损配乐、短视频自然收尾与强拍多机位混剪武器库。**

---

## 🧭 五仓星型架构定位与职责边界（Architecture & Boundaries）

- **本仓唯一职责（2D 后期剪辑与声画收尾大师）**：专注 2D 像素级后期精修（胶片颗粒/运动模糊/光学三件套）、无损配乐、抖音卡点变速与 HUD、多机位混剪，以及**短视频工业级自然收尾**（`reverb_freeze` 重拍定格+空间混响余尾 / `speed_ramp_freeze` 曲线降速落定 / `seamless_loop` 零黑场莫比乌斯循环）。
- **标准输入契约**：3D 或 AI 渲染成片 `.mp4` + 伴奏音频 `.wav/.mp3` + **可选上游拍点网格** `--beats-json`（`cadence_beats.v1`）。
- **标准输出契约**：通过机械校验（无黑尾、帧数守恒、音画同步）的社媒最终成片 `.mp4` + 视觉抽检接触表 `.png`。
- **绝对禁区（绝不越界）**：**绝不碰 `.vmd`/`.pmx` 3D 资产、绝不访问主仓 `library.db`、绝不横向硬编码 import `cadence-cut` 源码**（未传 `--beats-json` 时使用内置轻量 NumPy 测拍兜底）。双平台统一入口：`bin/cadence-post`（POSIX）/ `bin/cadence-post.cmd`（Windows）。

---

## 🤖 Agent-Native Golden Loop / Agent 黄金四步闭环

`cadence-post v0.2.0` is built for the workflow **"Human drops raw clips & intent → AI Agent locates, executes combos, visually inspects contact sheets, and delivers final video"**:

1. **Fuzzy Media Radar (`scan` / `--dir`)**: Locate files by short trailing IDs (e.g. `"507"` for `v02c76...507.mp4`) sorted by `mtime` descending — no manual copying of messy filenames.
2. **One-Command Combo Workflows (`finish` / `triage`)**:
   - `finish`: Locates clip + runs WebGL2 GPU 3-stage postfx (`sweetspot` `grain=0.016`) + muxes audio directly during PNG re-encoding (zero intermediate MP4) + verifies + outputs Before/After contact sheet.
   - `triage`: Auto-scans latest `N` candidates, ranks them by objective `realism_index`, produces a badge-annotated comparison MP4, and emits a contact sheet.
3. **Multimodal Visual Self-Check (`detail.contact_sheet`)**: Every output command generates a lightweight `<=1600px` PNG contact sheet (`Before/After`, `(c-2, c, c+2)` cut-point anti-ghosting grid, or 5-frame strip) so multimodal Agents can visually verify no black tails, no double-exposure ghosts, and intact framing before replying.
4. **Zero-Config Launcher (`bin/cadence-post.cmd`) & Structured Error Envelope**: Pure ASCII+CRLF launcher sets `PYTHONPATH` and `.venv` automatically; `--json` mode guarantees valid JSON envelopes (`{"ok": false, "error_type": ..., "error": ..., "fix_hint": ...}`) even on failures.

---

## ✨ Core Capabilities / 核心武器库

- **`scan` & `resolve`**: Latest media scanner & trailing-ID fuzzy resolver.
- **`finish`**: Single-pass audio mux + WebGL2 GPU / NumPy CPU photorealistic postfx + Before/After contact sheet.
- **`triage`**: Batch candidate ranking (`flicker_score`, `sharpness_score`, `realism_index`) + anti-pitfall side-by-side comparison.
- **`postfx`**: 3-stage WebGL2 GLSL (`motion_blur`, `film_grain=0.016`, `optical_trio`), auto-skips `motion_blur` on static images, dynamic ephemeral ports (`127.0.0.1:0`), isolated Chrome profiles.
- **`dub`**: Lossless `-c:v copy` video pass-through with `atrim+afade` / `apad` branches.
- **`compare`**: 2~4 stream `hstack`/`vstack`/`grid` with `setpts=PTS-STARTPTS,fps={fps},trim=end_frame=...` normalization & even dimension enforcement.
- **`mix`**: Beat-synced multicam mixer (`cadence-cut` + NumPy fallback), exact integer frame conservation (`360` frames @ 24fps/15s), blocks `dissolve` by default, cuts silent video first then dubs full audio.
- **`stylize`**: Co-prime sinusoidal Film Weave + `TriggerWindow`/beat-energy `rgbashift` (`<=5px` @ 720p) + safe low-end accent (`bass + acompressor`, never `alimiter`).
- **`pingpong`**: 1080p Lanczos upscale + cinematic grading (`golden_sunset` / `birch_autumn` / `neutral_film` / `none`) + deduplicated-frame forward/reverse Ping-Pong seamless infinite loop (`2N-2` frames, zero 2-frame stutter) + `-14 LUFS` audio mastering.
- **`sheet` / `score` / `verify`**: Standalone contact sheet generator, objective realism scorer, and 1kHz audio correlation + tail-luma verifier.

---

## 🚀 Quick Usage / 快速调用

### 1. Zero-Config Agent Launcher (Windows)

```powershell
# 1. 扫描目录拿短尾号
"X:\ai_tool\cadence-post\bin\cadence-post.cmd" scan "D:\Downloads" --kind video --latest 5 --json

# 2. 一条龙完片（短尾号 507 + 配乐 + WebGL2 sweetspot + Before/After 接触表）
"X:\ai_tool\cadence-post\bin\cadence-post.cmd" finish 507 -a bgm.mp3 --dir "D:\Downloads" -o "D:\out\507_final.mp4" --json

# 3. 抽卡目录自动打分挑冠军 + 同播对比 + 接触表
"X:\ai_tool\cadence-post\bin\cadence-post.cmd" triage "D:\gacha_clips" --latest 3 -o "D:\out\triage.mp4" --json

# 4. 同曲多机位强拍混剪 (hard / 4帧 hblur，自动出切点鬼影审查接触表)
"X:\ai_tool\cadence-post\bin\cadence-post.cmd" mix cam_a cam_b --dir "D:\cams" --audio bgm.mp3 -o "D:\out\mix.mp4" --mode hblur --json
```

### 2. Python SDK

```python
import cadence_post as cp

# 模糊扫描与一步完片
items = cp.scan("D:/Downloads", kind="video", latest=3)
res = cp.finish("507", "D:/out/507_final.mp4", audio_input="bgm.mp3", search_dirs=["D:/Downloads"])
print(res.ok, res.verify.audio_corr, res.detail["contact_sheet"])

# 抽卡巡检自动择优
triage_res = cp.triage("D:/gacha_clips", "D:/out/triage.mp4", latest=3)
print(triage_res.detail["recommended_winner"])
```

### 3. Local Agent Skill (Polishing)

Skill definition lives locally at [skill/SKILL.md](skill/SKILL.md) (with progressive-disclosure reference at [skill/reference/PITFALLS.md](skill/reference/PITFALLS.md)). Ready for local polishing before global installation.

---

## 📄 License

MIT License © 2026 YellowDragonLive
