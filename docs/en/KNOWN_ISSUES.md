# Known Issues

[简体中文](../KNOWN_ISSUES.md) · [English](KNOWN_ISSUES.md)

This page lists known limitations of the current release. Features are frozen; these items are not planned for this release.

## 1. Native Playback Depends on Platform Codec Support

The native engine hands the original file directly to the browser `<video>` with no server-side transcoding. Playback depends on browser and OS codecs:

- MP4 (H.264 + AAC) is generally the most reliable;
- MKV containers, HEVC/H.265, 10-bit video and AC3/DTS/EAC3 audio often fail or play silently in most browsers;
- External subtitles are discovered only in the same directory with the same stem as the video; subdirectories are not scanned.

**Workaround**: switch to the built-in decoder engine (see below), or use "Download" and play locally (e.g. VLC, PotPlayer, IINA); alternatively keep MP4 copies.

## 2. Built-in Decoder Is Experimental and Unstable

The built-in decoder is based on self-hosted movi-player (WASM + WebCodecs, with remote fonts removed and streaming optimizations). It can decode MKV/HEVC/multiple audio tracks/AC3/DTS in-browser, but:

- it is **experimental**: black frames, stuttering, A/V desync or load failures may occur depending on browser version, GPU/driver and codec combination;
- requires Chrome / Edge 110+ with `wasm-unsafe-eval` and blob Workers allowed (CSP permits them); Safari / Firefox support is limited;
- first switch loads a ~1 MB JS + WASM bundle on demand and may take time on slow networks; timeouts fall back to the native engine;
- every playback starts with the native engine and **no engine preference is remembered**; switching preserves the resume position.

**Workaround**: stay on the native engine by default; fall back to native or download if the built-in decoder misbehaves; do not rely on it for critical viewing.

## 3. Lossy Subtitle Conversion

- External SRT / ASS / SSA files are converted to WebVTT by the server, keeping text and basic timing only; complex ASS effects (drawing, transforms, precise positioning, font styling) are lost;
- The built-in decoder's ASS effect support is limited and not pixel-identical to libass;
- Encoding detection covers UTF-8 / UTF-16 / GB18030 / Big5; rare encodings may render incorrectly.

**Workaround**: prefer SRT or lightly styled ASS; use a local player with the original subtitle file when effects matter.

## 4. Unofficial Douban Endpoints

Metadata, watched entries and posters rely on unofficial Douban endpoints, which may change, rate-limit or return 403:

- automatic matching uses strict title+year validation and prefers "unmatched" over a wrong match;
- titles not listed on Douban can be added offline via `manual_entries`; restricted posters can be supplied via `poster_overrides` (local image or external URL) or an optional TMDB API key.

**Workaround**: follow "Manual Catalog Entries & Poster Fallbacks" in the [Deployment Guide](DEPLOY.md) and back up `./data/` regularly.

## 5. 8-Hour Offset in Some Container Manager Log Columns

Log content uses the container `TZ` (default `Asia/Shanghai`) and is correct local time; some container manager UIs display Docker's UTC metadata timestamp directly, making the time column appear 8 hours earlier. This display behavior comes from the UI and cannot be changed inside the container.

**Workaround**: rely on the local timestamp at the start of each log line (e.g. `[YYYY-MM-DD HH:MM:SS] [sync] ...`).

## 6. Console Warnings from Reverse Proxy Headers

If an HTTPS reverse proxy injects a `Permissions-Policy` header containing unrecognized legacy features (`browsing-topics`, `run-ad-action`, `join-ad-interest-group`, `attribution-reporting`), the browser console logs `Error with Permissions-Policy header: Unrecognized feature`. The application does not set this header and cannot override externally injected headers.

**Workaround**: remove those legacy features in the reverse proxy and forward `Content-Encoding`, `ETag`, `Vary` and `Cache-Control`.

## 7. Other Boundaries

- Single-user design with no multi-user RBAC; public exposure requires an access password and an HTTPS reverse proxy (see [Security](SECURITY.md)).
- Media streams send `Cache-Control: private, max-age=3600`; if the local file behind a `subject_id` is replaced, browsers may reuse the cached copy for up to an hour. Reloading the page or clearing browser cache resolves it.
- No ffmpeg or server-side transcoding, so there is no live audio-only transcoding or server-side track selection; audio track switching happens in-browser via the built-in decoder.
