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
auth:
  password: "你的访问密码"      # 启用整站登录（服务会提供影片文件，强烈建议设置）
  # cookie_secure: true       # 经 HTTPS 反向代理访问时设为 true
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
curl http://127.0.0.1:8080/api/health     # {"ok": true, ...}  始终公开，用于健康检查
# 未登录访问受保护资源：页面重定向到 /login，API 返回 401
curl -i http://127.0.0.1:8080/api/movies  # 401 {"error": "login_required"}
# 已设置密码时，登录后拿 Cookie 再访问：
curl -c cookie.txt -X POST http://127.0.0.1:8080/api/login \
  -H "Content-Type: application/json" -d '{"password":"你的访问密码"}'
curl -b cookie.txt http://127.0.0.1:8080/api/movies | head -c 200
```

浏览器打开 `http://<主机IP>:8080`，未登录会进入登录页，输入 `auth.password` 后进入电影库；点击卡片上的「▶ 播放」即可在网页中播放并切换字幕（右上角菜单可隐藏字幕）。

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

也可手动触发（需 token 或已登录会话），支持分模式同步：

```bash
curl -X POST http://<主机IP>:8080/api/sync \
  -H "X-Api-Token: 你的token" \
  -H "Content-Type: application/json" -d '{"mode": "all"}'
```

`mode` 可选：`all`（默认，全部）、`local`（本地文件扫描/匹配/统计 + 补齐本地可播放影片缺失的海报）、`online`（仅豆瓣已看/评分/海报，跳过本地扫描）、`posters`（仅补齐全库缺失海报）。另可加 `"force": true` 强制刷新已看与评分。各同步阶段耗时与豆瓣限流/退避均写入容器日志，便于定位慢步骤。

页面右上角「↻ 同步」按钮（仅登录态显示）提供上述四种模式，完成后弹出结果摘要并刷新页面；同一时刻只允许一个同步任务运行，重复触发会返回「同步正在进行中」。

每次同步结束，日志会输出一行摘要，例如：

