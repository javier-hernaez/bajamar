# syntax=docker/dockerfile:1.7
#   docker build -t bajamar .                 # imagen de producción
#   docker build --target dev -t bajamar:dev . # con las herramientas de pruebas

# ffmpeg y ffprobe estáticos (unir vídeo y audio, convertir a MP3/WAV) y deno (yt-dlp lo usa para
# resolver el reto de JavaScript de YouTube). Binarios sueltos: sin cientos de bibliotecas del sistema.
# Fijadas por huella: aunque alguien se haga con esas cuentas y cambie la etiqueta, aquí no entra nada.
FROM mwader/static-ffmpeg:9.1@sha256:dd09509d8c2152bfa601c8c20e3dd166bde906d37951b9f7e8bbd922267f5ac9 AS ffmpeg
FROM denoland/deno:bin-2.9.8@sha256:b507583d3c68ba69f3ed2ce5969ae5b8b70f43421c781279c7aea06435263543 AS deno

# --- Base: Python + binarios -------------------------------------------------------------------------
FROM python:3.14-slim-trixie AS base
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH
RUN apt-get update \
 && apt-get upgrade -y \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ffmpeg /ffmpeg /ffprobe /usr/local/bin/
COPY --from=deno /deno /usr/local/bin/deno
RUN python -m venv /opt/venv
WORKDIR /app

# --- Dependencias, verificadas por hash --------------------------------------------------------------
FROM base AS deps
COPY requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes --no-deps -r /tmp/requirements.txt

# --- Pruebas (CI y desarrollo); no se publica --------------------------------------------------------
FROM deps AS dev
COPY requirements-dev.txt /tmp/requirements-dev.txt
RUN pip install --require-hashes --no-deps -r /tmp/requirements-dev.txt
WORKDIR /src
ENV HOME=/tmp
USER 65534:65534
CMD ["python", "-m", "pytest"]

# --- Producción --------------------------------------------------------------------------------------
FROM base AS runtime
ARG BAJAMAR_VERSION=dev
ENV BAJAMAR_VERSION=${BAJAMAR_VERSION} \
    BAJAMAR_HOST=0.0.0.0 \
    BAJAMAR_PUERTO=8030 \
    BAJAMAR_DIR_TRABAJO=/trabajo \
    HOME=/tmp \
    DENO_DIR=/tmp/deno \
    DENO_NO_UPDATE_CHECK=1
COPY --from=deps /opt/venv /opt/venv
COPY bajamar ./bajamar
# pip no hace falta en producción y trae sus propias copias de urllib3 y compañía: fuera.
RUN useradd --system --uid 10001 --no-create-home bajamar \
 && mkdir -p /trabajo && chown bajamar /trabajo \
 && /opt/venv/bin/python -m pip uninstall -y -q pip \
 && /usr/local/bin/python -m pip uninstall -y -q pip \
 && python -c "import bajamar.servidor, yt_dlp, yt_dlp_ejs" \
 && ffmpeg -hide_banner -version >/dev/null && deno --version >/dev/null
USER bajamar
EXPOSE 8030
LABEL org.opencontainers.image.title="Bajamar" \
      org.opencontainers.image.description="Descarga vídeos de YouTube en MP4, MP3, M4A o WAV" \
      org.opencontainers.image.source="https://github.com/javier-hernaez/bajamar"
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8030/api/estado', timeout=4)"]
STOPSIGNAL SIGTERM
CMD ["python", "-m", "bajamar"]
