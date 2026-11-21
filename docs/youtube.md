# Cuando YouTube cambia algo

YouTube cambia de vez en cuando cómo entrega los vídeos (firmas, retos en JavaScript, clientes
permitidos…). Toda esa parte la resuelve [yt-dlp](https://github.com/yt-dlp/yt-dlp), que suele
publicar el arreglo en horas. En Bajamar todo lo que depende de YouTube está en un solo sitio:
`bajamar/motor.py` y la versión de yt-dlp en `requirements.in`.

## Cómo se nota

- La página dice «No se pudo descargar. Si pasa con todos los vídeos…» o «YouTube está bloqueando
  las descargas desde este servidor».
- `GET /api/estado` devuelve **503** con `averias_seguidas` ≥ 3 (tres descargas seguidas fallidas por
  algo que no depende del vídeo). Un monitor que mire esa dirección avisa solo.
- `make youtube` (o el paso «Descarga real de YouTube» del CI) falla.

## 1. Esperar a la actualización automática (lo normal)

El flujo **Actualizar yt-dlp** mira cada día si hay versión nueva en PyPI; si la hay, pasa las
pruebas, la sube a `main` y `develop` y publica la imagen. Watchtower la despliega en un minuto.

Para no esperar a su hora: GitHub → Actions → *Actualizar yt-dlp* → *Run workflow*.

## 2. Actualizar a mano

```sh
# en requirements.in: yt-dlp[default]==<versión nueva>
make dependencias      # regenera requirements.txt con hashes (yt-dlp-ejs se ajusta solo)
make youtube           # comprueba que vuelve a descargar
git commit -am "Actualiza yt-dlp a <versión>" && git push
```

Si el arreglo solo está aún en la versión *nightly* de yt-dlp, se puede fijar igual
(`yt-dlp[default]==2026.11.20.232656.dev0`) y `make dependencias` la resuelve.

## 3. Salir del paso sin tocar código

`BAJAMAR_YTDLP_OPCIONES` añade opciones de yt-dlp (las mismas claves que la API de Python de
yt-dlp, en JSON) por encima de las de `motor.py`. Se pone en `deploy/.env` y se reinicia:
`docker compose up -d`. Lo habitual en los avisos de yt-dlp es cambiar el cliente de YouTube:

```sh
BAJAMAR_YTDLP_OPCIONES={"extractor_args": {"youtube": {"player_client": ["tv", "web_safari"]}}}
```

Otras que pueden hacer falta:

- Cookies de una cuenta (vídeos con restricción de edad, o si YouTube bloquea la IP del servidor):
  exportar `cookies.txt`, montarlo en el contenedor y `{"cookiefile": "/cookies.txt"}`.
  Mejor una cuenta secundaria: YouTube puede suspender cuentas que descargan mucho.
- Permitir que yt-dlp descargue de internet la última versión del código que resuelve el reto
  de JavaScript: `{"remote_components": ["ejs:github"]}`.

Para ver qué está pasando, `BAJAMAR_DEPURAR=1` escribe en el registro todos los mensajes de yt-dlp
(`docker compose logs -f`). Incluyen enlaces: quitarlo al terminar.

## 4. Cambiar el código

En `bajamar/motor.py`:

- `recetas()`: qué formatos se piden a YouTube y cómo se convierten (cadena `format`,
  `format_sort`, postprocesadores de ffmpeg).
- `MotorYtDlp._opciones()`: las opciones con las que se llama a yt-dlp.
- `_ERRORES`: cómo se traducen los mensajes de yt-dlp a la página. Si aparece un mensaje nuevo
  que depende del vídeo y no del servicio, añadirlo aquí evita que cuente como avería.

Las pruebas de `tests/test_motor.py` cubren esa parte sin red; `make youtube` la prueba de verdad.

## deno y ffmpeg

yt-dlp necesita un intérprete de JavaScript (deno) para el reto de YouTube y ffmpeg para unir y
convertir. Sus versiones están en el `Dockerfile` (y en `.github/workflows/ejecutable.yml` para
Windows); Dependabot propone las nuevas imágenes cada semana.