```
[2026-12-24 13:00:00] [scheduler] 开始同步
[2026-12-24 13:00:02] [sync] 同步完成（2.1s）: 本地新增1（新片.mp4）；纠正匹配1（平安夜.Silent.Night.2002...mp4: 34951617→1407149）；海报地址补齐13；海报新增13；页面已重建 | 本地 209 部 / 已看 1597 条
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
A：优先按「八·六、未收录影片手动补录与海报兜底」配置 `poster_overrides`（推荐，配置持久化、重建容器后仍生效）。也可临时把海报文件命名为 `{subject_id}.webp` 放入 `./data/posters/` 并刷新页面（同步不会覆盖已存在的大于 500 字节的海报文件；但删除海报文件或重建数据卷后会丢失，故推荐配置兜底）。

**Q：端口冲突？**
A：改 `.env` 的 `MOVIELIB_HOST_PORT`（冒号左侧），如 `8081`。

**Q：换了电影目录路径？**
A：同步改 `config.yaml` 的 `library.paths` 与 `.env` 的 `MOVIELIB_MEDIA`，重启后会自动检测增删。

**Q：点击播放没反应，或提示「浏览器无法播放该格式」？**
A：网页播放器直接用浏览器内置解码器读取原文件，受浏览器能力限制——通常 MP4（H.264 + AAC）最稳；MKV 容器、HEVC/H.265、AC3/DTS 等音轨在多数浏览器中无法解码。此时播放器会显示错误提示与「下载」按钮，请下载后用本地播放器观看，或为影片准备 MP4 版本。服务端按文件扩展名返回 `Content-Type`，不做转码。

**Q：字幕没有出现？**
A：字幕只识别与影片**同目录、同主体名**的文件，例如 `电影.mp4` 对应 `电影.srt`、`电影.zh.srt`、`电影.en.ass`、`电影.chs.srt`。支持 `.srt`、`.ass`、`.vtt`，服务端统一转为 WebVTT；编码自动识别 UTF-8（含 BOM）/ UTF-16 / GB18030 / Big5。播放器内右上角「字幕」菜单可切换或关闭，偏好会保存在浏览器本地。ASS 的复杂特效不会保留（只转文本与基本样式）。

**Q：为什么有的卡片没有「▶ 播放」按钮？**
A：只有能定位到本地真实文件（位于 `library.paths` 内、未越界、文件存在）的影片才显示播放按钮。仅存在于豆瓣已看记录、但本地没有对应文件的影片不显示。

**Q：如何修改或重置访问密码？**
A：修改 `config.yaml` 的 `auth.password`（或环境变量 `MOVIEVAULT_AUTH_PASSWORD`）后重启容器即可；修改密码会让所有已登录会话立即失效。清空密码则关闭登录（不推荐暴露到局域网以外）。

**Q：容器日志的时间列和日志内容里的时间差 8 小时？**
A：容器内时区由 `TZ`（默认 `Asia/Shanghai`）决定，日志内容的时间是对的。Docker 引擎记录的时间戳本身是 UTC，部分容器管理界面（如群晖 Container Manager）会直接把 UTC 时间列展示出来，于是看起来早 8 小时；这属于界面展示行为，无法由容器内配置更改。**请以每行日志开头的本地时间为准**：

```
[2026-12-23 13:00:00] [sync] ...
```

## 八·五、传输与缓存策略

- **主页面瘦身**：前端数据只下发实际使用的字段并省略空值；文本/JSON/脚本/WASM/字幕响应在客户端支持时启用 gzip（压缩结果按内容缓存，避免重复压缩）。
- **条件请求**：首页、`/api/movies`、海报、静态资源与字幕均带 ETag，未变化时返回 `304`，避免重复下载。
- **海报版本化**：海报 URL 形如 `/posters/{sid}.webp?v={mtime_ns}`，版本化 URL 返回 `private, max-age=31536000, immutable`；海报被重下或替换时 URL 版本立即变化，浏览器缓存自动失效，不会滞后。旧的无版本 URL 仍按 `no-cache` + ETag 校验。
- **海报按需加载**：前端按当前可视列数与卡片行高计算，只加载「可视区域 + 1 行」海报，滚动/缩放窗口时增量补充；不使用浏览器原生 `loading="lazy"`（其预取距离过大，且内联加载回调会触发 Chrome 干预提示）。
- **反代注意**：若反向代理自行下发 `Permissions-Policy` 等响应头，请移除当前浏览器不识别的旧特性（如 `browsing-topics`、`run-ad-action`、`join-ad-interest-group`、`attribution-reporting`），否则控制台会输出 `Error with Permissions-Policy header: Unrecognized feature` 警告；该头由反代生成，应用本身不设置。反向代理应透传 `Content-Encoding`、`ETag`、`Vary` 与 `Cache-Control`。

## 八·六、未收录影片手动补录与海报兜底

### 自动匹配与纠错机制

1. 自动匹配现在有**严格校验**：候选片名必须与解析出的中文片名一致（或仅带副标题/续集后缀、或高度相似且年份差 ≤ 1 年），且年份差 ≤ 2 年；不合格候选一律拒绝，宁可提示「未匹配」，也不会把错片写入数据库（例如《大同》2015 不再错配《天下大同》2012 纪录片）。
2. 匹配优先级：`douban.manual_entries`（手动权威条目）→ `douban.id_overrides`（豆瓣权威 ID）→ 豆瓣搜索 + 严格打分。
3. 修改任一覆盖配置后，下次同步会执行 `reconcile_overrides` 自动纠正已有本地文件的错配，并调用 `prune_orphan_movies` 清理**既无本地文件、又无已看记录**的旧错配影片及其海报，页面不会再出现残留卡片。

### 场景 A：豆瓣有条目，但搜索匹配错误

在 `config.yaml` 的 `douban.id_overrides` 登记关键词 → 豆瓣 `subject_id`（关键词建议含年份或原名，最长优先）：

```yaml
douban:
  id_overrides:
    "平安夜.Silent.Night.2002": "1407149"
    "切肤之爱": "1302047"
    "自杀俱乐部": "3240436"
