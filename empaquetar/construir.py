"""Construye el ejecutable de un solo fichero con PyInstaller (Bajamar.exe en Windows).

Antes, deja en empaquetar/bin/ los binarios de ffmpeg, ffprobe y deno de la plataforma
(el flujo «Ejecutable» de GitHub los descarga con su hash comprobado). Después:
    pip install --require-hashes -r requirements.txt -r requirements-exe.txt
    python empaquetar/construir.py
El resultado queda en dist/.
"""

import os
import sys
from pathlib import Path

import PyInstaller.__main__

RAIZ = Path(__file__).resolve().parent.parent
BINARIOS = RAIZ / "empaquetar" / "bin"
EXT = ".exe" if os.name == "nt" else ""


def main() -> None:
    # fmt: off
    argumentos = [
        str(RAIZ / "empaquetar" / "lanzador.py"),
        "--onefile", "--noconfirm", "--clean",
        "--name", "Bajamar",
        "--paths", str(RAIZ),
        "--distpath", str(RAIZ / "dist"),
        "--workpath", str(RAIZ / "build"),
        "--specpath", str(RAIZ / "build"),
        "--add-data", f"{RAIZ / 'bajamar' / 'static'}{os.pathsep}bajamar/static",
        # El código JavaScript con el que yt-dlp resuelve el reto de YouTube.
        "--collect-data", "yt_dlp_ejs",
    ]
    # fmt: on
    for nombre in ("ffmpeg", "ffprobe", "deno"):
        ruta = BINARIOS / f"{nombre}{EXT}"
        if not ruta.is_file():
            sys.exit(f"Falta {ruta}")
        argumentos += ["--add-binary", f"{ruta}{os.pathsep}."]
    PyInstaller.__main__.run(argumentos)


if __name__ == "__main__":
    main()
