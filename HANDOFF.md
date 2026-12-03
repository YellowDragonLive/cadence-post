# cadence-post 项目交接与架构规范文档（HANDOFF · v0.2.0）

> **仓库路径**：`X:\ai_tool\cadence-post`  
> **远端地址**：`https://github.com/YellowDragonLive/cadence-post.git`（当前版本 `v0.2.0` · Agent-Native 武器库，姊妹仓：`X:\ai_tool\cadence-cut`）

---

## 一、核心产品定位与模块索引

`cadence-post v0.2.0` 面向 **AI Agent 原生调用（Agent-Native）**：人类只需提供素材目录与自然语言意图，AI Agent 通过零配置启动器 `bin\cadence-post.cmd` 扫描短尾号、运行 `finish`/`triage`/`mix` 组合连招、通过 `detail.contact_sheet` PNG 完成多模态视觉自检后直接交付成片。

```text
X:\ai_tool\cadence-post\
├── bin/cadence-post.cmd                  # 纯 ASCII + CRLF 零配置一键启动器
├── pyproject.toml                        # v0.3.0 打包配置，注册 cadence-post CLI
├── README.md                             # Agent-Native 产品说明与 CLI/SDK 示例
├── HANDOFF.md                            # 本文档
├── skill/
│   ├── SKILL.md                          # <80 行薄入口：意图路由表 + 正负触发边界 + Fatal Veto 红线表（本地打磨中）
│   └── reference/PITFALLS.md             # 渐进式披露手册：RTX NVENC、--last、曲风策略模型与排障速查
├── src/cadence_post/
│   ├── __init__.py / __main__.py         # 顶层导出与 `python -m cadence_post` 入口
│   ├── types.py / presets.py             # 强类型 Dataclass 与 sweetspot(0.016) 等预设
│   ├── api.py                            # 15 个 SDK 门面函数（含 scan/resolve/sheet/finish/triage）
│   ├── cli.py / _cli_io.py               # 12 个 CLI 子命令 + --last/--sheet/--dir + 结构化 JSON 错误信封
│   ├── assets/
│   │   ├── postfx_gl.js                  # 完整无损迁自 vmd_studio_repo 的 WebGL2 着色器内核
│   │   └── gpu_postfx_driver.mjs         # 动态端口 + 独立 Profile + 二进制 Blob POST 驱动器
│   └── core/
│       ├── ffmpeg_utils.py               # 二进制探测、h264_nvenc 自动探针、ff_escape_filter_path、even_dim
│       ├── session_state.py              # 跨回合磁盘记忆 last_session.json（支撑 --last 追问与防二次叠噪）
│       ├── probe_and_verify.py           # probe_media、probe_tail_luma、audio_sample_correlation、verify_output、evaluate_realism
│       ├── beat_bridge.py                # 优先直连 cadence_cut.analyze()，缺失时回退纯 NumPy 自相关
│       ├── locator.py                    # scan_media（mtime 倒序 + short_id）、resolve_input（短尾号/子串定位）
│       ├── contact_sheet.py              # Before/After 对比、切点 (c-2,c,c+2) 鬼影审查、5 帧总览接触表
│       ├── workflows.py                  # finish_video（零中间视频配乐+GPU后期+接触表）、triage_candidates
│       ├── dub.py                        # build_dub_audio_filter（共享无损配乐滤镜）+ dub_video (-c:v copy)
│       ├── compare.py                    # 2~4 路 fps/PTS 归一、偶数对齐对比 + 实拍感选片推荐排序
│       ├── multicam.py                   # 24fps 整数帧恒等推导混剪（hard / hblur + 静音先剪后配乐）
│       ├── extend.py                     # v0.3.0 四段式无缝循环延展（L1 Match-Cut + Boomerang + 镜像近景）
│       ├── tiktok_master.py              # v0.3.0 TikTok 炫技大师（曲线变速 + 残影 + 36 柱频谱/取景框 HUD）
│       ├── stylize.py                    # Film Weave 互质正弦微晃 + 动作/节拍色差 + 安全重音 (bass+acompressor)
│       ├── postfx_gpu.py                 # WebGL2 GPU / NumPy CPU 调度（支持直混 audio_input）
│       └── postfx_cpu.py                 # 纯 NumPy CPU 兜底逐帧渲染器
└── tests/
    ├── conftest.py                       # 动态合成横竖屏/非整数帧率/120BPM WAV/静态 PNG 测试素材
    ├── test_step1_core.py                # 基础探测、路径转义与节拍桥接单测
    ├── test_dub_and_verify.py            # framemd5 画面零损、长短配乐与 1kHz 样本相关性测试
    ├── test_compare_and_score.py         # 异构帧率/奇数尺寸对比与实拍感单调性排序测试
    ├── test_multicam_postfx_stylize.py   # 多机位 360 帧混剪、Film Weave、WebGL2 GPU 真跑与 CLI 测试
    ├── test_guardrails_and_contracts.py  # 6 大实战防坑不变量与代码卫生机械守卫
    └── test_agent_workflows_and_skill.py # scan/resolve、3 模式接触表、finish/triage、JSON 错误信封、.cmd 字节级校验与 SKILL 同步测试
```

---

## 二、开发与全量测试命令

```powershell
[Console]::InputEncoding = [Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONPATH = 'X:\ai_tool\cadence-post\src;X:\ai_tool\cadence-cut\src'
& 'x:\ai_tool\vmd_studio_repo\backend\.venv\Scripts\python.exe' -m pytest 'X:\ai_tool\cadence-post\tests' -v --basetemp="$env:TEMP\cp_pytest_$(Get-Date -Format HHmmssfff)"
```
