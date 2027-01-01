"""Peticiones pensadas para hacer daño: coladas dentro de otras, a medias, demasiadas o desde mil sitios."""

import dataclasses
import re
import socket
import time

import pytest

from bajamar import servidor as modulo
from bajamar.servidor import red_de
from bajamar.trabajos import Gestor, Rechazado

from .conftest import ID_VIDEO, Cliente, MotorFalso, arrancar, detener, esperar_estado

COLADA = b"GET /api/config HTTP/1.1\r\nHost: x\r\n\r\n"


def crudo(puerto: int, *trozos: bytes, espera: float = 0.6, pausa: float = 0.0) -> bytes:
    """Lo que contesta el servidor a unos bytes tal cual, hasta que cierra o deja de decir nada."""
    with socket.create_connection(("127.0.0.1", puerto), 5) as conexion:
        conexion.settimeout(espera)
        for trozo in trozos:
            conexion.sendall(trozo)
            time.sleep(pausa)
        recibido = b""
        try:
            while trozo := conexion.recv(65536):
                recibido += trozo
        except (TimeoutError, ConnectionResetError):
            pass
        return recibido


def estados(respuesta: bytes) -> list[int]:
    return [int(e) for e in re.findall(rb"HTTP/1\.[01] (\d{3})", respuesta)]


@pytest.mark.parametrize(
    "peticion, esperado",
    [
        # Un cuerpo que nadie espera se lee igual: no puede quedar ahí como si fuera otra petición.
        (b"GET /api/estado HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n", 200),
        (b"HEAD /api/estado HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n", 200),
        (b"DELETE /api/trabajos/x HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n", 404),
        (b"POST /otra HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n", 404),
        (b"POST /api/trabajos HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n", 415),
    ],
)
def test_no_se_cuela_una_peticion_dentro_de_otra(servidor, peticion, esperado):
    puerto = servidor[2].puerto
    assert estados(crudo(puerto, peticion % len(COLADA) + COLADA)) == [esperado]


@pytest.mark.parametrize(
    "cabeceras",
    [
        b"Transfer-Encoding: chunked\r\n",
        b"Transfer-Encoding: chunked\r\nContent-Length: 4\r\n",
        b"Content-Length: 4\r\nContent-Length: 40\r\n",
        b"Content-Length: +4\r\n",
        b"Content-Length: -4\r\n",
        b"Content-Length: 4, 4\r\n",
    ],
)
def test_si_no_se_sabe_cuanto_ocupa_se_corta(servidor, cabeceras):
    puerto = servidor[2].puerto
    for metodo in (b"POST", b"GET", b"HEAD"):
        respuesta = crudo(
            puerto, metodo + b" /api/estado HTTP/1.1\r\nHost: x\r\n" + cabeceras + b"\r\n" + COLADA
        )
        assert estados(respuesta) == [400], (metodo, cabeceras)
        assert b"Connection: close" in respuesta


def test_un_cuerpo_enorme_corta_la_conexion(servidor):
    puerto = servidor[2].puerto
    respuesta = crudo(
        puerto, b"POST /api/trabajos HTTP/1.1\r\nHost: x\r\nContent-Length: 9000\r\n\r\n" + COLADA
    )
    assert estados(respuesta) == [413] and b"Connection: close" in respuesta


def test_dos_peticiones_seguidas_por_la_misma_conexion(servidor):
    puerto = servidor[2].puerto
    primera = b"POST /otra HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}"
    assert estados(crudo(puerto, primera + COLADA)) == [404, 200]


def test_un_cuerpo_con_cuentagotas_no_retiene_la_conexion(servidor, monkeypatch):
    monkeypatch.setattr(modulo, "_PLAZO_CUERPO", 0.3)
    inicio = time.monotonic()
    cabeza = b"POST /api/trabajos HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n\r\n"
    try:
        respuesta = crudo(servidor[2].puerto, cabeza, *[b"{"] * 8, espera=3, pausa=0.1)
    except (BrokenPipeError, ConnectionResetError):  # ya había cerrado
        respuesta = b""
    assert respuesta == b"" and time.monotonic() - inicio < 2


def test_json_muy_anidado(servidor):
    estado, datos = servidor[2].json(
        "POST", "/api/trabajos", crudo=b"[" * 8000, cabeceras={"Content-Type": "application/json"}
    )
    assert estado == 400 and "JSON" in datos["error"]


