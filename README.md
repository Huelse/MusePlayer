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
