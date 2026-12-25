# MovieVault · 个人电影库服务

[![CI & Docker Image](https://github.com/withwind8/movievault/actions/workflows/ci.yml/badge.svg)](https://github.com/withwind8/movievault/actions/workflows/ci.yml)
[![Tests & Coverage](https://img.shields.io/badge/tests%20%26%20coverage-Actions-blue?logo=githubactions)](https://github.com/withwind8/movievault/actions/workflows/ci.yml)
[![GHCR](https://img.shields.io/badge/ghcr.io-withwind8%2Fmovievault-blue?logo=docker)](https://github.com/withwind8/movievault/pkgs/container/movievault)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

一个轻量的自托管服务：自动扫描本地影片文件、同步豆瓣观影记录，生成并托管一个**美观、可多维筛选**的电影网页，并按配置的节奏**增量更新**。

部署方式与平台无关：任意能运行 Docker 的机器（Linux 小主机、服务器、NAS 等）均可；也可直接用 Python 运行。

---

## 功能特性

- 📁 **本地影片扫描**：多目录、可配置扩展名与排除目录；自动解析文件名（中英片名 / 年份）。
- 🎬 **豆瓣观影记录**：按账号 UID 拉取「已看」电影，含我的评分、观看日期、短评。
- 🔖 **双标记**：每部片标记「已看 / 本地可看」，可组合筛选。
- ▶️ **双内核网页播放器**：卡片点击即播，默认 HTML5 `<video>` 原生播放；可一键切换「内置解码」内核（基于 [movi-player](https://github.com/MrUjjwalG/movi-player)，Apache-2.0），在浏览器端解 MKV 容器、切换多音轨、渲染内嵌字幕，服务端零转码。支持拖动进度 / HTTP Range、播放进度记忆、音量/静音记忆、播放器尺寸拖拽与全屏。
- 💬 **字幕支持**：自动发现影片同目录同名的 `.srt` / `.ass` / `.vtt`（含 `.zh`、`.en`、`.chs` 等语言后缀），服务端转为 WebVTT 并自动匹配浏览器编码；播放器内可切换字幕/关闭，偏好本地保存。
- 🔐 **访问登录**：在配置中设置预设访问密码后，整站（页面、API、海报、视频流、字幕）需登录才能访问；会话 Cookie 为 HttpOnly + SameSite=Lax，密码错误过多会按 IP 临时锁定。
- 🔍 **多维筛选**：评分、年代、国家、语言、类型、观看状态、片源、文件夹（含子目录）；选项带数量并按数量降序，并列分类支持多选；关键词搜索；筛选与排序状态本地保存。
- 🃏 **卡片信息清晰**：已看状态、我的星级、已看日期同行展示；滚动到底自动加载更多；排序可反复点击切换正/倒序，支持按本地文件时间排序。
- 📱 **移动端友好**：筛选面板可折叠；向下滚动自动隐藏工具栏，留出浏览面积。
- ⚙️ **高度可配置**：文件库路径、豆瓣账号、调度节奏、反爬参数、Web 端口、通知钩子全部可配；支持环境变量覆盖。
- 🔄 **增量更新**：本地增删、已看增删改、豆瓣评分变化都能检测；无变化时几乎零网络请求。
- 📝 **清晰的同步日志**：每轮同步输出一行摘要，说明本次更新了哪些影片/记录/评分/海报。
- 🛡️ **反爬治理**：UA 轮换、请求节奏、指数退避、熔断冷却、随机参数、失败不落盘。
- 🖼️ **海报本地化**：下载到数据卷，服务直接托管，规避豆瓣图片防盗链。
- 🔔 **可选文件变化通知**：提供 Webhook 端点，外部工具可在文件变动时主动触发同步（不依赖，定时扫描始终兜底）。
- 🧪 **充分测试**：覆盖配置、解析、匹配、存储、增量同步、渲染、API、日志、登录鉴权、媒体流/字幕转换、播放器前端交互；网络全部 mock。

---

## 快速开始

### 1. 本地运行（开发/试用）

```bash
cd movie-vault
python -m pip install -r requirements-dev.txt
cp config.example.yaml config.yaml
# 编辑 config.yaml：设置 library.paths、douban.user_id，并设置 auth.password（访问密码）

# 启动服务（Web + 定时调度）
python -m app serve
# 打开 http://localhost:8080 （会先进入登录页）
```

### 2. Docker 部署（首选：使用官方预构建镜像）

CI 在每次推送后自动运行测试并构建推送镜像，推荐直接使用，无需在本机构建：

```bash
# 首选镜像（GHCR，随每次提交自动更新）
IMAGE=ghcr.io/withwind8/movievault:latest

cp config.example.yaml config.yaml
cp .env.example .env
# 编辑 config.yaml（library.paths=/movies、douban.user_id、auth.password）与 .env（宿主机影片目录、数据目录）
docker pull "$IMAGE"
docker run -d --name movievault --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/data" \
  -v "/srv/movies:/movies:ro" \
  "$IMAGE"
# 打开 http://<主机IP>:8080
```

若偏好 Docker Compose，把 `docker-compose.yml` 中的 `build: .` 替换为 `image: ghcr.io/withwind8/movievault:latest`，再执行 `docker compose up -d`。若配置了 Docker Hub Secrets，镜像也会同步发布到 Docker Hub。

**备选：本机构建源码** — `docker compose up -d --build`，详见 [`docs/DEPLOY.md`](docs/DEPLOY.md)（文末附 NAS 容器管理器的可选说明）。

---

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `python -m app serve` | 启动 Web 服务 + 定时调度（Docker 默认） |
| `python -m app sync` | 立即执行一次增量同步 |
| `python -m app sync --force` | 强制全量刷新已看记录与评分 |
| `python -m app check` | 只检测本地文件增删（不联网、不改动） |
| `python -m app render` | 只用现有数据重建网页（零网络） |
| `python -m app init-config` | 生成 `config.yaml` 示例 |

所有命令都可用 `--config PATH` 指定配置文件，或用 `MOVIEVAULT_CONFIG` 环境变量。

---

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/login` | 登录页（启用访问密码时） |
| POST | `/api/login` | 校验访问密码并下发会话 Cookie；失败过多返回 429 + `Retry-After` |
| POST | `/api/logout` | 清除会话 Cookie |
| GET | `/` | 电影库网页（启用访问密码且未登录时重定向到登录页） |
| GET | `/posters/{sid}.webp` | 海报图片 |
| GET | `/media/{sid}` | 影片视频流（支持 `Range` 拖动与 `HEAD`；`?download=1` 作为附件下载） |
| GET | `/subtitles/{sid}/{n}.vtt` | 字幕（服务端从同目录 `.srt`/`.ass` 转 WebVTT） |
| GET | `/static/movi-player/0.4.1/*` | 内置解码播放器静态资源（JS / WASM，同源白名单下发） |
| GET | `/static/jassub/2.5.39/*` | 内嵌 ASS/SSA 字幕渲染所需资源（JASSUB / libass-wasm / 开源中文字体，按需加载） |
| GET | `/api/status` | 同步状态与统计 |
| GET | `/api/movies` | 电影数据 JSON |
| GET | `/api/health` | 健康检查（始终公开，用于容器健康检查） |
| POST | `/api/sync` | 手动触发同步，支持 `{"mode": "all\|local\|online\|posters"}` 与 `{"force": true}`；需 `X-Api-Token` 或已登录（页面右上角「↻ 同步」按钮即调用此接口） |
| POST | `/api/notify` | 文件变化通知钩子（需开启 notifier，凭 `X-Notify-Token` 免登录） |

> 未设置 `auth.password` 时服务保持公开访问（除 `POST /api/sync` 与可选的 `/api/notify`）；设置后除 `/login`、`/api/login`、`/api/health` 与通知钩子外均需登录。**如要暴露到公网，请先阅读 [`docs/DEPLOY.md`](docs/DEPLOY.md) 的「安全提示」**——建议设置访问密码并置于 HTTPS 反向代理之后，不要直接暴露 8080 端口。

**播放器说明**：每次打开影片默认「原生」，可在标题栏点「原生 / 内置解码」临时切换内核（**不记忆内核偏好**，切换时保留当前播放进度与续播位置）：

- **原生**：直接把影片流交给浏览器 `<video>`，最省电；能否解码取决于浏览器内置解码器（MP4/H.264、WebM 等通常可播；MKV/HEVC/AC3 等可能无声或无法播放）。外挂字幕仅识别与影片**同目录、同主体名**的文件（如 `电影.mp4` 对应 `电影.srt`、`电影.zh.srt`、`电影.en.ass`），不会读取子目录。
- **内置解码**：按需加载自托管的 [movi-player](https://github.com/MrUjjwalG/movi-player)（Apache-2.0，WASM + WebCodecs，对自托管脚本做了移除远程字体、优先 WebCodecs 音频解码、复用已知文件大小跳过 HEAD 探测、单条 open-ended Range 长连接流式拉取等补丁），缓冲窗口设为最小的 2MB 滑动窗口，支持 MKV / HEVC 10bit / 多音轨切换 / 内嵌与外置字幕（外置字幕以「外置 ·」标识）。浏览器原生支持的音频优先走 WebCodecs，AC3/EAC3/DTS 等由内置 WASM 解码。内嵌 ASS/SSA 在选中时按需加载 [JASSUB](https://github.com/ThaUnknown/jassub)（libass-wasm + OFL 开源思源黑体/宋体）渲染完整样式、颜色、位置与特效，其余字幕仍由播放器内置渲染。服务端仍**不安装 ffmpeg、不转码、不占额外 CPU 与磁盘**。需 Chrome / Edge 110+，并允许 `wasm-unsafe-eval` 与 blob Worker（服务已配置相应 CSP）。若加载失败或超时会自动回退原生播放器。

两种内核无法播放时均提供「下载」按钮作为兜底。

---

## 配置

配置从 `config.yaml` 加载，任意项可用环境变量覆盖：`MOVIEVAULT_` + 下划线大写路径，例如：

```bash
MOVIEVAULT_DOUBAN_USER_ID=YOUR_DOUBAN_UID
MOVIEVAULT_SERVER_PORT=8080
MOVIEVAULT_LIBRARY_PATHS=/movies,/mnt/films
MOVIEVAULT_AUTH_PASSWORD='一个足够长的随机密码'   # 启用访问登录
```

完整配置项与含义见 [`config.example.yaml`](config.example.yaml) 与 [`docs/CONFIG.md`](docs/CONFIG.md)。

---

## 架构与数据流

```
本地影片目录 ──扫描──┐
                     ├──> SQLite(元数据) ──渲染──> index.html ──> Web 服务
豆瓣 rexxar API ─同步─┘         │                                    │
                             海报下载 ──> /data/posters/ ────────────┘
定时调度 / 手动 API / 文件通知 ──> 触发增量同步
```

- **存储**：单个 SQLite 文件（`movies` / `local_files` / `watched` / `state` 四表），事务安全、去重可靠。
- **增量**：已看记录用「总数 + 顶部指纹」检测；本地用路径集合 diff；评分定期刷新。
- **解耦**：网络客户端、匹配、存储、渲染、调度、Web 各为独立模块，可单独测试与替换。

---

## 测试与 CI/CD

本地运行：

```bash
python -m pip install -r requirements-dev.txt
pytest -q --cov=app --cov-report=term-missing
```

测试结果与覆盖率以 [GitHub Actions 最新运行](https://github.com/withwind8/movievault/actions/workflows/ci.yml)为准（含 `coverage-report` Artifact 与 Step Summary），不在此处手工维护数字。

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) 在每次 push / PR 时自动执行 pytest + 覆盖率；`master`/`main` 分支和 `v*` 标签通过后自动用 Buildx 构建并推送镜像到 [GHCR](https://github.com/withwind8/movievault/pkgs/container/movievault)（标签含 `latest`、分支名、SHA、语义化版本）。若配置了 Secrets `DOCKERHUB_USERNAME` 与 `DOCKERHUB_TOKEN`，会同时推送到 Docker Hub。详见 [`docs/TEST.md`](docs/TEST.md) 与 [`docs/BUILD.md`](docs/BUILD.md)。

---

## 文档

- [构建说明](docs/BUILD.md)
- [测试说明](docs/TEST.md)
- [部署指南](docs/DEPLOY.md)
- [配置参考](docs/CONFIG.md)

---

## 许可

MIT License（见 [LICENSE](LICENSE)）。数据来自豆瓣，仅供个人整理与学习使用，请遵守豆瓣服务条款。