```

详情请求仍由豆瓣完成，评分、简介、演员等自动同步。

### 场景 B：豆瓣未收录（或被下架），无法用豆瓣 ID 表示

使用 `douban.manual_entries`，完全离线构建元数据：

```yaml
douban:
  manual_entries:
    "大同.Datong.2015":                 # 文件名子串（最长关键词优先）
      subject_id: "manual_datong_2015"  # 唯一合成 ID：manual_ 前缀，勿用豆瓣数字 ID
      title: "大同"
      original_title: "The Chinese Mayor"
      year: 2015
      genres: ["纪录片"]
      countries: ["中国大陆"]
      languages: ["汉语普通话", "山西大同方言"]
      directors: ["周浩"]
      actors: ["耿彦波"]
      duration: "86分钟"
      url: "https://www.imdb.com/title/tt4056808/"   # 非豆瓣链接会展示为卡片跳转地址
      summary: "又名《中国市长》，周浩执导、赵琦监制的纪录片。"
```

要点：
- `subject_id` 必须唯一且匹配 `[A-Za-z0-9_-]{1,64}`；推荐 `manual_<片名>_<年份>`，**不要**复用任何豆瓣 ID，也不要填不存在的豆瓣数字 ID。
- 手动条目的评分留空（页面显示「暂无」），不会用其它站点评分冒充豆瓣评分，也不会被评分刷新任务覆盖或误请求豆瓣接口。
- 海报见场景 C 的 `poster_overrides`；不配置时显示「暂无海报」占位，不影响播放与筛选。

### 场景 C：豆瓣有条目但海报获取失败

**根因分析**：`subject_abstract` 接口已不再返回封面；补取封面依赖 `m.douban.com/rexxar/api/v2/movie/{id}`。部分限制级/被下架影片（如 `1302047`《切肤之爱》、《3240436`《自杀俱乐部》）该详情接口持续返回 `403`，同时豆瓣搜索也检索不到原条目，网页版又触发 `sec.douban.com` 风控校验，导致自动化链路拿不到海报地址。程序已有 1800s 负缓存避免反复撞 403，但对这些条目需要兜底。

优先级从高到低：
1. **`poster_overrides`（推荐，本地文件，零网络）**：把海报放到 `./data/manual_posters/`（容器内 `/data/manual_posters/`），配置绝对路径：

   ```yaml
   douban:
     poster_overrides:
       "manual_datong_2015": "/data/manual_posters/manual_datong_2015.png"
       "1302047": "/data/manual_posters/1302047.jpg"
       "3240436": "/data/manual_posters/3240436.jpg"
   ```

   同步时会校验图片魔数并复制到 `./data/posters/{subject_id}.webp`，前端按常规版本化 URL 展示，可长期缓存且在文件更新后立即失效。容器重建、数据库重建后配置与图片仍在，不会回归无图状态。
2. **`poster_overrides` 外链**：也可填 `https://image.tmdb.org/t/p/w500/...jpg` 或 `https://upload.wikimedia.org/...png`；外链保持原扩展名请求（不会像豆瓣 CDN 那样改写成 `.webp`），下载到本地后才存为 `{subject_id}.webp`。
3. **可选 TMDB 自动兜底**：申请免费 TMDB API Key 后配置 `network.tmdb_api_key`，豆瓣详情失败时自动按「片名 + 年份（±1 年）」查询 TMDB 海报。无 Key 时静默跳过，不影响主流程。

### 以后遇到类似影片的标准处理步骤

