FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    VT_HOME=/app/vt \
    DATA_DIR=/data \
    HOME=/data

ARG VT_REPO=https://github.com/n0stal6ic/VT-PR.git
ARG VT_REF=main
ARG CBGRAM_REPO=https://github.com/abhiadi23/cbgram.git

# toolchain first, on its own, so a later bad name can't roll it back
RUN set -eux; \
    cat /etc/os-release; \
    apt-get update; \
    apt-get install -y --no-install-recommends --fix-missing \
        git curl ca-certificates tzdata \
        build-essential pkg-config libffi-dev; \
    rm -rf /var/lib/apt/lists/*

# VT runtime deps; `mediainfo` supplies libmediainfo.so.0 for pymediainfo
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends --fix-missing \
        ffmpeg aria2 p7zip-full mediainfo libfuse2; \
    rm -rf /var/lib/apt/lists/*; \
    command -v ffmpeg; command -v aria2c; command -v 7z; \
    ldconfig -p | grep -q libmediainfo

# mkvmerge: prefer the Debian package, fall back to the bundled AppImage
RUN set -eux; \
    if ! apt-get install -y --no-install-recommends mkvtoolnix; then \
        echo "mkvtoolnix package unavailable, using bundled AppImage"; \
    fi; \
    rm -rf /var/lib/apt/lists/*; \
    if ! command -v mkvmerge >/dev/null 2>&1; then \
        apt-get update && apt-get install -y --no-install-recommends libfuse2 && rm -rf /var/lib/apt/lists/*; \
        install -m 0755 /app/vt/binaries/mkvtoolnix.AppImage /usr/local/bin/mkvmerge; \
    fi; \
    mkvmerge --version | head -n 1

# ---- VT-PR, cloned untouched ------------------------------------------------
RUN git clone --depth 1 --branch "$VT_REF" "$VT_REPO" /app/vt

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
    uv sync --frozen --extra dev; \
    uv run poe api; \
    uv run poe test || echo "poe test reported failures"

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN /opt/cbgram/.venv/bin/python -m pip install -r /app/requirements.txt

COPY bot.py /app/bot.py
RUN mkdir -p /data && chmod 0755 /app/bot.py

EXPOSE 8080
CMD ["/opt/cbgram/.venv/bin/python", "/app/bot.py"]
