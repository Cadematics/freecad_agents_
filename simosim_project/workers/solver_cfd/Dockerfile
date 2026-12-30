FROM opencfd/openfoam-default:2406

USER root
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    libpq-dev \
    libgl1 \
    libxrender1 \
    && rm -rf /var/lib/apt/lists/*

COPY workers/solver_cfd/requirements.txt .
RUN pip3 install --no-cache-dir --break-system-packages -r requirements.txt

COPY api/ ./api/
COPY workers/ ./workers/

ENV PYTHONPATH=/app