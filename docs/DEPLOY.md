# 部署指南

[简体中文](DEPLOY.md) · [English](en/DEPLOY.md)

MovieVault 可运行在任意支持 Docker 的主机（Linux 服务器、迷你主机、NAS 等），也可直接用 Python 运行。推荐使用 CI 发布的预构建镜像，无需本机构建。

## 一、准备

- 宿主机电影目录，例如 `/srv/movies`（容器内挂载到 `/movies`）。
- 豆瓣账号数字 UID（个人主页 URL 中 `/people/<UID>/` 的数字）。
- Docker 20.10+ 与 Docker Compose v2；或 Python 3.11+。

## 二、Docker 部署（推荐）

镜像标签：`ghcr.io/withwind8/movievault:latest`（默认分支最新）、`ghcr.io/withwind8/movievault:sha-<commit>`（固定提交）、`ghcr.io/withwind8/movievault:<version>`（版本标签）。配置 Docker Hub Secrets 时也会同步推送到 Docker Hub。

```bash
mkdir -p /opt/movievault/data && cd /opt/movievault
curl -fsSLO https://raw.githubusercontent.com/withwind8/movievault/master/config.example.yaml
mv config.example.yaml config.yaml
# 编辑 config.yaml：douban.user_id、auth.password；library.paths 保持 /movies
```

启动（把 `/srv/movies` 改为真实影片目录）：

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

使用 Docker Compose 时，基于仓库的 `docker-compose.yml` 与 `.env`：

```bash
cp config.example.yaml config.yaml
cp .env.example .env          # 设置 MOVIELIB_MEDIA 为宿主机影片目录
docker compose up -d
docker compose logs -f movievault
```

容器以 root 读取挂载目录；若读不到文件，请确认宿主机目录对 Docker 可读。`config.yaml` 以只读挂载，`/data` 必须持久化。

`docker-compose.yml` 提供两种网络模式，默认启用 **host 网络模式**（`network_mode: host`）：容器直接使用宿主机网络，应用监听 8080 即宿主机 8080，无需端口映射，直连与反向代理访问都能在登录日志中记录真实客户端 IP。如需改用 **bridge + 端口映射**（例如宿主不支持 host 网络，或需要自定义宿主端口），按文件内注释切换：注释掉 `network_mode: host`，取消 `ports` 两行注释。注意 bridge 模式下 Docker 端口转发（`docker-proxy`）会把不经反代的直连来源地址改写为网桥网关（如 `172.18.0.1`），无法仅靠应用层还原直连真实 IP；经反向代理并透传 `X-Forwarded-For` / `X-Real-IP` 的访问不受影响。

### Python 直接运行

```bash
python -m pip install -r requirements.txt
cp config.example.yaml config.yaml   # 修改 library.paths 为宿主机路径
python -m app serve
```

### NAS 容器管理器

将项目目录上传到 NAS 共享目录（如 `/volume1/docker/movievault`），准备 `config.yaml` 与 `.env`（`MOVIELIB_MEDIA` 改为 NAS 影片目录），在容器管理器中选择「新增项目 → 使用现有 docker-compose.yml → 创建并启动」。

## 三、验证与登录

```bash
curl http://127.0.0.1:8080/api/health     # {"ok": true, ...}  始终公开
curl -i http://127.0.0.1:8080/api/movies  # 未登录返回 401 {"error": "login_required"}
curl -c cookie.txt -X POST http://127.0.0.1:8080/api/login \
  -H "Content-Type: application/json" -d '{"password":"你的访问密码"}'
curl -b cookie.txt http://127.0.0.1:8080/api/movies | head -c 200
```

浏览器打开 `http://<主机IP>:8080`，输入 `auth.password` 进入电影库。

## 四、同步节奏与升级

默认启动后立即同步一次，随后每 6 小时增量同步。可在 `config.yaml` 调整：

```yaml
scheduler:
  mode: cron                 # interval | cron
  cron_at: "03:30"           # cron 模式（容器本地时间，默认 TZ=Asia/Shanghai）
  interval_hours: 6          # interval 模式
  run_on_start: true
```

修改配置后重启容器：`docker compose restart movievault`（或 `docker restart movievault`）。

升级镜像（保留 `config.yaml` 与 `/data`）：

```bash
docker compose pull && docker compose up -d
```

手动触发同步（页面右上角「↻ 同步」或 API，支持 `mode` 与 `force`）：

```bash
curl -X POST http://<主机IP>:8080/api/sync \
  -H "X-Api-Token: 你的token" \
  -H "Content-Type: application/json" -d '{"mode": "all"}'
```

`mode` 可选 `all`（默认，全部）、`local`（本地扫描/匹配/统计 + 本地影片海报补齐）、`online`（仅豆瓣已看/评分/海报）、`posters`（仅补齐全库缺失海报）；加 `"force": true` 强制刷新已看与评分。同一时刻只允许一个同步任务运行；各阶段耗时与网络退避写入容器日志。

### 可选：文件变化通知

外部工具（下载器、文件监控等）可在影片变动后立即调用通知钩子，无需等待定时任务：

```yaml
notifier:
  enabled: true
  notify_token: "另一个随机串"
```

```bash
curl -X POST http://<主机IP>:8080/api/notify \
  -H "X-Notify-Token: 另一个随机串"
```

连续通知在 `debounce_seconds` 窗口内合并为一次同步；务必设置 `notify_token`。

## 五、手动补录与海报兜底

自动匹配先按 `manual_entries` → `id_overrides` → 豆瓣搜索（严格片名+年份校验）顺序执行；不合格候选一律拒绝，宁可未匹配也不写入错配。覆盖配置变更后，下一次同步自动纠正已有本地文件的错配，并清理既无本地文件也无已看记录的孤立影片及其海报。