1. 确认影片是否真的在豆瓣：用 `id_overrides` 或豆瓣搜索按「中文名 + 年份」核对；若同名不同年/不同片，切勿强行绑定。
2. 仅文件名匹配错 → 加 `id_overrides`；豆瓣未收录 → 加 `manual_entries`（合成 ID）。
3. 从可靠公开来源（Wikipedia / IMDb / TMDB / 豆瓣图片 CDN）核对片名、年份、导演、片长，并下载海报到 `./data/manual_posters/{subject_id}.<ext>`。
4. 在 `config.yaml` 写好 `poster_overrides`（本地路径优先），若评分是豆瓣分则无需手填；非豆瓣分不要填入 `rating`。
5. 重启容器或触发一次同步（`POST /api/sync?mode=local`，带 `X-API-Token`）使配置生效；检查日志中的「纠正匹配」「手动海报落盘」「清理孤立元数据」，刷新页面确认卡片与海报正确、旧错配条目已消失。
6. 同步会定期覆盖手动条目的元数据吗？不会：`manual_entries` 完全离线，评分刷新也跳过合成 ID；`poster_overrides` 始终优先于豆瓣补取地址。

## 九、安全提示（公网暴露前必读）

服务自 2026-12 起支持**访问登录**（`auth.password`）与**安全的媒体流**：

- 设置 `auth.password` 后，除 `/login`、`/api/login`、`/api/health` 与可选的 `/api/notify` 外，页面、API、海报、`/media/*` 视频流与 `/subtitles/*` 字幕全部要求登录；未登录访问页面会重定向到登录页，访问 API/媒体返回 `401`。
- 会话 Cookie 为 `HttpOnly; SameSite=Lax`（HTTPS 下建议将 `cookie_secure` 设为 `true`），令牌由服务端 HMAC 签名，修改密码后旧会话立即失效；同一 IP 连续失败 `max_failed_attempts` 次会被临时锁定（`429` + `Retry-After`）。
- 媒体流仅根据数据库登记的**相对路径**定位影片，拒绝绝对路径、`..`、符号链接逃逸到 `library.paths` 之外；字幕同理且大小受限（8 MB）。
- 所有响应带基础安全头：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`、CSP（仅允许同源资源）；登录页 `Cache-Control: no-store`。

仍需注意：

- **不要**在不设置 `auth.password` 的情况下把 8080 直接映射到公网：未启用登录时，`GET /`、`/api/movies`、`/posters/*`、`/media/*` 会公开**整个电影库、观影记录与本地影片文件**。
- `/api/status` 会返回同步状态、统计以及最近一次同步摘要（含新增/移除的相对文件名、报错信息）。
- `POST /api/sync`：配置了 `server.api_token` 时需 `X-Api-Token`；未配置 token 时，启用访问登录后需已登录会话，否则任何人可触发，反复调用会导致大量抓取豆瓣、可能被限流甚至封 IP。
- `POST /api/notify` 若启用且 `notify_token` 为空同样可被随意触发（有 debounce，但仍可被反复利用）；它不要求登录，请务必设置 `notify_token`。
- 访问密码通过明文 HTTP 传输时可被同网络嗅探，公网访问请置于 **HTTPS 反向代理**之后（并设 `cookie_secure: true`），或仅通过 VPN/内网访问。
- 建议同时为 `server.api_token` 与 `notifier.notify_token` 设置足够长的随机串，关闭不需要的 `/api/notify`，限制来源 IP 与请求频率，不要直接映射 8080 到公网。

## 十、可选：NAS 容器管理器（如群晖 Container Manager）

如果使用带容器管理界面的 NAS，可选按以下方式部署（与上面的 Docker 思路一致）：

1. 把项目目录上传到 NAS 共享目录，如 `/volume1/docker/movievault`。
2. 在其中准备好 `config.yaml` 与 `.env`，并把 `.env` 的 `MOVIELIB_MEDIA` 改成 NAS 上电影目录的真实路径（如 `/volume1/movies`）。
3. 打开 Container Manager → 项目 → 新增 → 选择该目录 → 使用现有的 `docker-compose.yml` → 创建并启动。
4. 若 NAS 的容器日志界面出现上面提到的 8 小时时间列偏移，请看日志行内的本地时间。
