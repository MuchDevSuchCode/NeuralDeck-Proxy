# The image the chat's coding tools run in: run_python, workspace_run, git,
# lint, format and tests. Built by the deck (the tag carries a hash of this
# file, so editing it builds a fresh image) and run with no network, a CPU
# and memory cap, a read-only root and a short timeout; nothing in it can
# reach the deck, the proxy or the LAN. Node comes from the official image
# so the base stays python:3.12-slim.
FROM node:24-slim AS node
FROM python:3.12-slim
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && \
    ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx && \
    ln -s ../lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack && \
    apt-get update && apt-get install -y --no-install-recommends git shellcheck sqlite3 ca-certificates && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir numpy pandas sympy matplotlib requests pyyaml pytest ruff black && \
    npm install -g --no-audit --no-fund prettier && npm cache clean --force && \
    useradd -m -u 65534 -o sandbox 2>/dev/null || true
ENV MPLBACKEND=Agg PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NO_COLOR=1
WORKDIR /tmp
USER 65534
