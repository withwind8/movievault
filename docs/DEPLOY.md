# 部署指南

MovieVault 是一个标准的 Docker 服务，可部署在任意支持 Docker 的主机（Linux 服务器、迷你主机、NAS 等）。下面以 Docker Compose 为主线，文末附 NAS 容器管理器（如群晖 Container Manager）的可选操作。

## 一、准备

1. 宿主机上的电影目录路径，例如 `/srv/movies`（部署时挂载到容器内 `/movies`）。
2. 豆瓣账号数字 UID（个人主页 URL 里 `/people/YOUR_DOUBAN_UID/` 的数字）。
3. 已安装 Docker（20.10+）与 Docker Compose（v2 的 `docker compose` 或独立 `docker-compose`）。

## 二、首选：使用 CI 预构建镜像（推荐）

无需克隆源码或本机编译，直接拉取 GitHub Actions 自动构建并推送的镜像：

| 镜像 | 说明 |
| --- | --- |
| `ghcr.io/withwind8/movievault:latest` | **首选**，master 分支每次测试通过后自动更新 |
| `ghcr.io/withwind8/movievault:sha-<commit>` | 固定到某次提交，便于回滚 |
| `ghcr.io/withwind8/movievault:v1.0.0` | 按 Git tag 发布的版本 |
| `<DOCKERHUB_USER>/movievault:latest` | 可选，仓库配置了 Docker Hub Secrets 时同步推送 |

准备一个目录（如 `/opt/movievault`）存放配置和数据：

```bash
mkdir -p /opt/movievault/data && cd /opt/movievault
curl -fsSLO https://raw.githubusercontent.com/withwind8/movievault/master/config.example.yaml
mv config.example.yaml config.yaml
```

编辑 `config.yaml`：

```yaml
library:
  paths: ["/movies"]          # 容器内路径，对应下方挂载
douban:
  user_id: "YOUR_DOUBAN_UID"
  nickname: "你的昵称"
server:
  api_token: "一个随机字符串"   # 保护 POST /api/sync（强烈建议设置）
```

启动（把 `/srv/movies` 改成宿主机上的真实电影目录）：

```bash
docker pull ghcr.io/withwind8/movievault:latest
docker run -d --name movievault --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/data" \
  -v "/srv/movies:/movies:ro" \
  ghcr.io/withwind8/movievault:latest

docker logs -f movievault
```

若使用 Compose，把 `docker-compose.yml` 中的 `build: .` 改为 `image: ghcr.io/withwind8/movievault:latest`，其余配置不变，执行 `docker compose up -d`。

> 权限提示：容器以 root 读取挂载目录；若出现读不到文件，确认宿主机上该目录对 Docker 可读。

### 备选：自行构建源码

```bash
git clone https://github.com/withwind8/movievault.git && cd movievault
cp config.example.yaml config.yaml
cp .env.example .env
# 编辑 config.yaml（library.paths=/movies）与 .env（MOVIELIB_MEDIA=/srv/movies）
docker compose up -d --build
docker compose logs -f movievault
```

首次启动若 `run_on_start=true`，会自动执行一次同步（本地扫描 + 豆瓣已看 + 海报下载）。首次全量海报下载可能需要几分钟，之后增量很快。

## 四、验证

```bash
curl http://127.0.0.1:8080/api/health     # {"ok": true, "running": false}
curl http://127.0.0.1:8080/api/status     # 同步状态与统计
```

浏览器打开 `http://<主机IP>:8080`。

## 五、更新节奏

默认每 6 小时增量同步一次（已看记录无变化时几乎零网络请求）。可在 `config.yaml` 调整：

```yaml
scheduler:
  mode: cron
  cron_at: "03:30"       # 每天凌晨 3:30（容器本地时间，默认 TZ=Asia/Shanghai）
  interval_hours: 6      # mode=interval 时生效
```

改完重启容器生效：`docker compose restart movievault`（用 `docker run` 启动的则执行 `docker restart movievault`）。

**升级到最新镜像**（数据卷 `/data` 与 `config.yaml` 保持不变）：

```bash
# Compose 方式
docker compose pull && docker compose up -d

# docker run 方式
docker pull ghcr.io/withwind8/movievault:latest
docker rm -f movievault
# 再按第二节的 docker run 命令重新创建容器
```

也可手动触发（需 token）：

```bash
curl -X POST http://<主机IP>:8080/api/sync \
  -H "X-Api-Token: 你的token" \
  -H "Content-Type: application/json" -d '{}'
```

