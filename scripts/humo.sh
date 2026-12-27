#!/usr/bin/env bash
# Prueba de humo de la imagen con el mismo endurecimiento que en producción (solo lectura, sin
# capacidades): arranca sana, sirve la página y la API responde.
# Con HUMO_YOUTUBE=1 además descarga de verdad un vídeo corto en todos los formatos.
set -euo pipefail
IMAGEN="${IMAGEN:-bajamar:candidata}"
PUERTO="${PUERTO:-8039}"
NOMBRE="humo-bajamar-$$"
BASE="http://127.0.0.1:$PUERTO"

limpiar() {
  docker container rm --force "$NOMBRE" >/dev/null 2>&1 || true
  docker volume rm --force "$NOMBRE" >/dev/null 2>&1 || true
}
trap limpiar EXIT

docker run -d --name "$NOMBRE" -p "127.0.0.1:$PUERTO:8030" --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges:true -v "$NOMBRE:/trabajo" "$IMAGEN" >/dev/null

for _ in $(seq 1 30); do
  curl -fsS "$BASE/api/estado" >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS "$BASE/api/estado"
echo
curl -fsS "$BASE/" | grep -q '<title>Bajamar</title>'
curl -fsS "$BASE/app.js" >/dev/null
codigo=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
  -d '{"url":"https://vimeo.com/1","formato":"mp3"}' "$BASE/api/trabajos")
test "$codigo" = 400

leer() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

if [ "${HUMO_YOUTUBE:-0}" = 1 ]; then
  for formato in mp4 mp3 m4a wav; do
    id=$(curl -fsS -X POST -H 'Content-Type: application/json' \
      -d "{\"url\":\"https://youtu.be/jNQXAC9IVRw\",\"formato\":\"$formato\"}" "$BASE/api/trabajos" |
      leer 'd["id"]')
    estado=""
    for _ in $(seq 1 120); do
      estado=$(curl -fsS "$BASE/api/trabajos/$id" | leer 'd["estado"], d.get("error") or ""')
      case "$estado" in listo* | error*) break ;; esac
      sleep 1
    done
    echo "$formato: $estado"
    case "$estado" in
      listo*) ;;
      *) exit 1 ;;
    esac
    bytes=$(curl -fsS "$BASE/api/trabajos/$id/archivo" | wc -c)
    test "$bytes" -gt 10000
    test "$(curl -s -o /dev/null -w '%{http_code}' "$BASE/api/trabajos/$id/archivo")" = 404
  done
  # Entregado todo, no queda nada en disco.
  test -z "$(docker exec "$NOMBRE" find /trabajo -mindepth 1 -name 't-*')"
fi

test "$(docker inspect -f '{{.Config.User}}' "$NOMBRE")" = bajamar
echo "Prueba de humo correcta"
