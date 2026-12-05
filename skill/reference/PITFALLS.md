# cadence-post 进阶参考与踩坑排障手册（按需加载）

本手册沉淀自真实 AIGC 舞蹈短视频工业化实战，仅在异常排查、参数精调或硬件环境调优时按需查阅。

---

## 一、RTX 3060 Ti 硬件加速与环境变量开关

| 环境变量 | 可选值 / 示例 | 作用 |
| :--- | :--- | :--- |
| `CADENCE_POST_ENCODER` | `auto`（默认）/ `h264_nvenc` / `libx264` | 控制 H.264 编码器；`auto` 首次自动执行 256×256 黑帧探针，支持 NVENC 时走 `-preset p4 -tune hq -rc constqp -qp <crf>`，失败自动无感回退 `libx264` |
| `CADENCE_POST_CHROME` | `C:\...\chrome.exe` | 覆盖自动探测的 Headless Chrome/Edge 路径（WebGL2 GPU 后期用） |
| `CADENCE_POST_DIRS` | `F:\浏览器下载;D:\renders` | 分号分隔的默认模糊搜索目录，免每次重复传 `--dir` |
| `CADENCE_POST_STATE_FILE` | `D:\tmp\session.json` | 覆盖 `--last` 会话记忆落盘路径（默认 `%LOCALAPPDATA%\cadence-post\last_session.json`） |

> **并发提醒**：GeForce 消费级显卡存在 NVENC 并发会话数与 8GB 显存上限，多任务并发建议控制在 `<= 3` 路以内。

---

## 二、`--last` 上一轮会话记忆智能回溯规则

可通过 `cadence-post.cmd session --json` 随时查看当前磁盘记忆（`last_command` / `last_source` / `last_output` / `last_audio` / `last_contact_sheet`）。

| 上一轮命令 | 本轮追加 `--last` 的命令 | 默认选取目标 | 设计意图（防踩坑） |
| :--- | :--- | :--- | :--- |
| `triage` | `finish --last` / `postfx --last` / `dub --last` | `last_source`（自动锁定 `recommended_winner` 胜出原片） | 防止误把“多路拼接对比片”拿去配歌或加颗粒 |
| `finish` / `postfx` | `finish --last --grain 0.008` | `last_source`（干净原片）+ 自动沿用 `last_audio` | 防止在已加颗粒的成片上**二次叠加颗粒与暗角** |
| 任意出片命令 | `stylize --last` / `verify --last` / `sheet --last` | `last_output`（刚产出的成片） | 自然接力做后续风格化、验收或补看接触表 |

- 如需打破默认路由，可显式追加 `--use-last-output`（强制取上次产出成片）或 `--use-last-source`（强制取上次原片）。

---

## 三、六大实战踩坑与自愈速查表

1. **颗粒强度甜点档**：`0.032` 偏噪、`0.008` 偏干净，肉眼盲测定稿 `sweetspot = 0.016`（`seed=42`）。静态图自动跳过 `motion_blur` 光流阶段并无损直出 PNG。
2. **多机位 `xfade` 少帧变 13.4s**：`xfade` 是重叠而非拼接，引擎已按 24fps 整数帧恒等反推起止帧，保证 15.0s 恒等 360 帧。
3. **AI 视频非整数帧率变 48fps / 奇数宽拒编**：`compare` 对所有输入强制执行 `setpts=PTS-STARTPTS,fps=24,trim=end_frame=...,setpts=N/(24*TB)` 且所有宽高经 `even_dim()` 对齐偶数。
4. **音轨切碎与 0.49s 错位**：混剪严禁段间 `acrossfade`，强制先 `-an` 剪静音画面再一次贴完整原曲；重音母带严禁 `alimiter`，锁定 `bass + acompressor`。
5. **WebGL2 驱动端口冲突**：动态分配 `127.0.0.1:0` 与空闲 CDP 端口 + 独立 `%TEMP%` Chrome Profile，彻底消灭固定端口 `9444/9555` 死锁。
6. **Windows FFmpeg I/O 雷区**：滤镜路径一律经 `ff_escape_filter_path()` 转义盘符冒号 `:`；PCM/灰度帧校验一律落 `%TEMP%` 临时文件后 `np.fromfile` 读取，严禁走 `stdout` `-` 管道。

