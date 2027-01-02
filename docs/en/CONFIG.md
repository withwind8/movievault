# Configuration Reference

[简体中文](../CONFIG.md) · [English](CONFIG.md)

Configuration lives in `config.yaml` (copied from `config.example.yaml`). Every setting has a default; only override what you need. Configuration is validated at startup and invalid values fail fast with readable errors.

## Precedence & Environment Variables

`environment variables > config.yaml > built-in defaults`

Environment variable naming: `MOVIEVAULT_` + uppercase underscore-joined path; keys containing underscores are matched longest-first. Examples:

| Setting | Environment variable |
| --- | --- |
| `server.port` | `MOVIEVAULT_SERVER_PORT` |
| `douban.user_id` | `MOVIEVAULT_DOUBAN_USER_ID` |
| `library.paths` | `MOVIEVAULT_LIBRARY_PATHS` (comma-separated) |
| `auth.password` | `MOVIEVAULT_AUTH_PASSWORD` (numeric passwords remain strings) |
| `network.tmdb_api_key` | `MOVIEVAULT_NETWORK_TMDB_API_KEY` |

`${VAR}` inside string values is expanded from the environment (e.g. `paths: ["${MEDIA_ROOT}"]`). Additional standalone variables: `MOVIEVAULT_CONFIG` (config file path), `MOVIEVAULT_TEMPLATE` (index template), `MOVIEVAULT_LOGIN_TEMPLATE` (login template). `MOVIEVAULT_INSECURE_SSL=1` disables outbound TLS certificate verification (not recommended).

## library (Local Media)

| Key | Default | Description |
| --- | --- | --- |
| `paths` | `[/movies]` | Container-visible movie directories; mount host paths in Docker |
| `video_extensions` | Common video suffixes | Extensions treated as video files (case-insensitive) |
| `exclude_dirs` | `.git,.workbuddy,posters,movie-vault` | Directory names skipped at any depth |
| `scan_on_start` | `true` | Scan immediately on startup (then follow the scheduler) |

## douban (Account & Manual Entries)

| Key | Default | Description |
| --- | --- | --- |
| `enabled` | `true` | Disable for local-only scanning with no network access |
| `user_id` | empty (required if enabled) | Numeric Douban UID |
| `nickname` | empty | Used in the page subtitle |
| `status` | `done` | Douban status used for watched sync (default `done`); the wish list is always synced with Douban's `mark` status and is unaffected by this option |
| `page_size` | `50` | Entries per page |
| `sync_my_rating` | `true` | Sync my star rating, comment and watch date |
| `id_overrides` | `{}` | `filename keyword: Douban subject_id` (longest key wins) |
| `manual_entries` | `{}` | Offline metadata for titles not listed on Douban (see [Deployment Guide](DEPLOY.md), "Manual Catalog Entries") |
| `poster_overrides` | `{}` | `{subject_id: container-local image path or external URL}` |

Matching priority: `manual_entries` → `id_overrides` → Douban search with strict title/year validation (year difference ≤2; Chinese titles must match exactly, carry only a subtitle/sequel suffix, or be highly similar with a year difference ≤1). Implausible candidates are discarded. After changing overrides, the next sync corrects existing local files and prunes orphan metadata.

Each `manual_entries` `subject_id` must be unique, match `[A-Za-z0-9_-]{1,64}`, and must not be purely numeric (recommended: `manual_<title>_<year>`). Manual entries run fully offline, never call Douban details or rating refresh, and leave ratings blank.

## storage (Data)

| Key | Default | Description |
| --- | --- | --- |
| `data_dir` | `/data` | Data root (SQLite + rendered page); must be persistent |
| `sqlite_name` | `library.db` | Metadata database filename |
| `poster_dir` | `/data/posters` | Poster directory, `{subject_id}.webp` |
| `poster_url_prefix` | `/posters/` | URL prefix used in the rendered page |

## server (Web Server)

