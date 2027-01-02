# Changelog

[简体中文](CHANGELOG.md) · [English](CHANGELOG.en.md)

This project follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The first release is `0.0.1`, which lists only the capabilities included in the initial release, with no changes relative to a previous version; subsequent releases record differences from the previous release. Versioning rules are described in [CI/CD & Build](docs/en/CICD.md). All other documentation describes the current state only.

## [Unreleased]

### Fixed
- Fixed re-released/imported films using their latest mainland-China release (re-release) date as the earliest release date (for example WALL·E was recorded as the 2026-08-19 re-release instead of 2008-06-27): Douban's `pubdate` only reports the latest mainland release, and it was not validated against the film's original year. Douban's `pubdate` and the corrected earliest release date are now stored separately; when `pubdate` is later than the original year, the earliest day-precision theatrical date across countries/regions is resolved via Wikidata (matched exactly by Douban film ID, excluding premiere/festival venues), and when no reliable date is available the date is cleared so sorting falls back to the original year instead of the re-release date. The first sync after upgrading fixes all existing data, including wrong dates already stored in local databases.
- Fixed upgrade migrations stopping early on the old fingerprint and re-fetching only the first two pages of watched/wish records: forced syncs and migrations now page through the full list, and incomplete pulls no longer record migration completion or sync state so the next sync retries automatically.
- Fixed bulk media-type backfill hitting Douban's detail-API IP rate limit (HTTP 400 `subject_ip_rate_limit`): type backfill now uses the `subject_abstract` endpoint (which reliably returns `subtype`/`is_tv` without bulk rate limiting), failures stay unchecked for the next retry, and manual entries created before the upgrade also get their configured media type (movie by default) and release date backfilled offline.

### Changed
- "Recently watched" and "Recently wished" now sort by second-precision record timestamps (deterministic order even for multiple records on the same day); dates in the UI are still displayed at day precision. The first online sync after upgrading automatically re-fetches watched and wish records once to fill in precise timestamps.

### Added
- Keyword search is now an all-fields fuzzy search: it covers title, original title, directors, actors, genres, countries/regions, languages, year, release date, duration, summary, comments, wish notes, record dates, folders and every other stored field delivered to the frontend; multiple space-separated keywords must all match, ignoring case and common punctuation.
- Year sorting ("Year") now uses the exact release date: when a title has multiple release dates, the earliest one is used, and titles without a release date fall back to the year; the first online sync after upgrading backfills release dates for existing data.
- Distinguish movies from TV series: record and show the media type (movie / TV series), display a "TV Series" badge on cards and in the player, and add a single-select "All types" filter (movie / TV series). Existing local data is backfilled automatically during the first online sync after upgrading.
- Sync and display the Douban "want to watch" list (rexxar `status=mark`): incrementally fetch wish dates and notes, and include movies that only exist in the wish list; the "watch status" filter now offers watched / wish / unwatched as a single-select choice, the stats bar shows the wish count, sorting adds "Recently wished", and cards show a wish badge with date.

## [0.0.2] - 2026-12-31

### Added
- Added a "My Rating" filter (multi-select: 5–1 stars and no rating) and a "My Rating" sort option, both placed right after the Douban rating controls.

### Changed
- Login logs and login failure throttling now record the real client IP: direct connections use the peer address; when the request comes from a loopback/private address (Docker gateway or local reverse proxy), `X-Forwarded-For` / `X-Real-IP` are resolved right-to-left to the first public address, and headers from public direct clients are ignored.
- `docker-compose.yml` now defaults to host networking so both direct and reverse-proxied access log the real client IP; the bridge + port-mapping option is kept commented out for switching, with deployment, configuration, security docs and the env example updated.

### Fixed
- Fixed the toolbar collapsing too early on initial upward scroll, which left blank space above the card grid; it now collapses only after the top of the card grid has scrolled past the viewport top.
- Fixed the unresponsive filter button after the toolbar auto-reveals on phones/narrow screens: the open filter panel and toolbar are no longer collapsed by scroll anchoring when the panel increases toolbar height.
- Fixed the sort row on phones/narrow screens: the sort label is no longer squeezed into vertical text that increases row height, and the sort buttons scroll horizontally within the container instead of widening the page.

## [0.0.1] - 2026-12-27

### Added
- Automatic and manual data refresh: lightweight version polling while the page is visible updates the list in place without reloading; manual refresh via button and mobile pull-to-refresh, preserving search, filters, sorting and scroll position.
- Build-time version display in the UI (injected by CI), unified browser/page/iOS home-screen icons, a Web App Manifest and iOS safe-area support.
- Multi-dimensional filters (rating/decade/country/language/genre/watch status/source/folder), keyword search, sorting, card grid, infinite scroll and scroll-back-to-first-card on sort changes.
- Native web player and optional built-in decoder engine (self-hosted movi-player, WASM + WebCodecs) for MKV, multiple audio tracks, AC3/DTS and external subtitle labels; native `<video>` is the default and engine preference is not remembered. Includes a single open-ended Range connection, a 2 MB sliding window and codec-based software decoding.
- Multi-directory local movie scanning and filename parsing, incremental Douban watched entries and ratings, local posters, SQLite storage and scheduled sync.
- Strict title+year candidate validation to avoid substring mismatches; `manual_entries` for offline cataloging of titles absent from Douban; `poster_overrides` local/external image fallbacks and optional TMDB API key lookup; orphan metadata and poster cleanup.
- Transfer and caching: slim index payload (frontend-used fields only), gzip, ETag/304, versioned poster URLs (`?v={mtime_ns}`) with immutable long-term caching, viewport-based poster loading and atomic writes for posters and `index.html`.
- Access control and configuration validation: login (HMAC session cookie + per-IP failure throttling), `Cache-Control: no-store` on login/logout, rejection of invalid or negative `Content-Length`, credential redaction in outbound HTTP error logs, startup config validation and `.env` overrides.
- Network resilience and observability: 403/429 circuit breaking with backoff, separate poster CDN circuit, short-term negative cache for failed details and stage timing logs `[sync]` / `[poster]` / `[net]`.
- Dockerfile / docker-compose, GitHub Actions CI/CD with GHCR image publishing, a bilingual documentation suite (Chinese default) and regression tests covering rendering, server, auth, player and frontend logic.
