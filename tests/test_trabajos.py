import dataclasses
import time

import pytest

from bajamar.trabajos import Gestor, Rechazado

from .conftest import ID_VIDEO, MotorFalso, esperar_estado


def test_descarga_completa_y_entrega(gestor, motor):
    trabajo = gestor.crear(ID_VIDEO, "mp3", "1.1.1.1")
    datos = esperar_estado(gestor, trabajo.id, ("listo",))
    assert datos["nombre"] == "Vídeo «de prueba».mp3"
    assert datos["tamano"] == len(motor.contenido)
    assert datos["titulo"] == "Vídeo «de prueba»"
    assert datos["miniatura"].endswith(f"/{ID_VIDEO}/mqdefault.jpg")
    carpeta = trabajo.carpeta
    assert carpeta and carpeta.exists()

    entregable = gestor.archivo_para_entregar(trabajo.id)
    assert entregable is trabajo
    gestor.entregado(trabajo, completo=True)
    # Entregado: ni fichero ni rastro del trabajo.
    assert not carpeta.exists()
    assert gestor.consultar(trabajo.id) is None
    assert gestor.archivo_para_entregar(trabajo.id) is None


def test_entrega_cortada_se_puede_repetir(gestor):
    trabajo = gestor.crear(ID_VIDEO, "wav", "c")
    esperar_estado(gestor, trabajo.id, ("listo",))
    gestor.entregado(gestor.archivo_para_entregar(trabajo.id), completo=False)
    assert gestor.archivo_para_entregar(trabajo.id) is trabajo


def test_error_del_motor(gestor, motor):
    motor.error = "El vídeo es privado."
    trabajo = gestor.crear(ID_VIDEO, "mp4", "c")
    datos = esperar_estado(gestor, trabajo.id, ("error",))
    assert datos["error"] == "El vídeo es privado."
    assert trabajo.carpeta is None
    assert gestor.archivo_para_entregar(trabajo.id) is None


def test_fallo_inesperado_no_revela_detalles(gestor, motor):
    motor.excepcion = RuntimeError("/ruta/interna secreta")
    trabajo = gestor.crear(ID_VIDEO, "mp4", "c")
    datos = esperar_estado(gestor, trabajo.id, ("error",))
    assert datos["error"] == "Error inesperado en el servidor."


def test_cancelar_en_marcha(gestor, motor):
    motor.esperar = True
    trabajo = gestor.crear(ID_VIDEO, "mp4", "c")
    esperar_estado(gestor, trabajo.id, ("descargando",))
    carpeta = trabajo.carpeta
    assert gestor.cancelar(trabajo.id)
    limite = time.monotonic() + 3
    while gestor.consultar(trabajo.id) and time.monotonic() < limite:
        time.sleep(0.02)
    assert gestor.consultar(trabajo.id) is None
    assert not carpeta.exists()
    assert not gestor.cancelar("no-existe")


def test_cancelar_en_cola_y_posicion(config, motor):
    gestor = Gestor(dataclasses.replace(config, simultaneas=1, max_por_ip=5), motor)
    gestor.iniciar()
    try:
        motor.esperar = True
        primero = gestor.crear(ID_VIDEO, "mp4", "c")
        esperar_estado(gestor, primero.id, ("descargando",))
        segundo = gestor.crear(ID_VIDEO, "mp3", "c")
        tercero = gestor.crear(ID_VIDEO, "wav", "c")
        assert gestor.consultar(segundo.id)["posicion"] == 1
        assert gestor.consultar(tercero.id)["posicion"] == 2
        gestor.cancelar(segundo.id)
        assert gestor.consultar(segundo.id) is None
        assert gestor.consultar(tercero.id)["posicion"] == 1
        motor.soltar.set()
        esperar_estado(gestor, tercero.id, ("listo",))
        assert ("jNQXAC9IVRw", "mp3") not in motor.llamadas  # el cancelado no llegó a empezar
    finally:
        motor.soltar.set()
        gestor.parar()


def test_limites(config, motor):
    gestor = Gestor(dataclasses.replace(config, max_por_ip=2, max_cola=3), motor)  # sin iniciar: no avanza
    gestor.crear(ID_VIDEO, "mp4", "a")
    gestor.crear(ID_VIDEO, "mp4", "a")
    with pytest.raises(Rechazado) as exc:
        gestor.crear(ID_VIDEO, "mp4", "a")
    assert exc.value.estado_http == 429
    gestor.crear(ID_VIDEO, "mp4", "b")
    with pytest.raises(Rechazado) as exc:
        gestor.crear(ID_VIDEO, "mp4", "c")
    assert exc.value.estado_http == 503
    assert gestor.resumen() == {"activos": 3, "listos": 0, "averias_seguidas": 0}


