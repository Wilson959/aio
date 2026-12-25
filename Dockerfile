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

# runtime + build deps: VT needs ffmpeg, mkvtoolnix, aria2, mediainfo, 7z
RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates tzdata \
        ffmpeg mkvtoolnix aria2 p7zip-full \
        libmediainfo0v2 libssl3 zlib1g \
        build-essential pkg-config libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# ---- VT-PR, cloned untouched ------------------------------------------------
RUN git clone --depth 1 --branch "$VT_REF" "$VT_REPO" /app/vt

# binaries/ must hold every external tool: vinetrimmer sets PATH to ./binaries
RUN cd /app/vt \
    && rm -rf binaries && mkdir -p binaries \
    && mv linux_binaries/* binaries/ \
    && cd binaries \
    && 7z x -y ffmpeg-n6.1.7z \
    && cp "$(command -v aria2c)" "$(command -v mkvmerge)" "$(command -v curl)" . \
    && find . -maxdepth 1 -type f -exec chmod +x {} +

# VT venv (poetry, in-project so .venv/bin/python is stable)
RUN pip install "poetry==1.8.5" \
    && cd /app/vt \
    && poetry config virtualenvs.in-project true \
    && poetry install --no-interaction --no-ansi

# ---- cbgram, cloned untouched, dev workflow per docs ------------------------
RUN git clone "$CBGRAM_REPO" /opt/cbgram \
    && cd /opt/cbgram \
    && pip install uv \
    && uv sync --frozen --extra dev \
    && (uv run poe api || true) \
    && (uv run poe test || true)

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN /opt/cbgram/.venv/bin/python -m pip install -r /app/requirements.txt

COPY bot.py /app/bot.py
RUN mkdir -p /data && chmod +x /app/bot.py

EXPOSE 8080
CMD ["/opt/cbgram/.venv/bin/python", "/app/bot.py"]
