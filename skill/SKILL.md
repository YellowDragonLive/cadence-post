---
name: cadence-post
description: "Agent-Native 视频后期与音画精加工武器库。触发场景：AI 生成视频配乐/换音轨、WebGL2 GPU 去 AI 塑料感/加胶片颗粒/快门运动模糊/暗角光晕、多候选抽卡选片打分与并排/上下同播对比、同曲多机位强拍卡点混剪、Film Weave 胶片微晃与动作触发色差、视频成片质量机械验收及生成视觉审查接触表。"
---

# cadence-post — Agent-Native 视频后期黄金闭环指南

> **零配置直接调用入口**：`"X:\ai_tool\cadence-post\bin\cadence-post.cmd"`  
> （自动绑定 `PYTHONPATH` 与项目 `.venv` Python，支持任意工作目录直接调用，所有子命令支持 `--json` 结构化输出。）

## 核心铁律（严禁手搓临时 FFmpeg 脚本）

遇到配乐、去 AI 塑料感、抽卡比选、多机位卡点混剪、微晃色差或成片质量检查时，**一律直接调用 `cadence-post.cmd` + `--json`**，严禁从零拼装脆弱的 `ffmpeg` 命令（以规避 `alimiter` 0.49s 延迟、AI 非整数帧率变 48fps、奇数宽高 `libx264` 拒编、默认 `dissolve` 双影鬼影、片尾黑屏与 Windows 管道截断等六大深坑）。

---

## Agent 黄金四步闭环

### 第一步：模糊雷达定位素材（免向用户索要长文件名）
用户说“最新那 3 条抽卡选最好的”“把尾号 507 那条配歌去塑料味”时，直接扫描目录：
```powershell
"X:\ai_tool\cadence-post\bin\cadence-post.cmd" scan "D:\Downloads" --kind video --latest 5 --json
```
返回每条素材的 `short_id`（如 `"507"`）、宽高、帧率、时长与 `aspect_tag`；后续所有命令均可直接传短尾号 `"507"` 并附带 `--dir "D:\Downloads"`！

### 第二步：优先使用一键组合连招（`--json`）

1. **AI 成片回流一条龙（配乐 + WebGL2 GPU 去塑料感 + 验收 + 接触表）**：
   ```powershell
   "X:\ai_tool\cadence-post\bin\cadence-post.cmd" finish 507 -a bgm.mp3 --dir "D:\Downloads" -o "D:\out\507_final.mp4" --preset sweetspot --json
   ```
   - 底层零中间视频，直接在 PNG 重封装阶段完成配乐与 `sweetspot` (`grain=0.016`) 后期，并生成 `Before / After` 接触表。

2. **抽卡候选自动巡检打分 + 同播对比**：
   ```powershell
   "X:\ai_tool\cadence-post\bin\cadence-post.cmd" triage "D:\gacha_clips" --latest 3 -o "D:\out\triage_cmp.mp4" --json
   ```
   - 自动按 `realism_index` 选出 `recommended_winner`，生成带实拍分角标的防坑同播对比视频与接触表。

3. **同曲多机位强拍混剪（`hard` / 4帧 `hblur`）**：
   ```powershell
   "X:\ai_tool\cadence-post\bin\cadence-post.cmd" mix cam1 cam2 --dir "D:\cams" --audio bgm.mp3 -o "D:\out\mix.mp4" --mode hblur --duration 15 --json
   ```
   - 自动抽取前 4 个切点 `(c-2, c, c+2)` + 末帧生成防鬼影审查接触表。

4. **其他原子武器**：
   - `dub`：仅换音轨 `-c:v copy` 画面零损配乐；
   - `postfx`：单文件（视频/静态图自动跳过 `motion_blur`）或目录批量后期（支持 `--dry-run`）；
   - `compare`：2~4 路异构视频同播对比；
   - `stylize`：Film Weave 胶片微晃 + 能量/动作窗口 (`--triggers-json`) 色差；
   - `score` / `verify` / `sheet`：独立客观评分、成片验收与抽帧接触表生成。

### 第三步：多模态视觉自检（交片前必做！）
拿到 JSON 输出后，**必须同时核对两件事**：
1. **程序契约全绿**：确认 `ok == true` 且 `verify.ok == true`（偶数尺寸、精确帧数、末帧 `tail_yavg > 5`、音轨 `audio_corr > 0.95`）；
2. **睁眼看接触表**：用图像读取工具直接查看 `detail.contact_sheet` 指向的 PNG 文件，亲眼确认：
   - 无末帧黑屏、无过曝/偏色；
   - 多机位切点 `(c-2, c, c+2)` 无双影鬼影；
   - 对比角标与裁切构图未切人物头部。

### 第四步：故障自愈与精准交付
- 若命令返回 `ok == false`（即使参数错误 `--json` 也会返回合法 JSON 信封），直接读取 `error_type`、`error` 与 `fix_hint` 自我修正重试；
- 验收全绿后，向用户汇报成片路径、`verify` 关键指标及视觉自检结论。
