# 安全说明

[简体中文](SECURITY.md) · [English](en/SECURITY.md)

MovieVault 会读取并流式提供本地影片文件，部署时须按本说明加固。架构层面的实现见 [架构说明](ARCHITECTURE.md)。

## 一、已实现的安全控制

- **整站登录**：设置 `auth.password` 后，除 `/login`、`/api/login`、`/api/health` 与可选的 `/api/notify` 外，页面、API、海报、`/media/*` 与 `/subtitles/*` 均需登录。
- **会话管理**：令牌为 `过期时间.HMAC-SHA256`，密钥由密码派生；修改密码后所有旧会话立即失效。Cookie 为 `HttpOnly; SameSite=Lax; Path=/`，HTTPS 场景下可附加 `Secure`（`auth.cookie_secure: true`）。密码与签名比较使用常量时间比较。
- **登录限速**：按来源 IP 计数失败，达到 `max_failed_attempts` 后锁定 `lockout_seconds` 并返回 `429` + `Retry-After`；成功登录清零；限速表内存有界且过期条目自动清理。仅当请求来自回环/内网地址（Docker 网关或本机反向代理）时采信 `X-Forwarded-For` / `X-Real-IP` 中的真实客户端 IP；公网直连忽略转发头。登录日志记录解析后的真实客户端 IP。Docker bridge 端口映射（`docker-proxy`）会把直连来源改写为网桥网关地址，应用层无法还原，推荐使用 `docker-compose.yml` 默认的 host 网络模式。
- **管理接口鉴权**：`POST /api/sync` 需 `X-Api-Token` 或已登录会话；`POST /api/notify` 需开启 notifier 且校验 `X-Notify-Token`（务必设置非空 token）。请求体上限 64KB，并严格校验 `Content-Length` 与 JSON 字段类型。
- **路径安全**：`/media/{sid}` 与 `/subtitles/{sid}/{n}.vtt` 只按数据库登记的**相对路径**定位，拒绝绝对路径、`..`、Windows 盘符与符号链接逃逸出 `library.paths`；字幕大小上限 8MB；静态资源使用文件名白名单。
- **响应安全头**：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`、CSP（`default-src 'self'`，仅允许同源资源；为满足内置解码器允许 `wasm-unsafe-eval` 与 `blob:` Worker），登录/退出接口 `Cache-Control: no-store`。
- **凭据保护**：出站 HTTP 日志对 `api_key`、`token` 等查询参数脱敏；`config.yaml` 与 `.env` 已加入 `.gitignore`，密码可通过环境变量注入，不写入代码库。
- **输入校验**：启动时校验端口、调度、认证、网络、手动条目与海报覆盖配置；非法配置快速失败。

## 二、公网暴露前检查清单

1. **必须设置 `auth.password`**（建议使用足够长的随机串，可用 `MOVIEVAULT_AUTH_PASSWORD` 注入）。未设置时 `GET /`、`/api/movies`、`/posters/*`、`/media/*` 会公开整个电影库、观影记录与影片文件。
2. **必须置于 HTTPS 反向代理之后**，并设置 `auth.cookie_secure: true`；不要直接把 8080 暴露到公网（明文密码可被嗅探）。同时建议设置 `server.api_token` 与 `notifier.notify_token`，关闭不需要的 `/api/notify`。
3. 反向代理应透传 `Content-Encoding`、`ETag`、`Vary` 与 `Cache-Control`；如代理自行下发 `Permissions-Policy`，请移除浏览器不识别的旧特性（如 `browsing-topics`、`run-ad-action`、`join-ad-interest-group`、`attribution-reporting`）。
4. 限制来源 IP 与请求频率；仅映射必要端口；影片目录以只读方式挂载（`:ro`），`config.yaml` 只读挂载。
5. `/api/status` 会返回同步状态、统计与最近一次同步摘要（包含相对文件名与错误信息），仅在登录后可见；`/api/health` 始终公开但不包含敏感数据。
6. 保持镜像更新：按 [CI/CD 文档](CICD.md) 校验 digest 后升级，数据卷与配置独立持久化。

## 三、已知边界

- 会话令牌为无状态签名串，无法在服务端单独吊销某一个会话；通过修改密码可使全部会话失效。
- `MOVIEVAULT_INSECURE_SSL=1` 会关闭出站 HTTPS 证书校验，仅用于缺少 CA 证书的精简容器，不应在生产环境启用。
- 应用不实现细粒度多用户与角色权限；设计目标是单用户私人电影库。

## 四、报告安全问题

请通过仓库的 GitHub Security Advisory（ privately report a vulnerability）提交问题，包含复现步骤、影响范围和建议修复方式；请勿在公开 Issue 中披露未修复的漏洞细节。
