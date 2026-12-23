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
- 🔍 **多维筛选**：评分、年代、国家、语言、类型、观看状态、片源、文件夹（含子目录）；选项带数量并按数量降序，并列分类支持多选；关键词搜索；筛选与排序状态本地保存。
- 🃏 **卡片信息清晰**：已看状态、我的星级、已看日期同行展示；滚动到底自动加载更多；排序可反复点击切换正/倒序，支持按本地文件时间排序。
- 📱 **移动端友好**：筛选面板可折叠；向下滚动自动隐藏工具栏，留出浏览面积。
- ⚙️ **高度可配置**：文件库路径、豆瓣账号、调度节奏、反爬参数、Web 端口、通知钩子全部可配；支持环境变量覆盖。
- 🔄 **增量更新**：本地增删、已看增删改、豆瓣评分变化都能检测；无变化时几乎零网络请求。
- 📝 **清晰的同步日志**：每轮同步输出一行摘要，说明本次更新了哪些影片/记录/评分/海报。
- 🛡️ **反爬治理**：UA 轮换、请求节奏、指数退避、熔断冷却、随机参数、失败不落盘。
- 🖼️ **海报本地化**：下载到数据卷，服务直接托管，规避豆瓣图片防盗链。
- 🔔 **可选文件变化通知**：提供 Webhook 端点，外部工具可在文件变动时主动触发同步（不依赖，定时扫描始终兜底）。
- 🧪 **充分测试**：覆盖配置、解析、匹配、存储、增量同步、渲染、API、日志；网络全部 mock。

---

## 快速开始

### 1. 本地运行（开发/试用）

```bash
cd movie-vault
python -m pip install -r requirements-dev.txt
cp config.example.yaml config.yaml
# 编辑 config.yaml：设置 library.paths、douban.user_id

# 启动服务（Web + 定时调度）
python -m app serve
# 打开 http://localhost:8080
```

### 2. Docker 部署（首选：使用官方预构建镜像）

CI 在每次推送后自动运行测试并构建推送镜像，推荐直接使用，无需在本机构建：

```bash
# 首选镜像（GHCR，随每次提交自动更新）
IMAGE=ghcr.io/withwind8/movievault:latest

cp config.example.yaml config.yaml
cp .env.example .env
# 编辑 config.yaml（library.paths=/movies、douban.user_id）与 .env（宿主机影片目录、数据目录）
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
| GET | `/` | 电影库网页 |
| GET | `/posters/{sid}.webp` | 海报图片 |
| GET | `/api/status` | 同步状态与统计 |
| GET | `/api/movies` | 电影数据 JSON |
| GET | `/api/health` | 健康检查 |
| POST | `/api/sync` | 手动触发同步（`{"force": true}` 可强制；需 `X-Api-Token`） |
| POST | `/api/notify` | 文件变化通知钩子（需开启 notifier） |

> 除 `POST /api/sync` 与可选的 `/api/notify` 外，其余端点为公开只读。**如要暴露到公网，请先阅读 [`docs/DEPLOY.md`](docs/DEPLOY.md) 的「安全提示」**——建议置于 HTTPS 反向代理与访问鉴权之后，不要直接暴露 8080 端口。

---

## 配置

配置从 `config.yaml` 加载，任意项可用环境变量覆盖：`MOVIEVAULT_` + 下划线大写路径，例如：

```bash
MOVIEVAULT_DOUBAN_USER_ID=YOUR_DOUBAN_UID
MOVIEVAULT_SERVER_PORT=8080
MOVIEVAULT_LIBRARY_PATHS=/movies,/mnt/films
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
