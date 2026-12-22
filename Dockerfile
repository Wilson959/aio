FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        libarchive-tools \
        p7zip-full \
        unrar-free \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY bot.py .

RUN mkdir -p /var/data/accounts /var/data/jobs /var/data/inbox

VOLUME ["/var/data"]
CMD ["python", "-u", "bot.py"]
