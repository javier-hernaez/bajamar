"""Todo lo que depende de cómo sirve YouTube los vídeos está aquí y en yt-dlp.

Cuando YouTube cambia algo, lo normal es que baste con actualizar yt-dlp (requirements.txt; el flujo
«Actualizar yt-dlp» lo hace solo cada día). Si hiciera falta más, se tocan las RECETAS o las opciones
de abajo, o se pasan opciones extra sin cambiar código con BAJAMAR_YTDLP_OPCIONES (ver docs/youtube.md).
"""

from __future__ import annotations

import logging
import shutil
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config
from .enlaces import url_canonica

registro = logging.getLogger("bajamar.motor")

FORMATOS = ("mp4", "mp3", "m4a", "wav")

# Título, autor y portada en los ficheros de audio, para que se vean bien en el reproductor.
_ETIQUETAS: list[dict[str, Any]] = [
    {"key": "FFmpegMetadata", "add_metadata": True},
    {"key": "EmbedThumbnail"},
]
# YouTube sirve la portada en WebP, que muchos reproductores no enseñan.
_PORTADA_JPG = {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"}


def recetas(altura_max: int) -> dict[str, dict[str, Any]]:
    """Qué pedir a YouTube y cómo convertirlo para cada formato de salida."""
    return {
        # Vídeo y audio por separado (así se llega a 1080p) y unidos sin recodificar: casi sin CPU.
        # Se prefiere H.264 + AAC, que abre cualquier reproductor.
        "mp4": {
            "format": "bv*+ba/b",
            "format_sort": [f"res:{altura_max}", "vcodec:h264", "acodec:aac", "ext:mp4:m4a"],
            "merge_output_format": "mp4",
        },
        # Solo la pista de audio, convertida a MP3 VBR (~190 kbit/s) con título, autor y portada.
        "mp3": {
            "format": "ba/b",
            "writethumbnail": True,
            "postprocessors": [
                _PORTADA_JPG,
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "2"},
                *_ETIQUETAS,
            ],
        },
        # El audio AAC tal como lo sirve YouTube: sin volver a comprimir no pierde nada más y no
        # cuesta CPU. Solo se convierte si el vídeo no trae pista AAC.
        "m4a": {
            "format": "ba[ext=m4a]/ba/b",
            "writethumbnail": True,
            "postprocessors": [
                _PORTADA_JPG,
                {"key": "FFmpegExtractAudio", "preferredcodec": "m4a"},
                *_ETIQUETAS,
            ],
        },
        # Audio sin comprimir: decodificar es barato, pero el fichero ocupa ~10 MB por minuto.
        "wav": {
            "format": "ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
        },
    }


_PASOS = {
    "Merger": "Uniendo vídeo y audio",
    "ExtractAudio": "Convirtiendo el audio",
    "FFmpegExtractAudio": "Convirtiendo el audio",
    "Metadata": "Añadiendo título y autor",
    "FFmpegMetadata": "Añadiendo título y autor",
    "EmbedThumbnail": "Añadiendo la portada",
}

# Mensajes de yt-dlp → explicación para quien usa la página. Se comparan en minúsculas.
_ERRORES = [
    (("private video",), "El vídeo es privado."),
    (
        ("confirm your age", "age-restricted", "inappropriate for some users"),
        "El vídeo tiene restricción de edad y no se puede descargar sin iniciar sesión.",
    ),
    (
        ("not a bot", "sign in to confirm"),
        BLOQUEO := "YouTube está bloqueando las descargas desde este servidor. Prueba más tarde.",
    ),
    (("members-only", "join this channel"), "El vídeo es solo para miembros del canal."),
    (("drm",), "El vídeo está protegido (DRM) y no se puede descargar."),
    (
        ("not available in your country", "geo restrict", "blocked it in your country"),
        "El vídeo no está disponible en el país del servidor.",
    ),
    (
        (
            "removed",
            "terminated",
            "no longer available",
            "video unavailable",
            "does not exist",
            "this video is unavailable",
        ),
        "El vídeo no existe o ya no está disponible.",
    ),
    (("premieres in", "live event will begin", "is_upcoming"), "El vídeo aún no se ha estrenado."),
    (("larger than max-filesize",), "El vídeo es demasiado grande para este servidor."),
    (("ffmpeg", "ffprobe"), "Falta ffmpeg en el servidor."),
    (
        ("timed out", "connection reset", "temporary failure", "network is unreachable", "http error 5"),
        "No se pudo conectar con YouTube. Prueba otra vez en un momento.",
    ),
]
_ERROR_GENERICO = (
    "No se pudo descargar. Si pasa con todos los vídeos, puede que YouTube haya cambiado algo y haya "
    "que actualizar yt-dlp."
)


