"""Servidor HTTP con la biblioteca estándar: sin dependencias, poca memoria y fácil de empaquetar."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import mimetypes
import re
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from . import __version__
from .config import Config
from .enlaces import EnlaceNoValido, extraer_id
from .motor import FORMATOS
from .opciones import OpcionNoValida, alturas_disponibles, leer_opciones
from .trabajos import Gestor, Rechazado

registro = logging.getLogger("bajamar.servidor")

ESTATICOS = Path(__file__).parent / "static"
_RUTA_TRABAJO = re.compile(r"^/api/trabajos/([A-Za-z0-9_-]{16,64})(/archivo|/cancelar)?$")
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' https://i.ytimg.com data:; "
    "connect-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)
_MAX_CUERPO = 8 * 1024
_INTENTOS_CLAVE = 10  # por cliente y cuarto de hora


class _Estatico:
    def __init__(self, ruta: Path):
        self.datos = ruta.read_bytes()
        tipo = mimetypes.guess_type(ruta.name)[0] or "application/octet-stream"
        if ruta.suffix == ".webmanifest":
            tipo = "application/manifest+json"
        self.tipo = tipo + (
            "; charset=utf-8"
            if tipo.startswith("text/") or "javascript" in tipo or tipo.endswith("json")
            else ""
        )
        self.etag = '"' + hashlib.sha256(self.datos).hexdigest()[:20] + '"'


def cargar_estaticos() -> dict[str, _Estatico]:
    """Se leen una vez al arrancar: son pocos kilobytes y así no se toca el disco por petición."""
    return {"/" + p.name: _Estatico(p) for p in ESTATICOS.iterdir() if p.is_file()}


class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, config: Config, gestor: Gestor, motor_info: dict[str, Any]):
        self.config = config
        self.gestor = gestor
        self.motor_info = motor_info
        self.estaticos = cargar_estaticos()
        self._fallos_clave: dict[str, list[float]] = {}
        self._lock_fallos = threading.Lock()
        super().__init__((config.host, config.puerto), Manejador)

    def clave_bloqueada(self, cliente: str) -> bool:
        with self._lock_fallos:
            recientes = [t for t in self._fallos_clave.get(cliente, []) if time.monotonic() - t < 900]
            if recientes:
                self._fallos_clave[cliente] = recientes
            else:
                self._fallos_clave.pop(cliente, None)
            return len(recientes) >= _INTENTOS_CLAVE

    def anotar_fallo_clave(self, cliente: str) -> None:
        with self._lock_fallos:
            self._fallos_clave.setdefault(cliente, []).append(time.monotonic())


class _SinCuerpo:
    """Sustituye a la salida tras las cabeceras de una respuesta a HEAD."""

    def write(self, datos: bytes) -> int:
        return len(datos)

    def flush(self) -> None:
        pass


class Manejador(BaseHTTPRequestHandler):
    server: Servidor
    server_version = "Bajamar"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    # Sin registro de accesos: no queda rastro de quién descarga qué.
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def end_headers(self) -> None:
        super().end_headers()
        if self.command == "HEAD":
            # Las cabeceras ya han salido; el cuerpo que venga detrás se tira.
            self.wfile = _SinCuerpo()  # type: ignore[assignment]

    # --- utilidades ---------------------------------------------------------------------------------
    def _cabeceras_comunes(self) -> None:
        self.send_header("Content-Security-Policy", _CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def _json(self, estado: int, datos: Any) -> None:
        cuerpo = json.dumps(datos, ensure_ascii=False).encode()
        self.send_response(estado)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self._cabeceras_comunes()
        self.end_headers()
        self.wfile.write(cuerpo)

    def _error(self, estado: int, mensaje: str) -> None:
        self._json(estado, {"error": mensaje})

    def _cliente(self) -> str:
        if self.server.config.cabecera_ip:
            valor = self.headers.get(self.server.config.cabecera_ip, "")
            if valor:
                return valor.split(",")[0].strip()
        return self.client_address[0]

    def _leer_json(self) -> dict[str, Any] | None:
        try:
            longitud = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            longitud = -1
        if longitud < 0 or longitud > _MAX_CUERPO:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Petición demasiado grande.")
            return None
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Se esperaba JSON.")
            return None
        try:
            datos = json.loads(self.rfile.read(longitud) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            datos = None
        if not isinstance(datos, dict):
            self._error(HTTPStatus.BAD_REQUEST, "JSON no válido.")
            return None
        return datos

    def _descartar_cuerpo(self) -> None:
        try:
            longitud = min(int(self.headers.get("Content-Length") or 0), _MAX_CUERPO)
        except ValueError:
            longitud = 0
        if longitud > 0:
            self.rfile.read(longitud)

    # --- métodos ------------------------------------------------------------------------------------
    def do_GET(self) -> None:
        ruta = urlsplit(self.path).path
        if ruta == "/api/config":
            self._json(
                HTTPStatus.OK,
                {
                    "clave": bool(self.server.config.clave),
                    "formatos": list(FORMATOS),
                    "altura_max": self.server.config.altura_max,
                    "alturas": alturas_disponibles(self.server.config.altura_max),
                    "version": __version__,
                },
            )
        elif ruta == "/api/estado":
            # 503 si falta ffmpeg o deno, o si las últimas descargas han fallado por algo ajeno al
            # vídeo (lo típico cuando YouTube cambia algo): así lo ve un monitor externo.
            info = self.server.motor_info
            resumen = self.server.gestor.resumen()
            sano = bool(info.get("ffmpeg") and info.get("deno")) and resumen["averias_seguidas"] < 3
            self._json(
                HTTPStatus.OK if sano else HTTPStatus.SERVICE_UNAVAILABLE,
                {"ok": sano, "version": __version__, **info, **resumen},
            )
        elif m := _RUTA_TRABAJO.match(ruta):
            if m.group(2) == "/archivo":
                self._enviar_archivo(m.group(1))
            elif m.group(2) is None:
                datos = self.server.gestor.consultar(m.group(1))
                if datos is None:
                    self._error(HTTPStatus.NOT_FOUND, "La descarga ya no existe.")
                else:
                    self._json(HTTPStatus.OK, datos)
            else:
                self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Método no permitido.")
        else:
            self._estatico("/index.html" if ruta == "/" else ruta)

    def do_HEAD(self) -> None:
        """Igual que GET pero sin cuerpo (lo usan los monitores de disponibilidad). Las rutas de una
        descarga no lo admiten: pedir el archivo lo entrega y lo borra."""
        salida = self.wfile
        try:
            if _RUTA_TRABAJO.match(urlsplit(self.path).path):
                self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
                self.send_header("Allow", "GET, POST, DELETE")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.do_GET()
        finally:
            self.wfile = salida

    def do_POST(self) -> None:
        ruta = urlsplit(self.path).path
        if ruta == "/api/trabajos":
            self._crear()
        elif (m := _RUTA_TRABAJO.match(ruta)) and m.group(2) == "/cancelar":
            # Lo usa navigator.sendBeacon al cerrar la página: el identificador basta como permiso.
            self._descartar_cuerpo()
            self.server.gestor.cancelar(m.group(1))
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._descartar_cuerpo()
            self._error(HTTPStatus.NOT_FOUND, "No existe.")

    def do_DELETE(self) -> None:
        m = _RUTA_TRABAJO.match(urlsplit(self.path).path)
        if not m or m.group(2):
            self._error(HTTPStatus.NOT_FOUND, "No existe.")
            return
        self.server.gestor.cancelar(m.group(1))
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # --- acciones -----------------------------------------------------------------------------------
    def _crear(self) -> None:
        cliente = self._cliente()
        clave = self.server.config.clave
        if clave:
            if self.server.clave_bloqueada(cliente):
                self._descartar_cuerpo()
                self._error(HTTPStatus.TOO_MANY_REQUESTS, "Demasiados intentos. Espera un rato.")
                return
            if not hmac.compare_digest(self.headers.get("X-Clave", "").encode(), clave.encode()):
                self.server.anotar_fallo_clave(cliente)
                self._descartar_cuerpo()
                self._error(HTTPStatus.UNAUTHORIZED, "Clave incorrecta.")
                return
        datos = self._leer_json()
        if datos is None:
            return
        formato = str(datos.get("formato", "")).lower()
        if formato not in FORMATOS:
            self._error(HTTPStatus.BAD_REQUEST, "Elige MP4, MP3, M4A o WAV.")
            return
        try:
            id_video = extraer_id(str(datos.get("url", "")))
            opciones = leer_opciones(datos.get("opciones"), formato)
            trabajo = self.server.gestor.crear(id_video, formato, cliente, opciones)
        except (EnlaceNoValido, OpcionNoValida) as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        except Rechazado as exc:
            self._error(exc.estado_http, exc.mensaje)
            return
        self._json(HTTPStatus.CREATED, {"id": trabajo.id})

    def _enviar_archivo(self, id_trabajo: str) -> None:
        gestor = self.server.gestor
        trabajo = gestor.archivo_para_entregar(id_trabajo)
        if not trabajo or not trabajo.archivo:
            self._error(HTTPStatus.NOT_FOUND, "El fichero ya no está disponible. Vuelve a pedirlo.")
            return
        completo = False
        try:
            fichero = trabajo.archivo.open("rb")
        except OSError:
            gestor.entregado(trabajo, completo)
            self._error(HTTPStatus.NOT_FOUND, "El fichero ya no está disponible. Vuelve a pedirlo.")
            return
        try:
            with fichero:
                tamano = trabajo.archivo.stat().st_size
                self.send_response(HTTPStatus.OK)
                self.send_header(
                    "Content-Type",
                    mimetypes.guess_type(trabajo.archivo.name)[0] or "application/octet-stream",
                )
                self.send_header("Content-Length", str(tamano))
                self.send_header("Content-Disposition", disposicion(trabajo.archivo.name))
                self.send_header("Cache-Control", "no-store")
                self._cabeceras_comunes()
                self.end_headers()
                # sendfile: el núcleo copia del disco al socket sin pasar por Python.
                enviado = self.connection.sendfile(fichero)
                completo = enviado == tamano
        except OSError:
            self.close_connection = True
        finally:
            gestor.entregado(trabajo, completo)

    def _estatico(self, ruta: str) -> None:
        recurso = self.server.estaticos.get(ruta)
        if not recurso:
            self._error(HTTPStatus.NOT_FOUND, "No existe.")
            return
        if self.headers.get("If-None-Match") == recurso.etag:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", recurso.etag)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", recurso.tipo)
        self.send_header("Content-Length", str(len(recurso.datos)))
        self.send_header("ETag", recurso.etag)
        self.send_header("Cache-Control", "no-cache")
        self._cabeceras_comunes()
        self.end_headers()
        self.wfile.write(recurso.datos)


def disposicion(nombre: str) -> str:
    """Content-Disposition con nombre ASCII de respaldo y el nombre real en UTF-8 (RFC 6266)."""
    ascii_ = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in nombre)
    return f"attachment; filename=\"{ascii_}\"; filename*=UTF-8''{quote(nombre, safe='')}"
