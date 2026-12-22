# 构建说明

## 环境要求

- **本地开发**：Python 3.10+（推荐 3.11），pip。
- **Docker 构建**：Docker 20.10+ 或群晖 Container Manager；镜像基于 `python:3.11-slim`，支持 amd64 / arm64。
- **运行时依赖**：仅 PyYAML（配置解析）；其余全部是 Python 标准库。

## 依赖安装

```bash
cd movie-vault
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -r requirements-dev.txt        # 含 pytest
# 生产环境只需： pip install -r requirements.txt
```

## 构建 Docker 镜像

```bash
# 本机构建
docker build -t movievault:latest .

# 指定平台（如在 x86 上构建群晖 ARM 镜像，需 buildx）
docker buildx build --platform linux/arm64 -t movievault:arm64 --load .

# 用 compose 构建并启动
docker compose up -d --build
```

构建分两阶段：`builder` 安装 PyYAML 到独立前缀，`runtime` 只拷贝依赖与代码，镜像更小、攻击面更低。

## 目录结构

```
movie-vault/
├── app/
│   ├── __main__.py        CLI 与依赖注入入口
│   ├── config.py          配置加载/校验/环境变量覆盖
│   ├── models.py          数据模型（Movie/LocalFile/WatchedRecord）
│   ├── db.py              SQLite 存储层
│   ├── http_client.py     带反爬治理的 HTTP 客户端
│   ├── matcher.py         片名匹配与豆瓣数据规范化
│   ├── scanner.py         文件扫描与文件名解析
│   ├── douban_service.py  豆瓣同步服务（已看/评分/海报）
│   ├── sync.py            同步编排器（带锁）
│   ├── renderer.py        网页渲染
│   ├── server.py          Web 服务与 API
│   ├── scheduler.py       定时调度
│   ├── migrate.py         旧数据迁移
│   └── templates/index.html
├── tests/                 自动化测试
├── docs/                  文档
├── config.example.yaml    配置示例
├── Dockerfile
├── docker-compose.yml
├── requirements*.txt
└── pytest.ini
```

## 打包发布到镜像仓库（可选）

```bash
docker tag movievault:latest <你的仓库>/movievault:1.0.0
docker push <你的仓库>/movievault:1.0.0
# 然后把 docker-compose.yml 的 build: . 改为 image: <你的仓库>/movievault:1.0.0
```
