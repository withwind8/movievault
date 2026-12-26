# Changelog

[简体中文](CHANGELOG.md) · [English](CHANGELOG.en.md)

All notable changes to this project are documented here, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). No official release has been published yet; all changes are collected under `[Unreleased]`. The first release and subsequent versioning rules are described in [CI/CD & Build](docs/en/CICD.md). All other documentation describes the current state only.

## [Unreleased]

### Added
- Automatic and manual data refresh: lightweight version polling while the page is visible updates the list in place without reloading; manual refresh via button and mobile pull-to-refresh.
- Build-time version display in the UI (injected by CI), unified browser/page/iOS home-screen icons and a Web App Manifest.
- Multi-dimensional filters (rating/decade/country/language/genre/watch status/source/folder), sorting, card grid and infinite scroll.
- Native web player and optional built-in decoder engine (self-hosted movi-player, WASM + WebCodecs) for MKV, multiple audio tracks, AC3/DTS and external subtitle labels; native `<video>` remains the default and engine preference is not remembered.
- Multi-directory local movie scanning and filename parsing, incremental Douban watched entries and ratings, local posters, SQLite storage and scheduled sync.
- Strict title+year candidate validation to prevent substring mismatches; `manual_entries` for offline cataloging of titles absent from Douban; `poster_overrides` local/external image fallbacks and optional TMDB API key lookup.
- Orphan metadata cleanup (no local file and no watched record) including associated posters.
- Stage timing and network backoff logs: `[sync]` / `[poster]` / `[net]`.
- Access login (HMAC session cookie + per-IP failure throttling), `.env` overrides, Dockerfile / docker-compose and GitHub Actions CI/CD with GHCR image publishing.

### Changed
- Slim index payload to frontend-used fields with gzip and ETag/304; versioned poster URLs (`?v={mtime_ns}`) support immutable long-term caching; viewport-based "viewport + 1 row" poster loading without inline load callbacks.
- Built-in decoder: remove remote fonts, software-decode AC3/DTS by codec, skip HEAD probing when `filesize` is known, stream over a single open-ended Range connection with a 2 MB sliding window; completely remove JASSUB.
- Count retries within one 403/429 logical request as a single circuit event and bypass the API circuit for poster CDN downloads; short-term negative cache for failed details.
- Run poster backfill in all sync modes and write `cover_url` back immediately after download.
- Write posters and `index.html` atomically to avoid readers seeing partially written files; close file handles when inspecting legacy HTML poster files.
- Resolve default template paths relative to the module; align HTTP `Server` version with `__version__`; move `LazyRenderer` into `app/renderer.py`.
- Filter log output by `logging.level`; honor `sync_my_rating=false` as configured.
- Clean up stale comments and introduce a bilingual documentation suite (Chinese default), split into deployment, user guide, architecture, testing, CI/CD, configuration, security and known issues.

### Security
- Reject negative or invalid `Content-Length` and strictly validate the `force` field on `/api/sync`; add `Cache-Control: no-store` to login/logout responses.
- Redact `api_key`, `token` and similar query parameters from outbound HTTP error logs to prevent TMDB API key leakage.
- Bound login failure throttling memory and expire stale entries to resist random-IP exhaustion.
- Validate `manual_entries` (unique, non-numeric synthetic IDs), `poster_overrides`, `network.poster_workers`, `circuit_threshold`, `retries` and `logging.level` at startup.

### Fixed
- HEAD probe stalls, excessive Range connections, false unhealthy health checks; stale mismatched entries remaining on the page after correction; poster photo pages saved as HTML and hotlink failures.

### Tests
- Regression tests for negative `Content-Length`, credential redaction, throttling memory bound, configuration validation, atomic rendering, log levels and `sync_my_rating`.
