"""Lo que se puede pedir además del formato: calidad, recorte, subtítulos y quitar patrocinios.

Todo es optativo. Se valida aquí, antes de poner nada en la cola, y a yt-dlp solo llegan números y
valores de una lista cerrada: nunca texto escrito por quien usa la página.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

ALTURAS = (2160, 1440, 1080, 720, 480, 360)
IDIOMAS = {"es": "español", "en": "inglés"}

_RELOJ = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})")
_SEGUNDOS = re.compile(r"\d{1,6}")


class OpcionNoValida(ValueError):
    """Una opción no se entiende. El mensaje se enseña tal cual en la página."""


@dataclass(frozen=True)
class Opciones:
    calidad: int | None = None  # altura máxima del MP4; None: la del servidor
    inicio: int | None = None  # recorte, en segundos
    fin: int | None = None
    subtitulos: str | None = None  # clave de IDIOMAS; solo en MP4
    sin_patrocinios: bool = False

    @property
    def recorta(self) -> bool:
        return self.inicio is not None or self.fin is not None


SIN_OPCIONES = Opciones()


def alturas_disponibles(altura_max: int) -> list[int]:
    """Las que se ofrecen en la página: las que quedan por debajo del máximo del servidor."""
    return [a for a in ALTURAS if a < altura_max]


def leer_tiempo(texto: str) -> int | None:
    """«1:30», «1:02:03» o «90» → segundos. Vacío → None."""
    texto = texto.strip()
    if not texto:
        return None
    if _SEGUNDOS.fullmatch(texto):
        return int(texto)
    m = _RELOJ.fullmatch(texto)
    if not m or int(m.group(3)) > 59 or (m.group(1) and int(m.group(2)) > 59):
        raise OpcionNoValida("Escribe los tiempos del recorte como 1:30 o 1:02:03.")
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def escribir_tiempo(segundos: float) -> str:
    total = int(segundos)
    horas, resto = divmod(total, 3600)
    minutos, seg = divmod(resto, 60)
    return f"{horas}:{minutos:02}:{seg:02}" if horas else f"{minutos}:{seg:02}"


def leer_opciones(datos: Any, formato: str) -> Opciones:
    """Del JSON de la petición. Lo que no se aplica al formato elegido se ignora."""
    if datos is None:
        return SIN_OPCIONES
    if not isinstance(datos, dict):
        raise OpcionNoValida("Opciones no válidas.")

    calidad = datos.get("calidad") or None
    if calidad is not None and (isinstance(calidad, bool) or calidad not in ALTURAS):
        raise OpcionNoValida("Esa calidad no está entre las disponibles.")
    subtitulos = datos.get("subtitulos") or None
    if subtitulos is not None and (not isinstance(subtitulos, str) or subtitulos not in IDIOMAS):
        raise OpcionNoValida("Los subtítulos pueden ser en español o en inglés.")

    inicio = leer_tiempo(str(datos.get("inicio") or "")) or None  # empezar en 0 es no recortar
    fin = leer_tiempo(str(datos.get("fin") or ""))
    if fin is not None and fin <= (inicio or 0):
        raise OpcionNoValida("El final del recorte tiene que ir después del principio.")

    es_video = formato == "mp4"
    return Opciones(
        calidad=calidad if es_video else None,
        inicio=inicio,
        fin=fin,
        subtitulos=subtitulos if es_video else None,
        sin_patrocinios=datos.get("sin_patrocinios") is True,
    )
