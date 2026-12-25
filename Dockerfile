FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    APPIMAGE_EXTRACT_AND_RUN=1 \
    UV_PYTHON=3.11 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    VT_HOME=/app/vt \
    DATA_DIR=/data \
    HOME=/data

ARG VT_REPO=https://github.com/n0stal6ic/VT-PR.git
ARG VT_REF=main
ARG CBGRAM_REPO=https://github.com/abhiadi23/cbgram.git

# toolchain
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends --fix-missing \
        git curl ca-certificates tzdata \
        build-essential pkg-config libffi-dev; \
    rm -rf /var/lib/apt/lists/*

# VT runtime deps; `mediainfo` supplies libmediainfo.so.0 for pymediainfo
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends --fix-missing \
        ffmpeg aria2 p7zip-full mediainfo; \
    command -v ffmpeg; command -v aria2c; command -v 7z; \
    ldconfig -p | grep -q libmediainfo; \
    rm -rf /var/lib/apt/lists/*

# ---- VT-PR, cloned untouched ------------------------------------------------
RUN git clone --depth 1 --branch "$VT_REF" "$VT_REPO" /app/vt

# mkvmerge: Debian package first, bundled AppImage as fallback (now that it exists)
RUN set -eux; \
    if ! apt-get update || ! apt-get install -y --no-install-recommends mkvtoolnix; then \
        echo "mkvtoolnix package unavailable, falling back to bundled AppImage"; \
        apt-get install -y --no-install-recommends libfuse2 || true; \
        install -m 0755 /app/vt/binaries/mkvtoolnix.AppImage /usr/local/bin/mkvmerge; \
    fi; \
    rm -rf /var/lib/apt/lists/*; \
    mkvmerge --version | head -n 1

# binaries/ must hold every external tool: vinetrimmer sets PATH to ./binaries
RUN set -eux; \
    cd /app/vt; \
    rm -rf binaries; mkdir -p binaries; \
    mv linux_binaries/* binaries/; \
    cd binaries; \
    7z x -y ffmpeg-n6.1.7z; \
    cp "$(command -v aria2c)" "$(command -v curl)" .; \
    cp "$(command -v mkvmerge)" .; \
    rm -f mkvtoolnix.AppImage; \
    find . -maxdepth 1 -type f -exec chmod 0755 {} +; \
    ls -la

# VT venv (poetry, in-project so .venv/bin/python is stable)
RUN set -eux; \
    pip install "poetry==1.8.5"; \
    cd /app/vt; \
    poetry config virtualenvs.in-project true; \
    poetry install --no-interaction --no-ansi

# ---- cbgram, cloned untouched, dev workflow per docs ------------------------
RUN set -eux; \
    git clone "$CBGRAM_REPO" /opt/cbgram; \
    cd /opt/cbgram; \
    pip install uv; \
    uv sync --frozen --extra dev || uv sync --extra dev; \
    uv run poe api || echo "poe api failed, continuing"; \
    uv run poe test || echo "poe test failed, continuing"; \
    uv run python -c "import cbgram, cbcrypto; print('cbgram + cbcrypto import ok')"

WORKDIR /app
COPY requirements.txt /app/requirements.txt
COPY bot.py /app/bot.py

# uv venvs have no pip; uv pip targets .venv. Source-installed cbgram stays in place,
# only the bot's extra dependency is added on top.
RUN set -eux; \
    cd /opt/cbgram; \
    uv pip install --python /opt/cbgram/.venv/bin/python PyYAML==6.0.2; \
    uv run python -c "import yaml, cbgram, cbcrypto; print('bot deps ok')"; \
    mkdir -p /data; \
    chmod 0755 /app/bot.py

EXPOSE 8080
CMD ["/opt/cbgram/.venv/bin/python", "/app/bot.py"]
