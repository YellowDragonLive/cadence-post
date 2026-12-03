# cadence-post

**GPU-accelerated photorealistic post-processing, lossless dubbing, anti-pitfall comparison & beat-synced multicam mixing engine (Python SDK / CLI).**  
**面向 AIGC 生成成片与短视频流水线的 WebGL2 GPU 真实感后期精加工、无损配乐、防坑多路对比与强拍多机位混剪双栖引擎。**

---

## ✨ Core Modules / 核心能力

1. **WebGL2 GPU Photorealistic PostFX (`postfx`)**
   - Ports the 3-stage WebGL2 GLSL shader pipeline (`motion_blur` optical flow shutter, `film_grain` frequency-separated 35mm grain, `optical_trio` chromatic aberration + halation + vignette), with pure NumPy CPU fallback.
   - Locks the blind-tested sweetspot preset (`film_grain.strength = 0.016`, `seed = 42`), automatically skips `motion_blur` on static images, and preserves original audio via `-c:a copy`.
   - Uses dynamic ephemeral ports (`127.0.0.1:0`) and isolated Chrome user-data directories for safe multi-process execution.
2. **Lossless Dubbing (`dub`)**
   - Forces `-c:v copy` zero-loss video pass-through, handles `audio_start_sec` offsets, auto-trims long audio with `afade`, and auto-pads short audio with `apad`.
3. **Anti-Pitfall Multi-View Comparison & Realism Scorer (`compare` / `score`)**
   - Normalizes heterogeneous frame rates (including AI non-integer rates like `1000000/41667`) via `setpts=PTS-STARTPTS,fps={fps},trim=end_frame=...,setpts=N/({fps}*TB)` and enforces even cell/output dimensions.
   - Computes objective `flicker_score`, `sharpness_score`, and `realism_index` rankings (`detail["rankings"]`).
4. **Beat-Synced Multicam Mixer (`mix`)**
   - Integrates with `cadence-cut` (with built-in pure NumPy kick-band FFT fallback), derives exact integer frame cuts (`24fps` default), disables `dissolve` on moving subjects by default (preferring `hard` or 4-frame `hblur`), cuts silent video first (`-an`), and dubs the full track in one pass.
5. **Film Weave & Action-Triggered Stylize (`stylize`)**
   - Co-prime sinusoidal film weave (`~2px`), energy- or `TriggerWindow`-driven `rgbashift` chromatic pulses (`<= 5px` @ 720p), and safe low-end accent (`bass + acompressor`, never `alimiter`).
6. **Mechanical Output Verifier (`verify`)**
   - Checks even dimensions, exact frame counts/duration, non-black tail frame (`tail_yavg`), and 1kHz mid-section audio Pearson correlation (`> 0.98`) via temp-file I/O.

---

## 📦 Installation / 安装

```bash
pip install -e .
# 可选安装 cadence-cut 以获得高精度MIR节拍/副歌联动
pip install -e ".[cadence]"
```

> Dependencies: `numpy>=1.24` (optional `cadence-cut>=0.2.0`). System requirements: `ffmpeg` / `ffprobe` on `PATH`; optional `node` (>=18) + Chrome/Edge for `webgl2_gpu` acceleration.

---

## 🚀 Usage / 使用方式

### 1. Standalone CLI

```bash
# 查看全量帮助与子命令
python -m cadence_post --help

# 1) WebGL2 GPU 真实感后期（单文件视频/静态图，或文件夹批量 --dry-run）
cadence-post postfx input.mp4 -o out_fx.mp4 --preset sweetspot
cadence-post postfx ./renders_dir --dry-run

# 2) 画面零损配乐 (-c:v copy)
cadence-post dub video.mp4 bgm.mp3 -o dubbed.mp4 --audio-start 12.5

# 3) 2~4 路防坑同播对比与实拍感排序
cadence-post compare a.mp4 b.mp4 -o cmp.mp4 --layout hstack --badge

# 4) 同曲多机位强拍混剪 (hard / 4帧 hblur)
cadence-post mix cam_a.mp4 cam_b.mp4 --audio bgm.mp3 -o mix.mp4 --mode hblur --duration 15

# 5) Film Weave 胶片微晃与动作触发色差
cadence-post stylize input.mp4 -o styled.mp4 --preset film_weave

# 6) 客观实拍感评分与成片机械验收
cadence-post score cand_a.mp4 cand_b.mp4 --json
cadence-post verify out_fx.mp4 --ref-audio input.mp4 --json
```

### 2. Python SDK

```python
import cadence_post as cp
from cadence_post import TriggerWindow

# 1. GPU 真实感后期（默认 sweetspot grain=0.016）
res = cp.postfx("raw.mp4", "raw_fx.mp4", preset="sweetspot")

# 2. 多机位强拍混剪（精确 360 帧 @ 24fps）
mix_res = cp.mix_multicam(["cam1.mp4", "cam2.mp4"], "mix.mp4", audio_path="bgm.wav", mode="hblur")

# 3. 外部动作窗口触发色差（无缝对接骨骼/光流信号）
st_res = cp.stylize(
    "dance.mp4",
    "dance_styled.mp4",
    external_triggers=[TriggerWindow(start_sec=1.2, end_sec=1.55, intensity=0.95, label="kick")],
)

# 4. 多路对比与选片排序
cmp_res = cp.compare(["v1.mp4", "v2.mp4"], "cmp.mp4", with_realism_badge=True)
print(cmp_res.detail["rankings"])
```

---

## 📄 License

MIT License © 2026 YellowDragonLive
