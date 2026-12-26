# =============================================================================
# MovieVault Dockerfile
# 多阶段构建：构建阶段装依赖，运行阶段保持精简。
# 目标平台：任意支持 Docker 的主机（linux/amd64、linux/arm64 均可）。
# =============================================================================
FROM python:3.11-slim AS builder

# 国内网络可用默认清华源；CI 或海外环境可覆盖为 https://pypi.org/simple
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt \
    --index-url "$PIP_INDEX_URL" \
    --timeout 60 --retries 5

# -----------------------------------------------------------------------------
FROM python:3.11-slim AS runtime

# 构建版本由 CI 注入（形如 v0.0.0+29-54f5eae / v1.0.0），运行时用于页面与 Server 头
ARG MOVIEVAULT_VERSION=unreleased

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    MOVIEVAULT_VERSION=${MOVIEVAULT_VERSION}

# 复制构建好的依赖
COPY --from=builder /install /usr/local

WORKDIR /app
COPY app/ ./app/
COPY config.example.yaml ./config.example.yaml

# 数据目录（SQLite + 海报）由 volume 挂载，这里建默认路径
RUN mkdir -p /data/posters

# 健康检查依赖 curl（slim 镜像默认无 curl），用 python 自带 urllib 避免额外包
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/api/health',timeout=3)" || exit 1

EXPOSE 8080

# 默认启动 Web 服务 + 定时调度；命令行参数可覆盖（见 README）
ENTRYPOINT ["python", "-m", "app"]
CMD ["serve"]
