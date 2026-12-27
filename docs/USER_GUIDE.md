# 使用手册

[简体中文](USER_GUIDE.md) · [English](en/USER_GUIDE.md)

本手册描述当前版本的界面功能、播放操作、同步方式与接口。部署与配置见 [部署指南](DEPLOY.md) 和 [配置参考](CONFIG.md)。

## 一、浏览与筛选

- **统计栏**：显示影片总数、本地可看、已看、本地待看与平均评分。
- **搜索**：按中文/英文片名关键词实时过滤。
- **筛选面板**：点工具栏「筛选」展开，每个选项显示该选项下的影片数量。
  - 单选：观看状态（已看 / 未看）、片源（本地可看 / 仅豆瓣记录）、评分（9/8/7/6 分以上、6 分以下、暂无评分）、文件夹（含父子目录关系）。
  - 多选：年代、国家/地区、语言、类型；多选条件按「任一命中」组合，不同维度按「同时满足」组合。
  - 「✕ 清除筛选」清空筛选与搜索，保留排序。
- **排序**：评分、年代、片名、最近看过、本地时间；再次点击同一项切换正/倒序。「最近看过」与「本地时间」始终把有相应记录的影片排在前面。切换排序后自动平滑滚动到第一张卡片，便于立即查看新排序结果。
- **卡片**：显示海报、标题、年份、豆瓣评分、已看标记、我的星级与已看日期、本地可看标记；点击卡片跳转豆瓣详情（手动条目跳转其配置的外部资料链接），点击「▶ 播放」打开播放器。
- **加载**：滚动到底自动加载更多，也可点「加载更多」；海报按可视区域按需加载。
- **状态记忆**：搜索词、筛选条件、排序与播放器音量/字幕偏好保存在浏览器 `localStorage`；播放器内核偏好不保存。
- **数据刷新**（无需刷新网页）：
  - 自动：页面可见时每 60 秒请求一次轻量数据摘要（`/api/data-version`，约 60B），仅在后端数据变化时拉取完整数据并原地更新列表；切回前台或网络恢复时也会尽快检查，页面隐藏或播放器中不轮询。
  - 手动：点击工具栏结果数旁的「↻ 刷新」，或在移动端从页面顶部下拉刷新（整个界面随手指一起下移，依次显示「下拉刷新 → 释放刷新 → 刷新中转圈」，释放后平滑回弹）；刷新保留搜索、筛选、排序与当前滚动位置。
- **版本显示**：右上角「退出登录」下方右侧显示构建时注入的版本号（本地开发显示 `unreleased`）。
- **图标与添加到主屏幕**：浏览器标签、页面左上角与 iOS Safari 添加到主屏幕共用同一套图标（SVG / PNG / ICO + Web App Manifest）。以主屏 Web App 方式打开时，页面背景与 iOS 状态栏自然融合、无白线分隔；顶部元素显示时自动避开刘海与 Home 指示条，工具栏显示时以纯色不透明遮罩占满状态栏区域避免卡片流透出，工具栏收起后遮罩同步移出、卡片流可延伸至状态栏空间；全界面不使用毛玻璃模糊，保证可见性。

## 二、网页播放器

标题栏显示影片标题、年份、评分、导演与主演；提供内核切换、字幕选择、下载、占满/缩小与关闭按钮，右下角可拖动调整窗口大小，按 `Esc` 关闭。

### 原生内核（默认）

直接把影片流交给浏览器 `<video>`：最省电、启动最快，能否解码取决于浏览器与操作系统。MP4（H.264 + AAC）通常最稳；MKV/HEVC/AC3/DTS 可能无声或无法播放。不支持时显示错误提示与「下载」按钮。

### 内置解码内核（实验性）

按需加载自托管 movi-player（WASM + WebCodecs）：可解 MKV 容器、HEVC 10bit、多音轨切换与 AC3/EAC3/DTS 音频；通过 2MB 滑动窗口与单条 open-ended HTTP Range 长连接流式读取，不占用服务端转码 CPU。需 Chrome / Edge 110+ 并允许 `wasm-unsafe-eval` 与 blob Worker；加载失败或超时会自动回退原生内核。

切换内核时会保留续播位置；每次打开默认使用原生内核，**不记忆原生/内置偏好**。两种内核均无法播放时请点击「下载」用本地播放器观看。详见 [已知问题](KNOWN_ISSUES.md)。

### 字幕

