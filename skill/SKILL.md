---
name: cadence-post
description: "Agent-Native 音视频后期精加工武器库：对已有 AI 生成视频/实拍素材/静态图执行无损配乐换音轨、WebGL2 GPU 去 AI 塑料感（0.016 胶片颗粒+光流运动模糊+暗角光晕）、多候选抽卡打分与防坑并排/上下同播对比、同曲多机位强拍卡点混剪、Film Weave 胶片微晃与动作触发色差，以及成片机械验收与视觉审查接触表生成。不用于从零生成 AI 视频、3D 编舞制作、剧本分镜策划或 React 编程动画；开发维护 cadence-post 仓库源码时不触发视频生产。"
---

# cadence-post — Agent-Native 视频后期薄入口

> **双平台统一入口**：`bin/cadence-post`（macOS/Linux） / `bin/cadence-post.cmd`（Windows，零跨仓 `PYTHONPATH` 耦合，优先走 RTX `h264_nvenc` 硬编，全命令支持 `--json`）。
> **唯一职责与禁区**：2D 后期剪辑与声画收尾大师——吃 `.mp4 + .wav + 可选 --beats-json`，专攻去 AI 塑料感、卡点炫技、无损配乐与短视频收尾（`outro` / `--outro reverb_freeze|speed_ramp_freeze|seamless_loop`）；**绝不碰 `.vmd`/`.pmx` 3D 资产与主仓数据库**。

## 1. 意图路由表（先查表，严禁手搓临时 FFmpeg 脚本）

| 用户自然语言意图 | 直接调用的子命令（统一附加 `--json`） |
| :--- | :--- |
| 找下载夹最新几条片 / 问尾号 507 规格 | `scan "<目录>" --kind video --latest 5 --json` |
| 多条抽卡片打分选最好 + 并排/上下对比 | `triage "<目录或2~4条>" --latest 3 -o "<out.mp4>" --json` |
| 给 AI 片配原曲 + GPU 去塑料味一条龙 | `finish <路径或尾号> -a <bgm> --dir "<目录>" -o "<out.mp4>" --json` |
| 仅无损换音轨（画面 `-c:v copy`） | `dub <视频> -a <bgm> --dir "<目录>" -o "<out.mp4>" --json` |
| 单文件/文件夹批量去塑料味（图自动跳光流） | `postfx <文件或目录> -o "<输出>" --preset sweetspot --json` |
| 同曲多机位强拍卡点交替混剪（15s 无黑尾） | `mix <cam1> <cam2> --audio <bgm> --mode hard\|hblur -o "<out.mp4>" --json` |
| 短视频无缝延展（如 11s→20s，可加 `--tiktok` 炫技） | `extend <视频> --duration 20 -a <bgm> [--tiktok] -o "<out.mp4>" --json` |
| AI 成片 1080p 电影调色 + 去重帧正放倒放无限循环 | `pingpong <视频> -a <bgm> --preset golden_sunset\|birch_autumn\|neutral_film -o "<out.mp4>" --json` |
| 加胶片微晃 / TikTok 曲线变速残影频谱炫技 | `stylize <视频> --preset film_weave\|tiktok_master -o "<out.mp4>" --json` |
| 追问「给刚才胜出那条配歌 / 降一半噪点」 | 省略输入路径直接加 `--last`（如 `finish --last --grain 0.008 -o "<out.mp4>" --json`） |

## 2. Fatal Veto 一票否决红线（违者必须拦截并改用替代）

| 严禁反模式（Fatal Veto） | 标准安全替代（内置契约已锁死） |
| :--- | :--- |
| 现场手搓临时 `ffmpeg` 滤镜脚本 | 一律调 `cadence-post.cmd` + `--json`，遇错读 `fix_hint` 自愈 |
| 运动主体多机位用 `dissolve` 叠化（必出鬼影） | 强制用 `--mode hard`（主推）或 `--mode hblur`（4 帧甩镜） |
| 音频重音用 `alimiter`（0.49s 前视导致错位） | 引擎已锁定 `bass + acompressor`，源码级封杀 `alimiter` |
| 片尾加画面 `fade=t=out`（造成黑屏死尾） | 仅留片头柔和淡入与音频短淡出，末帧必过 `tail_yavg` 检查 |
| 默认用高噪点 `grain=0.032` 或二次叠噪 | 默认锁定盲测定稿 `0.016`；重调参数用 `--last` 自动回溯干净原片 |

## 3. 验收三权分立（交片前必过前两关，第三关交还人类）

1. **机器契约关**：核对 JSON 中 `ok == true` 与 `verify.ok == true`（偶数宽高、精确帧数、末帧非黑 `tail_yavg`、1kHz 音轨互相关 `> 0.95`）；
2. **视觉自检关**：必须用图像读取工具打开 `detail.contact_sheet` 指向的 PNG 审查图，亲眼确认无黑尾、无切点双影鬼影、无切头、无角标贴反；
3. **人类审美关**：技术验收与接触表自检均不替代最终观感——交付时简洁汇报成片路径、关键指标与视觉自检结论，审美定稿权交由用户拍板。

> 详细踩坑清单、RTX 3060 Ti `h264_nvenc`/WebGL2 调优与 `--last` 会话记忆规则，按需查阅 [reference/PITFALLS.md](reference/PITFALLS.md)。
