# Testing

[简体中文](../TEST.md) · [English](TEST.md)

Authoritative test results and coverage come from the [latest GitHub Actions run](https://github.com/withwind8/movievault/actions/workflows/ci.yml) (Step Summary and `coverage-report` artifact); no hardcoded numbers are maintained here.

## 1. Running Locally

```bash
python -m pip install -r requirements-dev.txt
pytest                       # full suite
pytest -q                    # concise output
pytest --cov=app --cov-report=term-missing   # with coverage
pytest tests/test_db.py -v   # single file
```

Frontend interaction tests execute the real inline script from `app/templates/index.html` via `node` (minimal DOM stub) and skip automatically if `node` is unavailable. On Linux the symlink-escape test runs; on Windows it is skipped due to permission restrictions.

## 2. Testing Strategy

**All network access is mocked.** Tests never depend on Douban, real accounts, or rate limits:

- `tests/conftest.py` provides `cfg` (minimal config with Douban disabled and no login), `store` (temporary SQLite), and `FakeHTTP` (scriptable fake client recording call sequences).
- Douban responses are preset via `FakeHTTP` (`interests_pages`, `abstracts`, `searches`, `details`, `poster_data`), with exact assertions on call counts and arguments.
- HTTP tests start a real `WebServer` on a local port to verify login, Range, subtitle conversion, gzip/ETag/304 and security headers.
- Frontend smoke tests load the template script in `node` to verify filtering, sorting, playback, subtitles, resume, and the sync button.

## 3. Coverage Matrix

| File | Coverage |
| --- | --- |
| `test_config.py` | Defaults merge, env overrides, `${VAR}` interpolation, coercion, validation (manual entries, poster overrides, log level) |
| `test_scanner.py` | Filename parsing (CN/EN/year/noise), multi-directory scan, exclusions, add/remove diff |
| `test_matcher.py` | Region normalization (Hong Kong/Macao/Taiwan, China), language inference, strict candidate validation, year scoring, manual entries and poster URLs |
| `test_db.py` | CRUD, state, fingerprints, three-source merged view, counts, orphan pruning |
| `test_http_client.py` | Pacing, circuit breaker (one count per logical request), poster circuit bypass, TMDB fallback, log redaction, UA/Referer |
| `test_douban_service.py` | Fingerprint change detection, watched add/remove/rating change, zero-change zero-request, local matching, rating refresh, `sync_my_rating` |
| `test_renderer_server.py` | Slim data injection, versioned posters, atomic render, `LazyRenderer`, API and shutdown race |
| `test_sync.py` | Summary logs (changes / no changes), end-to-end sync engine, override correction and orphan cleanup, modes (mocked network) |
| `test_logutil.py` | Log line format, local timestamp, level filtering |
| `test_auth.py` | Password check, token issue/expiry/tamper/password-change invalidation, cookie attributes, login throttling and memory bound |
| `test_media.py` | Range parsing (valid/unsatisfiable/invalid), path safety and symlink escape rejection, MIME, subtitle discovery/language/dedup/cache, encoding detection, SRT/ASS→WebVTT |
| `test_player_http.py` | Endpoint auth before/after login, 302/401/429, security headers, Range 206/416, HEAD, download, subtitles, gzip/ETag/304, immutable posters, `/api/sync` & `/api/notify` auth, strict POST validation |
| `test_frontend_js.py` | Player UI: playback, subtitle selection/preference, resume, error fallback/download, sort/filter state, sync button, viewport poster loading |
| `conftest.py` | Shared fixtures and `FakeHTTP` |

## 4. Key Regression Cases

- **Zero change, zero requests**: second watched sync issues only one page-0 request.
- **Incomplete fetch never deletes**: watched entries below 90% fetch coverage are preserved.
- **Rating/comment change detection**: star or comment change updates the fingerprint and triggers incremental sync.
- **Strict title/year validation**: the 1992 "Aladdin" beats the 2019 candidate; "大同" (2015) never matches "天下大同" (2012).
- **Regional naming compliance**: `香港/台湾/澳门` normalize to `中国香港/中国台湾/中国澳门`.
- **Orphan cleanup**: correcting a mismatch removes the stale movie and poster from the database and page.
- **Poster anti-hotlinking & immediate visibility**: undownloaded posters never use remote URLs; downloaded posters immediately write back `cover` with a versioned URL.
- **Shutdown race**: concurrent natural `serve_forever` exit and external `shutdown()` must not raise.
- **Auth guarantees**: unauthenticated access is blocked, password changes invalidate sessions, throttling is bounded and expires.
- **Path traversal defense**: `/media` resolves only registered relative paths, rejecting absolute paths, `..`, and symlink escapes.
- **Range semantics & subtitles**: 206 for valid ranges, 416 for unsatisfiable, empty HEAD body; multi-encoding SRT/ASS converted to valid WebVTT.
- **No credential leakage**: HTTP error logs redact `api_key`.
- **Transfer efficiency**: gzip + ETag/304, versioned immutable posters, no unused fields or native lazy-intervention attributes in the index page.

## 5. When Adding or Changing Features

1. Pure logic (parsing/matching/normalization) → parameterized unit tests.
2. Network behavior → preset `FakeHTTP` responses and assert call sequences; never touch the network.
3. Database behavior → use the `store` fixture for an isolated temporary database.
4. HTTP behavior → use real local-port fixtures such as `player_server` to verify headers and status codes.
