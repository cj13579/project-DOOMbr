FROM python:3.12-slim AS assets

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip
WORKDIR /build
COPY build.sh ./
RUN ./build.sh

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY run.py index.html events.js ./
COPY engine/chocolate-doom.js engine/chocolate-doom.wasm engine/default.cfg ./engine/
COPY --from=assets /build/wads/ ./wads/
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8000
CMD ["python", "run.py", "--host", "0.0.0.0", "--event-file", "/data/doom-events.parquet"]
