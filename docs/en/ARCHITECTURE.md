# Architecture

[简体中文](../ARCHITECTURE.md) · [English](ARCHITECTURE.md)

MovieVault is a single-process full-stack service: a Python standard-library `ThreadingHTTPServer` serves the web UI and API, SQLite stores metadata, a background daemon handles scheduled sync, and the frontend is a single-file data-injected static page plus self-hosted player assets.

## 1. Data Flow

```
Local movie directories ──scan──┐
                                ├──> SQLite (metadata) ──render──> data/index.html ──> Web server
Douban rexxar API ──────sync────┘         │                                       │
                                       posters ──> data/posters/ ────────────────┘
Scheduler / manual API / file webhook ──> triggers incremental sync
```

Four sources merge by `subject_id`:

- `movies`: Douban metadata or offline `manual_entries`
- `local_files`: relative video paths, parsed titles/years, size and mtime
- `watched`: Douban watched entries (my rating, watch date, comment, tags)
- `wishes`: Douban wish-list entries (wish time, note, tags)

The view outputs only titles with a local file, a watched record or a wish record. Orphan metadata with none of them is pruned during sync and never displayed.

## 2. Module Responsibilities

| Module | Responsibility |
| --- | --- |
| `app/__main__.py` | CLI entry and dependency injection (Store / DoubanHTTP / DoubanService / LazyRenderer / SyncEngine / Scheduler / WebServer) |
| `app/config.py` | Defaults, YAML loading, `${VAR}` interpolation, `MOVIEVAULT_` env overrides and startup validation |
| `app/models.py` | `Movie` / `LocalFile` / `WatchedRecord` / `WishRecord` models and serialization |
| `app/db.py` | Thread-local SQLite connections, write transactions, merged view, orphan pruning |
| `app/scanner.py` | Multi-directory scan, filename parsing (CN/EN title, year, noise words), add/remove diff |
| `app/matcher.py` | Strict title+year candidate validation, scoring, manual entries and poster URL normalization |
| `app/release_dates.py` | Earliest release-date correction: looks up multi-country theatrical dates on Wikidata by Douban film ID, excludes premiere venues and takes the earliest |
| `app/http_client.py` | Douban/TMDB HTTP client: UA rotation, pacing, exponential backoff, circuit cooldown, credential-redacted logs |
| `app/douban_service.py` | Incremental watched/wish sync, local matching and correction, rating refresh, poster URL resolution and concurrent download |
| `app/sync.py` | Sync orchestration (mutex lock, mode dispatch, stage timings and summary logs) |
| `app/renderer.py` | Slim frontend payload, versioned posters, atomic rendering and `LazyRenderer` |
| `app/server.py` | HTTP routing, auth, gzip/ETag/304, tiered caching, media Range streaming, subtitles, static whitelist |
| `app/auth.py` | Password check, HMAC session tokens, bounded per-IP failure throttling |
| `app/media.py` | Safe path resolution, subtitle discovery, SRT/ASS→WebVTT conversion, HTTP Range parsing |
| `app/scheduler.py` | interval / cron background scheduling thread |
| `app/logutil.py` | Unified logs with local timestamps and level filtering |
| `app/templates/` | Index and login HTML templates |
| `app/static/movi-player/0.4.1/` | Self-hosted built-in decoder (remote fonts removed, streaming optimized) |

## 3. Incremental Sync

1. **Watched / wish entries**: fetch page 0 and compare `(total, top fingerprint)`; no change means zero extra requests. Otherwise fetch pages until a page is entirely known with matching fingerprints; never delete records if fetch coverage is below 90%. Watched uses `status=done`; wish uses `status=mark`.
2. **Local files**: diff relative path sets; new files try manual/authoritative IDs first, else search + strict validation; existing files refresh size/mtime only; override changes correct existing mismatches.
3. **Ratings**: watched titles update with their records; local-only titles refresh every `rating_refresh_days`; synthetic manual IDs are skipped.
4. **Metadata backfill & release-date correction**: fetch Douban abstracts for existing titles whose metadata (such as media type) has not been checked yet (per-run cap, pauses after consecutive failures). Douban's `pubdate` only represents the latest mainland-China release (the re-release date for re-released films) and is stored separately as `pubdate`; when it is later than the original year, Wikidata is queried by Douban ID for the earliest day-precision theatrical date across countries/regions (excluding premiere/festival venues) and written to `release_date`; when no reliable date exists it is left empty so sorting falls back to the original year. Results are cached per `pubdate` (`release_checked`) to avoid repeated lookups.
5. **Posters**: local `poster_overrides` → external `poster_overrides` → Douban details → optional TMDB; magic-byte validation, atomic write, immediate `cover_url` write-back.
6. **Cleanup & rebuild**: prune orphan metadata and posters, rebuild `index.html`.

Modes: `all` (default), `local`, `online`, `posters`; `force=true` refreshes watched/wish entries and ratings completely.

## 4. Transfer & Caching

- **Index page**: only frontend-used fields, empty values omitted, compact JSON; gzip results cached by content digest; ETag (`mtime-size`) with 304 support.
- **Posters**: URLs like `/posters/{sid}.webp?v={mtime_ns}`; versioned URLs return `private, max-age=31536000, immutable` and invalidate automatically on replacement; unversioned URLs use `no-cache` + ETag.
- **Frontend**: loads "viewport + 1 row" posters computed from visible columns and card height, incrementally on scroll/resize; does not use native `loading="lazy"`.
- **Static & subtitles**: gzip + ETag + 7-day / 5-minute caching; `/api/status`, `/api/health`, `/login` are `no-store`.
- **Media streaming**: Range 206 / 416 / HEAD, 64 KB chunked writes, HTTP/1.1 Keep-Alive; the built-in decoder uses one open-ended Range connection with a 2 MB sliding window.

Any data update changes the ETag or poster `?v=` version, so cache hits are never stale.

## 5. Security Model

- With `auth.password`, all endpoints except `/login`, `/api/login`, `/api/health` and the optional `/api/notify` require an HMAC-signed HttpOnly session cookie; changing the password invalidates sessions; per-IP failure throttling is bounded in memory.
- Media and subtitles resolve only relative paths registered in the database, rejecting absolute paths, `..`, and symlink escapes outside `library.paths`; static assets use a filename whitelist.
- Security headers on all responses: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, CSP (same-origin only, allowing `wasm-unsafe-eval` and blob Workers).
- Outbound logs redact sensitive query parameters such as `api_key`; management endpoints require `X-Api-Token` or a login session.

See [Security](SECURITY.md).

## 6. Directory Layout

```
movie-vault/
├── app/
│   ├── __main__.py, config.py, models.py, db.py
│   ├── scanner.py, matcher.py, http_client.py, douban_service.py, sync.py
│   ├── renderer.py, server.py, auth.py, media.py, scheduler.py, logutil.py
│   ├── templates/            index.html, login.html
│   └── static/movi-player/0.4.1/
├── tests/                    automated tests (all network mocked)
├── docs/, docs/en/           Chinese and English documentation
├── .github/workflows/ci.yml  tests and image publishing
├── config.example.yaml, .env.example, docker-compose.yml, Dockerfile
├── README.md, README.en.md, CHANGELOG.md, CHANGELOG.en.md, LICENSE
└── requirements.txt, requirements-dev.txt, pytest.ini
```
