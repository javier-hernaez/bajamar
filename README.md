# Bajamar

Página web mínima para descargar vídeos de YouTube: pegas el enlace y eliges **MP4** (vídeo),
**MP3**, **M4A** o **WAV** (audio). Muestra el progreso, no guarda nada de lo que se descarga y funciona igual
en un servidor que como programa en el propio ordenador (un `.exe` en Windows).

![Bajamar descargando un vídeo](docs/captura.png)

## Cómo funciona

1. El navegador envía el enlace y el formato. Solo se aceptan vídeos de YouTube: el servidor no
   descarga de otros sitios ni hace peticiones a direcciones arbitrarias.
2. El servidor descarga el vídeo con [yt-dlp](https://github.com/yt-dlp/yt-dlp) y, si hace falta,
   lo pasa por ffmpeg: une vídeo y audio (MP4, sin recodificar) o convierte el audio (MP3, WAV). El M4A
   es el audio tal como lo sirve YouTube, sin volver a comprimirlo.
   La página pregunta el estado cada segundo y enseña el porcentaje, la velocidad y lo que queda.
3. Al terminar, el navegador se descarga el fichero y el servidor lo borra en ese momento.

Hace falta que el servidor descargue primero el vídeo: YouTube ata cada enlace de descarga a la IP
que lo pidió, así que el navegador no puede ir directamente a YouTube.

### Opciones

En un desplegable, para que la página siga siendo pegar y pulsar. Todas son optativas:

- **Desde / Hasta**: quedarse solo con un trozo (`1:30`, `1:02:03` o segundos). En audio el corte es
  exacto; en MP4 cae en el fotograma clave anterior, porque no se recodifica, y puede empezar unos
  segundos antes.
- **Calidad del MP4**: 720p, 480p… por debajo del máximo del servidor, para que ocupe menos.
- **Subtítulos del MP4**: en español o en inglés, incrustados como pista que se activa en el
  reproductor. Se prefieren los escritos por alguien; si no hay, los automáticos de YouTube. Si no
  existen o YouTube no los da, el vídeo se entrega igual y la página lo dice.
- **Quitar patrocinios**: corta la publicidad y la autopromoción que la comunidad de
  [SponsorBlock](https://sponsor.ajay.app/) ha marcado en ese vídeo. Solo se consulta al marcar la
  casilla, y se le envían cuatro caracteres del resumen SHA-256 del identificador, no el vídeo.

La calidad, los subtítulos y los patrocinios se recuerdan en el navegador; el recorte, no. Los MP3 y
M4A llevan título, autor, capítulos y portada.

### Poca carga en el servidor

- **Sin recodificar vídeo**: el MP4 se une con copia de flujos (H.264 + AAC preferidos), casi sin
  CPU. Solo MP3 y WAV pasan por un convertidor de audio, que es barato.
- **Sin base de datos ni dependencias**: Python con la biblioteca estándar y yt-dlp. La página son
  tres ficheros estáticos sin frameworks, que se sirven desde memoria con caché por ETag.
- **El fichero se envía con `sendfile`** (del disco a la red sin pasar por Python).
- **Límites** configurables: descargas simultáneas, cola, descargas por persona, duración, tamaño y
  resolución máximos. Si alguien cierra la página, su descarga se cancela.
- **El disco no se llena**: no se empieza una descarga si las que hay en marcha, en el peor caso, no
  caben en lo que queda libre, ni si ya hay demasiado esperando a que alguien lo recoja.

### Seguridad

- **El servidor lee cada petición entera antes de contestar** y corta la conexión si no está claro
  dónde acaba (`Transfer-Encoding`, dos `Content-Length`…). Lo que quedara sin leer se tomaría por
  otra petición, y por la misma conexión del túnel llegan las de todo el mundo.
- **Topes**: 8 KB y 10 segundos por cuerpo, y 100 conexiones a la vez; a partir de ahí, 503.
- **Por persona es por casa**: en IPv6 se cuenta el bloque /64, que es lo que recibe cada conexión, no
  cada una de sus direcciones. La clave admite diez fallos por cuarto de hora.
- Sin JavaScript de fuera ni en línea (CSP), y HTTPS obligatorio en el navegador que ya haya entrado
  por HTTPS.
- Las dependencias van con su resumen criptográfico, y las imágenes de terceros de las que se copian
  ffmpeg y deno, por huella.

### Privacidad

- No se guarda **nada** sobre las descargas: ni enlaces, ni títulos, ni IP, ni registro de accesos.
  El estado de cada descarga vive en memoria y desaparece al entregarla.
- El fichero solo existe en disco mientras se prepara y espera a que el navegador lo recoja: se borra
  al entregarlo, al cancelar o a los 10 minutos si nadie lo recoge. Al arrancar se vacía la carpeta.
- Ni siquiera el registro dice cuántas descargas ha habido. Solo `BAJAMAR_DEPURAR=1` escribe
  detalles, para diagnosticar un fallo y volver a quitarlo.

## Usarlo en el propio ordenador

Con Python 3.11 o más reciente, [ffmpeg](https://ffmpeg.org/) y [deno](https://deno.com/) en el PATH:

```sh
python -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt
.venv/bin/python -m bajamar --abrir
```

**Windows (.exe)**: el flujo *Ejecutable* de GitHub Actions (a mano, o al crear una etiqueta `v*`)
construye `Bajamar.exe`, un único fichero que ya lleva dentro Python, yt-dlp, ffmpeg y deno. Al
abrirlo arranca en el propio equipo y abre el navegador; para salir, se cierra su ventana.
Se puede construir en cualquier sistema con `python empaquetar/construir.py` (ver el propio script).

## Despliegue en el servidor

```sh
cd deploy
cp .env.example .env    # opcional: clave de acceso y límites
docker compose up -d
```

Escucha en `127.0.0.1:8030`; desde fuera se entra por un túnel de Cloudflare que apunte a
`http://localhost:8030`. El contenedor corre sin root, con el sistema de ficheros en solo lectura y
sin capacidades. `GET /api/estado` responde 200 si todo va bien y 503 si falta ffmpeg o deno, o si
las últimas descargas han fallado seguidas por algo ajeno al vídeo (la señal típica de que YouTube ha
cambiado algo): sirve para un monitor externo.

### CI/CD

| Flujo | Cuándo | Qué hace |
|---|---|---|
| **CI** | push, pull request, lunes | ruff, pruebas (cobertura ≥ 85 %), pip-audit, interfaz en Chromium, gitleaks, Semgrep, imagen, Trivy, prueba de humo; en `main` publica `ghcr.io/…/bajamar:latest` |
| **Actualizar yt-dlp** | cada día | si hay versión nueva de yt-dlp, la prueba, la sube a `main` y `develop` y publica |
| **Ejecutable** | a mano o etiqueta `v*` | construye y prueba `Bajamar.exe` |
| Dependabot | lunes | resto de dependencias, imágenes base y acciones (contra `develop`) |

Watchtower, en el servidor, ve la imagen nueva y reinicia el contenedor en menos de un minuto.

Ramas: el trabajo va en `feature/…` o `fix/…` desde `develop`; `develop` se lleva a `main` para
publicar.

## Configuración

Todo por variables de entorno, todas opcionales (en el servidor, en `deploy/.env`):

| Variable | Por defecto | |
|---|---|---|
| `BAJAMAR_CLAVE` | *(vacía)* | Clave para usar la página. Recomendable si es pública |
| `BAJAMAR_HOST` / `BAJAMAR_PUERTO` | `127.0.0.1` / `8030` | Dónde escucha (`0` = puerto libre) |
| `BAJAMAR_SIMULTANEAS` | `2` | Descargas a la vez |
| `BAJAMAR_MAX_COLA` | `10` | Descargas en marcha o en cola en total |
| `BAJAMAR_MAX_POR_IP` | `2` | Descargas en marcha por persona |
| `BAJAMAR_DURACION_MAX` | `10800` | Duración máxima del vídeo (s) |
| `BAJAMAR_TAMANO_MAX` | `2147483648` | Tamaño máximo descargado de YouTube (bytes) |
| `BAJAMAR_ALTURA_MAX` | `1080` | Resolución máxima del MP4 |
| `BAJAMAR_ESPERA_MAX` | `21474836480` | Bytes listos y sin recoger entre todos; al llegar, no se empiezan más. Una sola persona, como mucho una cuarta parte |
| `BAJAMAR_CADUCIDAD` | `600` | Segundos que espera un fichero listo antes de borrarse |
| `BAJAMAR_ABANDONO` | `300` | Sin noticias del navegador en este tiempo, se cancela |
| `BAJAMAR_CABECERA_IP` | *(vacía)* | Cabecera con la IP real tras un proxy (`CF-Connecting-IP`) |
| `BAJAMAR_DIR_TRABAJO` | temporal del sistema | Carpeta de ficheros en preparación |
| `BAJAMAR_FFMPEG` / `BAJAMAR_DENO` | se buscan solos | Rutas a los binarios |
| `BAJAMAR_YTDLP_OPCIONES` | | Opciones extra para yt-dlp en JSON ([docs/youtube.md](docs/youtube.md)) |
| `BAJAMAR_DEPURAR` | | `1` = registro detallado (incluye enlaces) |

## Cuando YouTube cambia algo

Casi siempre basta con esperar: el flujo *Actualizar yt-dlp* trae la versión que lo arregla en menos
de un día. Qué hacer si corre prisa o no basta: [docs/youtube.md](docs/youtube.md).

## Desarrollo

```
bajamar/
  motor.py       todo lo que depende de YouTube: recetas de formato, opciones y errores de yt-dlp
  opciones.py    qué más se puede pedir: recorte, calidad, subtítulos y patrocinios
  trabajos.py    cola en memoria, límites, cancelación y borrado
  servidor.py    HTTP (biblioteca estándar) y API
  enlaces.py     qué enlaces se aceptan
  config.py      variables de entorno
  static/        la página (HTML, CSS y JS sin dependencias)
tests/           pruebas (pytest; Playwright para la interfaz)
empaquetar/      ejecutable con PyInstaller
deploy/          docker-compose para el servidor
```

Todo corre en contenedores con versiones fijas, igual que en el CI:

```sh
make todo          # lo mismo que el CI antes de publicar
make pruebas       # pruebas + auditoría de dependencias
make interfaz      # la página en Chromium
make youtube       # descarga de verdad de YouTube en todos los formatos
make dependencias  # regenera los requirements*.txt (con hashes) desde los .in
```

API: `POST /api/trabajos {"url", "formato", "opciones"}` → `{"id"}`; `GET /api/trabajos/<id>` (estado
y progreso); `GET /api/trabajos/<id>/archivo`; `DELETE /api/trabajos/<id>`; `GET /api/estado`.
`opciones` es optativo, y todos sus campos también:
`{"inicio": "0:10", "fin": "1:00", "calidad": 720, "subtitulos": "es", "sin_patrocinios": true}`.

## Aviso

Descarga solo contenido que tengas derecho a guardar: tuyo, con licencia libre o con permiso de quien
lo publicó. Las condiciones de YouTube no permiten descargar contenido salvo donde el servicio lo
ofrece.