def test_limpieza_de_caducados_y_abandonados(config, motor):
    gestor = Gestor(dataclasses.replace(config, caducidad=60, abandono=60), motor)
    gestor.iniciar()
    try:
        listo = gestor.crear(ID_VIDEO, "mp3", "a")
        esperar_estado(gestor, listo.id, ("listo",))
        carpeta = listo.carpeta
        motor.esperar = True
        activo = gestor.crear(ID_VIDEO, "mp4", "b")
        esperar_estado(gestor, activo.id, ("descargando",))

        gestor.limpiar(time.monotonic() + 30)  # aún no
        assert gestor.consultar(listo.id) and gestor.consultar(activo.id)

        gestor.limpiar(time.monotonic() + 120)
        assert gestor.consultar(listo.id) is None
        assert not carpeta.exists()
        assert activo.cancelado.is_set()  # nadie pregunta por él: se cancela
    finally:
        motor.soltar.set()
        gestor.parar()


def test_limpieza_no_borra_lo_que_se_esta_entregando(config, motor):
    gestor = Gestor(dataclasses.replace(config, caducidad=60), motor)
    gestor.iniciar()
    try:
        trabajo = gestor.crear(ID_VIDEO, "mp3", "a")
        esperar_estado(gestor, trabajo.id, ("listo",))
        gestor.archivo_para_entregar(trabajo.id)
        gestor.limpiar(time.monotonic() + 120)
        assert trabajo.archivo and trabajo.archivo.exists()
    finally:
        gestor.parar()


def test_abandonado_en_cola_se_olvida(config, motor):
    gestor = Gestor(dataclasses.replace(config, abandono=60), motor)  # sin iniciar: sigue en cola
    trabajo = gestor.crear(ID_VIDEO, "mp4", "a")
    gestor.limpiar(time.monotonic() + 120)
    assert gestor.consultar(trabajo.id) is None


def test_al_arrancar_y_parar_no_quedan_restos(config):
    resto = config.dir_trabajo / "t-viejo"
    resto.mkdir(parents=True)
    (resto / "video.mp4").write_bytes(b"x")
    cache = config.dir_trabajo / "cache"
    cache.mkdir()
    gestor = Gestor(config, MotorFalso())
    gestor.iniciar()
    assert not resto.exists()
    assert cache.exists()  # la caché de yt-dlp no tiene nada de las descargas
    trabajo = gestor.crear(ID_VIDEO, "mp3", "a")
    esperar_estado(gestor, trabajo.id, ("listo",))
    gestor.parar()
    assert not any(p.name.startswith("t-") for p in config.dir_trabajo.iterdir())


def test_averias_seguidas(gestor, motor):
    from bajamar.motor import ErrorMotor

    motor.excepcion = ErrorMotor("No se pudo descargar.", averia=True)
    for _ in range(2):
        esperar_estado(gestor, gestor.crear(ID_VIDEO, "mp3", "x").id, ("error",))
    motor.excepcion = RuntimeError("inesperado")
    esperar_estado(gestor, gestor.crear(ID_VIDEO, "mp3", "y").id, ("error",))
    assert gestor.resumen()["averias_seguidas"] == 3
    # Un fallo propio del vídeo (privado, borrado…) no cuenta como avería.
    motor.excepcion = ErrorMotor("El vídeo es privado.")
    esperar_estado(gestor, gestor.crear(ID_VIDEO, "mp3", "z").id, ("error",))
    assert gestor.resumen()["averias_seguidas"] == 3
    motor.excepcion = None
    esperar_estado(gestor, gestor.crear(ID_VIDEO, "mp3", "w").id, ("listo",))
    assert gestor.resumen()["averias_seguidas"] == 0


def test_sin_sitio_para_la_carpeta_la_cola_sigue(gestor, config):
    # Un fichero donde debería ir la carpeta hace fallar mkdir, como un disco lleno.
    config.dir_trabajo.rmdir()
    config.dir_trabajo.write_text("")
    for _ in range(config.simultaneas + 1):
        trabajo = gestor.crear(ID_VIDEO, "mp3", "a")
        datos = esperar_estado(gestor, trabajo.id, ("error",))
        assert datos["error"] == "Error inesperado en el servidor."
    config.dir_trabajo.unlink()
    config.dir_trabajo.mkdir()
    esperar_estado(gestor, gestor.crear(ID_VIDEO, "mp3", "a").id, ("listo",))
