import dataclasses
import time

import pytest

from bajamar.opciones import Opciones
from bajamar.servidor import disposicion

from .conftest import ID_VIDEO, arrancar, detener


def _esperar(cliente, id_trabajo, estados=("listo", "error")):
    limite = time.monotonic() + 5
    while time.monotonic() < limite:
        estado, datos = cliente.json("GET", f"/api/trabajos/{id_trabajo}")
        if estado != 200 or datos["estado"] in estados:
            return estado, datos
        time.sleep(0.02)
    raise AssertionError(datos)


def test_un_corchete_suelto_tiene_respuesta(servidor):
    _, _, cliente = servidor
    pedido = {"url": f"https://[youtube.com/watch?v={ID_VIDEO}", "formato": "mp3"}
    estado, datos = cliente.json("POST", "/api/trabajos", pedido)
    assert estado == 400 and "mal escrito" in datos["error"]
    assert cliente.json("GET", "http://[/api/estado", cabeceras={"Host": "x"})[0] == 400


def test_pagina_y_estaticos(servidor):
    _, _, cliente = servidor
    estado, cabeceras, cuerpo = cliente.pedir("GET", "/")
    assert estado == 200
    assert cabeceras["content-type"] == "text/html; charset=utf-8"
    assert b"Bajamar" in cuerpo
    assert "default-src 'none'" in cabeceras["content-security-policy"]
    assert cabeceras["x-content-type-options"] == "nosniff"
    assert cabeceras["server"].startswith("Bajamar")
    for ruta, tipo in (
        ("/app.js", "javascript"),
        ("/estilo.css", "text/css"),
        ("/manifest.webmanifest", "application/manifest+json"),
        ("/icono.svg", "svg"),
    ):
        estado, cab, _ = cliente.pedir("GET", ruta)
        assert estado == 200 and tipo in cab["content-type"], ruta
    estado, cab, _ = cliente.pedir("GET", "/app.js")
    estado, _, cuerpo = cliente.pedir("GET", "/app.js", cabeceras={"If-None-Match": cab["etag"]})
    assert estado == 304 and cuerpo == b""


@pytest.mark.parametrize("ruta", ["/no-existe", "/../pyproject.toml", "/static/app.js", "/api/nada"])
def test_rutas_desconocidas(servidor, ruta):
    _, _, cliente = servidor
    assert cliente.pedir("GET", ruta)[0] == 404


def test_config_y_estado(servidor):
    _, _, cliente = servidor
    estado, datos = cliente.json("GET", "/api/config")
    assert estado == 200
    assert datos == {
        "clave": False,
        "formatos": ["mp4", "mp3", "m4a", "wav"],
        "altura_max": 1080,
        "alturas": [720, 480, 360],
        "version": "dev",
    }
    estado, datos = cliente.json("GET", "/api/estado")
    assert estado == 200 and datos["ok"] is True and datos["activos"] == 0


def test_head_como_get_sin_cuerpo(servidor):
    _, _, cliente = servidor
    for ruta in ("/api/estado", "/api/config", "/", "/app.js"):
        estado, cabeceras, cuerpo = cliente.pedir("HEAD", ruta)
        _, _, cuerpo_get = cliente.pedir("GET", ruta)
        assert estado == 200 and cuerpo == b"", ruta
        assert int(cabeceras["content-length"]) == len(cuerpo_get), ruta
    assert cliente.pedir("HEAD", "/no-existe")[0] == 404
    # Pedir el archivo de una descarga lo entrega y lo borra: con HEAD no se toca.
    estado, cabeceras, _ = cliente.pedir("HEAD", "/api/trabajos/" + "a" * 22 + "/archivo")
    assert estado == 405 and "GET" in cabeceras["allow"]


def test_estado_sin_ffmpeg_es_503(config, motor):
    srv, gestor = arrancar(config, motor, {"yt_dlp": "x", "ffmpeg": False, "deno": True})
    try:
        from .conftest import Cliente

        estado, datos = Cliente(srv.server_address[1]).json("GET", "/api/estado")
        assert estado == 503 and datos["ok"] is False
    finally:
        detener(srv, gestor, motor)


