# MusePlayer — fnOS 轻量级专业播放器

> 本文档是完整的实现规格说明，供 Agent 直接读取并按阶段实施。

- **应用英文名 / appname**：`MusePlayer`（fpk manifest 中的 appname）

---

## 1. 项目概述

为 fnOS（飞牛OS，基于 Debian 12 定制的 NAS 系统）开发一个 Web 应用，功能：

1. **任意媒体文件双击播放** `app/ui/config` 中 fileTypes 中注册支持
2. **支持直接查看详细编码参数** ffmpeg ffprobe 等系统内置功能
3. **支持专业音频波形与频谱**
4. **支持快捷切换同目录文件** 打开文件时默认通过飞牛API授权目录权限
5. **拥有精致、统一的视频和音乐播放界面**
6. **尽可能保留原始音视频质量** 但也支持720P、360P等低分辨率低网速要求的转码播放
7. 打包前`fnpack cert import -key ~/developer.key -crt ~/developer.crt`导入开发者证书（只需运行一次）
8. 最终打包为 fnOS 的 `.fpk` 应用包，通过应用中心分发

参考项目（架构范本）：`https://github.com/Huelse/HashFile`, `https://github.com/Huelse/Unbox`

飞牛OS官方文档索引[llms.txt](https://developer.fnnas.com/llms.txt)

方案技术[选型](https://chatgpt.com/share/6b239e52-07a0-83e8-ac05-e59078309d78)

## 2. 构建与运行

目标系统为 fnOS 1.2.0401 及以上。应用以普通包用户运行，使用系统 Python 3、FFmpeg 和 ffprobe。转码需要 FFmpeg 提供 libx264 与 AAC 编码器。前端随包内置 `@trimjs/web-app` 0.7.0 的 ESM 文件，无需 Node.js 或外部 CDN。

在仓库根目录执行以下命令。首次打包时若证书尚未就绪，按第 7 项导入。

```sh
python3 -B -m unittest discover -s tests -v
fnpack cert status
fnpack build
```

将生成的 `MusePlayer.fpk` 通过应用中心手动安装。测试使用模拟的飞牛网关，缺少 FFmpeg 或 ffprobe 时会跳过转码用例。

## 3. 使用与验收

- 通过飞牛文件管理器选择 MusePlayer 打开媒体，或在播放器内选择目录。首次打开会请求所在目录的个人授权。拒绝后不会列出或播放该目录内容。服务端按用户校验目录范围及文件读取权限，跳过符号链接和子目录。
- 点击播放列表切换文件，或用上一首、下一首按钮。浏览器拦截自动播放时，点击播放或按空格。点击信息按钮查看容器、音视频轨道、字幕和标签。
- 浏览器本地记住播放列表的展开状态、音量、静音和手动选择的播放质量。视频和音频分别记忆，不存储文件路径。首次播放按 HTTP Range 直传原文件。浏览器报告解码失败时尝试转成 H.264/AAC 或纯音频 AAC。720P 和 360P 限制视频高度，不放大小视频。转码拖动进度时从目标时间重新启动 FFmpeg，无需写入临时媒体文件。
- 空格切换播放和暂停，↑ / ↓ 调节音量（每次 5%），← / → 调节进度（每次 5 秒）。Esc 优先关闭参数弹窗或退出全屏，正常窗口中关闭飞牛播放器。
- 顶部显示当前文件名。播放视频时默认收起音频分析区，播放音乐时默认展开。点击音量旁的波形按钮可切换显示。波形和频谱分析浏览器实际播放的音频。频谱采用 8192 点 FFT、对数频率轴，右上方显示主峰频率和电平。浏览器限制 Web Audio 时需先与页面交互。
- 真机验收建议使用两个权限不同的账号，检查首次双击、拒绝授权、再次打开、同目录切换、无权限文件过滤和停止应用后的进程清理。启动日志位于 `TRIM_PKGVAR/app.log`。
