"""La página en un navegador de verdad (Chromium con Playwright), con el motor de mentira.

Se ejecuta en la imagen oficial de Playwright: make interfaz
"""

import dataclasses
import re

import pytest

from bajamar.opciones import Opciones

from .conftest import ID_VIDEO, arrancar, detener

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.interfaz


@pytest.fixture(scope="module")
def navegador():
    with playwright.sync_playwright() as p:
        navegador = p.chromium.launch()
        yield navegador
        navegador.close()


@pytest.fixture
def pagina(navegador):
    contexto = navegador.new_context(accept_downloads=True, locale="es-ES")
    pagina = contexto.new_page()
    errores: list[str] = []
    pagina.on("pageerror", lambda e: errores.append(str(e)))
    pagina.on("console", lambda m: m.type == "error" and errores.append(m.text))
    yield pagina
    contexto.close()
    # Errores de JavaScript, no las respuestas 4xx que las pruebas provocan a propósito
    # ni las miniaturas de i.ytimg.com, que pueden no cargar sin red.
    assert [e for e in errores if not e.startswith("Failed to load resource")] == []


@pytest.fixture
def web(config, motor):
    srv, gestor = arrancar(config, motor)
    yield f"http://127.0.0.1:{srv.server_address[1]}", motor, gestor
    detener(srv, gestor, motor)


def test_descarga_mp3(pagina, web):
    url, motor, _ = web
    pagina.goto(url)
    pagina.get_by_label("Enlace de YouTube").fill(f"https://youtu.be/{ID_VIDEO}")
    with pagina.expect_download() as descarga:
        pagina.get_by_role("button", name="MP3").click()
    assert descarga.value.suggested_filename == "Vídeo «de prueba».mp3"
    assert pagina.get_by_text("Listo: Vídeo «de prueba».mp3").is_visible()
    assert pagina.get_by_role("button", name="Descargar otro").is_visible()
    assert not pagina.get_by_role("button", name="Cancelar").is_visible()
    assert motor.llamadas == [(ID_VIDEO, "mp3")]

    pagina.get_by_role("button", name="Descargar otro").click()
    assert pagina.get_by_label("Enlace de YouTube").input_value() == ""
    assert not pagina.locator("#tarjeta").is_visible()


def test_progreso_y_cancelar(pagina, web):
    url, motor, gestor = web
    motor.esperar = True
    pagina.goto(url)
    pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
    pagina.get_by_role("button", name="MP4").click()
    estado = pagina.locator("#estado")
    estado.get_by_text("Descargando 50 %").wait_for()
    assert "quedan 3 s" in estado.inner_text()
    assert pagina.get_by_role("progressbar").get_attribute("aria-valuenow") == "50"
    assert pagina.get_by_role("button", name="MP3").is_disabled()
    assert not pagina.get_by_role("button", name="Descargar otro").is_visible()
    pagina.get_by_role("button", name="Cancelar").click()
    assert not pagina.locator("#tarjeta").is_visible()
    assert pagina.get_by_role("button", name="MP3").is_enabled()
    pagina.wait_for_function("1")  # deja pasar el DELETE
    for _ in range(100):
        if gestor.resumen()["activos"] == 0:
            break
        pagina.wait_for_timeout(30)
    assert gestor.resumen()["activos"] == 0


def test_sigue_tras_un_error_del_proxy(pagina, web):
    url, _, _ = web
    consultas = []

    def responder(ruta):
        consultas.append(ruta.request.url)
        if len(consultas) == 1:
            ruta.fulfill(status=502, content_type="text/html", body="<h1>Bad gateway</h1>")
        else:
            ruta.continue_()

    pagina.route(re.compile(r"/api/trabajos/[^/]+$"), responder)
    pagina.goto(url)
    pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
    with pagina.expect_download():
        pagina.get_by_role("button", name="MP3").click()
        pagina.locator("#estado").get_by_text("El servidor no responde").wait_for()
    assert pagina.get_by_text("Listo: Vídeo «de prueba».mp3").is_visible()


def test_cancelar_con_una_consulta_en_marcha(pagina, web):
    url, motor, _ = web
    motor.esperar = True
    pendientes = []
    pagina.route(re.compile(r"/api/trabajos/[^/]+$"), lambda ruta: pendientes.append(ruta))
    pagina.goto(url)
    pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
    with pagina.expect_request(re.compile(r"/api/trabajos/[^/]+$")):
        pagina.get_by_role("button", name="MP4").click()
    pagina.get_by_role("button", name="Cancelar").click()
    pagina.wait_for_timeout(100)
    for ruta in pendientes:
        if ruta.request.method == "GET":
            ruta.fulfill(json={"estado": "descargando", "progreso": 0.5})
        else:
            ruta.continue_()
    pagina.wait_for_timeout(200)
    # Ni vuelve a salir la tarjeta ni hay errores de JavaScript (lo comprueba el fixture).
    assert not pagina.locator("#tarjeta").is_visible()