每次同步结束，日志会输出一行摘要，例如：

```
[2026-12-23 13:00:00] [scheduler] 开始同步
[2026-12-23 13:00:02] [sync] 同步完成（2.1s）: 本地新增1（新片.mp4）；已看新增2（片A、片B）；评分变化1（片C 7.1→7.2）；海报新增2；页面已重建 | 本地 209 部 / 已看 1597 条
```

无变化时显示 `无变化 | 本地 ... 部 / 已看 ... 条`。

## 六、可选：文件变化通知

若希望影片增删后**立即**更新（不必等定时），可启用 Webhook：

```yaml
notifier:
  enabled: true
  notify_token: "另一个随机串"
```

由文件监控/下载器/任务计划等外部工具在影片变动后调用：

```bash
curl -X POST http://<主机IP>:8080/api/notify \
  -H "X-Notify-Token: 另一个随机串"
```

服务收到后会在 `debounce_seconds` 窗口内合并连续通知，再触发一次增量同步。这是**可选增强**——不配置时定时扫描照常工作。

## 七、数据与备份

- SQLite 元数据：`./data/library.db`（WAL 模式，另有 `-wal`/`-shm` 文件）。
- 海报：`./data/posters/*.webp`；渲染页面：`./data/index.html`。
- 备份：停掉容器后打包 `./data/` 即可；恢复时放回原路径。

## 八、常见问题

**Q：页面能打开但没有豆瓣数据？**
A：检查 `douban.user_id` 是否正确、`douban.enabled` 是否为 true；看 `docker compose logs` 中的同步摘要与提示。被限流时调大 `network.request_delay` 与 `circuit_cooldown`。

**Q：海报显示不出来？**
A：首次同步会下载海报；确认 `./data/posters/` 有文件、`/api/movies` 返回的 `cover` 以 `/posters/` 开头。

**Q：端口冲突？**
A：改 `.env` 的 `MOVIELIB_HOST_PORT`（冒号左侧），如 `8081`。

**Q：换了电影目录路径？**
A：同步改 `config.yaml` 的 `library.paths` 与 `.env` 的 `MOVIELIB_MEDIA`，重启后会自动检测增删。

**Q：容器日志的时间列和日志内容里的时间差 8 小时？**
A：容器内时区由 `TZ`（默认 `Asia/Shanghai`）决定，日志内容的时间是对的。Docker 引擎记录的时间戳本身是 UTC，部分容器管理界面（如群晖 Container Manager）会直接把 UTC 时间列展示出来，于是看起来早 8 小时；这属于界面展示行为，无法由容器内配置更改。**请以每行日志开头的本地时间为准**：

```
[2026-12-23 13:00:00] [sync] ...
```

## 九、安全提示（公网暴露前必读）

默认只有 `POST /api/sync` 与可选的 `POST /api/notify` 需要 token，其余为公开只读：

- `GET /`、`GET /api/movies`、`GET /posters/*` 会公开**整个电影库与观影记录**（片名、评分、观看日期、我的评分/短评、本地文件名）；
- `GET /api/status` 会返回同步状态、统计，以及最近一次同步的摘要（含新增/移除的相对文件名、报错信息）；
- `POST /api/sync` 若 `server.api_token` 为空则**任何人可触发**，反复调用会导致大量抓取豆瓣、可能被限流甚至封 IP；
- `POST /api/notify` 若启用且 `notify_token` 为空同样可被随意触发（有 debounce，但仍可被反复利用）。

若必须暴露到公网，建议：置于 HTTPS 反向代理之后并加访问认证（Basic Auth / SSO / 仅 VPN 访问）；为 `server.api_token` 与 `notifier.notify_token` 设置足够长的随机串；关闭不需要的 `/api/notify`；限制来源 IP 与请求频率；不要直接映射 8080 到公网。

## 十、可选：NAS 容器管理器（如群晖 Container Manager）

如果使用带容器管理界面的 NAS，可选按以下方式部署（与上面的 Docker 思路一致）：

1. 把项目目录上传到 NAS 共享目录，如 `/volume1/docker/movievault`。
2. 在其中准备好 `config.yaml` 与 `.env`，并把 `.env` 的 `MOVIELIB_MEDIA` 改成 NAS 上电影目录的真实路径（如 `/volume1/movies`）。
3. 打开 Container Manager → 项目 → 新增 → 选择该目录 → 使用现有的 `docker-compose.yml` → 创建并启动。
4. 若 NAS 的容器日志界面出现上面提到的 8 小时时间列偏移，请看日志行内的本地时间。
