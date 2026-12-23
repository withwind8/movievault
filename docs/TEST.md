# 测试说明

## 运行

```bash
python -m pip install -r requirements-dev.txt
pytest                       # 全部测试
pytest -q                    # 简洁输出
pytest --cov=app --cov-report=term-missing   # 覆盖率
pytest tests/test_db.py -v   # 单个文件
```

## 最新测试结果（2026-12-23）

| 项目 | 结果 |
| --- | --- |
| 测试总数 | 65 passed, 0 failed |
| 覆盖率 | **75%**（1478 语句 / 368 未覆盖） |
| 执行环境 | Python 3.13 本地实测；CI 使用 Python 3.11 |
| 命令 | `pytest -q --cov=app --cov-report=term-missing` |

按模块覆盖率：

| 模块 | 覆盖率 |
| --- | --- |
| `app/renderer.py` | 98% |
| `app/db.py` | 95% |
| `app/scanner.py` | 95% |
| `app/models.py` | 94% |
| `app/matcher.py` | 92% |
| `app/config.py` | 89% |
| `app/sync.py` | 85% |
| `app/http_client.py` | 78% |
| `app/douban_service.py` | 76% |
| `app/server.py` | 65% |
| `app/__main__.py` / `app/scheduler.py` | 0%（CLI 入口与守护线程，通过真实容器端到端验证） |

每次 push / PR 由 `.github/workflows/ci.yml` 自动执行上述命令，覆盖率报告以 Artifact 和 Step Summary 形式保留。

**CI 验证（2026-12-23，run `51333571506`）**：`Pytest + Coverage`（65 passed，75% coverage）与 `Build & Push Image` 均 `success`，`coverage-report` Artifact 已上传；成功后自动发布的 GHCR 镜像 `ghcr.io/withwind8/movievault:latest` 已验证可匿名拉取。

## 测试哲学

**所有网络访问都被 mock**，测试不依赖豆瓣、不需要真实账号、不会因为限流而失败。核心手段：

- `tests/conftest.py` 提供 `cfg`（douban 关闭的最小配置）、`store`（临时 SQLite）、`FakeHTTP`（可编排的假客户端）。
- 需要豆瓣数据时用 `FakeHTTP` 预置 `interests_pages` / `abstracts` / `searches`，精确验证调用次数与参数。

## 覆盖矩阵

| 文件 | 覆盖内容 |
| --- | --- |
| `test_config.py` | 默认值合并、环境变量覆盖、`${VAR}` 插值、类型强制转换、配置校验 |
| `test_scanner.py` | 文件名解析（中英/年份/噪声）、多目录扫描、排除目录、增删 diff |
| `test_matcher.py` | 地区规范化（港澳台合规）、语言推断、权威 ID 覆盖、年份打分选片 |
| `test_db.py` | 增删改查、状态存取、指纹、三源合并视图、统计 |
| `test_http_client.py` | 请求节奏、熔断、重试、空结果 vs 网络失败、UA/Referer |
| `test_douban_service.py` | 指纹变化检测、已看增/删/改评分、零变化零请求、本地匹配、评分刷新 |
| `test_renderer_server.py` | 数据注入、本地海报优先、API 端点、鉴权 |
| `test_sync.py` | 同步摘要日志（有变化 / 无变化）、同步引擎端到端（mock 网络） |
| `test_logutil.py` | 日志行格式与本地时间戳 |

## 关键回归用例

- **零变化零请求**：第二次同步已看记录时，`FakeHTTP.calls` 必须只有第 0 页一次。
- **改评价检测**：同一 sid 星级/短评变化 → 指纹变化 → 触发增量。
- **年份错配防护**：1992 版《阿拉丁》必须胜过 2019 版候选。
- **港澳台合规**：`香港/台湾/澳门` 归一为 `中国香港/中国台湾/中国澳门`。
- **海报防盗链**：未下载的海报不写远程 URL，前端走占位图。
- **服务关闭竞态**：`serve_forever` 自然退出与外部 `shutdown()` 并发调用时不得出现 `NoneType.server_close`。

## 新增功能时

1. 纯逻辑（解析/匹配/规范化）→ 加参数化测试。
2. 涉及网络 → 用 `FakeHTTP` 预置响应，断言调用序列。
3. 涉及数据库 → 用 `store` fixture，每个测试独立临时库。
