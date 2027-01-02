# Deployment Guide

[简体中文](../DEPLOY.md) · [English](DEPLOY.md)

MovieVault runs on any Docker-capable host (Linux server, mini PC, NAS) or directly with Python. Using the CI-published image is recommended; no local build is required.

## 1. Prerequisites

- A host movie directory, e.g. `/srv/movies` (mounted inside the container at `/movies`).
- Your numeric Douban UID (the number in `/people/<UID>/` on your profile URL).
- Docker 20.10+ and Docker Compose v2; or Python 3.11+.

## 2. Docker Deployment (Recommended)

Image tags: `ghcr.io/withwind8/movievault:latest` (latest default branch), `ghcr.io/withwind8/movievault:sha-<commit>` (pinned commit), `ghcr.io/withwind8/movievault:<version>` (version tag). When Docker Hub secrets are configured, images are also pushed there.

```bash
mkdir -p /opt/movievault/data && cd /opt/movievault
curl -fsSLO https://raw.githubusercontent.com/withwind8/movievault/master/config.example.yaml
mv config.example.yaml config.yaml
# Edit config.yaml: douban.user_id, auth.password; keep library.paths as /movies
```

Start the container (replace `/srv/movies` with your real movie directory):

```bash
docker pull ghcr.io/withwind8/movievault:latest
docker run -d --name movievault --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -v "$(pwd)/config.yaml:/app/config.yaml:ro" \
  -v "$(pwd)/data:/data" \
  -v "/srv/movies:/movies:ro" \
  ghcr.io/withwind8/movievault:latest

docker logs -f movievault
```

With Docker Compose, use the repository's `docker-compose.yml` and `.env`:

```bash
cp config.example.yaml config.yaml
cp .env.example .env          # set MOVIELIB_MEDIA to your host movie directory
docker compose up -d
docker compose logs -f movievault
```

The container reads mounted directories as root; ensure the host directory is readable by Docker. `config.yaml` is mounted read-only and `/data` must be persistent.

`docker-compose.yml` offers two network modes and enables **host networking** by default (`network_mode: host`): the container shares the host network namespace, so the app listens on host port 8080 without port mapping, and both direct and reverse-proxied requests can log the real client IP. To use **bridge + port mapping** instead (for example on hosts without host networking, or to customize the host port), follow the comments in the file: comment out `network_mode: host` and uncomment the two `ports` lines. Under bridge mode, Docker port forwarding (`docker-proxy`) rewrites the source of direct non-proxied connections to the bridge gateway (e.g. `172.18.0.1`), so the real direct client IP cannot be recovered at the application layer; reverse-proxy traffic that forwards `X-Forwarded-For` / `X-Real-IP` is unaffected.

### Running with Python Directly

```bash
python -m pip install -r requirements.txt
cp config.example.yaml config.yaml   # set library.paths to your host path
python -m app serve
```

### NAS Container Managers

Upload the project directory to a NAS share (e.g. `/volume1/docker/movievault`), prepare `config.yaml` and `.env` (`MOVIELIB_MEDIA` pointing to your NAS movie directory), then create the project from the existing `docker-compose.yml`.

## 3. Verify & Sign In

```bash
curl http://127.0.0.1:8080/api/health     # {"ok": true, ...} always public
curl -i http://127.0.0.1:8080/api/movies  # 401 {"error": "login_required"} before login
curl -c cookie.txt -X POST http://127.0.0.1:8080/api/login \
  -H "Content-Type: application/json" -d '{"password":"your-password"}'
curl -b cookie.txt http://127.0.0.1:8080/api/movies | head -c 200
```

Open `http://<host-ip>:8080` and enter `auth.password`.

## 4. Sync Schedule & Upgrades

By default a sync runs on startup and then every 6 hours. Configure in `config.yaml`:

```yaml
scheduler:
  mode: cron                 # interval | cron
  cron_at: "03:30"           # cron mode (container local time, default TZ=Asia/Shanghai)
  interval_hours: 6          # interval mode
  run_on_start: true
```

Restart the container after editing: `docker compose restart movievault` (or `docker restart movievault`).

To upgrade (keeping `config.yaml` and `/data`):

```bash
docker compose pull && docker compose up -d
```

Trigger a sync manually via the top-right "↻ Sync" button or the API:

```bash
curl -X POST http://<host-ip>:8080/api/sync \
  -H "X-Api-Token: your-token" \
  -H "Content-Type: application/json" -d '{"mode": "all"}'
```

`mode` accepts `all` (default), `local` (local scan/match/stats + posters for local titles), `online` (Douban watched/ratings/posters only), and `posters` (missing posters library-wide). Add `"force": true` to force a full refresh of watched entries and ratings. Only one sync runs at a time; stage timings and network backoff are written to container logs.

### Optional: File Change Notification

External tools (downloaders, file watchers) can trigger an immediate sync via a webhook:

```yaml
notifier:
  enabled: true
  notify_token: "another-random-string"
```

```bash
curl -X POST http://<host-ip>:8080/api/notify \
  -H "X-Notify-Token: another-random-string"
```

Notifications within `debounce_seconds` are coalesced into one sync. Always set `notify_token`.

## 5. Manual Catalog Entries & Poster Fallbacks