def traducir_error(texto: str) -> str:
    texto = texto.lower()
    for claves, mensaje in _ERRORES:
        if any(c in texto for c in claves):
            return mensaje
    return _ERROR_GENERICO


class ErrorMotor(Exception):
    """Fallo que se puede contar tal cual a quien descarga.

    `averia` marca los fallos que no dependen del vídeo (YouTube ha cambiado algo o bloquea al
    servidor): si se repiten, /api/estado avisa.
    """

    def __init__(self, mensaje: str, averia: bool = False):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.averia = averia


class Cancelado(Exception):
    """La descarga se ha cancelado (por quien la pidió o porque dejó la página)."""


@dataclass
class Avance:
    fase: str  # preparando | descargando | procesando
    progreso: float | None = None  # 0..1
    velocidad: float | None = None  # bytes por segundo
    eta: int | None = None  # segundos
    titulo: str | None = None
    paso: str | None = None


@dataclass
class Resultado:
    archivo: Path
    titulo: str


Aviso = Callable[[Avance], None]


def buscar_binario(nombre: str, configurado: str = "") -> str | None:
    """Ruta configurada → junto al ejecutable (útil en el .exe) → PATH."""
    if configurado:
        return configurado if Path(configurado).exists() else None
    candidatos = [Path(sys.executable).parent]
    if hasattr(sys, "_MEIPASS"):
        candidatos.insert(0, Path(sys._MEIPASS))
    for carpeta in candidatos:
        for nombre_fichero in (nombre, nombre + ".exe"):
            ruta = carpeta / nombre_fichero
            if ruta.is_file():
                return str(ruta)
    return shutil.which(nombre)


class _Registro:
    """Recibe los mensajes de yt-dlp. Sin depurar no se escribe nada: incluyen enlaces y títulos."""

    def __init__(self, depurar: bool):
        self.depurar = depurar

    def debug(self, msg: str) -> None:
        if self.depurar:
            registro.debug(msg)

    def info(self, msg: str) -> None:
        if self.depurar:
            registro.info(msg)

    def warning(self, msg: str) -> None:
        if self.depurar:
            registro.warning(msg)

    def error(self, msg: str) -> None:
        if self.depurar:
            registro.error(msg)


class _Progreso:
    """Suma el avance de todas las pistas (en MP4 se bajan vídeo y audio por separado)."""

    def __init__(self, avisar: Aviso, cancelado: threading.Event):
        self.avisar = avisar
        self.cancelado = cancelado
        self.totales: dict[str, float] = {}
        self.bajados: dict[str, float] = {}
        self.titulo: str | None = None
        self.velocidad: float | None = None
        self._ultimo = 0.0

    def empezar(self, info: dict[str, Any]) -> None:
        self.titulo = info.get("title")
        for f in info.get("requested_formats") or [info]:
            self.totales[str(f.get("format_id"))] = f.get("filesize") or f.get("filesize_approx") or 0
        self.avisar(Avance("descargando", progreso=0.0, titulo=self.titulo))

    def descarga(self, d: dict[str, Any]) -> None:
        if self.cancelado.is_set():
            raise Cancelado
        clave = str((d.get("info_dict") or {}).get("format_id"))
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                self.totales[clave] = total
            self.bajados[clave] = d.get("downloaded_bytes") or 0
        elif d.get("status") == "finished":
            self.bajados[clave] = self.totales.get(clave) or d.get("total_bytes") or 0
        else:
            return
        ahora = time.monotonic()
        if d.get("status") == "downloading" and ahora - self._ultimo < 0.25:
            return
        self._ultimo = ahora
        total = sum(self.totales.values())
        bajado = sum(self.bajados.values())
        progreso = min(bajado / total, 1.0) if total else None
        # YouTube entrega a trozos y la velocidad instantánea salta mucho: media móvil.
        if d.get("speed"):
            self.velocidad = (
                d["speed"] if self.velocidad is None else (0.2 * d["speed"] + 0.8 * self.velocidad)
            )
        velocidad = self.velocidad
        eta = int((total - bajado) / velocidad) if velocidad and total > bajado else None
        self.avisar(Avance("descargando", progreso, velocidad, eta, self.titulo))

    def proceso(self, d: dict[str, Any]) -> None:
        if self.cancelado.is_set():
            raise Cancelado
        paso = _PASOS.get(d.get("postprocessor") or "")
        if d.get("status") == "started" and paso:
            self.avisar(Avance("procesando", titulo=self.titulo, paso=paso))


