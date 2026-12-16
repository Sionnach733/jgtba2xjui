# syntax=docker/dockerfile:1
# Base images are pinned by digest; Dependabot proposes digest bumps.

FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

# ---------- build stage: resolve nothing, install exactly what uv.lock says ----------
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# ---------- runtime stage: no uv, no build tools, non-root ----------
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS runtime
# Apply Debian security fixes newer than the pinned base image, then remove pip: the app
# never installs packages at runtime, and pip's vendored libraries (urllib3, msgpack,
# pkg_resources) are otherwise reported as vulnerable dead weight.
# hadolint ignore=DL3005
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
COPY --from=build --chown=root:root /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEATHER_ENVIRONMENT=production \
    WEATHER_DOCS_ENABLED=false
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"]
# Server-level limits (NFR4):
#   --limit-concurrency 1000       a backstop against running out of sockets/memory, not
#                                  throughput control: idle keep-alive connections and the
#                                  health check count too, so a low value would make a busy
#                                  container fail its health check. Real admission control is
#                                  the DB pool (5) plus the proxy/LB in front.
#   --backlog 256                  bounded queue of not-yet-accepted connections
#   --timeout-keep-alive 5         idle keep-alive connections are closed after 5 s
#   --timeout-graceful-shutdown 10 in-flight requests get 10 s on SIGTERM, then exit
#   --h11-max-incomplete-event-size 16384  caps request line + headers at 16 KiB
#   --no-access-log                the app writes its own structured access log (NFR5)
# uvicorn has no request-read timeout (slow-loris): in a deployment the load balancer or
# reverse proxy in front enforces it.
CMD ["uvicorn", "--factory", "weather_api.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-server-header", "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1", \
     "--http", "h11", "--h11-max-incomplete-event-size", "16384", \
     "--limit-concurrency", "1000", "--backlog", "256", \
     "--timeout-keep-alive", "5", "--timeout-graceful-shutdown", "10", \
     "--no-access-log"]