def test_tope_de_conexiones(config, motor, monkeypatch):
    monkeypatch.setattr(modulo, "_MAX_CONEXIONES", 3)
    srv, gestor = arrancar(config, motor)
    puerto = srv.server_address[1]
    calladas = [socket.create_connection(("127.0.0.1", puerto), 5) for _ in range(3)]
    try:
        limite = time.monotonic() + 3
        while srv._huecos._value and time.monotonic() < limite:
            time.sleep(0.01)
        assert estados(crudo(puerto, b"")) == [503]
        calladas.pop().close()
        while not srv._huecos._value and time.monotonic() < limite:
            time.sleep(0.01)
        assert Cliente(puerto).pedir("GET", "/api/config")[0] == 200
    finally:
        for conexion in calladas:
            conexion.close()
        detener(srv, gestor, motor)


def test_https_siempre_si_se_entra_por_https(servidor):
    cliente = servidor[2]
    _, cabeceras, _ = cliente.pedir("GET", "/", cabeceras={"X-Forwarded-Proto": "https"})
    assert cabeceras["strict-transport-security"].startswith("max-age=")
    assert "strict-transport-security" not in cliente.pedir("GET", "/")[1]


@pytest.mark.parametrize(
    "ip, red",
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2::7", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "2001:db8:1:2::/64"),
        ("2001:db8:1:3::7", "2001:db8:1:3::/64"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("x" * 200, "x" * 45),
    ],
)
def test_en_ipv6_se_cuenta_por_casa(ip, red):
    assert red_de(ip) == red


def test_cambiar_de_direccion_ipv6_no_da_mas_descargas(config, motor):
    config = dataclasses.replace(config, max_por_ip=1, cabecera_ip="CF-Connecting-IP")
    srv, gestor = arrancar(config, motor)
    try:
        cliente = Cliente(srv.server_address[1])
        motor.esperar = True
        cuerpo = {"url": ID_VIDEO, "formato": "mp4"}

        def pedir(ip: str) -> int:
            return cliente.json("POST", "/api/trabajos", cuerpo, cabeceras={"CF-Connecting-IP": ip})[0]

        assert [pedir(f"2001:db8::{n}") for n in (1, 2, 3)] == [201, 429, 429]
        assert pedir("2001:db8:0:1::1") == 201
    finally:
        detener(srv, gestor, motor)


def test_los_fallos_de_clave_no_llenan_la_memoria(servidor, monkeypatch):
    monkeypatch.setattr(modulo, "_MAX_CLIENTES", 20)
    srv = servidor[0]
    for _ in range(10):
        srv.anotar_fallo_clave("uno")
    for n in range(100):
        srv.anotar_fallo_clave(f"203.0.113.{n}")
    assert len(srv._fallos_clave) == 20
    assert not srv.clave_bloqueada("uno") and "203.0.113.99" in srv._fallos_clave


def test_lo_que_nadie_recoge_tiene_un_tope(config, motor):
    gestor = Gestor(dataclasses.replace(config, espera_max=len(motor.contenido) * 2, max_por_ip=9), motor)
    gestor.iniciar()
    try:
        listos = [gestor.crear(ID_VIDEO, "mp3", cliente) for cliente in ("c", "d")]
        for trabajo in listos:
            esperar_estado(gestor, trabajo.id, ("listo",))
        with pytest.raises(Rechazado, match="no tiene sitio") as rechazo:
            gestor.crear(ID_VIDEO, "mp3", "b")
        assert rechazo.value.estado_http == 503
        gestor.cancelar(listos[0].id)
        gestor.crear(ID_VIDEO, "mp3", "b")
    finally:
        gestor.parar()


def test_una_sola_persona_no_ocupa_todo_el_sitio(config, motor):
    gestor = Gestor(dataclasses.replace(config, espera_max=len(motor.contenido) * 8), motor)
    gestor.iniciar()
    try:
        listos = []
        for _ in range(2):
            listos.append(gestor.crear(ID_VIDEO, "mp3", "a"))
            esperar_estado(gestor, listos[-1].id, ("listo",))
        with pytest.raises(Rechazado, match="sin guardar"):
            gestor.crear(ID_VIDEO, "mp3", "a")
        gestor.crear(ID_VIDEO, "mp3", "b")
        # Lo que ya se está guardando no le impide pedir otro.
        gestor.archivo_para_entregar(listos[0].id)
        gestor.crear(ID_VIDEO, "mp3", "a")
    finally:
        gestor.parar()


def test_no_se_llena_el_disco(config, motor: MotorFalso, monkeypatch):
    gestor = Gestor(dataclasses.replace(config, tamano_max=1000, max_por_ip=9), motor)
    gestor.iniciar()
    try:
        motor.esperar = True
        libre = {"free": 2500}
        monkeypatch.setattr("shutil.disk_usage", lambda _: type("Uso", (), libre))
        gestor.crear(ID_VIDEO, "mp3", "a")
        gestor.crear(ID_VIDEO, "mp3", "a")
        with pytest.raises(Rechazado, match="no tiene sitio"):
            gestor.crear(ID_VIDEO, "mp3", "a")
    finally:
        motor.soltar.set()
        gestor.parar()
