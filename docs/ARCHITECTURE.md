# 架构说明

[简体中文](ARCHITECTURE.md) · [English](en/ARCHITECTURE.md)

MovieVault 是单进程全栈服务：Python 标准库 `ThreadingHTTPServer` 提供 Web/API，SQLite 保存元数据，后台守护线程执行定时同步，前端为注入数据的单文件静态页与自托管播放器资源。

## 一、数据流

```
本地影片目录 ──扫描──┐
                     ├──> SQLite(元数据) ──渲染──> data/index.html ──> Web 服务
豆瓣 rexxar API ─同步─┘         │                                       │
                             海报下载 ──> data/posters/ ───────────────┘
定时调度 / 手动 API / 文件通知 ──> 触发增量同步
```

四个数据源按 `subject_id` 合并：

- `movies`：豆瓣元数据或 `manual_entries` 离线条目（含类型：电影 / 剧集）
- `local_files`：本地视频相对路径、解析出的片名/年份、大小与时间
- `watched`：豆瓣已看记录（我的星级、观看日期、短评、标签）
- `wishes`：豆瓣想看记录（收藏时间、备注、标签）

视图只输出「有本地文件」「有已看记录」或「有想看记录」的影片；既无本地也无记录的孤立元数据在同步时清理，不展示。

## 二、模块职责

| 模块 | 职责 |
| --- | --- |
| `app/__main__.py` | CLI 入口与依赖注入（组装 Store / DoubanHTTP / DoubanService / LazyRenderer / SyncEngine / Scheduler / WebServer） |
| `app/config.py` | 默认配置、YAML 加载、`${VAR}` 插值、`MOVIEVAULT_` 环境变量覆盖与启动校验 |
| `app/models.py` | `Movie` / `LocalFile` / `WatchedRecord` / `WishRecord` 数据模型与序列化 |
| `app/db.py` | SQLite 线程局部连接、写事务、增量视图、孤立记录清理 |
| `app/scanner.py` | 多目录扫描、文件名解析（中英片名/年份/噪声词）、增删 diff |
| `app/matcher.py` | 严格片名+年份候选校验、打分选片、手动条目与海报 URL 规范化 |
| `app/release_dates.py` | 最早上映日期校正：按豆瓣电影 ID 查询 Wikidata 多国公映日期，排除首映礼场地后取最早 |
| `app/http_client.py` | 豆瓣/TMDB HTTP 客户端：UA 轮换、请求节奏、指数退避、熔断冷却、凭据脱敏日志 |
| `app/douban_service.py` | 已看/想看记录增量同步、本地匹配与纠错、评分刷新、海报地址补齐与并发下载 |
| `app/sync.py` | 同步编排（加锁互斥、分模式执行、阶段耗时与摘要日志） |
| `app/renderer.py` | 精简前端数据、海报版本化、原子渲染与 `LazyRenderer` |
| `app/server.py` | HTTP 路由、鉴权、gzip/ETag/304、分级缓存、媒体 Range 流、字幕、静态资源白名单 |
| `app/auth.py` | 密码校验、HMAC 会话令牌、按 IP 失败限速（有界内存） |
| `app/media.py` | 安全路径解析、字幕发现与 SRT/ASS→WebVTT 转换、HTTP Range 解析 |
| `app/scheduler.py` | interval / cron 后台调度线程 |
| `app/logutil.py` | 带本地时间与级别过滤的统一日志 |
| `app/templates/` | 主页与登录页 HTML 模板 |
| `app/static/movi-player/0.4.1/` | 自托管内置解码播放器（已移除远程字体并做流式优化） |

## 三、增量同步

