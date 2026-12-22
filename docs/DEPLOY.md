# 部署到群晖 NAS（Docker / Container Manager）

本文面向群晖 DSM 7.x（Container Manager）与 DSM 6.x（Docker 套件）。服务本身与平台无关，也可部署到任意 Docker 主机。

## 一、准备

1. 确认影片目录的宿主机路径，例如 `/volume1/movies`（在 DSM 文件站中看到的路径）。
2. 确认豆瓣账号数字 UID（个人主页 URL 里 `/people/YOUR_DOUBAN_UID/` 的数字）。
3. 在本机（或任意可 ssh 的机器）准备好本项目文件。

## 二、上传项目

把整个 `movie-vault/` 目录上传到群晖，例如 `/volume1/docker/movievault/`。

```bash
# 或用 scp
scp -r movie-vault/ <user>@<nas-ip>:/volume1/docker/movievault/
```

## 三、配置

```bash
cd /volume1/docker/movievault
cp config.example.yaml config.yaml
cp .env.example .env
```

编辑 `config.yaml`：

```yaml
library:
  paths: ["/movies"]          # 容器内路径，对应下方挂载
douban:
  user_id: "YOUR_DOUBAN_UID"
  nickname: "你的昵称"
server:
  api_token: "一个随机字符串"   # 保护 /api/sync
```

编辑 `.env`：

```env
MOVIELIB_HOST_PORT=8080
MOVIELIB_DATA=./data
MOVIELIB_MEDIA=/volume1/movies   # 群晖上电影的真实路径
```

> 权限提示：Docker 容器以 `root` 运行读取 `/volume1/movies` 一般没问题；若遇到权限问题，确认该共享文件夹对 Docker 用户可读。

## 四、启动

### 方式 A：命令行（ssh 到群晖）

```bash
cd /volume1/docker/movievault
sudo docker compose up -d --build
sudo docker compose logs -f movievault
```

### 方式 B：Container Manager 图形界面

1. 打开 Container Manager → **项目** → **新增**。
2. 项目路径选 `/volume1/docker/movievault`。
3. 来源选「使用现有的 docker-compose.yml」。
4. 填项目名（如 `movievault`），下一步 → 完成，等待构建与启动。
5. 容器运行后，在「容器」中可见 `movievault`，状态为运行中。

## 五、访问

浏览器打开：

```
http://<群晖IP>:8080
```

首次启动若 `run_on_start=true`，会自动执行一次同步（本地扫描 + 豆瓣已看 + 海报下载）。首次全量海报下载可能几分钟，之后增量很快。

查看同步状态：

```bash
curl http://<群晖IP>:8080/api/status
```

## 六、从旧项目迁移（重要）

如果你已有旧版 `.movie_site/` 数据（海报、已看记录），先迁移再启动，避免重复抓取：

```bash
docker compose run --rm movievault \
  python -m app migrate --site /movies/.movie_site
```

> 迁移时旧 `posters/` 目录需在 `--site` 的同级（即 `/movies/posters/`）。迁移器会拷贝海报到数据卷。等价于在宿主机运行：
> `python -m app migrate --site /path/to/your/movies/.movie_site`

迁移完成后正常 `docker compose up -d` 即可。

## 七、更新节奏

默认每 6 小时增量同步一次。可改 `config.yaml`：

```yaml
scheduler:
  mode: cron
  cron_at: "03:30"      # 每天凌晨 3:30
  interval_hours: 6
```

改完重启容器生效：`docker compose restart movievault`。

也可手动触发（需 token）：

```bash
curl -X POST http://<群晖IP>:8080/api/sync \
  -H "X-Api-Token: 你的token" \
  -H "Content-Type: application/json" -d '{}'
```

## 八、可选：文件变化主动通知

若希望影片增删后**立即**更新（不必等定时），可启用 Webhook：

```yaml
notifier:
  enabled: true
  notify_token: "另一个随机串"
```

在群晖「任务计划」中新建一个「用户定义的脚本」，在影片增删后执行：

```bash
curl -X POST http://localhost:8080/api/notify \
  -H "X-Notify-Token: 另一个随机串"
```

服务收到后会在 `debounce_seconds` 窗口内合并通知，触发一次增量同步。这是**可选增强**——即便不配置，定时扫描仍会照常工作。

> 群晖部分套件/第三方工具也支持 webhook 或事件触发，理论上只要能发 HTTP POST 到 `/api/notify` 即可。具体的文件删除通知能力取决于你的群晖版本与套件，本服务不依赖它。

## 九、数据与备份

- SQLite 元数据：`./data/library.db`（WAL 模式，另有 `-wal`/`-shm` 文件）。
- 海报：`./data/posters/*.webp`。
- 备份：停掉容器后打包 `./data/` 即可。恢复时放回原路径。

## 十、常见问题

**Q：页面能打开但没有豆瓣数据？**
A：检查 `douban.user_id` 是否正确、`douban.enabled` 是否为 true；看 `docker compose logs` 是否有网络错误。国内网络若被限流，调大 `network.request_delay` 与 `circuit_cooldown`。

**Q：海报显示不出来？**
A：首次同步会下载海报；确认 `./data/posters/` 有文件、`/api/movies` 返回里 `cover` 以 `/posters/` 开头。

**Q：端口冲突？**
A：改 `.env` 里的 `MOVIELIB_HOST_PORT`（冒号左侧），如 `8081`。

**Q：换了电影目录路径？**
A：同步改 `config.yaml` 的 `library.paths` 与 `.env` 的 `MOVIELIB_MEDIA`，重启后会自动检测增删。
