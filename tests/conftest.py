"""Piezas comunes: un motor de mentira y un servidor real escuchando en un puerto libre."""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from bajamar.config import Config
from bajamar.motor import Avance, Cancelado, ErrorMotor, Resultado
from bajamar.opciones import SIN_OPCIONES, Opciones
from bajamar.servidor import Servidor
from bajamar.trabajos import Gestor

ID_VIDEO = "jNQXAC9IVRw"


class MotorFalso:
    """Simula yt-dlp: avisa del progreso, escribe un fichero y respeta la cancelación."""

    def __init__(self) -> None:
        self.error: str | None = None
        self.excepcion: Exception | None = None
        self.soltar = threading.Event()  # si `esperar`, no termina hasta que se suelte
        self.esperar = False
        self.llamadas: list[tuple[str, str]] = []
        self.opciones: list[Opciones] = []
        self.nota: str | None = None
        self.contenido = b"ID3" + b"\x00" * 4096

    def descargar(
        self, id_video, formato, destino: Path, avisar, cancelado, pedido: Opciones = SIN_OPCIONES
    ) -> Resultado:
        self.llamadas.append((id_video, formato))
        self.opciones.append(pedido)
        avisar(Avance("preparando"))
        avisar(Avance("descargando", progreso=0.5, velocidad=1000.0, eta=3, titulo="Vídeo «de prueba»"))
        if self.esperar:
            while not self.soltar.wait(0.02):
                if cancelado.is_set():
                    raise Cancelado
        if cancelado.is_set():
            raise Cancelado
        if self.excepcion:
            raise self.excepcion
        if self.error:
            raise ErrorMotor(self.error)
        avisar(Avance("procesando", paso="Convirtiendo el audio", titulo="Vídeo «de prueba»"))
        archivo = destino / f"Vídeo «de prueba».{formato}"
        archivo.write_bytes(self.contenido)
        return Resultado(archivo=archivo, titulo="Vídeo «de prueba»", nota=self.nota)


def esperar_estado(gestor: Gestor, id_trabajo: str, estados: tuple[str, ...], tope: float = 5) -> dict:
    limite = time.monotonic() + tope
    while time.monotonic() < limite:
        datos = gestor.consultar(id_trabajo)
        if datos and datos["estado"] in estados:
            return datos
        time.sleep(0.02)
    raise AssertionError(f"El trabajo no llegó a {estados}: {gestor.consultar(id_trabajo)}")


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(host="127.0.0.1", puerto=0, dir_trabajo=tmp_path / "trabajo")


@pytest.fixture
def motor() -> MotorFalso:
    return MotorFalso()


@pytest.fixture
def gestor(config: Config, motor: MotorFalso) -> Iterator[Gestor]:
    g = Gestor(config, motor)
    g.iniciar()
    yield g
    motor.soltar.set()
    g.parar()


class Cliente:
    def __init__(self, puerto: int):
        self.puerto = puerto

    def pedir(
        self,
        metodo: str,
        ruta: str,
        cuerpo: Any = None,
        cabeceras: dict | None = None,
        crudo: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conexion = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=10)
        cab = dict(cabeceras or {})
        datos = crudo
        if cuerpo is not None:
            datos = json.dumps(cuerpo).encode()
            cab.setdefault("Content-Type", "application/json")
        conexion.request(metodo, ruta, body=datos, headers=cab)
        respuesta = conexion.getresponse()
        contenido = respuesta.read()
        conexion.close()
        return respuesta.status, {k.lower(): v for k, v in respuesta.getheaders()}, contenido

    def json(self, metodo: str, ruta: str, cuerpo: Any = None, **kw: Any) -> tuple[int, Any]:
        estado, _, contenido = self.pedir(metodo, ruta, cuerpo, **kw)
        return estado, json.loads(contenido) if contenido else None


def arrancar(config: Config, motor: MotorFalso, info: dict | None = None):
    gestor = Gestor(config, motor)
    gestor.iniciar()
    servidor = Servidor(config, gestor, info or {"yt_dlp": "x", "ffmpeg": True, "deno": True})
    hilo = threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    hilo.start()
    return servidor, gestor


def detener(servidor: Servidor, gestor: Gestor, motor: MotorFalso) -> None:
    motor.soltar.set()
    servidor.shutdown()
    servidor.server_close()
    gestor.parar()


@pytest.fixture
def servidor(config: Config, motor: MotorFalso) -> Iterator[tuple[Servidor, Gestor, Cliente]]:
    srv, gestor = arrancar(config, motor)
    yield srv, gestor, Cliente(srv.server_address[1])
    detener(srv, gestor, motor)
