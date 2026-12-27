# MovieVault · 私人电影库

[简体中文](README.md) · [English](README.en.md)

[![CI & Docker Image](https://github.com/withwind8/movievault/actions/workflows/ci.yml/badge.svg)](https://github.com/withwind8/movievault/actions/workflows/ci.yml)
[![GHCR](https://img.shields.io/badge/ghcr.io-withwind8%2Fmovievault-blue?logo=docker)](https://github.com/withwind8/movievault/pkgs/container/movievault)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue?logo=python)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

轻量自托管电影库：扫描本地影片、同步豆瓣「已看」记录与豆瓣评分，生成可筛选、可在线播放的电影网页，本地托管海报并增量更新。仅依赖 PyYAML，其余全部基于 Python 标准库；服务端不安装 ffmpeg、不做转码。

---

## 功能概览

- **本地扫描**：多目录、可配置扩展名与排除目录，自动解析中英片名与年份。
- **豆瓣同步**：已看记录（我的评分、日期、短评）、评分刷新、海报本地化、严格片名+年份校验防错配。
- **手动补录**：`id_overrides` / `manual_entries` / `poster_overrides` 覆盖错配、豆瓣未收录影片与无封面影片。
- **多维浏览**：评分、年代、国家/地区、语言、类型、观看状态、片源、文件夹多选筛选；关键词搜索；排序与筛选状态本地保存。
- **双内核播放**：默认 HTML5 原生 `<video>`；可选内置解码内核（自托管 movi-player，WASM + WebCodecs）解 MKV/多音轨/AC3/DTS，支持 HTTP Range 拖动、续播、外置与内嵌字幕、音量与窗口记忆。
- **访问保护**：可选整站登录（HMAC 签名 HttpOnly Cookie、IP 失败限速）、媒体路径安全校验、CSP 与安全响应头。
- **增量调度**：定时同步、手动同步 API、文件变化通知钩子；无变化时几乎零网络请求。
- **传输优化**：gzip、ETag/304、版本化海报 immutable 缓存、按可视区域加载海报。

> 当前发布版本为 `0.0.1`；详见 [更新日志](CHANGELOG.md) 与 [已知问题](docs/KNOWN_ISSUES.md)。

## 最简部署

准备一个目录存放 `config.yaml` 与数据卷，设置豆瓣数字 UID、宿主机影片目录和访问密码：

```bash
mkdir -p /opt/movievault/data && cd /opt/movievault
curl -fsSLO https://raw.githubusercontent.com/withwind8/movievault/master/config.example.yaml
mv config.example.yaml config.yaml
# 编辑 config.yaml：douban.user_id、auth.password；library.paths 保持 /movies

docker run -d --name movievault --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/data" \
  -v "/srv/movies:/movies:ro" \
  ghcr.io/withwind8/movievault:latest
```

打开 `http://<主机IP>:8080`，输入 `auth.password` 登录。使用 Docker Compose 可直接基于仓库的 `docker-compose.yml` 启动。其他方式（Python 直接运行、NAS 容器管理器、HTTPS 反代、升级与备份）见 [部署指南](docs/DEPLOY.md)。

## 基本使用

| 操作 | 方式 |
| --- | --- |
| 浏览与筛选 | 卡片显示已看/本地标记、我的星级与日期；工具栏按多维条件筛选、搜索与排序 |
| 在线播放 | 点击卡片「▶ 播放」；标题栏可临时切换「原生 / 内置解码」，不记忆内核偏好；可下载原文件兜底 |
| 字幕 | 自动发现同目录同主体名的 `.srt` / `.ass` / `.vtt`，服务端转为 WebVTT，播放器内切换 |
| 立即同步 | 页面右上角「↻ 同步」，或调用 `POST /api/sync`（`X-Api-Token` 或登录会话） |
| 命令行 | `python -m app serve`（默认）、`sync`、`check`、`render`、`init-config`，均支持 `--config PATH` |

完整操作与 API 列表见 [使用手册](docs/USER_GUIDE.md)，全部配置项见 [配置参考](docs/CONFIG.md)。

## 已知问题（摘要）

- 原生播放器的解码能力取决于浏览器与操作系统：MP4/H.264+AAC 最稳，MKV/HEVC/AC3/DTS 常无声或无法播放。
- 内置解码播放器为**实验性功能**，在部分浏览器/影片组合下可能不稳定，默认不启用、不记忆偏好；失败时自动回退原生播放或下载。
- 外置 ASS 字幕由服务端转为 WebVTT，复杂特效会丢失；内置解码对 ASS 特效的支持有限。
- 豆瓣接口为非官方接口，可能变更或限流；部分受限条目需通过 `poster_overrides` 或手动条目补录。

完整清单与规避建议：[已知问题](docs/KNOWN_ISSUES.md) · [English](docs/en/KNOWN_ISSUES.md)。

## 文档

| 文档 | 中文 | English |
| --- | --- | --- |
| 部署指南 | [docs/DEPLOY.md](docs/DEPLOY.md) | [docs/en/DEPLOY.md](docs/en/DEPLOY.md) |
| 使用手册 | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | [docs/en/USER_GUIDE.md](docs/en/USER_GUIDE.md) |
| 配置参考 | [docs/CONFIG.md](docs/CONFIG.md) | [docs/en/CONFIG.md](docs/en/CONFIG.md) |
| 架构说明 | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | [docs/en/ARCHITECTURE.md](docs/en/ARCHITECTURE.md) |
| 测试说明 | [docs/TEST.md](docs/TEST.md) | [docs/en/TEST.md](docs/en/TEST.md) |
| CI/CD 与构建 | [docs/CICD.md](docs/CICD.md) | [docs/en/CICD.md](docs/en/CICD.md) |
| 安全说明 | [docs/SECURITY.md](docs/SECURITY.md) | [docs/en/SECURITY.md](docs/en/SECURITY.md) |
| 已知问题 | [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | [docs/en/KNOWN_ISSUES.md](docs/en/KNOWN_ISSUES.md) |
| 更新日志 | [CHANGELOG.md](CHANGELOG.md) | [CHANGELOG.en.md](CHANGELOG.en.md) |

## 许可

[MIT License](LICENSE)。影片元数据来自豆瓣，仅供个人整理与学习使用，请遵守相应服务条款。
