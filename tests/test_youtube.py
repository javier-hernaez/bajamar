"""Descarga de verdad un vídeo corto de YouTube en todos los formatos y comprueba el resultado.

Es la prueba que avisa de que YouTube ha cambiado algo. Necesita red, ffmpeg y deno:
    BAJAMAR_PRUEBA_YOUTUBE=1 python -m pytest -m youtube
"""

import json
import os
import subprocess
import threading

import pytest

from bajamar.config import Config
from bajamar.motor import Avance, MotorYtDlp, buscar_binario
from bajamar.opciones import Opciones

pytestmark = [
    pytest.mark.youtube,
    pytest.mark.skipif(not os.environ.get("BAJAMAR_PRUEBA_YOUTUBE"), reason="BAJAMAR_PRUEBA_YOUTUBE=1"),
]

# «Me at the zoo»: el primer vídeo de YouTube, 19 segundos. Difícil que desaparezca.
VIDEO = os.environ.get("BAJAMAR_PRUEBA_VIDEO", "jNQXAC9IVRw")


def _sondear(ruta):
    ffprobe = buscar_binario("ffprobe")
    assert ffprobe, "hace falta ffprobe"
    salida = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(ruta)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(salida)


@pytest.mark.parametrize(
    "formato, codecs",
    [
        ("mp4", {"h264", "aac"}),
        ("mp3", {"mp3", "mjpeg"}),
        ("m4a", {"aac", "mjpeg"}),
        ("wav", {"pcm_s16le"}),
    ],
)
def test_descarga_real(tmp_path, formato, codecs):
    motor = MotorYtDlp(Config(dir_trabajo=tmp_path))
    assert motor.ffmpeg and motor.deno, "hacen falta ffmpeg y deno"
    avisos: list[Avance] = []
    resultado = motor.descargar(VIDEO, formato, tmp_path, avisos.append, threading.Event())

    assert resultado.archivo.suffix == f".{formato}"
    assert resultado.titulo
    datos = _sondear(resultado.archivo)
    # Si el vídeo tiene capítulos, el M4A los lleva en una pista de datos aparte.
    assert {s["codec_name"] for s in datos["streams"]} - {"bin_data"} == codecs
    assert float(datos["format"]["duration"]) > 5
    fases = [a.fase for a in avisos]
    assert fases[0] == "preparando" and "descargando" in fases
    assert any(a.progreso == 1.0 for a in avisos)
    if formato in ("mp3", "m4a"):
        assert datos["format"]["tags"]["title"] == resultado.titulo
    # Solo queda el fichero final: nada de temporales.
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == [resultado.archivo.name]


def test_recorte_y_patrocinios_de_verdad(tmp_path):
    motor = MotorYtDlp(Config(dir_trabajo=tmp_path))
    pedido = Opciones(inicio=5, fin=10, sin_patrocinios=True)
    resultado = motor.descargar(VIDEO, "mp3", tmp_path, lambda a: None, threading.Event(), pedido)
    assert float(_sondear(resultado.archivo)["format"]["duration"]) == pytest.approx(5, abs=0.3)
    assert "patrocinio" in resultado.nota


def test_video_con_subtitulos_de_verdad(tmp_path):
    motor = MotorYtDlp(Config(dir_trabajo=tmp_path))
    pedido = Opciones(calidad=360, subtitulos="en")
    resultado = motor.descargar(VIDEO, "mp4", tmp_path, lambda a: None, threading.Event(), pedido)
    datos = _sondear(resultado.archivo)
    assert {s["codec_name"] for s in datos["streams"]} == {"h264", "aac", "mov_text"}
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == [resultado.archivo.name]


def test_cancelar_de_verdad(tmp_path):
    motor = MotorYtDlp(Config(dir_trabajo=tmp_path))
    cancelado = threading.Event()

    def avisar(avance):
        if avance.fase == "descargando":
            cancelado.set()

    from bajamar.motor import Cancelado

    with pytest.raises(Cancelado):
        motor.descargar(VIDEO, "mp4", tmp_path, avisar, cancelado)