def test_errores_visibles(pagina, web):
    url, motor, _ = web
    pagina.goto(url)
    pagina.get_by_role("button", name="WAV").click()
    assert pagina.get_by_role("alert").inner_text() == "Pega primero el enlace del vídeo."
    pagina.get_by_label("Enlace de YouTube").fill("https://vimeo.com/123")
    pagina.get_by_role("button", name="WAV").click()
    pagina.get_by_role("alert").get_by_text("Solo se admiten enlaces de YouTube.").wait_for()

    motor.error = "El vídeo es privado."
    pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
    pagina.get_by_role("button", name="WAV").click()
    pagina.locator("#estado.error").get_by_text("El vídeo es privado.").wait_for()


def test_opciones(pagina, web):
    url, motor, _ = web
    motor.nota = "Los subtítulos son los automáticos de YouTube."
    pagina.goto(url)
    pagina.get_by_text("Opciones").click()
    pagina.get_by_label("Desde").fill("0:10")
    pagina.get_by_label("Hasta").fill("1:00")
    pagina.get_by_label("Calidad del MP4").select_option("720p")
    pagina.get_by_label("Subtítulos del MP4").select_option("Español")
    pagina.get_by_label("Quitar patrocinios").check()
    resumen = "de 0:10 a 1:00 · 720p · subtítulos en español · sin patrocinios"
    assert pagina.locator("#resumen").inner_text() == resumen
    pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
    with pagina.expect_download():
        pagina.get_by_role("button", name="MP4").click()
    assert motor.opciones == [Opciones(720, 10, 60, "es", True)]
    assert pagina.get_by_text("Los subtítulos son los automáticos").is_visible()

    # El recorte es de ese vídeo; lo demás se recuerda, también al volver otro día.
    pagina.get_by_role("button", name="Descargar otro").click()
    assert pagina.locator("#resumen").inner_text() == "720p · subtítulos en español · sin patrocinios"
    pagina.reload()
    pagina.locator("#resumen").get_by_text("720p · subtítulos en español · sin patrocinios").wait_for()


def test_recorte_mal_escrito(pagina, web):
    url, motor, _ = web
    pagina.goto(url)
    pagina.get_by_text("Opciones").click()
    pagina.get_by_label("Desde").fill("un minuto")
    pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
    pagina.get_by_role("button", name="M4A").click()
    pagina.get_by_role("alert").get_by_text("Escribe los tiempos del recorte como 1:30").wait_for()
    assert motor.llamadas == []


def test_enlace_compartido_desde_otra_app(pagina, web):
    url, _, _ = web
    pagina.goto(f"{url}/?text=Mira%20esto%20https%3A%2F%2Fyoutu.be%2F{ID_VIDEO}")
    assert ID_VIDEO in pagina.get_by_label("Enlace de YouTube").input_value()
    assert pagina.url == f"{url}/"


def test_clave(pagina, config, motor):
    srv, gestor = arrancar(dataclasses.replace(config, clave="marea"), motor)
    try:
        pagina.goto(f"http://127.0.0.1:{srv.server_address[1]}")
        campo_clave = pagina.get_by_label("Clave de acceso")
        campo_clave.wait_for()
        pagina.get_by_label("Enlace de YouTube").fill(ID_VIDEO)
        campo_clave.fill("mala")
        pagina.get_by_role("button", name="MP3").click()
        pagina.get_by_role("alert").get_by_text("Clave incorrecta.").wait_for()
        campo_clave.fill("marea")
        with pagina.expect_download():
            pagina.get_by_role("button", name="MP3").click()
        assert not campo_clave.is_visible()
        # La clave se recuerda en este navegador.
        pagina.reload()
        pagina.wait_for_load_state("networkidle")
        assert not campo_clave.is_visible()
    finally:
        detener(srv, gestor, motor)


def test_movil_sin_desbordes(navegador, web):
    url, _, _ = web
    contexto = navegador.new_context(viewport={"width": 360, "height": 740})
    pagina = contexto.new_page()
    pagina.goto(url)
    pagina.get_by_text("Opciones").click()
    ancho = pagina.evaluate("document.documentElement.scrollWidth")
    assert ancho <= 360
    contexto.close()
