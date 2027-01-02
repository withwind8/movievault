# User Guide

[简体中文](../USER_GUIDE.md) · [English](USER_GUIDE.md)

This guide describes the current UI, playback, sync operations and HTTP API. For installation and settings, see the [Deployment Guide](DEPLOY.md) and [Configuration Reference](CONFIG.md).

## 1. Browsing & Filtering

- **Stats bar**: total titles, locally playable, watched, wish, local unwatched, and average rating.
- **Search**: real-time fuzzy filtering across all stored information, including title, original title, directors, actors, genres, countries/regions, languages, year, release date, duration, summary, comments, wish notes, record dates and folders; case and common punctuation are ignored, and multiple space-separated keywords must all match (across fields, e.g. "Nolan sci-fi").
- **Filter panel**: click "Filter" in the toolbar; each option shows the number of matching titles.
  - Single-select: watch status (watched / wish / unwatched), type (all types / movie / TV series), source (local / Douban-only), rating (≥9/8/7/6, <6, unrated), folder (including parent/child relationships).
  - Multi-select: decade, country/region, language, genre, my rating; selections within a dimension are OR-ed, across dimensions AND-ed.
  - "✕ Clear filters" clears filters and search while keeping sort order.
- **Sorting**: rating, my rating, year, title, recently watched, recently wished, local file time; clicking the same option again reverses direction. "Year" sorts by the earliest release date (the earliest date across regions is used; Douban re-release/import dates are corrected to the earliest theatrical release, falling back to the original year when no accurate date can be confirmed); "Recently watched" and "Recently wished" sort by second-precision record timestamps (dates in the UI are still displayed at day precision), and like "Local file time" always place titles with such data first.
- **Cards**: poster, title, year, Douban rating, TV-series badge, watched badge, my star rating and watch date, wish badge and date, local badge. Clicking a card opens its Douban page (or the configured external URL for manual entries); clicking "▶ Play" opens the player.
- **Loading**: infinite scroll with a "Load more" fallback; posters load on demand by viewport.
- **Saved state**: search, filters, sort, player volume and subtitle preference are stored in browser `localStorage`; playback engine preference is not saved.
- **Data refresh** (without reloading the page):
  - Automatic: while the page is visible, a tiny version probe (`/api/data-version`, ~60 B) runs every 60 seconds; full movie data is fetched and applied in place only when the digest changes. Returning to the foreground or regaining connectivity also triggers a check (subject to a 10-second minimum interval); polling pauses while hidden or while the player is open.
  - Manual: click "↻ Refresh" next to the result count, or pull down from the top of the page on mobile (the whole interface follows your finger and springs back smoothly on release). Search, filters, sort and scroll position are preserved.
- **Version display**: the build version injected at image build time appears below "Log out" on the right (local development shows `unreleased`).
- **Icons & Home Screen**: browser tab, in-page brand mark and iOS Safari "Add to Home Screen" share one icon set (SVG / PNG / ICO + Web App Manifest). As an iOS home-screen web app, the page background blends into the status bar without a white separator; visible top chrome avoids the notch and home indicator, while the card stream may extend into the status bar area once the toolbar collapses.

## 2. Web Player

The title bar shows title, year, rating, director and cast, plus engine switch, subtitle selector, download link, fit/restore, close, and a bottom-right resize handle. Press `Esc` to close.

### Native Engine (Default)

Hands the media stream directly to the browser `<video>`: lowest power usage and fastest startup. Codec support depends on the browser and OS. MP4 (H.264 + AAC) is the most reliable; MKV/HEVC/AC3/DTS may play silently or fail. An error message and a download link are shown on failure.

### Built-in Decoder Engine (Experimental)

Loads the self-hosted movi-player (WASM + WebCodecs) on demand: handles MKV containers, HEVC 10-bit, multiple audio tracks, and AC3/EAC3/DTS audio; streams over a single open-ended HTTP Range connection with a 2 MB sliding window and no server-side transcoding. Requires Chrome / Edge 110+ with `wasm-unsafe-eval` and blob Workers allowed; load failures or timeouts fall back to the native engine.