def test_descarga_de_principio_a_fin(servidor, motor):
    _, _, cliente = servidor
    estado, datos = cliente.json(
        "POST", "/api/trabajos", {"url": f"https://youtu.be/{ID_VIDEO}?si=x", "formato": "MP3"}
    )
    assert estado == 201
    id_trabajo = datos["id"]
    estado, datos = _esperar(cliente, id_trabajo)
    assert datos["estado"] == "listo" and datos["nombre"].endswith(".mp3")

    estado, cabeceras, cuerpo = cliente.pedir("GET", f"/api/trabajos/{id_trabajo}/archivo")
    assert estado == 200
    assert cuerpo == motor.contenido
    assert cabeceras["content-type"] == "audio/mpeg"
    assert cabeceras["content-length"] == str(len(motor.contenido))
    assert cabeceras["content-disposition"] == disposicion("Vídeo «de prueba».mp3")
    assert cabeceras["cache-control"] == "no-store"
    # Se borra en cuanto se entrega.
    assert cliente.pedir("GET", f"/api/trabajos/{id_trabajo}/archivo")[0] == 404
    assert cliente.pedir("GET", f"/api/trabajos/{id_trabajo}")[0] == 404
    assert motor.llamadas == [(ID_VIDEO, "mp3")]


@pytest.mark.parametrize(
    "cuerpo, mensaje",
    [
        ({"url": "https://vimeo.com/1", "formato": "mp3"}, "Solo se admiten"),
        ({"url": f"https://youtu.be/{ID_VIDEO}", "formato": "flac"}, "Elige"),
        ({"formato": "mp3"}, "Pega"),
        ({"url": ID_VIDEO, "formato": "mp3", "opciones": {"inicio": "luego"}}, "1:30"),
        ({"url": ID_VIDEO, "formato": "mp4", "opciones": {"calidad": 5000}}, "calidad"),
        ([1, 2], "JSON"),
    ],
)
def test_peticiones_no_validas(servidor, cuerpo, mensaje):
    _, _, cliente = servidor
    estado, datos = cliente.json("POST", "/api/trabajos", cuerpo)
    assert estado == 400 and mensaje in datos["error"]


def test_las_opciones_llegan_al_motor(servidor, motor):
    _, _, cliente = servidor
    motor.nota = "Se ha quitado un patrocinio."
    pedido = {"url": ID_VIDEO, "formato": "mp3", "opciones": {"fin": "1:30", "sin_patrocinios": True}}
    estado, datos = cliente.json("POST", "/api/trabajos", pedido)
    assert estado == 201
    _, datos = _esperar(cliente, datos["id"])
    assert datos["nota"] == "Se ha quitado un patrocinio."
    assert motor.opciones == [Opciones(fin=90, sin_patrocinios=True)]