class MotorYtDlp:
    def __init__(self, config: Config):
        self.config = config
        self.ffmpeg = buscar_binario("ffmpeg", config.ffmpeg)
        self.deno = buscar_binario("deno", config.deno)

    def version(self) -> str:
        from yt_dlp.version import __version__

        return __version__

    def comprobar(self) -> dict[str, Any]:
        return {"yt_dlp": self.version(), "ffmpeg": bool(self.ffmpeg), "deno": bool(self.deno)}

    def _opciones(self, destino: Path, formato: str, progreso: _Progreso) -> dict[str, Any]:
        opciones: dict[str, Any] = {
            "logger": _Registro(self.config.depurar),
            "quiet": True,
            "no_warnings": not self.config.depurar,
            "noprogress": True,
            "color": "never",
            # Un vídeo de YouTube y nada más: ni listas, ni otros sitios, ni ficheros extra.
            "allowed_extractors": ["youtube"],
            "noplaylist": True,
            "paths": {"home": str(destino), "temp": str(destino)},
            "outtmpl": "%(title).150B.%(ext)s",
            "windowsfilenames": True,
            "overwrites": True,
            "cachedir": str(self.config.dir_trabajo / "cache"),
            "max_filesize": self.config.tamano_max,
            "socket_timeout": 20,
            "retries": 5,
            "fragment_retries": 5,
            "progress_hooks": [progreso.descarga],
            "postprocessor_hooks": [progreso.proceso],
            # YouTube exige resolver un reto en JavaScript: yt-dlp usa deno y el paquete yt-dlp-ejs.
            "js_runtimes": {"deno": {"path": self.deno} if self.deno else {}},
        }
        if self.ffmpeg:
            opciones["ffmpeg_location"] = self.ffmpeg
        opciones.update(recetas(self.config.altura_max)[formato])
        opciones.update(self.config.ytdlp_opciones)
        return opciones

    def _validar(self, info: dict[str, Any]) -> None:
        if info.get("_type") == "playlist":
            raise ErrorMotor("Las listas de reproducción no se admiten: pega el enlace de un vídeo.")
        if info.get("live_status") in ("is_live", "is_upcoming") or info.get("is_live"):
            raise ErrorMotor("Los directos no se pueden descargar hasta que terminan.")
        duracion = info.get("duration") or 0
        if duracion > self.config.duracion_max:
            horas = self.config.duracion_max / 3600
            raise ErrorMotor(f"El vídeo dura más de {horas:g} h, el máximo de este servidor.")
        tamano = sum(
            (f.get("filesize") or f.get("filesize_approx") or 0)
            for f in (info.get("requested_formats") or [info])
        )
        if tamano > self.config.tamano_max:
            raise ErrorMotor("El vídeo es demasiado grande para este servidor.")

    def descargar(
        self, id_video: str, formato: str, destino: Path, avisar: Aviso, cancelado: threading.Event
    ) -> Resultado:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadCancelled, YoutubeDLError

        if formato not in FORMATOS:
            raise ErrorMotor("Formato no admitido.")
        progreso = _Progreso(avisar, cancelado)
        avisar(Avance("preparando"))
        try:
            with YoutubeDL(self._opciones(destino, formato, progreso)) as ydl:
                info = ydl.extract_info(url_canonica(id_video), download=False)
                if not info:
                    raise ErrorMotor(_ERROR_GENERICO)
                self._validar(info)
                if cancelado.is_set():
                    raise Cancelado
                progreso.empezar(info)
                info = ydl.process_ie_result(info, download=True)
        except (Cancelado, DownloadCancelled) as exc:
            raise Cancelado from exc
        except ErrorMotor:
            raise
        except YoutubeDLError as exc:
            if cancelado.is_set():
                raise Cancelado from exc
            mensaje = traducir_error(str(exc))
            raise ErrorMotor(mensaje, averia=mensaje in (_ERROR_GENERICO, BLOQUEO)) from exc

        descargas = (info or {}).get("requested_downloads") or []
        ruta = Path(descargas[0]["filepath"]) if descargas and descargas[0].get("filepath") else None
        if not ruta or not ruta.is_file():
            # yt-dlp se salta sin error lo que supera max_filesize.
            raise ErrorMotor("El vídeo es demasiado grande para este servidor.")
        return Resultado(archivo=ruta, titulo=info.get("title") or ruta.stem)
