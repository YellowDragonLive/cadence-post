"""cadence-post CLI 参数解析器构建模块（从 cli.py 拆出以保持每文件 < 500 行卫士上限）。"""

from __future__ import annotations

import argparse

from cadence_post._cli_io import add_agent_flags, parse_size


class _JsonAwareParser(argparse.ArgumentParser):
    """在检测到 --json 时将参数错误转为异常，由上层输出合法 JSON 错误信封。"""

    def error(self, message: str) -> None:
        raise argparse.ArgumentError(None, message)


def build_parser() -> argparse.ArgumentParser:
    parser = _JsonAwareParser(
        prog="cadence-post",
        description="cadence-post v0.2.0: Agent-Native GPU 真实感后期、无损配乐、短视频自然收尾与强拍混剪引擎",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    # 1. scan
    p_scan = sub.add_parser("scan", help="按修改时间倒序扫描目录，返回短尾号与媒体规格")
    p_scan.add_argument("directory", help="待扫描目录路径")
    p_scan.add_argument("--kind", choices=["video", "audio", "image", "all"], default="video")
    p_scan.add_argument("--latest", type=int, default=10, help="最多返回最新 N 条 (默认 10)")
    p_scan.add_argument("--query", default=None, help="文件名模糊子串过滤")
    p_scan.add_argument("--no-probe", action="store_true", help="仅列基础文件信息，跳过 ffprobe")
    add_agent_flags(p_scan, with_dir=False, with_sheet=False)

    # 2. finish
    p_fin = sub.add_parser("finish", help="一步完片连招：模糊定位 + WebGL2 后期 + 零中间视频配乐 + 接触表")
    p_fin.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_fin.add_argument("-a", "--audio", default=None, help="可选新配乐路径或短尾号")
    p_fin.add_argument("-o", "--out", default=None, help="输出成片路径")
    p_fin.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_fin.add_argument("--fade-in", type=float, default=0.0, help="音频淡入秒数")
    p_fin.add_argument("--fade-out", type=float, default=0.30, help="音频淡出秒数")
    p_fin.add_argument("--preset", choices=["sweetspot", "clean", "vintage"], default="sweetspot")
    p_fin.add_argument("--backend", choices=["auto", "webgl2_gpu", "numpy_cpu"], default="auto")
    p_fin.add_argument("--grain", type=float, default=None, help="覆盖胶片颗粒强度 (默认 0.016)")
    p_fin.add_argument("--no-mb", action="store_true", help="禁用运动模糊阶段")
    p_fin.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_fin, with_dir=True, with_sheet=True, with_last=True)

    # 3. triage
    p_tri = sub.add_parser("triage", help="抽卡候选巡检：自动打分排序、同播对比与接触表")
    p_tri.add_argument("inputs", nargs="+", help="目录路径或 2~4 条视频路径/短尾号")
    p_tri.add_argument("-o", "--out", default=None, help="输出对比视频路径")
    p_tri.add_argument("--latest", type=int, default=3, help="目录模式下自动取最新 N 条 (默认 3)")
    p_tri.add_argument("-a", "--audio", default=None, help="共享配乐路径或短尾号")
    p_tri.add_argument("--layout", choices=["hstack", "vstack", "grid"], default="hstack")
    p_tri.add_argument("--no-badge", action="store_true", help="关闭角标实拍感评分")
    add_agent_flags(p_tri, with_dir=True, with_sheet=True)

    # 4. sheet
    p_sh = sub.add_parser("sheet", help="独立为任意视频或图片生成轻量视觉审查接触表 PNG")
    p_sh.add_argument("target", nargs="?", default=None, help="目标视频/图片路径或短尾号（配合 --last 可省略）")
    p_sh.add_argument("-o", "--out", default=None, help="输出 PNG 路径")
    p_sh.add_argument("--before", default=None, help="Before 对比原片路径或短尾号")
    p_sh.add_argument("--cut-frames", nargs="+", type=int, default=None, help="切点中心帧号列表")
    add_agent_flags(p_sh, with_dir=True, with_sheet=False, with_last=True)

    # 5. dub
    p_dub = sub.add_parser("dub", help="画面 -c:v copy 零损配乐")
    p_dub.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_dub.add_argument("audio", nargs="?", default=None, help="音频或含音轨视频路径/短尾号（亦可走 -a）")
    p_dub.add_argument("-a", "--audio-file", dest="audio_opt", default=None, help="可选配乐路径（配合 --last 推荐）")
    p_dub.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_dub.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_dub.add_argument("--fade-in", type=float, default=0.0, help="音频淡入秒数")
    p_dub.add_argument("--fade-out", type=float, default=0.30, help="音频淡出秒数")
    p_dub.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_dub, with_dir=True, with_sheet=True, with_last=True)

    # 6. postfx
    p_fx = sub.add_parser("postfx", help="WebGL2 GPU/CPU 真实感后期三件套（单文件/批量目录）")
    p_fx.add_argument("target", nargs="?", default=None, help="输入视频、静态图、短尾号或目录（配合 --last 可省略）")
    p_fx.add_argument("-o", "--out", default=None, help="输出文件或目录路径")
    p_fx.add_argument("--preset", choices=["sweetspot", "clean", "vintage"], default="sweetspot")
    p_fx.add_argument("--backend", choices=["auto", "webgl2_gpu", "numpy_cpu"], default="auto")
    p_fx.add_argument("--grain", type=float, default=None, help="覆盖胶片颗粒强度 (默认 0.016)")
    p_fx.add_argument("--no-mb", action="store_true", help="禁用运动模糊阶段")
    p_fx.add_argument("--ext", nargs="+", default=None, help="批量模式下过滤扩展名（如 .mp4 .png）")
    p_fx.add_argument("--recursive", action="store_true", help="批量模式下递归子目录")
    p_fx.add_argument("--dry-run", action="store_true", help="批量模式下仅预览扫描结果")
    p_fx.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_fx, with_dir=True, with_sheet=True, with_last=True)

    # 7. compare
    p_cmp = sub.add_parser("compare", help="2~4 路异构视频防坑同播对比与选片排序")
    p_cmp.add_argument("videos", nargs="+", help="2~4 路待对比视频路径或短尾号")
    p_cmp.add_argument("-o", "--out", required=True, help="输出对比视频路径")
    p_cmp.add_argument("--layout", choices=["hstack", "vstack", "grid"], default="hstack")
    p_cmp.add_argument("--fps", type=int, default=24, help="统一对齐帧率 (默认 24)")
    p_cmp.add_argument("--duration", type=float, default=None, help="截断时长（秒）")
    p_cmp.add_argument("--fit", choices=["contain", "cover"], default="contain")
    p_cmp.add_argument("--size", type=parse_size, default=None, help="单格尺寸 WxH")
    p_cmp.add_argument("--labels", nargs="+", default=None, help="各路自定义角标文字")
    p_cmp.add_argument("--no-labels", action="store_true", help="关闭左上角角标")
    p_cmp.add_argument("--badge", action="store_true", help="在角标附带实拍感评分")
    p_cmp.add_argument("--audio", default=None, help="共享配乐文件路径或短尾号")
    add_agent_flags(p_cmp, with_dir=True, with_sheet=True)

    # 8. mix
    p_mix = sub.add_parser("mix", help="同曲多机位强拍混剪（24fps 整数帧恒等推导）")
    p_mix.add_argument("videos", nargs="+", help="2 路或多路机位视频路径或短尾号")
    p_mix.add_argument("-o", "--out", required=True, help="输出混剪视频路径")
    p_mix.add_argument("--audio", default=None, help="配乐音频源（默认取第 1 路音轨）")
    p_mix.add_argument("--duration", type=float, default=15.0, help="目标时长（秒，默认 15.0）")
    p_mix.add_argument("--fps", type=int, default=24, help="输出帧率（默认 24）")
    p_mix.add_argument("--size", type=parse_size, default=(720, 1280), help="目标分辨率 WxH")
    p_mix.add_argument("--mode", choices=["hard", "hblur", "dissolve"], default="hard")
    p_mix.add_argument("--trans-frames", type=int, default=4, help="转场重叠帧数 (默认 4)")
    p_mix.add_argument("--every-n-beats", type=int, default=4, help="每隔几拍切镜 (默认 4)")
    p_mix.add_argument("--cut-frames", nargs="+", type=int, default=None, help="显式切点帧列表")
    p_mix.add_argument("--allow-motion-dissolve", action="store_true", help="显式放行 dissolve")
    add_agent_flags(p_mix, with_dir=True, with_sheet=True)

    # 9. stylize
    p_st = sub.add_parser("stylize", help="Film Weave 胶片微晃、动作色差或 TikTok 炫技大师")
    p_st.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_st.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_st.add_argument("--preset", choices=["film_weave", "beat_punch", "action_trigger", "tiktok_master", "none"], default="film_weave")
    p_st.add_argument("-a", "--audio", default=None, help="节拍参考/配乐音频源")
    p_st.add_argument("--beats-json", default=None, help="可选：上游 cadence_beats.v1 拍点网格 JSON（免重复解码）")
    p_st.add_argument("--outro", choices=["none", "natural_tail", "live_reverb", "reverb_freeze", "speed_ramp_freeze", "seamless_loop"], default="none", help="可选：短视频自然收尾模式")
    p_st.add_argument("--freeze-sec", type=float, default=0.85, help="配合 --outro 的混响余尾时长（秒）")
    p_st.add_argument("--voice-end-sec", type=float, default=None, help="配合 --outro live_reverb 指定主唱尾字吐完秒数（之后平滑转入大厅混响）")
    p_st.add_argument("--clean", action="store_true", help="纯净电影感母带（关闭底部频谱/取景框/重影/变速，仅保留柔和呼吸律动与调色）")
    p_st.add_argument("--max-shift", type=int, default=None, help="最大色差像素 (<=5 @720p)")
    p_st.add_argument("--punch", action="store_true", help="启用上半身锚点冲击缩放")
    p_st.add_argument("--audio-accent", action="store_true", help="启用安全重音母带 (bass+acompressor)")
    p_st.add_argument("--triggers-json", default=None, help="外部动作触发窗口 JSON 文件路径")
    p_st.add_argument("--no-velocity", action="store_true", help="tiktok_master 下关闭曲线变速")
    p_st.add_argument("--no-ghost", action="store_true", help="tiktok_master 下关闭赛博残影分身")
    p_st.add_argument("--no-spectrum", action="store_true", help="tiktok_master 下关闭底部频谱条")
    p_st.add_argument("--no-frame-hud", action="store_true", help="tiktok_master 下关闭四角取景框")
    p_st.add_argument("--fade-out-black", action="store_true", help="显式开启片尾画面淡黑（默认关闭）")
    add_agent_flags(p_st, with_dir=True, with_sheet=True, with_last=True)

    # 9b. extend
    p_ext = sub.add_parser("extend", help="短视频四段式无缝循环延展（如 11s->20s，可 --tiktok 炫技）")
    p_ext.add_argument("video", nargs="?", default=None, help="输入短视频路径或短尾号（配合 --last 可省略）")
    p_ext.add_argument("-o", "--out", required=True, help="输出延展视频路径")
    p_ext.add_argument("--duration", type=float, default=20.0, help="目标时长秒数 (默认 20.0)")
    p_ext.add_argument("--fps", type=int, default=24, help="输出帧率 (默认 24)")
    p_ext.add_argument("-a", "--audio", default=None, help="可选配乐或参考视频（自动抽音轨）")
    p_ext.add_argument("--beats-json", default=None, help="可选：上游 cadence_beats.v1 拍点网格 JSON")
    p_ext.add_argument("--outro", choices=["none", "reverb_freeze", "speed_ramp_freeze", "seamless_loop"], default="none", help="可选：延展后串联短视频自然收尾模式")
    p_ext.add_argument("--freeze-sec", type=float, default=0.85, help="配合 --outro reverb_freeze 的定格混响时长（秒）")
    p_ext.add_argument("--audio-start", type=float, default=0.0, help="音频起始偏移秒数")
    p_ext.add_argument("--fade-out", type=float, default=0.40, help="音频结尾淡出秒数")
    p_ext.add_argument("--no-mirror", action="store_true", help="关闭第 3 段镜像近景变奏")
    p_ext.add_argument("--tiktok", action="store_true", help="延展后一步直出 tiktok_master 炫技版")
    p_ext.add_argument("--no-velocity", action="store_true", help="配合 --tiktok 关闭曲线变速")
    p_ext.add_argument("--no-ghost", action="store_true", help="配合 --tiktok 关闭赛博残影分身")
    p_ext.add_argument("--no-spectrum", action="store_true", help="配合 --tiktok 关闭底部频谱条")
    p_ext.add_argument("--no-frame-hud", action="store_true", help="配合 --tiktok 关闭四角取景框")
    p_ext.add_argument("--fade-out-black", action="store_true", help="显式开启片尾画面淡黑")
    add_agent_flags(p_ext, with_dir=True, with_sheet=True, with_last=True)

    # 9c. outro
    p_out = sub.add_parser("outro", help="多平台与短视频自然收尾（B 站长片渐隐/大厅混响 / 抖音瞬卡/循环 / 定格余韵）")
    p_out.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_out.add_argument("-o", "--out", required=True, help="输出视频路径")
    p_out.add_argument(
        "--mode",
        choices=[
            "live_reverb",
            "reverb_freeze",
            "speed_ramp_freeze",
            "seamless_loop",
            "douyin_snap",
            "musical_log_fade",
            "stage_reverb_throw",
        ],
        default="live_reverb",
        help="收尾招式（默认 live_reverb）",
    )
    p_out.add_argument(
        "--profile",
        choices=["auto", "douyin_loop", "douyin_snap", "bilibili_stage", "ai_ref"],
        default=None,
        help="多平台听觉收尾路由档位（传入时自动覆盖 --mode 与 --curtain-sec）",
    )
    p_out.add_argument(
        "--stage-audio",
        choices=["log_fade", "reverb_throw"],
        default="log_fade",
        help="bilibili_stage 下的听觉尾声风格（log_fade 渐隐 / reverb_throw 剧场混响）",
    )
    p_out.add_argument("--curtain-sec", type=float, default=4.0, help="B 站舞台收尾尾声窗长（秒，默认 4.0）")
    p_out.add_argument("-a", "--audio", default=None, help="可选外部参考/伴奏音频")
    p_out.add_argument("--beats-json", default=None, help="可选：上游 cadence_beats.v1 拍点网格 JSON")
    p_out.add_argument("--freeze-sec", type=float, default=0.85, help="定格混响余尾时长（秒，默认 0.85）")
    p_out.add_argument("--voice-end-sec", type=float, default=None, help="配合 live_reverb / stage_reverb_throw 的主唱结束秒数")
    p_out.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_out, with_dir=True, with_sheet=True, with_last=True)

    # 9d. pingpong
    p_pp = sub.add_parser("pingpong", help="1080p 电影调色超分与去重单帧正放/倒放（Ping-Pong）零缝无限循环")
    p_pp.add_argument("video", nargs="?", default=None, help="输入视频路径或短尾号（配合 --last 可省略）")
    p_pp.add_argument("-o", "--out", required=True, help="输出正放倒放无限循环成片路径")
    p_pp.add_argument("-a", "--audio", default=None, help="可选无缝循环副歌音频路径或短尾号")
    p_pp.add_argument("--single-out", default=None, help="可选：同步导出单圈 1080p 精修母片路径")
    p_pp.add_argument("--loop-sec", type=float, default=None, help="单圈目标时长秒数（默认自动对齐音频或原片）")
    p_pp.add_argument(
        "--preset",
        choices=["golden_sunset", "birch_autumn", "neutral_film", "none"],
        default="golden_sunset",
        help="电影调色预设（默认 golden_sunset）",
    )
    p_pp.add_argument("--size", type=parse_size, default=(1080, 1920), help="目标分辨率 WxH（默认 1080x1920）")
    p_pp.add_argument("--fps", type=int, default=30, help="目标输出帧率（默认 30）")
    p_pp.add_argument("--crf", type=int, default=16, help="H.264 画质 CRF/QP（默认 16）")
    p_pp.add_argument("--encoder", choices=["auto", "h264_nvenc", "libx264"], default="auto", help="视频编码器")
    p_pp.add_argument("--no-verify", action="store_true", help="跳过出片验证")
    add_agent_flags(p_pp, with_dir=True, with_sheet=True, with_last=True)

    # 10. score
    p_sc = sub.add_parser("score", help="计算视频实拍感评分并排序选片")
    p_sc.add_argument("videos", nargs="*", help="1 个或多个待评估视频路径/短尾号（配合 --last 可省略）")
    add_agent_flags(p_sc, with_dir=True, with_sheet=False, with_last=True)

    # 11. verify
    p_vf = sub.add_parser("verify", help="机械验收成片（末帧非黑、帧数/时长与音轨相关性）")
    p_vf.add_argument("output", nargs="?", default=None, help="待验收成片路径或短尾号（配合 --last 可省略）")
    p_vf.add_argument("--ref-audio", default=None, help="参考音频路径或短尾号")
    p_vf.add_argument("--expected-duration", type=float, default=None)
    p_vf.add_argument("--expected-frames", type=int, default=None)
    p_vf.add_argument("--no-tail-check", action="store_true")
    add_agent_flags(p_vf, with_dir=True, with_sheet=False, with_last=True)

    # 12. session
    p_ses = sub.add_parser("session", help="查看上一轮会话记忆（供 --last 追问与 Agent 恢复状态）")
    add_agent_flags(p_ses, with_dir=False, with_sheet=False)

    return parser
