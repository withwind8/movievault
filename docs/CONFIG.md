# 配置参考

[简体中文](CONFIG.md) · [English](en/CONFIG.md)

配置文件为 `config.yaml`（由 `config.example.yaml` 复制而来）。所有项都有默认值，只需写要覆盖的部分；启动时集中校验，非法配置会快速失败并给出可读错误。

## 优先级与环境变量

`环境变量 > config.yaml > 内置默认值`

环境变量命名：`MOVIEVAULT_` + 配置路径的大写下划线形式；路径含下划线时按最长键匹配。例如：

| 配置项 | 环境变量 |
| --- | --- |
| `server.port` | `MOVIEVAULT_SERVER_PORT` |
| `douban.user_id` | `MOVIEVAULT_DOUBAN_USER_ID` |
| `library.paths` | `MOVIEVAULT_LIBRARY_PATHS`（逗号分隔） |
| `auth.password` | `MOVIEVAULT_AUTH_PASSWORD`（数字密码保持字符串） |
| `network.tmdb_api_key` | `MOVIEVAULT_NETWORK_TMDB_API_KEY` |

字符串中的 `${VAR}` 在加载时替换为对应环境变量（如 `paths: ["${MEDIA_ROOT}"]`）。另有仅在无对应环境变量时使用的路径：`MOVIEVAULT_CONFIG`（配置文件位置）、`MOVIEVAULT_TEMPLATE`（主页模板）、`MOVIEVAULT_LOGIN_TEMPLATE`（登录页模板）；`MOVIEVAULT_INSECURE_SSL=1` 可关闭出站 HTTPS 证书校验（不推荐）。

## library（影片文件库）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `paths` | `[/movies]` | 容器内可访问的电影目录，可多个；Docker 需挂载对应宿主机目录 |
| `video_extensions` | 常见视频后缀 | 视为视频文件的扩展名（小写比较） |
| `exclude_dirs` | `.git,.workbuddy,posters,movie-vault` | 任意层级命中即跳过该目录 |
| `scan_on_start` | `true` | 启动后立即扫描（随后按调度节奏） |

## douban（豆瓣账号与手动补录）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 关闭后只做本地扫描，不联网 |
| `user_id` | 空（启用时必填） | 豆瓣数字 UID |
| `nickname` | 空 | 仅用于页面标题展示 |
| `status` | `done` | 已看记录同步使用的豆瓣状态（默认 `done`）；想看列表固定按豆瓣 `mark` 状态同步，不受此项影响 |
| `page_size` | `50` | 每页条目数 |
| `sync_my_rating` | `true` | 是否读取我的评分/短评/观看日期 |
| `id_overrides` | `{}` | 权威 ID 覆盖：`文件名关键词: 豆瓣 subject_id`（最长关键词优先） |
| `manual_entries` | `{}` | 豆瓣未收录影片的离线元数据条目（见 [部署指南](DEPLOY.md)「手动补录与海报兜底」） |
| `poster_overrides` | `{}` | 海报兜底：`{subject_id: 容器内本地图片路径或外链}` |

匹配优先级：`manual_entries` → `id_overrides` → 豆瓣搜索 + 严格片名/年份校验（年份差 ≤2 年；中文片名须一致、仅带副标题/续集后缀，或高度相似且年份差 ≤1 年）。不合格候选直接丢弃，不会写入错配。覆盖配置变更后，下一次同步自动纠正已有本地文件的错配并清理孤立元数据。

`manual_entries` 的 `subject_id` 必须唯一、匹配 `[A-Za-z0-9_-]{1,64}` 且不能是纯数字豆瓣 ID（推荐 `manual_<片名>_<年份>`）。手动条目完全离线，不请求豆瓣详情、不参与评分刷新，评分留空。

## storage（数据存储）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `data_dir` | `/data` | 数据根目录（SQLite + 渲染页面），务必持久化挂载 |
| `sqlite_name` | `library.db` | 元数据文件名 |
| `poster_dir` | `/data/posters` | 海报目录，文件名 `{subject_id}.webp` |
| `poster_url_prefix` | `/posters/` | 网页中海报引用前缀 |

