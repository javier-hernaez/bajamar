"""Arranque: `python -m bajamar` (servidor) o `python -m bajamar --abrir` (uso en el propio equipo)."""

from __future__ import annotations

import argparse
import dataclasses
import logging
import signal
import sys
import threading
import webbrowser

from . import __version__
from .config import Config
from .motor import MotorYtDlp
from .servidor import Servidor
from .trabajos import Gestor

registro = logging.getLogger("bajamar")


def main(argv: list[str] | None = None) -> int:
    congelado = getattr(sys, "frozen", False)
    parser = argparse.ArgumentParser(prog="bajamar", description=__doc__)
    parser.add_argument("--host", help="dirección en la que escuchar (BAJAMAR_HOST)")
    parser.add_argument("--puerto", type=int, help="puerto; 0 = uno libre (BAJAMAR_PUERTO)")
    parser.add_argument(
        "--abrir",
        action="store_true",
        default=congelado,
        help="abre el navegador al arrancar (por defecto en el ejecutable)",
    )
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    config = Config.desde_entorno()
    cambios = {k: v for k, v in (("host", args.host), ("puerto", args.puerto)) if v is not None}
    config = dataclasses.replace(config, **cambios)

    logging.basicConfig(
        level=logging.DEBUG if config.depurar else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    motor = MotorYtDlp(config)
    info = motor.comprobar()
    if not info["ffmpeg"]:
        registro.warning("No encuentro ffmpeg: MP3, WAV y MP4 en alta calidad no funcionarán")
    if not info["deno"]:
        registro.warning("No encuentro deno: YouTube puede negar las descargas")

    gestor = Gestor(config, motor)
    try:
        servidor = Servidor(config, gestor, info)
    except OSError as exc:
        if not args.abrir or config.puerto == 0:
            raise SystemExit(f"No puedo escuchar en {config.host}:{config.puerto}: {exc}") from exc
        # En el ejecutable el puerto ocupado no es un problema: se usa otro cualquiera.
        config = dataclasses.replace(config, puerto=0)
        servidor = Servidor(config, gestor, info)
    gestor.iniciar()

    host, puerto = servidor.server_address[:2]
    todas = host in ("0.0.0.0", "::")  # noqa: S104 — solo para mostrar la dirección local
    direccion = f"http://{'127.0.0.1' if todas else host}:{puerto}/"
    registro.info("Bajamar %s (yt-dlp %s) en %s", __version__, info["yt_dlp"], direccion)

    def detener(*_: object) -> None:
        threading.Thread(target=servidor.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, detener)
    if args.abrir:
        threading.Timer(0.5, webbrowser.open, (direccion,)).start()
    try:
        servidor.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()
        gestor.parar()
    return 0
