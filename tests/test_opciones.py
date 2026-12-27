"""Qué se acepta en las opciones de una descarga y qué se rechaza antes de llegar a la cola."""

import pytest

from bajamar.opciones import (
    Opciones,
    OpcionNoValida,
    alturas_disponibles,
    escribir_tiempo,
    leer_opciones,
    leer_tiempo,
)


@pytest.mark.parametrize(
    "texto, segundos",
    [("", None), ("  ", None), ("90", 90), ("1:30", 90), ("90:00", 5400), ("1:02:03", 3723), (" 0:05 ", 5)],
)
def test_leer_tiempo(texto, segundos):
    assert leer_tiempo(texto) == segundos


@pytest.mark.parametrize(
    "texto", ["1:75", "1:75:00", "1:2", "uno", "-5", "1:30.5", "1:00:00:00", "²", "1" * 9]
)
def test_tiempos_que_no_se_entienden(texto):
    with pytest.raises(OpcionNoValida, match="1:30"):
        leer_tiempo(texto)


def test_escribir_tiempo():
    assert [escribir_tiempo(s) for s in (5, 90, 3723.9)] == ["0:05", "1:30", "1:02:03"]


def test_alturas_disponibles():
    assert alturas_disponibles(1080) == [720, 480, 360]
    assert alturas_disponibles(144) == []


def test_sin_opciones():
    assert leer_opciones(None, "mp4") == leer_opciones({}, "mp4") == Opciones()
    vacias = {"inicio": "", "fin": "", "calidad": None, "subtitulos": None, "sin_patrocinios": False}
    assert leer_opciones(vacias, "mp4") == Opciones()
    assert not leer_opciones({"inicio": "0:00"}, "mp3").recorta


def test_todas_las_opciones():
    datos = {"inicio": "0:10", "fin": "1:00", "calidad": 720, "subtitulos": "es", "sin_patrocinios": True}
    assert leer_opciones(datos, "mp4") == Opciones(720, 10, 60, "es", True)
    # Calidad y subtítulos son del vídeo: en audio no pintan nada.
    assert leer_opciones(datos, "mp3") == Opciones(None, 10, 60, None, True)


@pytest.mark.parametrize(
    "datos, mensaje",
    [
        ([], "no válidas"),
        ("x", "no válidas"),
        ({"calidad": 999}, "calidad"),
        ({"calidad": "720"}, "calidad"),
        ({"calidad": True}, "calidad"),
        ({"calidad": [720]}, "calidad"),
        ({"subtitulos": "all"}, "subtítulos"),
        ({"subtitulos": ["es"]}, "subtítulos"),
        ({"inicio": "1:00", "fin": "0:30"}, "después"),
        ({"inicio": "1:00", "fin": "1:00"}, "después"),
        ({"fin": "0:00"}, "después"),
        ({"inicio": {"a": 1}}, "1:30"),
    ],
)
def test_opciones_no_validas(datos, mensaje):
    with pytest.raises(OpcionNoValida, match=mensaje):
        leer_opciones(datos, "mp4")
