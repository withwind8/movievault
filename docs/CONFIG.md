# 配置参考

配置文件为 `config.yaml`（由 `config.example.yaml` 复制而来）。所有项都有默认值，只需写要覆盖的部分。

## 优先级

`环境变量 > config.yaml > 内置默认值`

环境变量命名：`MOVIEVAULT_` + 配置路径的大写下划线形式。例如：

| 配置项 | 环境变量 |
| --- | --- |
| `server.port` | `MOVIEVAULT_SERVER_PORT` |
| `douban.user_id` | `MOVIEVAULT_DOUBAN_USER_ID` |
| `library.paths` | `MOVIEVAULT_LIBRARY_PATHS`（逗号分隔） |
| `scheduler.enabled` | `MOVIEVAULT_SCHEDULER_ENABLED` |

字符串中的 `${VAR}` 会在加载时替换为对应环境变量（如 `paths: ["${MEDIA_ROOT}"]`）。

## library（影片文件库）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `paths` | `[/movies]` | 容器内可访问的电影目录，可多个。Docker 需挂载对应宿主机目录 |
| `video_extensions` | 常见视频后缀 | 视为视频文件的扩展名 |
| `exclude_dirs` | `.git,.workbuddy,posters,movie-vault` | 任意层级命中即跳过该目录（可按需加入系统/回收目录） |
| `scan_on_start` | `true` | 启动后立即扫描（随后按调度节奏） |

## douban（豆瓣账号）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 关闭后只做本地扫描，不联网 |
| `user_id` | 空（必填） | 豆瓣数字 UID（如 `YOUR_DOUBAN_UID`） |
| `nickname` | 空 | 仅用于页面标题展示 |
| `status` | `done` | 观影状态：`done`=已看；`wish`=想看；`doing`=在看 |
| `page_size` | `50` | 每页条目数，接口经验值 50 稳定 |
| `sync_my_rating` | `true` | 是否读取我的评分/短评/日期 |
| `id_overrides` | `{}` | 权威 ID 覆盖：`片名关键词: subject_id`。搜索错配时用它兜底 |

> **重要**：`id_overrides` 解决「按片名搜索不可靠」的问题。若某部老版电影被新版淹没，在文件名的关键词映射到正确的豆瓣 ID 即可，程序会优先用 ID 直接取详情，绝不再走搜索。

## storage（数据存储）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `data_dir` | `/data` | 数据根目录（SQLite + 海报），务必持久化挂载 |
| `sqlite_name` | `library.db` | 元数据文件名 |
| `poster_dir` | `/data/posters` | 海报目录，文件名 `{subject_id}.webp` |
| `poster_url_prefix` | `/posters/` | 网页中海报引用前缀 |

## server（Web 服务）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `host` | `0.0.0.0` | 监听地址 |
| `port` | `8080` | 监听端口 |
| `page_title` | 私人电影库 | 页面标题 |
| `page_subtitle` | 空（自动生成） | 页面副标题 |
| `api_token` | 空 | 设置后 `POST /api/sync` 需带 `X-Api-Token` 头（建议设置，尤其暴露到局域网以外时） |
| `public_base_url` | 空 | 对外 URL（仅日志/通知回显） |

## scheduler（定时调度）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 是否启用后台定时同步 |
| `mode` | `interval` | `interval`（每隔 N 小时）或 `cron`（每天固定时刻） |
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
| `user_agents` | `[]` | 自定义 UA 池（留空用内置） |

> 若网络环境稳定、豆瓣响应快，可调小 `request_delay`；若频繁被限流，调大 `request_delay` 与 `circuit_cooldown`。环境变量 `MOVIEVAULT_INSECURE_SSL=1` 可在缺 CA 证书的容器中关闭证书校验（不推荐）。

## notifier（文件变化通知，可选）

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `false` | 是否启用 Webhook 通知端点 |
| `webhook_path` | `/api/notify` | 通知路径 |
| `debounce_seconds` | `8` | 连续通知合并窗口（秒） |
| `notify_token` | 空 | 设置后需 `X-Notify-Token` 头校验 |

该能力是**可选增强**：外部工具（文件监控、任务计划等）可在文件增删后 POST 该端点，触发即时增量同步；不开通也不影响定时扫描。

## logging

| 项 | 默认 | 说明 |
| --- | --- | --- |
| `level` | `INFO` | 日志级别 |
| `file` | 空 | 留空只输出到 stdout（Docker 推荐） |