Switching engines preserves the resume position. Each playback starts with the native engine and **no engine preference is remembered**. If neither engine works, use "Download" to play locally. See [Known Issues](KNOWN_ISSUES.md).

### Subtitles

- Automatically discovers files in the **same directory with the same stem**: `Movie.srt`, `Movie.zh.srt`, `Movie.en.ass`, `Movie.chs.vtt`, etc.; subdirectories are not scanned.
- SRT / ASS / SSA are converted to WebVTT by the server, with UTF-8 (with BOM) / UTF-16 / GB18030 / Big5 detection; external tracks are labelled "外置 · ..." (external). Complex ASS effects are not preserved.
- The built-in decoder can also render embedded tracks, selectable from the subtitle menu.

## 3. Sync & CLI

A sync runs "local scan → Douban watched/wish/ratings → posters → orphan cleanup → page rebuild" as one flow; only one sync runs at a time.

- **UI button**: "↻ Sync" menu offers "All / Local only / Online only / Posters only", shows a summary on completion and refreshes data in place (no page reload).
- **CLI** (all accept `--config PATH` or `MOVIEVAULT_CONFIG`):

| Command | Purpose |
| --- | --- |
| `python -m app serve` | Start web server + scheduler (Docker default) |
| `python -m app sync` | Run one incremental sync |
| `python -m app sync --force` | Force a full refresh of watched/wish entries and ratings |
| `python -m app check` | Report local file additions/removals (no network, no writes) |
| `python -m app render` | Rebuild the page from existing data (no network) |
| `python -m app init-config` | Create a sample `config.yaml` |

## 4. HTTP API

With `auth.password` enabled, all endpoints except `/login`, `/api/login`, `/api/health`, icons/Manifest and the optional `/api/notify` require a session cookie. `X-Api-Token` can authenticate management endpoints.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/login` | Login page |
| POST | `/api/login` | Verify password and issue session cookie; 429 + `Retry-After` after repeated failures |
| POST | `/api/logout` | Clear session cookie |
| GET | `/` | Library page (redirects to `/login` when unauthenticated) |
| GET | `/posters/{sid}.webp` | Poster (`?v={mtime_ns}` versioned URLs are cacheable long-term) |
| GET | `/media/{sid}` | Video stream with `Range` / `HEAD`; `?download=1` forces download |
| GET | `/subtitles/{sid}/{n}.vtt` | Subtitle converted to WebVTT |
| GET | `/static/movi-player/0.4.1/*` | Built-in decoder assets (whitelist) |
| GET | `/api/status` | Sync status, counts and last sync summary |
| GET | `/api/data-version` | Lightweight data digest (ETag and title count) for refresh polling |
| GET | `/api/movies` | Movie data JSON |
| GET | `/icon.svg`, `/icon-192.png`, `/icon-512.png`, `/apple-touch-icon.png`, `/favicon.ico`, `/manifest.webmanifest` | Site icons and Web App Manifest (public) |
| GET | `/api/health` | Health check (always public) |
| POST | `/api/sync` | Manual sync: `{"mode": "all\|local\|online\|posters", "force": false}`; requires `X-Api-Token` or login |
| POST | `/api/notify` | File-change webhook; requires notifier enabled and `X-Notify-Token` |

Example:

```bash
curl -X POST http://<host-ip>:8080/api/sync \
  -H "X-Api-Token: your-token" \
  -H "Content-Type: application/json" \
  -d '{"mode": "local", "force": false}'
```

## 5. Operational Tips

- **New files appear immediately**: wait for the scheduled sync, or use "↻ Sync → Local only"; missing posters are downloaded and written back to `cover` in the same run.
- **After editing `id_overrides` / `manual_entries` / `poster_overrides`**: restart or trigger a sync; overrides correct mismatches and prune obsolete orphan entries.
- **Updates are never stale**: open pages pick up changes via automatic/manual refresh; newly opened pages fetch the updated `index.html` (ETag changes on rebuild), and replaced posters get a new `?v=` version so browsers fetch them automatically.
- **Log inspection**: `docker logs -f movievault` shows `[sync]` stage timings, `[poster]` poster downloads, and `[net]` rate-limit backoff.