def test_cuerpo_no_json_o_enorme(servidor):
    _, _, cliente = servidor
    estado, _, _ = cliente.pedir(
        "POST",
        "/api/trabajos",
        crudo=b"url=x",
        cabeceras={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert estado == 415
    estado, _, _ = cliente.pedir(
        "POST", "/api/trabajos", crudo=b"{", cabeceras={"Content-Type": "application/json"}
    )
    assert estado == 400
    estado, _, _ = cliente.pedir(
        "POST", "/api/trabajos", crudo=b"x" * 9000, cabeceras={"Content-Type": "application/json"}
    )
    assert estado == 413
    assert cliente.pedir("POST", "/otra", crudo=b"{}")[0] == 404


def test_cancelar(servidor, motor):
    _, _, cliente = servidor
    motor.esperar = True
    _, datos = cliente.json("POST", "/api/trabajos", {"url": ID_VIDEO, "formato": "mp4"})
    _esperar(cliente, datos["id"], ("descargando",))
    assert cliente.pedir("DELETE", f"/api/trabajos/{datos['id']}")[0] == 204
    limite = time.monotonic() + 3
    while cliente.pedir("GET", f"/api/trabajos/{datos['id']}")[0] != 404 and time.monotonic() < limite:
        time.sleep(0.02)
    assert cliente.pedir("GET", f"/api/trabajos/{datos['id']}")[0] == 404
    assert cliente.pedir("DELETE", "/api/trabajos/x")[0] == 404


def test_cancelar_con_beacon(servidor, motor):
    _, _, cliente = servidor
    motor.esperar = True
    _, datos = cliente.json("POST", "/api/trabajos", {"url": ID_VIDEO, "formato": "mp4"})
    estado, _, _ = cliente.pedir(
        "POST", f"/api/trabajos/{datos['id']}/cancelar", crudo=b"", cabeceras={"Content-Type": "text/plain"}
    )
    assert estado == 204
    assert cliente.pedir("GET", f"/api/trabajos/{datos['id']}/cancelar")[0] == 405


def test_limite_por_cliente_y_cabecera_ip(config, motor):
    config = dataclasses.replace(config, max_por_ip=1, cabecera_ip="CF-Connecting-IP")
    srv, gestor = arrancar(config, motor)
    try:
        from .conftest import Cliente

        cliente = Cliente(srv.server_address[1])
        motor.esperar = True
        cuerpo = {"url": ID_VIDEO, "formato": "mp4"}
        assert (
            cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"CF-Connecting-IP": "1.1.1.1"})[0] == 201
        )
        estado, datos = cliente.json(
            "POST", "/api/trabajos", cuerpo, cabeceras={"CF-Connecting-IP": "1.1.1.1, 10.0.0.1"}
        )
        assert estado == 429 and "en marcha" in datos["error"]
        assert (
            cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"CF-Connecting-IP": "2.2.2.2"})[0] == 201
        )
    finally:
        detener(srv, gestor, motor)


def test_clave_de_acceso(config, motor):
    srv, gestor = arrancar(dataclasses.replace(config, clave="marea"), motor)
    try:
        from .conftest import Cliente

        cliente = Cliente(srv.server_address[1])
        assert cliente.json("GET", "/api/config")[1]["clave"] is True
        cuerpo = {"url": ID_VIDEO, "formato": "mp3"}
        assert cliente.json("POST", "/api/trabajos", cuerpo)[0] == 401
        assert cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"X-Clave": "mal"})[0] == 401
        assert cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"X-Clave": "marea"})[0] == 201
        for _ in range(10):
            cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"X-Clave": "mal"})
        # Tras muchos fallos se bloquea un rato, incluso con la clave buena.
        estado, _ = cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"X-Clave": "marea"})
        assert estado == 429
    finally:
        detener(srv, gestor, motor)


def test_no_registra_accesos(servidor, capsys, caplog):
    _, _, cliente = servidor
    cliente.json("POST", "/api/trabajos", {"url": f"https://youtu.be/{ID_VIDEO}", "formato": "mp3"})
    salida = capsys.readouterr()
    assert ID_VIDEO not in salida.out + salida.err
    assert all(ID_VIDEO not in r.getMessage() for r in caplog.records)


def test_disposicion():
    assert disposicion("a.mp3") == "attachment; filename=\"a.mp3\"; filename*=UTF-8''a.mp3"
    valor = disposicion('Canción "ñ".mp3')
    assert 'filename="Canci_n ___.mp3"' in valor
    assert "filename*=UTF-8''Canci%C3%B3n%20%22%C3%B1%22.mp3" in valor


def test_estado_avisa_si_falla_todo(servidor):
    _, gestor, cliente = servidor
    gestor.averias_seguidas = 3
    estado, datos = cliente.json("GET", "/api/estado")
    assert estado == 503 and datos["ok"] is False and datos["averias_seguidas"] == 3


def test_fichero_borrado_del_disco(servidor):
    _, gestor, cliente = servidor
    trabajo = gestor.crear(ID_VIDEO, "mp3", "a")
    _esperar(cliente, trabajo.id)
    trabajo.archivo.unlink()
    estado, datos = cliente.json("GET", f"/api/trabajos/{trabajo.id}/archivo")
    assert estado == 404 and "ya no está disponible" in datos["error"]
    assert trabajo.entregando is False
