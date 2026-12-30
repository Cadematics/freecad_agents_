FROM python:3.11-slim

WORKDIR /app

# Runtime libs required by Gmsh and OpenCASCADE (headless)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    libgl1 \
    libglu1-mesa \
    libxrender1 \
    libxcursor1 \
    libxft2 \
    libxinerama1 \
    libsm6 \
    libice6 \
    && rm -rf /var/lib/apt/lists/*

COPY workers/cad_mesher/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY api/ ./api/
COPY workers/ ./workers/

ENV PYTHONPATH=/app
