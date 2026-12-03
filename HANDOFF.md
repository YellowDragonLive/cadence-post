# cadence-post 项目交接与架构规范文档（HANDOFF）

> **仓库路径**：`X:\ai_tool\cadence-post`  
> **远端地址**：`https://github.com/YellowDragonLive/cadence-post.git`（当前版本 `v0.1.0`，姊妹仓：`X:\ai_tool\cadence-cut`）

---

## 一、模块索引

```text
X:\ai_tool\cadence-post\
├── pyproject.toml                        # v0.1.0 打包配置，注册 cadence-post CLI
├── README.md                             # 中英双语产品说明与 CLI/SDK 示例
├── HANDOFF.md                            # 本文档
├── src/cadence_post/
│   ├── __init__.py / __main__.py         # 顶层导出与 `python -m cadence_post` 入口
│   ├── types.py                          # MediaInfo, VerifyReport, QualityScore, TriggerWindow, BeatGrid, PostFxSpec, StylizeSpec, OperationResult
│   ├── presets.py                        # POSTFX_PRESETS (sweetspot=0.016 / clean / vintage) & STYLIZE_PRESETS
│   ├── api.py                            # SDK 门面函数：probe, verify, score_realism, extract_beats, dub, postfx, batch_postfx, compare, mix_multicam, stylize
│   ├── cli.py                            # 7 个子命令：dub / postfx / compare / mix / stylize / score / verify
│   ├── assets/
│   │   ├── postfx_gl.js                  # 完整无损迁自 vmd_studio_repo 的 WebGL2 着色器内核
│   │   └── gpu_postfx_driver.mjs         # 动态端口 + 独立 Profile + 二进制 Blob POST 驱动器
│   └── core/
│       ├── ffmpeg_utils.py               # 二进制探测、ff_escape_filter_path、find_cjk_font、even_dim、安全子进程
│       ├── probe_and_verify.py           # probe_media、probe_tail_luma、audio_sample_correlation、verify_output、evaluate_realism
│       ├── beat_bridge.py                # 优先直连 cadence_cut.analyze()，缺失时回退纯 NumPy 45-150Hz 自相关
│       ├── dub.py                        # -c:v copy 零损配乐（trim / apad 自动分流）
│       ├── compare.py                    # 2~4 路 fps/PTS 归一、偶数对齐对比 + 实拍感选片推荐排序
│       ├── multicam.py                   # 24fps 整数帧恒等推导混剪（hard / hblur + 静音先剪后配乐）
│       ├── stylize.py                    # Film Weave 互质正弦微晃 + 动作/节拍色差 + 安全重音 (bass+acompressor)
│       ├── postfx_gpu.py                 # WebGL2 GPU / NumPy CPU 双后端调度与批量目录处理
│       └── postfx_cpu.py                 # 纯 NumPy CPU 兜底逐帧渲染器
└── tests/
    ├── conftest.py                       # 动态合成横竖屏/非整数帧率/120BPM WAV/静态 PNG 测试素材
    ├── test_step1_core.py                # 基础探测、路径转义与节拍桥接单测
    ├── test_dub_and_verify.py            # framemd5 画面零损、长短配乐与 1kHz 样本相关性测试
    ├── test_compare_and_score.py         # 异构帧率/奇数尺寸对比与实拍感单调性排序测试
    ├── test_multicam_postfx_stylize.py   # 多机位 360 帧混剪、Film Weave、WebGL2 GPU 真跑与 CLI 测试
    └── test_guardrails_and_contracts.py  # 6 大实战防坑不变量机械守卫
```

---

## 二、六大防坑不变量（由 `test_guardrails_and_contracts.py` 机械守卫）

1. **甜点颗粒与静态图分流**：`POSTFX_PRESETS["sweetspot"]` 锁定 `grain_strength = 0.016, seed = 42`；静态图 `to_stages(is_image=True)` 自动剔除 `motion_blur`。
2. **动态端口零冲突**：`gpu_postfx_driver.mjs` 一律监听 `127.0.0.1:0` 与动态空闲 CDP 端口，使用独立 `--user-data-dir`，5 位零填充 `%05d.png` + 二进制 `toBlob` 回传，`finally` 清理 Chrome 进程树。
3. **多机位整数帧守恒与反鬼影**：`multicam.py` 默认拦截 `mode="dissolve"`（除非 `allow_motion_dissolve=True`），采用 24fps 整数帧恒等推导保证 `hard`/`hblur` 精确输出 `round(dur * fps)` 帧，禁用片尾黑屏与段间 `acrossfade`，强制先 `-an` 出静音流再一次性贴完整音轨。
4. **禁用 `alimiter`**：全仓音频重音统一使用 `bass + acompressor`，规避 `0.49s` 前视延迟导致音画错位。
5. **多路对比时间轴与偶数尺寸对齐**：`compare.py` 强制 `setpts=PTS-STARTPTS,fps={fps},trim=end_frame=...,setpts=N/({fps}*TB)` 与 `even_dim()` 偶数宽高。
6. **Windows FFmpeg I/O 安全**：`drawtext`/`sendcmd` 路径均经 `ff_escape_filter_path()` 转义；所有原始灰度/PCM 解码均写入 `%TEMP%` 唯一文件后由 `np.fromfile()` 读取，严禁走 stdout `-` 管道。

---

## 三、开发与测试命令

```powershell
[Console]::InputEncoding = [Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONPATH = 'X:\ai_tool\cadence-post\src;X:\ai_tool\cadence-cut\src'
& 'x:\ai_tool\vmd_studio_repo\backend\.venv\Scripts\python.exe' -m pytest 'X:\ai_tool\cadence-post\tests' -v --basetemp="$env:TEMP\cp_pytest_$(Get-Date -Format HHmmssfff)"
```
