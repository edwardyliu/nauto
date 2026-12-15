# syntax=docker/dockerfile:1.7
#
# One image for the gateway (`nauto serve`), cluster workers (`nauto worker`), the MCP
# server (`nauto mcp`) and one-off runs (`nauto run ...`). Build:  docker build -t nauto:3 .

# ---------------------------------------------------------------- web UI
FROM node:22-alpine AS ui
WORKDIR /ui
COPY client/package.json client/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY client/index.html client/vite.config.js ./
COPY client/public ./public
COPY client/src ./src
RUN npm run build

# ---------------------------------------------------------------- runtime
# Playwright's image ships the browsers (matching playwright==1.66.0 in uv.lock) and their
# system libraries, plus the unprivileged `pwuser` account.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.10.0 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app
# Dependencies first (cached layer), resolved exactly from the lockfile.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra cluster --extra mcp --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra cluster --extra mcp --no-editable \
 && rm -rf /root/.cache

COPY --from=ui /ui/dist /app/ui

# Scripts created in the web UI and the artifacts workers save live here (named volumes
# in compose.yaml inherit this ownership); the rest of the image stays read-only.
RUN mkdir /scripts /artifacts && chown pwuser:pwuser /scripts /artifacts

# HOME=/tmp lets browsers keep caches on the tmpfs of a read-only container.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    NAUTO_UI_DIR=/app/ui \
    NAUTO_LOG_FORMAT=json

USER pwuser
EXPOSE 5000
ENTRYPOINT ["nauto"]
CMD ["serve", "--host", "0.0.0.0", "--port", "5000"]
