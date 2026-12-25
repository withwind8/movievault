# MovieVault · Personal Movie Library

[简体中文](README.md) · [English](README.en.md)

[![CI & Docker Image](https://github.com/withwind8/movievault/actions/workflows/ci.yml/badge.svg)](https://github.com/withwind8/movievault/actions/workflows/ci.yml)
[![GHCR](https://img.shields.io/badge/ghcr.io-withwind8%2Fmovievault-blue?logo=docker)](https://github.com/withwind8/movievault/pkgs/container/movievault)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue?logo=python)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A lightweight self-hosted movie library: scan local video files, sync Douban "watched" entries and ratings, and serve a filterable, playable movie page with locally hosted posters and incremental updates. The only runtime dependency is PyYAML; everything else uses the Python standard library. No ffmpeg and no server-side transcoding.

---

## Features

- **Local scanning**: multiple directories, configurable extensions/exclusions, Chinese/English title and year parsing.
- **Douban sync**: watched entries (my rating, date, comment), rating refresh, local posters, strict title+year matching to avoid false positives.
- **Manual overrides**: `id_overrides` / `manual_entries` / `poster_overrides` for mismatches, unlisted titles, and missing covers.
- **Rich browsing**: multi-select filters for rating, year, country/region, language, genre, watch status, source and folder; keyword search; saved filter/sort state.
- **Dual playback engines**: HTML5 native `<video>` by default; optional built-in decoder (self-hosted movi-player, WASM + WebCodecs) for MKV, multiple audio tracks, AC3/DTS, HTTP Range seeking, resume, embedded/external subtitles, volume and size memory.
- **Access control**: optional site-wide login (HMAC-signed HttpOnly cookie, per-IP failure throttling), safe media path resolution, CSP and security headers.
- **Incremental scheduling**: periodic sync, manual sync API, file-change webhook; near-zero network requests when nothing changed.
- **Transfer efficiency**: gzip, ETag/304, versioned immutable poster URLs, viewport-based poster loading.

> Features are frozen; this is the release-preparation state. See [Known Issues](docs/en/KNOWN_ISSUES.md).

## Quick Start

Create a directory for `config.yaml` and persistent data, set your numeric Douban UID, host movie path, and access password:

```bash
mkdir -p /opt/movievault/data && cd /opt/movievault
curl -fsSLO https://raw.githubusercontent.com/withwind8/movievault/master/config.example.yaml
mv config.example.yaml config.yaml
# Edit config.yaml: douban.user_id, auth.password; keep library.paths as /movies

docker run -d --name movievault --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/data" \
  -v "/srv/movies:/movies:ro" \
  ghcr.io/withwind8/movievault:latest
```

Open `http://<host-ip>:8080` and sign in with `auth.password`. Docker Compose users can start directly from the repository's `docker-compose.yml`. For Python execution, NAS container managers, HTTPS reverse proxying, upgrades and backups, see the [Deployment Guide](docs/en/DEPLOY.md).

## Basic Usage

| Task | How |
| --- | --- |
| Browse & filter | Cards show watched/local status, my rating and date; toolbar offers multi-dimensional filters, search and sorting |
| Play online | Click "▶ Play"; switch between "Native / Built-in" in the title bar (no engine preference is remembered); a download link is always available |
| Subtitles | Matching `.srt` / `.ass` / `.vtt` files in the same directory are converted to WebVTT and selectable in the player |
| Sync now | "↻ Sync" in the top-right corner, or `POST /api/sync` with `X-Api-Token` / a login session |
| CLI | `python -m app serve` (default), `sync`, `check`, `render`, `init-config`; all accept `--config PATH` |

See the [User Guide](docs/en/USER_GUIDE.md) for the full UI and API reference, and [Configuration](docs/en/CONFIG.md) for every setting.

## Known Issues (Summary)

- Native player support depends on the browser and OS: MP4 (H.264 + AAC) is the most reliable; MKV/HEVC/AC3/DTS often play without audio or fail.
- The built-in decoder is **experimental** and may be unstable for some browser/title combinations. It is off by default and its preference is never remembered; failures fall back to native playback or download.
- External ASS subtitles are converted to WebVTT, losing complex styling; built-in ASS effect support is limited.
- Douban endpoints are unofficial and may change or rate-limit; restricted titles may need `poster_overrides` or manual entries.

Full list and workarounds: [Known Issues](docs/en/KNOWN_ISSUES.md) · [简体中文](docs/KNOWN_ISSUES.md).

## Documentation

| Document | 简体中文 | English |
| --- | --- | --- |
| Deployment Guide | [docs/DEPLOY.md](docs/DEPLOY.md) | [docs/en/DEPLOY.md](docs/en/DEPLOY.md) |
| User Guide | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | [docs/en/USER_GUIDE.md](docs/en/USER_GUIDE.md) |
| Configuration | [docs/CONFIG.md](docs/CONFIG.md) | [docs/en/CONFIG.md](docs/en/CONFIG.md) |
| Architecture | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | [docs/en/ARCHITECTURE.md](docs/en/ARCHITECTURE.md) |
| Testing | [docs/TEST.md](docs/TEST.md) | [docs/en/TEST.md](docs/en/TEST.md) |
| CI/CD & Build | [docs/CICD.md](docs/CICD.md) | [docs/en/CICD.md](docs/en/CICD.md) |
| Security | [docs/SECURITY.md](docs/SECURITY.md) | [docs/en/SECURITY.md](docs/en/SECURITY.md) |
| Known Issues | [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | [docs/en/KNOWN_ISSUES.md](docs/en/KNOWN_ISSUES.md) |
| Changelog | [CHANGELOG.md](CHANGELOG.md) | [CHANGELOG.en.md](CHANGELOG.en.md) |

## License

[MIT License](LICENSE). Movie metadata comes from Douban and is intended for personal cataloging and study only; please respect the applicable terms of service.
