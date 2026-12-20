FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RENDER_MOUNT_PATH=/var/data

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    p7zip-full \
    unzip \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .

RUN mkdir -p /var/data/inbox /var/data/hits /var/data/buckets/free /var/data/buckets/on_hold /var/data/buckets/dead /var/data/buckets/broken /var/data/work

CMD ["python", "main.py"]
