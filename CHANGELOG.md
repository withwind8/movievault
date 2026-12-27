# 更新日志

[简体中文](CHANGELOG.md) · [English](CHANGELOG.en.md)

本文件遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。首个发布版本为 `0.0.1`，仅列出初始包含的能力，不含相对上一版本的变更；后续版本才在上一版本基础上记录差异。版本规则见 [CI/CD 与构建](docs/CICD.md)。除本文件外，其它文档只描述当前状态。

## [Unreleased]

## [0.0.1] - 2026-12-27

### Added
- 影片数据自动与手动刷新：页面可见时轻量轮询数据版本，发生变化后原地更新列表而不重载页面；支持按钮刷新与移动端下拉刷新，保留搜索、筛选、排序与滚动位置。
- 界面版本显示（构建时由 CI 注入），统一浏览器、页面与 iOS 添加到主屏幕图标；Web App Manifest 与 iOS 安全区适配。
- 多维筛选（评分/年代/国家/语言/类型/观看状态/片源/文件夹）、关键词搜索、排序、卡片列表、无限滚动与排序后回到首张卡片。
- 原生网页播放器与可选内置解码播放器（自托管 movi-player，WASM + WebCodecs），支持 MKV/多音轨/AC3/DTS 与外置字幕标识，默认原生内核且不记忆内核偏好；单条 open-ended Range 长连接、2MB 滑动窗口与按编码软解。
- 本地影片多目录扫描与文件名解析、豆瓣已看记录与评分增量同步、海报本地化、SQLite 存储与定时调度。
- 严格片名+年份候选校验，避免子串错配；`manual_entries` 离线补录豆瓣未收录影片；`poster_overrides` 本地图片/外链兜底与可选 TMDB API Key 自动补图；孤立元数据及对应海报清理。
- 传输与缓存：精简主 HTML（仅前端使用字段）、gzip、ETag/304、海报 `?v={mtime_ns}` 版本化 immutable 长缓存、按可视区域加载海报、海报与 `index.html` 原子写入。
- 访问保护与配置校验：登录（HMAC 会话 Cookie + IP 失败限速）、登录/退出响应 `no-store`、拒绝非法或负数 `Content-Length`、出站错误日志凭据脱敏、启动参数校验、`.env` 环境变量覆盖。
- 网络韧性与可观测性：403/429 熔断与退避、海报 CDN 独立熔断、详情失败短期负缓存、分阶段耗时日志 `[sync]` / `[poster]` / `[net]`。
- Dockerfile / docker-compose、GitHub Actions CI/CD 与 GHCR 镜像发布；中英文双语文档体系（默认中文）与覆盖渲染、服务、鉴权、播放器与前端逻辑的回归测试套件。