| Key | Default | Description |
| --- | --- | --- |
| `host` | `0.0.0.0` | Listen address |
| `port` | `8080` | Listen port |
| `page_title` | `私人电影库` | Page title |
| `page_subtitle` | empty (auto) | Page subtitle |
| `api_token` | empty | Enables `X-Api-Token` on `POST /api/sync` (recommended) |
| `public_base_url` | empty | External URL (log/notification display only) |
| `output_dir` | empty (`data_dir`) | Output directory for `index.html` |

## auth (Access Login, Recommended)

The service reads and streams local video files, so **setting an access password is strongly recommended**.

| Key | Default | Description |
| --- | --- | --- |
| `password` | empty | Empty disables login; otherwise all endpoints except `/login`, `/api/login`, `/api/health` and the notification hook require login |
| `session_days` | `7` | Session lifetime in days (`Max-Age`) |
| `cookie_secure` | `false` | Set `true` behind an HTTPS reverse proxy |
| `max_failed_attempts` | `5` | Failed attempts per IP before temporary lockout |
| `lockout_seconds` | `300` | Lockout duration in seconds (429 + `Retry-After`) |

Session tokens are `expiry.HMAC-SHA256` signed with a password-derived key; changing the password invalidates all sessions immediately. Cookie attributes: `HttpOnly; SameSite=Lax; Path=/` (plus `Secure` when `cookie_secure=true`). The failure table is per source IP and memory-bounded; `X-Forwarded-For` / `X-Real-IP` are honored only when the request comes from a loopback/private address (Docker gateway or local reverse proxy); headers from public direct clients are ignored. Note: Docker bridge port mapping (`docker-proxy`) rewrites the source of direct non-proxied connections to the bridge gateway, so it cannot be recovered from request headers; use the host networking mode enabled by default in `docker-compose.yml` to obtain the real direct client IP.

## scheduler (Scheduling)

| Key | Default | Description |
| --- | --- | --- |
| `enabled` | `true` | Enable background sync |
| `mode` | `interval` | `interval` or `cron` |
| `interval_hours` | `6` | Hours between syncs in `interval` mode |
| `cron_at` | `03:30` | Daily time (HH:MM, container timezone) in `cron` mode |
| `run_on_start` | `true` | Sync once on startup |
| `rating_refresh_days` | `7` | Full local rating refresh interval (days) |
| `rebuild_after_sync` | `true` | Rebuild the page after each sync |

## network (Rate Limiting / HTTP)

| Key | Default | Description |
| --- | --- | --- |
| `timeout` | `25` | Request timeout in seconds |
| `retries` | `3` | Retries per failed request |
| `request_delay` | `0.6` | Base delay between requests (seconds) |
| `delay_jitter` | `0.4` | Maximum random jitter (seconds) |
| `backoff_base` | `2.0` | Exponential backoff base: base·2ⁿ on attempt n |
| `circuit_threshold` | `3` | Consecutive empty/rate-limited responses before cooldown |
| `circuit_cooldown` | `60` | Cooldown duration (seconds) |
| `poster_workers` | `4` | Concurrent poster downloads |
| `user_agents` | `[]` | Custom UA pool (empty uses built-in) |
| `tmdb_api_key` | empty | Optional TMDB API key for poster fallback when Douban details lack a cover |
| `tmdb_poster_size` | `w500` | TMDB poster size (`w500`, `w780`, `original`, ...) |

Retries within one logical request count as a single circuit event; poster CDN downloads bypass the API circuit. Credentials such as `api_key` are redacted from log URLs. Increase `request_delay` and `circuit_cooldown` if rate-limited.

## notifier (File Change Webhook, Optional)

| Key | Default | Description |
| --- | --- | --- |
| `enabled` | `false` | Enable webhook endpoint |
| `webhook_path` | `/api/notify` | POST path |
| `debounce_seconds` | `8` | Coalescing window (seconds) |
| `notify_token` | empty | Requires `X-Notify-Token` when set (always set this) |

## logging

| Key | Default | Description |
| --- | --- | --- |
| `level` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `file` | empty | Empty writes to stdout only (recommended for Docker) |

Each line carries a local timestamp (from `TZ`) and a module tag such as `[sync]`, `[poster]`, `[net]`, `[auth]`, `[web]`.
