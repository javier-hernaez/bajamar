import pytest

from bajamar.config import Config


def test_valores_por_defecto(monkeypatch):
    for nombre in list(__import__("os").environ):
        if nombre.startswith("BAJAMAR_"):
            monkeypatch.delenv(nombre)
    config = Config.desde_entorno()
    assert config.puerto == 8030
    assert config.simultaneas == 2
    assert config.clave == ""
    assert config.ytdlp_opciones == {}
    assert config.depurar is False


def test_lee_variables(monkeypatch, tmp_path):
    monkeypatch.setenv("BAJAMAR_PUERTO", "9000")
    monkeypatch.setenv("BAJAMAR_DIR_TRABAJO", str(tmp_path))
    monkeypatch.setenv("BAJAMAR_CLAVE", "secreta")
    monkeypatch.setenv("BAJAMAR_SIMULTANEAS", "4")
    monkeypatch.setenv("BAJAMAR_CABECERA_IP", " CF-Connecting-IP ")
    monkeypatch.setenv("BAJAMAR_YTDLP_OPCIONES", '{"extractor_args": {"youtube": {"player_client": ["tv"]}}}')
    monkeypatch.setenv("BAJAMAR_DEPURAR", "sí")
    config = Config.desde_entorno()
    assert config.puerto == 9000
    assert config.dir_trabajo == tmp_path
    assert config.clave == "secreta"
    assert config.simultaneas == 4
    assert config.cabecera_ip == "CF-Connecting-IP"
    assert config.ytdlp_opciones["extractor_args"]["youtube"]["player_client"] == ["tv"]
    assert config.depurar is True


@pytest.mark.parametrize(
    "nombre, valor",
    [
        ("BAJAMAR_PUERTO", "abc"),
        ("BAJAMAR_SIMULTANEAS", "0"),
        ("BAJAMAR_YTDLP_OPCIONES", "{no es json"),
        ("BAJAMAR_YTDLP_OPCIONES", "[1, 2]"),
    ],
)
def test_errores_de_configuracion(monkeypatch, nombre, valor):
    monkeypatch.setenv(nombre, valor)
    with pytest.raises(SystemExit):
        Config.desde_entorno()
