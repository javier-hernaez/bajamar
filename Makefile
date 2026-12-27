# Todo se ejecuta en contenedores con versiones fijas: lo mismo aquí que en el CI.
#   make todo      → lo que hace el CI antes de publicar (pruebas, seguridad, imagen, Trivy, humo)
#   make youtube   → descarga de verdad de YouTube (dice si YouTube ha cambiado algo)
#   make local     → arranca Bajamar en este equipo (necesita ffmpeg y deno en el PATH)

IMAGEN      ?= bajamar:candidata
DEV         ?= bajamar:dev
# Fijadas por huella: Trivy recibe el socket de Docker, y todas corren donde se publica la imagen.
PLAYWRIGHT  := mcr.microsoft.com/playwright/python:v1.65.2-noble@sha256:38dd67fc654b56b3cba611e4c8eb71cd33750e1cd29eea2a5dc00b484817a75f
GITLEAKS    := ghcr.io/gitleaks/gitleaks:v8.28.0@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854
SEMGREP     := semgrep/semgrep:1.140.0@sha256:4372a1de903521f9f10f877b6caf15d150d17e1ca592582682c8d02b77cbd4f6
TRIVY       := aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb
COMO_YO     := -u "$$(id -u):$$(id -g)" -e HOME=/tmp
MONTAR      := -v "$$PWD:/src" -w /src

.PHONY: todo dev-imagen lint pruebas youtube interfaz seguridad imagen trivy humo dependencias local

todo: lint pruebas interfaz seguridad imagen trivy humo

dev-imagen:
	docker build --target dev -t $(DEV) .

lint: dev-imagen
	docker run --rm $(COMO_YO) $(MONTAR) $(DEV) sh -c "ruff check --no-cache . && ruff format --no-cache --check ."

pruebas: dev-imagen
	docker run --rm $(COMO_YO) $(MONTAR) -e COVERAGE_FILE=/tmp/.coverage $(DEV) \
		python -m pytest -p no:cacheprovider --cov
	docker run --rm $(COMO_YO) $(MONTAR) $(DEV) \
		pip-audit --strict --require-hashes --disable-pip -r requirements.txt

youtube: dev-imagen
	docker run --rm $(COMO_YO) $(MONTAR) -e BAJAMAR_PRUEBA_YOUTUBE=1 $(DEV) \
		python -m pytest -p no:cacheprovider -m youtube -v

interfaz:
	docker run --rm --ipc=host -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -v "$$PWD:/src:ro" -w /src $(PLAYWRIGHT) sh -c "\
		pip install -q --user --break-system-packages --no-warn-script-location \
			--require-hashes -r requirements-interfaz.txt && \
		python -m pytest -p no:cacheprovider -v tests/test_interfaz.py"

seguridad:
	docker run --rm -v "$$PWD:/repo" $(GITLEAKS) git /repo --redact --no-banner --exit-code 1
	docker run --rm -v "$$PWD:/src" $(SEMGREP) semgrep scan --error --metrics=off \
		--config p/owasp-top-ten --config p/python --config p/javascript \
		--config p/dockerfile --config p/github-actions

imagen:
	docker build --target runtime -t $(IMAGEN) \
		--build-arg BAJAMAR_VERSION=$$(git rev-parse --short HEAD 2>/dev/null || echo dev) .

# Los extractores de yt-dlp llevan escritas claves públicas de las API de otros sitios (p. ej. Shahid):
# el buscador de secretos las confunde con credenciales. Se salta solo esa carpeta; el análisis de
# vulnerabilidades del paquete yt-dlp sigue haciéndose.
trivy:
	docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v trivy-cache:/root/.cache/trivy $(TRIVY) \
		image --quiet --timeout 15m --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 --format table \
		--skip-dirs "**/site-packages/yt_dlp/extractor" $(IMAGEN)

humo:
	IMAGEN=$(IMAGEN) scripts/humo.sh

dependencias:
	scripts/fijar-dependencias.sh

local:
	python3 -m bajamar --abrir