## server（Web 服务）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `host` | `0.0.0.0` | 监听地址 |
| `port` | `8080` | 监听端口 |
| `page_title` | `私人电影库` | 页面标题 |
| `page_subtitle` | 空（自动生成） | 页面副标题 |
| `api_token` | 空 | 设置后 `POST /api/sync` 可用 `X-Api-Token` 调用（建议设置） |
| `public_base_url` | 空 | 对外 URL（仅日志/通知回显） |
| `output_dir` | 空（使用 `data_dir`） | `index.html` 输出目录 |

## auth（访问登录，推荐开启）

服务直接读取并流式提供影片文件，**强烈建议设置访问密码**。

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `password` | 空 | 访问密码；留空则关闭登录；设置后除 `/login`、`/api/login`、`/api/health` 与通知钩子外均需登录 |
| `session_days` | `7` | 会话有效天数（Cookie `Max-Age`） |
| `cookie_secure` | `false` | 经 HTTPS 反向代理对外时设为 `true` |
| `max_failed_attempts` | `5` | 同一 IP 连续失败多少次后临时锁定 |
| `lockout_seconds` | `300` | 锁定时长（秒），锁定期内返回 429 + `Retry-After` |

会话令牌为 `过期时间.HMAC-SHA256`，密钥由密码派生，修改密码后所有旧会话立即失效；Cookie 属性为 `HttpOnly; SameSite=Lax; Path=/`（`cookie_secure=true` 时附加 `Secure`）。失败计数按来源 IP 记录并限制内存占用；仅当请求来自回环/内网地址（Docker 网关或本机反代）时采信 `X-Forwarded-For` / `X-Real-IP` 解析真实客户端 IP，公网直连忽略转发头。注意：Docker bridge 端口映射（`docker-proxy`）会把不经反代的直连来源改写为网桥网关地址，无法从请求头还原；推荐使用 `docker-compose.yml` 默认的 host 网络模式直接获得真实客户端 IP。

## scheduler（定时调度）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 是否启用后台定时同步 |
| `mode` | `interval` | `interval` 或 `cron` |
| `interval_hours` | `6` | interval 模式的间隔小时数 |
| `cron_at` | `03:30` | cron 模式的时刻（HH:MM，容器时区） |
| `run_on_start` | `true` | 启动后立即同步一次 |
| `rating_refresh_days` | `7` | 本地电影评分全量刷新周期（天） |
| `rebuild_after_sync` | `true` | 每次同步后重建网页 |

## network（反爬 / 网络）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `timeout` | `25` | 请求超时秒数 |
| `retries` | `3` | 失败重试次数 |
| `request_delay` | `0.6` | 相邻请求基础间隔（秒） |
| `delay_jitter` | `0.4` | 间隔随机抖动上限 |
| `backoff_base` | `2.0` | 指数退避基数：第 n 次失败等待 base·2ⁿ |
| `circuit_threshold` | `3` | 连续空结果/限流达到阈值即熔断 |
| `circuit_cooldown` | `60` | 熔断冷却秒数 |
| `poster_workers` | `4` | 海报下载并发数 |
| `user_agents` | `[]` | 自定义 UA 池（留空使用内置） |
| `tmdb_api_key` | 空 | 可选 TMDB API Key，用于豆瓣详情无封面时按片名+年份兜底查海报 |
| `tmdb_poster_size` | `w500` | TMDB 海报尺寸（`w500` / `w780` / `original` 等） |

单次请求的多次重试只计一次熔断；海报 CDN 下载不受 API 熔断影响。日志中的 URL 查询串会对 `api_key` 等凭据脱敏。被限流时调大 `request_delay` 与 `circuit_cooldown`。

## notifier（文件变化通知，可选）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `false` | 是否启用 Webhook 通知端点 |
| `webhook_path` | `/api/notify` | 通知路径 |
| `debounce_seconds` | `8` | 连续通知合并窗口（秒） |
| `notify_token` | 空 | 设置后需 `X-Notify-Token` 头校验（务必设置） |

## logging

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `level` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `file` | 空 | 留空只输出到 stdout（Docker 推荐） |

每行日志自带本地时间（由 `TZ` 决定）与模块标签，例如 `[sync]`、`[poster]`、`[net]`、`[auth]`、`[web]`。
