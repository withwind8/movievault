# Security

[简体中文](../SECURITY.md) · [English](SECURITY.md)

MovieVault reads and streams local video files; follow this guide when deploying. Implementation details are in [Architecture](ARCHITECTURE.md).

## 1. Implemented Controls

- **Site-wide login**: with `auth.password` set, all endpoints except `/login`, `/api/login`, `/api/health` and the optional `/api/notify` require a session (page, API, posters, `/media/*`, `/subtitles/*`).
- **Sessions**: tokens are `expiry.HMAC-SHA256` signed with a password-derived key; changing the password invalidates all sessions immediately. Cookies are `HttpOnly; SameSite=Lax; Path=/`, with `Secure` added when `auth.cookie_secure: true`. Password and signature checks use constant-time comparison.
- **Login throttling**: failures are counted per source IP; reaching `max_failed_attempts` locks for `lockout_seconds` with `429` + `Retry-After`. Successful login clears the counter; the failure table is memory-bounded and expires entries. `X-Forwarded-For` / `X-Real-IP` are honored only when the request comes from a loopback/private address (Docker gateway or local reverse proxy); headers from public direct clients are ignored. Login logs record the resolved client IP. Docker bridge port mapping (`docker-proxy`) rewrites direct connection sources to the bridge gateway, which the application cannot recover; the host networking mode enabled by default in `docker-compose.yml` is recommended.
- **Management endpoints**: `POST /api/sync` requires `X-Api-Token` or a login session; `POST /api/notify` requires the notifier enabled and a matching `X-Notify-Token` (always set a non-empty token). Request bodies are limited to 64 KB with strict `Content-Length` and field-type validation.
- **Path safety**: `/media/{sid}` and `/subtitles/{sid}/{n}.vtt` resolve only relative paths registered in the database, rejecting absolute paths, `..`, Windows drive letters and symlink escapes outside `library.paths`. Subtitles are capped at 8 MB; static assets use a filename whitelist.
- **Security headers**: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, and CSP (`default-src 'self'`, allowing `wasm-unsafe-eval` and `blob:` Workers for the built-in decoder). Login/logout responses send `Cache-Control: no-store`.
- **Credential protection**: outbound HTTP logs redact `api_key`, `token` and similar query parameters; `config.yaml` and `.env` are gitignored, and the password can be injected via environment variable.
- **Input validation**: startup validates port, scheduler, auth, network, manual entries and poster overrides, failing fast on invalid values.

## 2. Public Exposure Checklist

1. **Always set `auth.password`** (a long random value, optionally injected via `MOVIEVAULT_AUTH_PASSWORD`). Without it, `GET /`, `/api/movies`, `/posters/*` and `/media/*` expose the entire library, watch history and video files.
2. **Use an HTTPS reverse proxy** and set `auth.cookie_secure: true`; never expose port 8080 directly to the internet (passwords would travel in cleartext). Also set `server.api_token` and `notifier.notify_token`, and disable `/api/notify` if unused.
3. Forward `Content-Encoding`, `ETag`, `Vary` and `Cache-Control`. If the proxy injects `Permissions-Policy`, remove unrecognized legacy features (`browsing-topics`, `run-ad-action`, `join-ad-interest-group`, `attribution-reporting`) to avoid browser console warnings.
4. Restrict source IPs and request rates; expose only the necessary port; mount the movie directory (`:ro`) and `config.yaml` read-only.
5. `/api/status` returns sync status, counts and the last sync summary (including relative filenames and errors) and is login-protected; `/api/health` is always public but contains no sensitive data.
6. Keep images updated by verifying the digest as described in [CI/CD](CICD.md); keep data volume and config separate from the image.

## 3. Known Boundaries

- Session tokens are stateless signatures and cannot be individually revoked server-side; changing the password invalidates all sessions.
- `MOVIEVAULT_INSECURE_SSL=1` disables outbound TLS certificate verification and is only intended for minimal containers lacking CA certificates; do not enable it in production.
- There is no multi-user RBAC; MovieVault is designed as a single-user personal library.

## 4. Reporting a Vulnerability

Please report security issues privately via the repository's GitHub Security Advisory, including reproduction steps, impact and suggested mitigation. Do not disclose unpatched vulnerability details in public issues.
