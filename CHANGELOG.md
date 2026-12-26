# 更新日志

[简体中文](CHANGELOG.md) · [English](CHANGELOG.en.md)

本文件遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。项目尚未发布正式版本，所有变更先记录在 `[Unreleased]`；首个正式版本及后续版本规则见 [CI/CD 与构建](docs/CICD.md)。除本文件外，其它文档只描述当前状态。

## [Unreleased]

### Added
- 影片数据自动与手动刷新：页面可见时轻量轮询数据版本，发生变化后原地更新列表而不重载页面；支持按钮刷新与移动端下拉刷新。
- 界面版本显示（构建时由 CI 注入），统一浏览器、页面左上角与 iOS 添加到主屏幕图标；新增 Web App Manifest。
- 多维筛选（评分/年代/国家/语言/类型/观看状态/片源/文件夹）、排序、卡片列表与无限滚动。
- 原生网页播放器与可选内置解码播放器（自托管 movi-player，WASM + WebCodecs），支持 MKV/多音轨/AC3/DTS 与外置字幕标识，保留原生内核为默认且不记忆内核偏好。
- 本地影片多目录扫描与文件名解析、豆瓣已看记录与评分增量同步、海报本地化、SQLite 存储与定时调度。
- 严格片名+年份候选校验，杜绝子串错配；`manual_entries` 离线补录豆瓣未收录影片；`poster_overrides` 本地图片/外链兜底与可选 TMDB API Key 自动补图。
- 孤立元数据清理（既无本地文件也无已看记录）及对应海报删除。
- 分阶段耗时与网络退避日志 `[sync]` / `[poster]` / `[net]`。
- 访问登录（HMAC 会话 Cookie + IP 失败限速）、`.env` 环境变量覆盖、Dockerfile / docker-compose 与 GitHub Actions CI/CD + GHCR 镜像发布。

### Changed
- 主 HTML 按前端实际字段精简并启用 gzip、ETag/304；海报 URL 带 `?v={mtime_ns}` 版本可 immutable 长缓存；前端按可视区域加载「可视区域 + 1 行」海报并移除内联加载回调。
- 内置解码器移除远程字体、按编码软解 AC3/DTS、已知 `filesize` 跳过 HEAD 探测、改用单条 open-ended Range 长连接与 2MB 滑动窗口；彻底移除 JASSUB。
- 403/429 单次请求的多次重试只计一次熔断，海报 CDN 下载绕过 API 熔断；详情失败短期负缓存。
- 所有同步模式均补齐缺失海报，下载后立即回写数据库 `cover_url`。
- 海报文件与 `index.html` 改为原子写入，避免并发读取半写入内容；修复海报照片页探测时的文件句柄未关闭。
- 模板路径默认基于模块目录解析；HTTP `Server` 版本头与 `__version__` 一致；`LazyRenderer` 提取到 `app/renderer.py`。
- 日志级别由 `logging.level` 控制；`sync_my_rating=false` 现在按配置生效。
- 清理过时注释与文档，统一中英文双语文档体系（默认中文），按开源惯例拆分部署、使用手册、架构、测试、CI/CD、配置、安全与已知问题文档。

### Security
- 拒绝非法或负数 `Content-Length`，严格校验 `/api/sync` 的 `force` 字段类型；登录/退出响应增加 `Cache-Control: no-store`。
- 出站 HTTP 错误日志对 `api_key`、`token` 等查询参数脱敏，避免 TMDB API Key 泄露。
- 登录失败限速表限制内存上限并自动过期清理，防止大量随机来源 IP 占用内存。
- 启动时校验 `manual_entries`（合成 ID 唯一且非纯数字）、`poster_overrides`、`network.poster_workers`、`circuit_threshold`、`retries` 与 `logging.level`。

### Fixed
- HEAD 探测卡顿、Range 连接过多、健康检查误报；纠正匹配后旧错配条目残留页面；封面照片页误存为 HTML 与防盗链问题。

### Tests
- 新增负 `Content-Length`、凭据脱敏、限速内存上限、配置校验、原子渲染、日志级别与 `sync_my_rating` 等回归测试。