### 场景 A：豆瓣有条目但搜索匹配错误

在 `douban.id_overrides` 登记文件名关键词到豆瓣 `subject_id`（最长关键词优先，建议含年份或原名）：

```yaml
douban:
  id_overrides:
    "平安夜.Silent.Night.2002": "1407149"
```

详情由豆瓣完成，评分、简介、演员等自动同步。

### 场景 B：豆瓣未收录（无法用豆瓣 ID 表示）

使用 `douban.manual_entries` 离线构建元数据，合成 ID 使用 `manual_` 前缀且不可为纯数字：

```yaml
douban:
  manual_entries:
    "大同.Datong.2015":
      subject_id: "manual_datong_2015"
      title: "大同"
      original_title: "The Chinese Mayor"
      year: 2015
      genres: ["纪录片"]
      countries: ["中国大陆"]
      directors: ["周浩"]
      duration: "86分钟"
      url: "https://www.imdb.com/title/tt4056808/"
      summary: "又名《中国市长》，周浩执导的纪录片。"
```

手动条目可选字段：`media_type`（`movie` / `tv`，默认 `movie`）、`release_date`（`YYYY-MM-DD`，多个上映日期时填最早一天）。

手动条目不请求豆瓣详情、不参与评分刷新，评分留空（页面显示「暂无」），不会用其他站点评分冒充豆瓣评分。

### 场景 C：海报获取失败

按优先级配置 `douban.poster_overrides`：

1. **本地文件（推荐，零网络）**：将图片放入 `./data/manual_posters/`，配置容器内绝对路径：

   ```yaml
   douban:
     poster_overrides:
       "1302047": "/data/manual_posters/1302047.jpg"
   ```

   同步时校验图片魔数并复制到 `./data/posters/{subject_id}.webp`，按版本化 URL 展示，文件更新后缓存自动失效；容器重建、数据库重建后仍生效。
2. **外链**：填 `https://image.tmdb.org/t/p/w500/...jpg` 或 `https://upload.wikimedia.org/...png`；外链保持原扩展名下载，落盘后统一存为 `{subject_id}.webp`。
3. **可选 TMDB 自动兜底**：配置 `network.tmdb_api_key` 后，豆瓣详情无封面时自动按「片名 + 年份（±1 年）」查询 TMDB 海报。未配置时静默跳过。

标准处理步骤：核对片名与年份 → 仅匹配错用 `id_overrides`、未收录用 `manual_entries` → 从可靠来源下载海报到 `./data/manual_posters/` → 配置 `poster_overrides` → 触发一次同步并检查日志与页面。

## 六、数据与备份

- `./data/library.db`（SQLite WAL 模式，另有 `-wal` / `-shm`）
- `./data/posters/*.webp`、`./data/index.html`、`./data/manual_posters/`
- 备份：停止容器后打包 `./data/`；恢复时放回原路径。

## 七、HTTPS 反向代理

如需公网访问，请置于 HTTPS 反向代理之后并设置 `auth.cookie_secure: true`。代理应透传 `Content-Encoding`、`ETag`、`Vary` 与 `Cache-Control`；如代理自行下发 `Permissions-Policy`，请移除浏览器不识别的旧特性（如 `browsing-topics`、`run-ad-action`、`join-ad-interest-group`、`attribution-reporting`），否则控制台会出现警告。详见 [安全说明](SECURITY.md)。

## 八、常见问题

**Q：页面能打开但没有豆瓣数据？**
A：检查 `douban.enabled` 与 `douban.user_id`，查看容器日志中的同步摘要与 `[net]` 限流退避记录。频繁被限流时调大 `network.request_delay` 与 `network.circuit_cooldown`。

**Q：海报显示不出来？**
A：配置 `poster_overrides` 指向本地图片或外链最稳妥；也可临时把图片命名为 `{subject_id}.webp` 放入 `./data/posters/`（大于 500 字节的有效图片不会被覆盖，但重建数据卷会丢失）。

**Q：端口冲突？**
A：默认 host 网络模式下修改 `config.yaml` 的 `server.port`；若改用 bridge + 端口映射模式，则修改 `.env` 的 `MOVIELIB_HOST_PORT`（如 `8081`）。

**Q：换了电影目录路径？**
A：同步修改 `config.yaml` 的 `library.paths` 与 `.env` 的 `MOVIELIB_MEDIA`，重启后自动检测增删。

**Q：点击播放没反应或提示「浏览器无法播放该格式」？**
A：原生内核受浏览器解码能力限制；MKV/HEVC/AC3/DTS 可尝试切换内置解码内核，或下载原文件用本地播放器观看。详见 [已知问题](KNOWN_ISSUES.md)。

**Q：字幕没有出现？**
A：字幕只识别与影片**同目录、同主体名**的文件（如 `电影.mp4` 对应 `电影.srt`、`电影.zh.srt`、`电影.en.ass`）。服务端转为 WebVTT，播放器内可切换；ASS 复杂特效不会保留。

**Q：为什么有的卡片没有「▶ 播放」按钮？**
A：只有能定位到 `library.paths` 内真实本地文件的影片才显示播放按钮；仅在豆瓣已看记录中的影片不显示。

**Q：如何修改或重置访问密码？**
A：修改 `auth.password`（或环境变量 `MOVIEVAULT_AUTH_PASSWORD`）后重启容器；修改密码会使所有已登录会话立即失效。清空密码即关闭登录（不建议对局域网以外开放）。

**Q：容器日志时间列和日志内容差 8 小时？**
A：日志内容由容器 `TZ`（默认 `Asia/Shanghai`）生成，是正确的本地时间；部分容器管理界面直接展示 Docker 的 UTC 元数据时间戳，导致视觉偏移。请以每行日志开头的本地时间为准。