Automatic matching tries `manual_entries` → `id_overrides` → Douban search (strict title+year validation). Implausible candidates are rejected rather than written as wrong matches. After changing overrides, the next sync corrects existing local files and prunes orphan movies (no local file and no watched record) along with their posters.

### Scenario A: Douban has the title but search mismatches

Map a distinctive filename substring to the Douban `subject_id` in `douban.id_overrides` (longest key wins):

```yaml
douban:
  id_overrides:
    "Silent.Night.2002": "1407149"
```

Metadata is still fetched from Douban.

### Scenario B: Title not listed on Douban

Use `douban.manual_entries` to build metadata offline. The synthetic ID must use the `manual_` prefix and must not be purely numeric:

```yaml
douban:
  manual_entries:
    "Datong.2015":
      subject_id: "manual_datong_2015"
      title: "大同"
      original_title: "The Chinese Mayor"
      year: 2015
      genres: ["纪录片"]
      countries: ["中国大陆"]
      directors: ["周浩"]
      duration: "86分钟"
      url: "https://www.imdb.com/title/tt4056808/"
      summary: "Zhou Hao's documentary about Datong, also known as The Chinese Mayor."
```

Optional manual entry fields: `media_type` (`movie` / `tv`, default `movie`) and `release_date` (`YYYY-MM-DD`, use the earliest date when there are multiple release dates).

Manual entries never call Douban details or rating refresh; ratings stay blank rather than borrowing scores from other sites.

### Scenario C: Poster fetch fails

Configure `douban.poster_overrides` in priority order:

1. **Local file (recommended, zero network)**: place the image in `./data/manual_posters/` and set the container path:

   ```yaml
   douban:
     poster_overrides:
       "1302047": "/data/manual_posters/1302047.jpg"
   ```

   Sync validates the image magic bytes and copies it to `./data/posters/{subject_id}.webp`, served via a versioned URL whose cache invalidates automatically on replacement. Survives container and database rebuilds.
2. **External URL**: e.g. `https://image.tmdb.org/t/p/w500/...jpg` or `https://upload.wikimedia.org/...png`; the original extension is preserved for the download and stored locally as `{subject_id}.webp`.
3. **Optional TMDB fallback**: set `network.tmdb_api_key` to look up posters by title + year (±1 year) when Douban details have no cover. Without a key this step is silently skipped.

Standard procedure: verify title/year → use `id_overrides` for mismatches or `manual_entries` for unlisted titles → download a poster into `./data/manual_posters/` → configure `poster_overrides` → trigger a sync and check logs and the page.

## 6. Data & Backup

- `./data/library.db` (SQLite WAL mode, plus `-wal` / `-shm`)
- `./data/posters/*.webp`, `./data/index.html`, `./data/manual_posters/`
- Backup: stop the container and archive `./data/`; restore to the same path.

## 7. HTTPS Reverse Proxy

For public access, place MovieVault behind an HTTPS reverse proxy and set `auth.cookie_secure: true`. The proxy should forward `Content-Encoding`, `ETag`, `Vary` and `Cache-Control`. If the proxy injects `Permissions-Policy`, remove unrecognized legacy features (`browsing-topics`, `run-ad-action`, `join-ad-interest-group`, `attribution-reporting`) to avoid browser console warnings. See [Security](SECURITY.md).

## 8. FAQ

**Q: The page opens but Douban data is missing?**
A: Check `douban.enabled` and `douban.user_id`, then inspect the sync summary and `[net]` backoff lines in container logs. Increase `network.request_delay` and `network.circuit_cooldown` if rate-limited.

**Q: Posters do not show up?**
A: Configure `poster_overrides` pointing to a local file or external URL. You can also place a valid image (>500 bytes) named `{subject_id}.webp` in `./data/posters/`, though that copy is lost if the data volume is recreated.

**Q: Port conflict?**
A: With the default host networking mode, change `server.port` in `config.yaml`; with bridge + port mapping, change `MOVIELIB_HOST_PORT` in `.env` (e.g. `8081`).

**Q: Movie directory path changed?**
A: Update `library.paths` in `config.yaml` and `MOVIELIB_MEDIA` in `.env`, then restart; additions/removals are detected automatically.

**Q: Playback fails or reports "browser cannot play this format"?**
A: Native playback depends on browser codecs. Try the built-in decoder engine, or download the original file. See [Known Issues](KNOWN_ISSUES.md).

**Q: Subtitles do not appear?**
A: Only files in the same directory with the same stem are discovered (e.g. `Movie.mp4` → `Movie.srt`, `Movie.zh.srt`, `Movie.en.ass`). They are converted to WebVTT; complex ASS effects are not preserved.

**Q: Why do some cards lack a "▶ Play" button?**
A: Only titles resolvable to a real local file inside `library.paths` are playable; Douban-only watched entries have no button.

**Q: How do I change or reset the access password?**
A: Change `auth.password` (or `MOVIEVAULT_AUTH_PASSWORD`) and restart; all existing sessions become invalid immediately. Clearing the password disables login (not recommended outside a LAN).

**Q: Container log timestamps differ by 8 hours from log content?**
A: Log content uses the container `TZ` (default `Asia/Shanghai`) and is correct; some container manager UIs display Docker's UTC metadata timestamp directly. Rely on the local time at the start of each log line.
