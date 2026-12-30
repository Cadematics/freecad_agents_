FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /app

# Install Python 3, CalculiX (ccx), and headless rendering libs for PyVista/VTK
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    gcc \
    libpq-dev \
    calculix-ccx \
    libgl1 \
    libxrender1 \
    && rm -rf /var/lib/apt/lists/*

COPY workers/solver_fea/requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

COPY api/ ./api/
COPY workers/ ./workers/

ENV PYTHONPATH=/app