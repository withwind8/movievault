# 测试说明

[简体中文](TEST.md) · [English](en/TEST.md)

测试结果与覆盖率以 [GitHub Actions 最新运行](https://github.com/withwind8/movievault/actions/workflows/ci.yml) 为准（含 Step Summary 与 `coverage-report` Artifact），此处不手工维护数字。

## 一、本地运行

```bash
python -m pip install -r requirements-dev.txt
pytest                       # 全部测试
pytest -q                    # 简洁输出
pytest --cov=app --cov-report=term-missing   # 含覆盖率
pytest tests/test_db.py -v   # 单个文件
```

前端交互用例通过 `node` 执行页面内真实脚本（极简 DOM stub）；本机无 `node` 时自动跳过该项。Linux 下会执行符号链接逃逸用例；Windows 因权限限制会跳过该用例。

## 二、测试策略

**所有网络访问均被 mock**，测试不依赖豆瓣、不需要真实账号、不受限流影响：

- `tests/conftest.py` 提供 `cfg`（douban 关闭、未启用登录的最小配置）、`store`（临时 SQLite）、`FakeHTTP`（可编排假客户端，记录调用序列）。
- 需要豆瓣数据时用 `FakeHTTP` 预置 `interests_pages` / `abstracts` / `searches` / `details` / `poster_data`，精确断言调用次数与参数。
- HTTP 层用真实本地端口启动 `WebServer` 验证登录、Range、字幕转换、gzip/ETag/304 与安全头。
- 前端冒烟测试用 `node` 加载 `app/templates/index.html` 中的脚本，验证筛选、排序、播放、字幕、进度记忆与同步按钮。

## 三、覆盖矩阵

| 文件 | 覆盖内容 |
| --- | --- |
| `test_config.py` | 默认值合并、环境变量覆盖、`${VAR}` 插值、类型强制转换、配置校验（含手动条目/海报兜底/日志级别） |
| `test_scanner.py` | 文件名解析（中英/年份/噪声）、多目录扫描、排除目录、增删 diff |
| `test_matcher.py` | 地区规范化（港澳台合规）、语言推断、严格候选校验、年份打分、手动条目与海报 URL |
| `test_db.py` | 增删改查、状态存取、指纹、三源合并视图、统计、孤立元数据清理 |
| `test_http_client.py` | 请求节奏、熔断（单次请求只计一次）、海报绕过熔断、TMDB 兜底、日志脱敏、UA/Referer |
| `test_douban_service.py` | 指纹变化检测、已看增/删/改评分、零变化零请求、本地匹配、评分刷新、`sync_my_rating` |
| `test_renderer_server.py` | 精简数据注入、版本化海报、原子渲染、`LazyRenderer`、API 与优雅停机竞态 |
| `test_sync.py` | 摘要日志（有变化/无变化）、同步引擎端到端、覆盖纠正与孤立清理、分模式同步（mock 网络） |
| `test_logutil.py` | 日志行格式、本地时间戳、级别过滤 |
| `test_auth.py` | 密码校验、会话签发/过期/篡改/改密失效、Cookie 属性、登录限速与内存上限 |
| `test_media.py` | Range 解析（有效/越界/语法错误）、路径安全与符号链接逃逸拒绝、MIME、字幕发现/语言标签/去重/缓存、编码探测、SRT/ASS→WebVTT |
| `test_player_http.py` | 登录前后各端点权限、302/401/429、安全响应头、Range 206/416、HEAD、下载、字幕、gzip/ETag/304、版本化海报 immutable、`/api/sync` 与 `/api/notify` 鉴权、严格 POST 输入校验 |
| `test_frontend_js.py` | 播放器前端交互：播放、字幕选择与偏好、进度保存/续播、错误兜底与下载、排序/筛选状态、同步按钮、按需海报加载 |
| `conftest.py` | 公共夹具与 `FakeHTTP` |

## 四、关键回归用例

- **零变化零请求**：第二次同步已看记录时，`FakeHTTP.calls` 只有第 0 页一次。
- **抓取不完整不误删**：已看记录覆盖率不足 90% 时不清空旧记录。
- **改评价检测**：同一 sid 星级/短评变化 → 指纹变化 → 触发增量。
- **年份与片名严格校验**：1992 版《阿拉丁》胜过 2019 版；《大同》不误配《天下大同》。
- **港澳台合规**：`香港/台湾/澳门` 归一为 `中国香港/中国台湾/中国澳门`。
- **孤立数据清理**：纠正匹配后旧错配影片及其海报被清理，页面不再展示。
- **海报防盗链与即时生效**：未下载海报不用远程 URL；下载落盘后立即回写 `cover` 并生成版本化 URL。
- **服务关闭竞态**：`serve_forever` 自然退出与外部 `shutdown()` 并发调用时不得抛异常。
- **未登录不可达 / 改密即失效 / 登录限速**：启用访问密码后的核心鉴权保障；限速表内存有界且过期自动清理。
- **路径穿越防护**：`/media` 只按 DB 登记的相对路径定位，拒绝绝对路径、`..` 与符号链接逃逸。
- **Range 语义与字幕转换**：合法范围 206、越界 416、HEAD 无响应体；多编码 SRT/ASS 正确输出 WebVTT。
- **凭据不落日志**：HTTP 错误日志对 `api_key` 脱敏。
- **传输优化**：gzip + ETag/304、版本化海报 immutable、主页面不含未使用字段与原生 lazy 干预属性。

## 五、新增或修改功能时

1. 纯逻辑（解析/匹配/规范化）→ 加参数化测试。
2. 涉及网络 → 用 `FakeHTTP` 预置响应并断言调用序列，不触网。
3. 涉及数据库 → 用 `store` fixture，每个测试独立临时库。
4. 涉及 HTTP 行为 → 用 `player_server` 等真实本地端口夹具验证 headers 与状态码。
