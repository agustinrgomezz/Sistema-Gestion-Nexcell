# Multi-stage build para producción
FROM python:3.11-slim as builder

# Instalar dependencias de build
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    default-libmysqlclient-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copiar requirements y código
COPY requirements.txt .
COPY nexcell_ai/ ./nexcell_ai/

# Instalar en directorio aislado
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


# --- Stage 2: Runtime ---
FROM python:3.11-slim

# Instalar runtime deps (libmysqlclient para asyncmy)
RUN apt-get update && apt-get install -y --no-install-recommends \
    default-libmysqlclient-dev \
    curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash app

WORKDIR /app

# Copiar dependencias instaladas
COPY --from=builder /install /usr/local

# Copiar código de la aplicación
COPY --chown=app:app nexcell_ai/ ./nexcell_ai/
COPY --chown=app:app config/ ./config/

# Cambiar a usuario no-root
USER app

# Exponer puerto
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health || exit 1

# Comando producción (sin reload)
CMD ["uvicorn", "nexcell_ai.main:app", "--host", "0.0.0.0", "--port", "8000"]