# 测试说明

## 运行

```bash
python -m pip install -r requirements-dev.txt
pytest                       # 全部测试
pytest -q                    # 简洁输出
pytest --cov=app --cov-report=term-missing   # 覆盖率
pytest tests/test_db.py -v   # 单个文件
```

## 最新测试结果（2026-12-24，权威 ID 纠正、海报补齐、分模式同步与筛选/播放器优化后）

| 项目 | 结果 |
| --- | --- |
| 测试总数 | **129 passed, 1 skipped**（跳过项为 Windows 本地无法创建符号链接的用例，Linux CI 会实际执行） |
| 覆盖率 | **82%**（2097 语句 / 376 未覆盖） |
| 执行环境 | Python 3.13 本地实测；CI 使用 Python 3.11；前端冒烟用例需本机有 `node`（无则自动 skip） |
| 命令 | `pytest -q --cov=app --cov-report=term-missing` |

按模块覆盖率：

| 模块 | 覆盖率 |
| --- | --- |
| `app/auth.py` | 98% |
| `app/renderer.py` | 98% |
| `app/db.py` | 95% |
| `app/scanner.py` | 95% |
| `app/models.py` | 94% |
| `app/media.py` | 93% |
| `app/config.py` | 90% |
| `app/matcher.py` | 85% |
| `app/sync.py` | 85% |
| `app/server.py` | 83% |
| `app/http_client.py` | 82% |
| `app/douban_service.py` | 85% |
| `app/__main__.py` / `app/scheduler.py` | 0%（CLI 入口与守护线程，通过真实容器端到端验证） |

每次 push / PR 由 `.github/workflows/ci.yml` 自动执行上述命令，覆盖率报告以 Artifact 和 Step Summary 形式保留。

**CI 验证（2026-12-24，run `51524032490`，commit `9b5b80b`）**：`Pytest + Coverage`（**130 passed，82% coverage**，Linux 下符号链接用例实际执行）与 `Build & Push Image` 均 `success`，新镜像已推送 GHCR（`latest`、`master`、`sha-9b5b80b`）。

## 测试哲学

**所有网络访问都被 mock**，测试不依赖豆瓣、不需要真实账号、不会因为限流而失败。核心手段：

- `tests/conftest.py` 提供 `cfg`（douban 关闭、未启用登录的最小配置）、`store`（临时 SQLite）、`FakeHTTP`（可编排的假客户端）。
- 需要豆瓣数据时用 `FakeHTTP` 预置 `interests_pages` / `abstracts` / `searches`，精确验证调用次数与参数。
- 播放器前端测试用 `node` 执行页面内真实脚本（极简 DOM stub），覆盖播放、字幕、进度记忆等交互；HTTP 层用真实本地端口起服务验证登录、Range、字幕转换。

## 覆盖矩阵

| 文件 | 覆盖内容 |
| --- | --- |
| `test_config.py` | 默认值合并、环境变量覆盖、`${VAR}` 插值、类型强制转换、配置校验（含 auth 段校验） |
| `test_scanner.py` | 文件名解析（中英/年份/噪声）、多目录扫描、排除目录、增删 diff |
| `test_matcher.py` | 地区规范化（港澳台合规）、语言推断、权威 ID 覆盖、年份打分选片 |
| `test_db.py` | 增删改查、状态存取、指纹、三源合并视图、统计、`local_files_for_sid` |
| `test_http_client.py` | 请求节奏、熔断、重试、空结果 vs 网络失败、UA/Referer |
| `test_douban_service.py` | 指纹变化检测、已看增/删/改评分、零变化零请求、本地匹配、评分刷新 |
| `test_renderer_server.py` | 数据注入、本地海报优先、播放/字幕元数据与 `AUTH_ENABLED` 注入、API 端点 |
| `test_sync.py` | 同步摘要日志（有变化 / 无变化）、同步引擎端到端、权威 ID 纠正已有错配、缺失海报地址补取、分模式同步（mock 网络） |
| `test_logutil.py` | 日志行格式与本地时间戳 |
| `test_auth.py` | 密码校验、会话令牌签发/过期/篡改/改密失效、Cookie 属性、登录限速与成功清零 |
| `test_media.py` | Range 解析（有效/越界/语法错误）、路径安全与符号链接逃逸拒绝、MIME、字幕发现/语言标签/去重/缓存、编码探测、SRT/ASS→WebVTT |
| `test_player_http.py` | 登录前后各端点权限、302/401、429 锁定、安全响应头、Range 206/416、HEAD、附件下载、字幕 VTT 输出、`/api/sync` 鉴权与 mode 校验、`/api/notify` token |
| `test_frontend_js.py` | 播放器前端交互：播放按钮打开模态、字幕选择与偏好保存、进度保存/续播提示、错误兜底与下载链接、关闭/Esc、排序状态保存、筛选默认/清空/全选、分组排序、播放器单行信息与同步按钮 |

## 关键回归用例

- **零变化零请求**：第二次同步已看记录时，`FakeHTTP.calls` 必须只有第 0 页一次。
- **改评价检测**：同一 sid 星级/短评变化 → 指纹变化 → 触发增量。
- **年份错配防护**：1992 版《阿拉丁》必须胜过 2019 版候选。
- **港澳台合规**：`香港/台湾/澳门` 归一为 `中国香港/中国台湾/中国澳门`。
- **海报防盗链**：未下载的海报不写远程 URL，前端走占位图。
- **服务关闭竞态**：`serve_forever` 自然退出与外部 `shutdown()` 并发调用时不得出现 `NoneType.server_close`。
- **未登录不可达**：启用访问密码后，未登录访问 `/` 应 302 到 `/login`，访问 `/api/movies`、`/media/*`、`/subtitles/*` 应 401；`/api/health` 保持 200。
- **改密即失效**：修改 `auth.password` 后，此前签发的会话令牌必须校验失败。
- **登录限速**：同一 IP 连续失败达到阈值后返回 429 且带 `Retry-After`，锁定期满后可再次尝试；成功登录会清零计数。
- **路径穿越防护**：`/media` 只按 DB 中登记的相对路径定位，拒绝绝对路径、`..`、符号链接逃逸出 `library.paths`。
- **Range 语义**：合法范围返回 206 与正确的 `Content-Range`/`Content-Length`；越界或非法返回 416；`HEAD` 不输出响应体。
- **字幕转换**：GB18030/Big5/UTF-16 编码的 SRT/ASS 均可正确解码并输出为合法 WebVTT。
- **前端播放器**：点击播放不触发卡片跳转；默认选中中文字幕；找不到中文字幕时回退到首个字幕；进度仅在 >10s 时保存并可自动恢复。
- **权威 ID 纠错**：修改 `id_overrides` 后，已登记的本地文件错配会被纠正，且绝不回退到搜索接口。
- **分组排序**：「最近看过」的正序/倒序都把已看影片排在前面；「本地时间」都把有本地文件的影片排在前面。

## 新增功能时

1. 纯逻辑（解析/匹配/规范化）→ 加参数化测试。
2. 涉及网络 → 用 `FakeHTTP` 预置响应，断言调用序列。
3. 涉及数据库 → 用 `store` fixture，每个测试独立临时库。
