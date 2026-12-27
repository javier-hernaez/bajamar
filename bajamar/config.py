"""Configuración por variables de entorno (todas opcionales)."""

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


def _entero(nombre: str, defecto: int, minimo: int = 0) -> int:
    valor = os.environ.get(nombre, "").strip()
    if not valor:
        return defecto
    try:
        numero = int(valor)
    except ValueError as exc:
        raise SystemExit(f"{nombre} debe ser un número entero (vale «{valor}»)") from exc
    if numero < minimo:
        raise SystemExit(f"{nombre} debe ser como mínimo {minimo}")
    return numero


def _booleano(nombre: str, defecto: bool) -> bool:
    valor = os.environ.get(nombre, "").strip().lower()
    if not valor:
        return defecto
    return valor in {"1", "true", "si", "sí", "yes", "on"}


def _json(nombre: str) -> dict:
    valor = os.environ.get(nombre, "").strip()
    if not valor:
        return {}
    try:
        datos = json.loads(valor)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{nombre} no es JSON válido: {exc}") from exc
    if not isinstance(datos, dict):
        raise SystemExit(f"{nombre} debe ser un objeto JSON ({{...}})")
    return datos


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    puerto: int = 8030
    # Carpeta donde se preparan los ficheros mientras duran. Se vacía al arrancar.
    dir_trabajo: Path = field(default_factory=lambda: Path(tempfile.gettempdir()) / "bajamar")
    # Clave de acceso opcional. Vacía: cualquiera que llegue a la página puede usarla.
    clave: str = ""
    # Límites para que el servidor no se sature.
    simultaneas: int = 2
    max_cola: int = 10
    max_por_ip: int = 2
    duracion_max: int = 3 * 3600  # segundos
    tamano_max: int = 2 * 1024**3  # bytes por fichero descargado de YouTube
    altura_max: int = 1080  # resolución máxima del MP4
    espera_max: int = 20 * 1024**3  # bytes listos y sin recoger, entre todos: a partir de ahí, a esperar
    # Un fichero listo que nadie recoge se borra pasados estos segundos.
    caducidad: int = 600
    # Si el navegador deja de preguntar por un trabajo durante este tiempo, se cancela.
    abandono: int = 300
    # Cabecera con la IP real del cliente cuando hay un proxy delante (p. ej. CF-Connecting-IP).
    cabecera_ip: str = ""
    # Rutas opcionales a ffmpeg y deno; si faltan se buscan junto al ejecutable y en el PATH.
    ffmpeg: str = ""
    deno: str = ""
    # Opciones extra para yt-dlp en JSON, que se suman a las de motor.py. Sirve para salir del paso
    # sin tocar código cuando YouTube cambia algo, p. ej.
    #   BAJAMAR_YTDLP_OPCIONES='{"extractor_args": {"youtube": {"player_client": ["tv"]}}}'
    ytdlp_opciones: dict = field(default_factory=dict)
    # Mensajes detallados de yt-dlp en el registro (incluyen enlaces: solo para diagnosticar).
    depurar: bool = False

    @classmethod
    def desde_entorno(cls) -> "Config":
        defecto = cls()
        return cls(
            host=os.environ.get("BAJAMAR_HOST", defecto.host),
            puerto=_entero("BAJAMAR_PUERTO", defecto.puerto, 0),
            dir_trabajo=Path(os.environ.get("BAJAMAR_DIR_TRABAJO") or defecto.dir_trabajo),
            clave=os.environ.get("BAJAMAR_CLAVE", ""),
            simultaneas=_entero("BAJAMAR_SIMULTANEAS", defecto.simultaneas, 1),
            max_cola=_entero("BAJAMAR_MAX_COLA", defecto.max_cola, 1),
            max_por_ip=_entero("BAJAMAR_MAX_POR_IP", defecto.max_por_ip, 1),
            duracion_max=_entero("BAJAMAR_DURACION_MAX", defecto.duracion_max, 1),
            tamano_max=_entero("BAJAMAR_TAMANO_MAX", defecto.tamano_max, 1),
            altura_max=_entero("BAJAMAR_ALTURA_MAX", defecto.altura_max, 144),
            espera_max=_entero("BAJAMAR_ESPERA_MAX", defecto.espera_max, 1),
            caducidad=_entero("BAJAMAR_CADUCIDAD", defecto.caducidad, 30),
            abandono=_entero("BAJAMAR_ABANDONO", defecto.abandono, 30),
            cabecera_ip=os.environ.get("BAJAMAR_CABECERA_IP", "").strip(),
            ffmpeg=os.environ.get("BAJAMAR_FFMPEG", "").strip(),
            deno=os.environ.get("BAJAMAR_DENO", "").strip(),
            ytdlp_opciones=_json("BAJAMAR_YTDLP_OPCIONES"),
            depurar=_booleano("BAJAMAR_DEPURAR", False),
        )
