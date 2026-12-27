# CI/CD 与构建

[简体中文](CICD.md) · [English](en/CICD.md)

## 一、环境要求

- **本地开发**：Python 3.11+（推荐 3.11），pip。
- **Docker 构建**：Docker 20.10+ 或兼容构建工具；镜像基于 `python:3.11-slim`，支持 `linux/amd64` 与 `linux/arm64`。
- **运行时依赖**：仅 PyYAML；开发/测试依赖见 `requirements-dev.txt`（pytest、pytest-cov）。

## 二、GitHub Actions 工作流

`.github/workflows/ci.yml` 在 push / PR 到 `master` 或 `main`、以及 `v*` 标签推送时触发：

1. **Pytest + Coverage**：Python 3.11 安装依赖，运行 `pytest -q --cov=app --cov-report=term-missing --cov-report=xml --cov-report=html`，上传 `coverage-report` Artifact 并写入 Step Summary。
2. **Build & Push Image**（测试通过后，非 PR）：使用 `setup-buildx-action` + `build-push-action` 构建并推送到 GHCR，启用 GHA 缓存与 OCI 标签元数据。
3. **Docker Hub（可选）**：在仓库 Settings → Secrets and variables → Actions 配置 `DOCKERHUB_USERNAME` 与 `DOCKERHUB_TOKEN` 后同步推送到 Docker Hub。

权限：`contents: read`、`packages: write`。`GITHUB_TOKEN` 由 Actions 自动提供。

### 构建版本规则

由 [scripts/version.sh](../scripts/version.sh) 计算，CI 在构建镜像时通过 `MOVIEVAULT_VERSION` 注入（页面右上角「退出登录」下方与 HTTP `Server` 头展示，同时写入 OCI `org.opencontainers.image.version` 标签）：

| 场景 | 应用版本 | 镜像标签 |
| --- | --- | --- |
| 当前 commit 打有 `v*` 版本标签 | 标签本身（忽略 `+` 及后续信息，例如 `v1.0.0`） | `v1.0.0` |
| 最近一个版本为 `v1.0.0`，其后新增 3 个 commit | `v1.0.0+3-<7位短SHA>` | `v1.0.0-3-<7位短SHA>` |
| 首次发布前（尚无任何 `v*` 标签） | `v0.0.0+<从最初到当前的总commit数>-<7位短SHA>` | `v0.0.0-<总commit数>-<7位短SHA>` |

Docker 镜像标签不允许 `+`，因此镜像标签将 `+` 替换为 `-`；应用版本、OCI 标签与界面显示仍保留 `+` 形式。版本标签打在某个 commit 上时，该 commit 对应的版本就是标签本身（忽略 `+` 及后续信息）。本地开发未注入版本时显示 `unreleased`。

### 镜像标签

| 标签 | 触发条件 |
| --- | --- |
| `latest` | 默认分支通过测试 |
| `master` / `main` | 对应分支推送 |
| `sha-<commit>` | 每次非 PR 构建 |
| `<version>` / `<major>.<minor>` | `v*` 语义化版本标签 |
| `<prev>-<x>-<short-sha>` 或 `<version>` | 按上述构建版本规则，每次非 PR 构建（Docker tag 将 `+` 替换为 `-`） |
| `<DOCKERHUB_USER>/movievault` | 配置 Docker Hub Secrets 时同步推送 |

## 三、发布流程

功能锁定后按以下步骤发布：

1. 本地运行完整测试与覆盖率检查；确认工作树干净。
2. 提交并推送到默认分支，等待 CI `Pytest + Coverage` 与 `Build & Push Image` 全部 success。
3. 从 GHCR 获取 `latest` 的 manifest digest；生产环境按 digest 拉取并固定版本，避免漂移。
4. 部署时如需经镜像加速站拉取，须校验拉取到的 digest 与 GHCR 官方一致，再打官方标签启动容器。
5. 检查容器健康状态、同步日志、页面版本显示与端到端访问；在 `v*` 标签发布后更新 [CHANGELOG.md](../CHANGELOG.md) 与 [CHANGELOG.en.md](../CHANGELOG.en.md)。首次发布（如 `v0.0.1`）只列 `### Added` 初始能力清单，不写相对上一版本的变更；后续版本才把 `[Unreleased]` 内容归入对应版本小节并记录相对上一版本的新增、变更与修复。

## 四、本机构建（备选）

预构建镜像是首选；仅在离线或二次开发时本机构建：

```bash
docker build -t movievault:latest .

# 指定平台（在 x86 上构建 ARM 镜像需 buildx）
docker buildx build --platform linux/arm64 -t movievault:arm64 --load .

# 用 compose 构建并启动
docker compose up -d --build

# 手动打标签推送
docker build --build-arg PIP_INDEX_URL=https://pypi.org/simple -t movievault:latest .
docker tag movievault:latest <你的仓库>/movievault:<version>
docker push <你的仓库>/movievault:<version>
```

Dockerfile 为两阶段构建：`builder` 将 PyYAML 安装到独立前缀，`runtime` 仅拷贝依赖与代码，并设置 `PYTHONUNBUFFERED=1`、`PYTHONDONTWRITEBYTECODE=1`、`TZ=Asia/Shanghai`、健康检查与 `EXPOSE 8080`。`PIP_INDEX_URL` 构建参数默认使用清华源，CI 中设为 `https://pypi.org/simple`。`.dockerignore` 排除配置、数据、测试与文档，减小构建上下文。

## 五、本地命令速查

```bash
python -m pip install -r requirements-dev.txt
pytest -q --cov=app --cov-report=term-missing
python -m app serve
python -m app sync
```
