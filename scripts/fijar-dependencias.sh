#!/usr/bin/env bash
# Regenera requirements.txt y requirements-dev.txt (versiones exactas y hashes) a partir de los .in.
# Universales: valen igual para la imagen de Linux y para el ejecutable de Windows.
#   scripts/fijar-dependencias.sh            # respeta las versiones ya fijadas si siguen valiendo
#   scripts/fijar-dependencias.sh --upgrade  # sube todo a lo último
set -euo pipefail
cd "$(dirname "$0")/.."
UV_IMAGEN="ghcr.io/astral-sh/uv:0.13.9-python3.14-trixie-slim"
for fichero in requirements requirements-dev requirements-interfaz requirements-exe; do
  docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp --tmpfs /tmp:mode=1777 -v "$PWD:/src" -w /src "$UV_IMAGEN" uv \
    pip compile --universal --generate-hashes --python-version 3.11 --no-header --quiet "$@" \
    "$fichero.in" -o "$fichero.txt"
done