- 自动发现与影片**同目录、同主体名**的字幕文件：`电影.srt`、`电影.zh.srt`、`电影.en.ass`、`电影.chs.vtt` 等；不读取子目录。
- 服务端将 SRT / ASS / SSA 统一转为 WebVTT，自动识别 UTF-8（含 BOM）/ UTF-16 / GB18030 / Big5；外置字幕标记为「外置 · ...」，ASS 复杂特效不保留。
- 内置解码内核还可渲染影片内嵌字幕，并在字幕菜单中切换或关闭。

## 三、同步与命令行

同步把「本地文件扫描 → 豆瓣已看/评分 → 海报补齐 → 孤立元数据清理 → 页面重建」串成一次流程，同一时刻只允许一个任务运行。

- **页面按钮**：右上角「↻ 同步」菜单提供「全部同步 / 仅同步本地 / 仅同步线上 / 仅补海报」，完成后弹出结果摘要并原地刷新数据（不重载页面）。
- **命令行**（均支持 `--config PATH` 或环境变量 `MOVIEVAULT_CONFIG`）：

| 命令 | 作用 |
| --- | --- |
| `python -m app serve` | 启动 Web 服务 + 定时调度（Docker 默认） |
| `python -m app sync` | 执行一次增量同步 |
| `python -m app sync --force` | 强制全量刷新已看记录与评分 |
| `python -m app check` | 只检测本地文件增删（不联网、不改动） |
| `python -m app render` | 只用现有数据重建网页（零网络） |
| `python -m app init-config` | 生成 `config.yaml` 示例 |

## 四、HTTP API

启用 `auth.password` 后，除 `/login`、`/api/login`、`/api/health`、图标/Manifest 与可选的 `/api/notify` 外均需登录会话 Cookie；`X-Api-Token` 可用于管理接口。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/login` | 登录页 |
| POST | `/api/login` | 校验访问密码并下发会话 Cookie；失败过多返回 429 + `Retry-After` |
| POST | `/api/logout` | 清除会话 Cookie |
| GET | `/` | 电影库网页（未登录重定向到 `/login`） |
| GET | `/posters/{sid}.webp` | 海报（`?v={mtime_ns}` 版本化 URL 可长缓存） |
| GET | `/media/{sid}` | 影片流，支持 `Range` / `HEAD`；`?download=1` 附件下载 |
| GET | `/subtitles/{sid}/{n}.vtt` | 字幕（服务端转 WebVTT） |
| GET | `/static/movi-player/0.4.1/*` | 内置解码播放器静态资源（白名单） |
| GET | `/api/status` | 同步状态、统计与最近一次同步摘要 |
| GET | `/api/data-version` | 轻量数据摘要（ETag 与影片数），供前端轮询变更 |
| GET | `/api/movies` | 电影数据 JSON |
| GET | `/icon.svg`、`/icon-192.png`、`/icon-512.png`、`/apple-touch-icon.png`、`/favicon.ico`、`/manifest.webmanifest` | 站点图标与 Web App Manifest（公开） |
| GET | `/api/health` | 健康检查（始终公开） |
| POST | `/api/sync` | 手动同步，`{"mode": "all\|local\|online\|posters", "force": false}`，需 `X-Api-Token` 或已登录 |
| POST | `/api/notify` | 文件变化通知钩子，需开启 notifier 与 `X-Notify-Token` |

`POST /api/sync` 示例：

```bash
curl -X POST http://<主机IP>:8080/api/sync \
  -H "X-Api-Token: 你的token" \
  -H "Content-Type: application/json" \
  -d '{"mode": "local", "force": false}'
```

## 五、常见操作提示

- **新加影片后立刻可见**：等待定时同步，或在页面点「↻ 同步 → 仅同步本地」；新海报会随本次同步下载并回写 `cover`。
- **修改 `id_overrides` / `manual_entries` / `poster_overrides`**：重启容器或触发一次同步，覆盖会自动纠正错配并清理旧孤立条目。
- **数据更新不会滞后**：定时或手动同步后，打开中的页面通过自动/手动刷新获取最新数据；新打开页面因 `index.html` ETag 变化取到新版，海报文件更新后 URL 的 `?v=` 版本变化，浏览器自动取新版。
- **日志排查**：`docker logs -f movievault` 查看 `[sync]` 阶段耗时、`[poster]` 海报补齐与 `[net]` 限流退避记录。
