# Multi-stage build:
#   base    -- deps + package source, shared by the test and runtime stages
#   test    -- runs the pytest suite inside the container (`make test`)
#   runtime -- the exporter image (default target of a plain `docker build`)

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY pyproject.toml README.md ./
COPY penumbra ./penumbra

# --- test stage: install dev extras + run the suite in the container ---
FROM base AS test

COPY tests ./tests
RUN pip install --no-cache-dir -e ".[dev]"
CMD ["python", "-m", "pytest", "tests", "-v"]

# --- runtime stage (last, so a plain `docker build .` yields the exporter) ---
FROM base AS runtime

RUN pip install --no-cache-dir .

# Prometheus /metrics port (override with PENUMBRA_PORT).
EXPOSE 9915

# The Motion Blinds gateway speaks UDP on the LAN; run with --network host so
# the exporter has L2 reach to the gateway for discovery/multicast.
ENTRYPOINT ["penumbra"]
