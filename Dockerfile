FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    TZ=Asia/Singapore \
    QT_QPA_PLATFORM=offscreen

WORKDIR /app

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates tzdata libgl1 libegl1 libxkbcommon0 libdbus-1-3 \
      libfontconfig1 libglib2.0-0 libxcb-cursor0 \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py ./
RUN python -m py_compile bot.py && echo "syntax ok"

RUN useradd -m -u 10001 bot && mkdir -p /app/jobs /app/store && chown -R bot:bot /app
USER bot

EXPOSE 8080
CMD ["python", "-u", "bot.py"]