1. **已看 / 想看记录**：拉第 0 页比对 `(total, 顶部指纹)`；无变化则 0 额外请求。有变化时逐页拉取，遇到整页已知且指纹一致即停；抓取覆盖率不足 90% 时绝不误删记录。已看走 `status=done`，想看走 `status=mark`。
2. **本地文件**：按相对路径集合 diff；新增文件优先走手动/权威 ID，否则搜索 + 严格校验；已存在文件仅刷新 size/mtime；覆盖配置变更时纠正已有错配。
3. **评分**：已看电影随记录更新；本地独占电影按 `rating_refresh_days` 全量刷新；手动合成 ID 跳过。
4. **元数据补齐与上映日期校正**：对尚未检查过类型等元数据的旧影片抓取豆瓣摘要补齐（单次上限、连续失败即暂停）。豆瓣 `pubdate` 只代表中国大陆最近一次上映（重映片即重映日），单独存为 `pubdate`；当它晚于首映年份时，用 Wikidata 按豆瓣 ID 匹配并取各国家/地区精确到日的最早公映日（排除首映礼/电影节场地）写入 `release_date`，查不到可靠日期则留空回退首映年份。校正结果按 `pubdate` 缓存（`release_checked`），避免每次同步重复查询。
5. **海报**：本地 `poster_overrides` → 外链 `poster_overrides` → 豆瓣详情 → 可选 TMDB；图片魔数校验后原子落盘并立即回写 `cover_url`。
6. **清理与重建**：删除孤立元数据及其海报，重建 `index.html`。

同步模式：`all`（默认）、`local`、`online`、`posters`；`force=true` 强制刷新已看与评分。

## 四、传输与缓存

- **主页面**：仅下发前端使用字段并省略空值，紧凑 JSON；gzip 压缩结果按内容摘要缓存；ETag（文件 mtime+size）支持 304。
- **海报**：URL 形如 `/posters/{sid}.webp?v={mtime_ns}`；版本化 URL 返回 `private, max-age=31536000, immutable`，海报替换后 `?v=` 变化即自动失效；无版本 URL 走 `no-cache` + ETag。
- **前端**：按可视列数与卡片行高计算「可视区域 + 1 行」海报按需加载，滚动/缩放增量补充；不使用浏览器原生 `loading="lazy"`。
- **静态与字幕**：gzip + ETag + 7 天 / 5 分钟缓存；`/api/status`、`/api/health`、`/login` 为 `no-store`。
- **媒体流**：Range 206 / 416 / HEAD，64KB 分块写入，HTTP/1.1 Keep-Alive；内置解码器使用单条 open-ended Range 长连接 + 2MB 滑动窗口。

所有数据更新都会触发 ETag 或海报 `?v=` 变化，缓存命中不会滞后。

## 五、安全模型

- 启用 `auth.password` 后，除 `/login`、`/api/login`、`/api/health` 与可选 `/api/notify` 外全部要求 HMAC 签名 HttpOnly 会话 Cookie；改密后旧会话即失效；按来源 IP 限制登录失败次数。
- 媒体与字幕只按数据库登记的相对路径定位，拒绝绝对路径、`..` 与符号链接逃逸出 `library.paths`；静态资源走文件名白名单。
- 统一安全响应头：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`、CSP（仅同源资源，允许 `wasm-unsafe-eval` 与 blob Worker）。
- 出站日志对 `api_key` 等敏感查询参数脱敏；管理接口用 `X-Api-Token` 或登录会话保护。

详见 [安全说明](SECURITY.md)。

## 六、目录结构

```
movie-vault/
├── app/
│   ├── __main__.py, config.py, models.py, db.py
│   ├── scanner.py, matcher.py, http_client.py, douban_service.py, sync.py
│   ├── renderer.py, server.py, auth.py, media.py, scheduler.py, logutil.py
│   ├── templates/            index.html, login.html
│   └── static/movi-player/0.4.1/
├── tests/                    自动化测试（全网络 mock）
├── docs/, docs/en/           中英文文档
├── .github/workflows/ci.yml  测试与镜像发布
├── config.example.yaml, .env.example, docker-compose.yml, Dockerfile
├── README.md, README.en.md, CHANGELOG.md, CHANGELOG.en.md, LICENSE
└── requirements.txt, requirements-dev.txt, pytest.ini
```