---

## 四、曲风驱动的策略模型路由（先判曲风，再选武器）

并非所有视频都适合套重卡点炫技——不同曲风暗藏不同的后期策略模型：

| 曲风 / 舞蹈类型 | 推荐策略模型与命令 | 避坑红线 |
| :--- | :--- | :--- |
| **K-Pop / 欧美 Pop / EDM 强律动舞曲**（四拍底鼓清晰、Hook 重复度高） | `extend --duration 20 --tiktok`（四段无缝延展 + 曲线变速/残影/频谱 HUD）或 `mix --mode hard\|hblur` | 仍禁运动主体 `dissolve` 与片尾黑屏 |
| **国风 / 汉服 / 抒情慢舞 / 电影感人像**（重衣袂流线与情绪呼吸感） | `finish --preset sweetspot`（WebGL2 `0.016` 真实感）+ 可选轻度 `stylize --preset film_weave` | 严禁强闪白、高频震屏与生硬 Boomerang 倒放破坏意境 |
| **多抽卡候选选片（不限曲风）** | 先 `triage` 打分 + 并排对比定冠军，再按上述曲风接 `finish --last` / `extend --last` | 切忌直接对对比拼接片或已加噪成片二次叠噪 |

---

## 五、常见 JSON 异常自愈指引

当 `--json` 返回 `{"ok": false, "error_type": ..., "fix_hint": ...}` 时：
- `FileNotFoundError`：先跑 `scan "<目录>" --json` 拿精确 `short_id`，再带 `--dir "<目录>"` 重试；
- `ValueError`（含 `dissolve`）：改用 `--mode hard` 或 `--mode hblur`；
- `RuntimeError`（含 `webgl2_gpu`）：回退 `--backend numpy_cpu` 或检查 `CADENCE_POST_CHROME`。

---

## 六、舞蹈卡点重剪（Beat-Sync Re-Cut）避坑红线（实战复盘沉淀）

基于真实 53s 舞蹈重剪实验（数学误差虽压至 `9.9ms` 但人类审美判定不过关）沉淀的 5 条铁律，详见 `docs/复盘与演进_舞蹈卡点重剪实战经验与案例学习框架.md`：

1. **严禁拿“熟肉成片”二次重剪**：已烧录旧闪白、残影或频谱 HUD 的成品视频一旦二次裁切缩放/变速，必然产生“全景有频谱、近景频谱消失”的穿帮跳变与特效互殴；重剪必须回溯干净母片（Clean Master / 原生渲染流）。
2. **严禁单机位同轴 2D 硬切冒充多机位**：纯靠 2D 平面裁切 `1.0x → 1.18x → 1.32x` 硬切违反电影 30° 法则，缺乏 3D 视差，体感极像突兀跳切（Jump-Cut）；优先走真多机位渲染流，单机位只允许带运动动机的平滑急推或短促甩镜。
3. **切点必须由“节拍 × 动作发力眼”联合驱动**：机械按固定 2 小节（8 拍）切刀会生生截断手臂挥甩或转身惯性；切镜前必须验证切点帧存在动作发力或定格动机。
4. **严禁在 30fps 素材上做长窗正弦软慢放**：铺满整个小节（`~1.85s`）的慢放曲线会让舞步发软、产生涂抹感；曲线变速应坚持“平时 1.0x 保律动，仅在重拍前 `6~10` 帧短促顿点 + `3~5` 帧脉冲甩出”。
5. **先诊断非整拍前摇再谈特效**：源片开头哪怕 `1s` 的黑场废前摇也会造成全片恒定拖拍（`-172ms`），先斩前摇对齐 8-Count 曲式宏观能量，再按优秀人类参考案例逐步迭代剪辑手感。
