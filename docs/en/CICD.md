# CI/CD & Build

[简体中文](../CICD.md) · [English](CICD.md)

## 1. Requirements

- **Local development**: Python 3.11+ (3.11 recommended), pip.
- **Docker build**: Docker 20.10+ or a compatible builder; image based on `python:3.11-slim`, supporting `linux/amd64` and `linux/arm64`.
- **Runtime dependencies**: PyYAML only; dev/test dependencies are in `requirements-dev.txt` (pytest, pytest-cov).

## 2. GitHub Actions Workflow

`.github/workflows/ci.yml` triggers on pushes / PRs to `master` or `main`, and on `v*` tag pushes:

1. **Pytest + Coverage**: installs dependencies on Python 3.11, runs `pytest -q --cov=app --cov-report=term-missing --cov-report=xml --cov-report=html`, uploads the `coverage-report` artifact and writes a Step Summary.
2. **Build & Push Image** (after tests pass, non-PR): builds and pushes to GHCR via `setup-buildx-action` + `build-push-action`, with GHA cache and OCI label metadata.
3. **Docker Hub (optional)**: configure `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` in repository Settings → Secrets and variables → Actions to also push there.

Permissions: `contents: read`, `packages: write`; `GITHUB_TOKEN` is provided automatically.

### Build Version Rules

Computed by [scripts/version.sh](../../scripts/version.sh) and injected into the image at build time via `MOVIEVAULT_VERSION` (shown below "Log out" in the UI and in the HTTP `Server` header, also recorded as the OCI `org.opencontainers.image.version` label):

| Scenario | Application version | Image tag |
| --- | --- | --- |
| Current commit carries a `v*` release tag | The tag itself (ignoring `+` and anything after, e.g. `v1.0.0`) | `v1.0.0` |
| Previous version is `v1.0.0`, 3 commits since | `v1.0.0+3-<7-char-short-sha>` | `v1.0.0-3-<7-char-short-sha>` |
| Before the first release (no `v*` tag yet) | `v0.0.0+<total commits from initial commit to HEAD>-<7-char-short-sha>` | `v0.0.0-<total commits>-<7-char-short-sha>` |

Docker image tags cannot contain `+`, so the tag replaces `+` with `-`; the application version, OCI label and UI keep the `+` form. When a version tag points at the current commit, that commit's version is the tag itself (ignoring `+` and after). Local development without an injected version shows `unreleased`.

### Image Tags

| Tag | Trigger |
| --- | --- |
| `latest` | Default branch passes tests |
| `master` / `main` | Branch push |
| `sha-<commit>` | Every non-PR build |
| `<version>` / `<major>.<minor>` | `v*` semantic version tag |
| `<prev>-<x>-<short-sha>` or `<version>` | Every non-PR build per the version rules above (`+` replaced by `-` for Docker) |
| `<DOCKERHUB_USER>/movievault` | When Docker Hub secrets are configured |

## 3. Release Procedure

With features frozen:

1. Run the full local test suite with coverage; ensure a clean working tree.
2. Commit and push to the default branch; wait for both `Pytest + Coverage` and `Build & Push Image` to succeed.
3. Read the `latest` manifest digest from GHCR; production deployments should pin by digest to prevent drift.
4. When pulling through a registry mirror, verify the pulled digest matches the official GHCR digest before tagging and starting the container.
5. Check container health, sync logs, the displayed build version and end-to-end access; after publishing a `v*` tag, update [CHANGELOG.md](../../CHANGELOG.md) and [CHANGELOG.en.md](../../CHANGELOG.en.md). The first release (e.g. `v0.0.1`) lists only `### Added` capabilities with no changes relative to a previous version; subsequent releases move `[Unreleased]` entries into the corresponding version section and record additions, changes and fixes relative to the previous release.

## 4. Local Build (Optional)

Prebuilt images are preferred; build locally only for offline use or development:

```bash
docker build -t movievault:latest .

# Cross-platform build (requires buildx on x86 for ARM)
docker buildx build --platform linux/arm64 -t movievault:arm64 --load .

# Build and start via compose
docker compose up -d --build

# Tag and push manually
docker build --build-arg PIP_INDEX_URL=https://pypi.org/simple -t movievault:latest .
docker tag movievault:latest <your-registry>/movievault:<version>
docker push <your-registry>/movievault:<version>
```

The Dockerfile uses two stages: `builder` installs PyYAML into an isolated prefix, and `runtime` copies only dependencies and code, setting `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1`, `TZ=Asia/Shanghai`, a health check and `EXPOSE 8080`. The `PIP_INDEX_URL` build arg defaults to a Tsinghua mirror and is set to `https://pypi.org/simple` in CI. `.dockerignore` excludes config, data, tests and docs to keep the build context small.

## 5. Local Command Cheat Sheet

```bash
python -m pip install -r requirements-dev.txt
pytest -q --cov=app --cov-report=term-missing
python -m app serve
python -m app sync
```
