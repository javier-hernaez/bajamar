"""El envoltorio de yt-dlp, sin red: se sustituye YoutubeDL por un doble."""

import io
import threading
from pathlib import Path
from typing import ClassVar

import pytest
import yt_dlp
from yt_dlp.networking import Response
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadCancelled, DownloadError

from bajamar import motor as m
from bajamar.config import Config
from bajamar.opciones import Opciones


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "privado"),
        ("ERROR: [youtube] x: Sign in to confirm your age", "restricción de edad"),
        ("ERROR: [youtube] x: Sign in to confirm you’re not a bot", "bloqueando"),
        ("ERROR: [youtube] x: Video unavailable", "no existe"),
        ("ERROR: This video is DRM protected", "DRM"),
        ("ERROR: unable to download: HTTP Error 503", "conectar"),
        ("ERROR: Unable to communicate with SponsorBlock API: HTTP Error 502", "SponsorBlock"),
        ("ERROR: algo completamente nuevo", "actualizar yt-dlp"),
    ],
)
def test_traduce_errores(texto, esperado):
    assert esperado in m.traducir_error(texto)


def _codec(receta):
    return next(p["preferredcodec"] for p in receta["postprocessors"] if "preferredcodec" in p)


def test_recetas():
    recetas = m.recetas(720)
    assert set(recetas) == set(m.FORMATOS)
    assert recetas["mp4"]["merge_output_format"] == "mp4"
    assert recetas["mp4"]["format_sort"][0] == "res:720"
    assert _codec(recetas["mp3"]) == "mp3"
    assert _codec(recetas["m4a"]) == "m4a"
    assert recetas["wav"]["postprocessors"][0]["preferredcodec"] == "wav"


def test_buscar_binario(tmp_path, monkeypatch):
    falso = tmp_path / "ffmpeg"
    falso.write_text("")
    assert m.buscar_binario("ffmpeg", str(falso)) == str(falso)
    assert m.buscar_binario("ffmpeg", str(tmp_path / "no-existe")) is None
    monkeypatch.setattr(m.sys, "executable", str(tmp_path / "python"))
    assert m.buscar_binario("ffmpeg") == str(falso)  # junto al ejecutable, como en el .exe
    monkeypatch.setattr(m.sys, "executable", "/no/existe/python")
    monkeypatch.setattr(m.shutil, "which", lambda nombre: f"/usr/bin/{nombre}")
    assert m.buscar_binario("deno") == "/usr/bin/deno"


def _motor(tmp_path, **kw) -> m.MotorYtDlp:
    motor = m.MotorYtDlp(Config(dir_trabajo=tmp_path, **kw))
    motor.ffmpeg = "/opt/ffmpeg"
    motor.deno = "/opt/deno"
    return motor


def test_opciones(tmp_path):
    motor = _motor(tmp_path, altura_max=480, ytdlp_opciones={"noplaylist": False, "extra": 1})
    progreso = m._Progreso(lambda a: None, threading.Event())
    opciones = motor._opciones(tmp_path / "t", "mp4", progreso)
    assert opciones["allowed_extractors"] == ["youtube"]
    assert opciones["ffmpeg_location"] == "/opt/ffmpeg"
    assert opciones["js_runtimes"] == {"deno": {"path": "/opt/deno"}}
    assert opciones["format_sort"][0] == "res:480"
    assert opciones["paths"]["home"] == str(tmp_path / "t")
    # Lo de BAJAMAR_YTDLP_OPCIONES manda sobre lo de serie.
    assert opciones["noplaylist"] is False and opciones["extra"] == 1


def test_comprobar(tmp_path):
    assert _motor(tmp_path).comprobar() == {
        "yt_dlp": yt_dlp.version.__version__,
        "ffmpeg": True,
        "deno": True,
    }


@pytest.mark.parametrize(
    "info, mensaje",
    [
        ({"_type": "playlist"}, "listas"),
        ({"live_status": "is_live"}, "directos"),
        ({"live_status": "is_upcoming"}, "directos"),
        ({"duration": 4 * 3600}, "dura más de 3 h"),
        ({"requested_formats": [{"filesize": 3 * 1024**3}, {"filesize_approx": 10}]}, "demasiado grande"),
    ],
)
def test_validar(tmp_path, info, mensaje):
    with pytest.raises(m.ErrorMotor, match=mensaje):
        _motor(tmp_path)._validar(info)


def test_validar_recorte_fuera_del_video(tmp_path):
    motor = _motor(tmp_path)
    with pytest.raises(m.ErrorMotor, match=r"dura 1:30: el recorte"):
        motor._validar({"duration": 90}, Opciones(inicio=90))
    motor._validar({"duration": 90}, Opciones(inicio=89, fin=500))


def _pasos(opciones):
    return [p["key"] for p in opciones.get("postprocessors", [])]


def test_opciones_de_calidad(tmp_path):
    motor = _motor(tmp_path, altura_max=720)
    progreso = m._Progreso(lambda a: None, threading.Event())
    assert motor._opciones(tmp_path, "mp4", progreso, Opciones(calidad=480))["format_sort"][0] == "res:480"
    # Pedir más de lo que permite el servidor no sirve de nada.
    assert motor._opciones(tmp_path, "mp4", progreso, Opciones(calidad=2160))["format_sort"][0] == "res:720"


def test_opciones_con_subtitulos_y_corte(tmp_path):
    motor = _motor(tmp_path)
    progreso = m._Progreso(lambda a: None, threading.Event())
    video = motor._opciones(
        tmp_path, "mp4", progreso, Opciones(subtitulos="es", inicio=5, sin_patrocinios=True)
    )
    assert video["writesubtitles"]
    # Los subtítulos tienen que estar dentro antes de cortar, o se desincronizan.
    assert _pasos(video) == ["FFmpegEmbedSubtitle", "ModifyChapters"]
    assert video["postprocessors"][1]["remove_ranges"] == [(0, 5)]
    assert video["postprocessors"][1]["remove_sponsor_segments"] == ["sponsor", "selfpromo"]

    audio = motor._opciones(tmp_path, "mp3", progreso, Opciones(inicio=5, fin=9))
    assert _pasos(audio) == [
        "FFmpegThumbnailsConvertor",
        "FFmpegExtractAudio",
        "ModifyChapters",
        "FFmpegMetadata",
        "EmbedThumbnail",
    ]
    corte = audio["postprocessors"][2]
    assert corte["remove_ranges"] == [(0, 5), (9, m._SIN_FIN)] and corte["remove_sponsor_segments"] == []
    # Sin opciones, el MP4 no pasa por ningún paso de más.
    assert _pasos(motor._opciones(tmp_path, "mp4", progreso)) == []


@pytest.mark.parametrize(
    "info, esperado",
    [
        ({"subtitles": {"es-419": [1], "es": [1]}, "automatic_captions": {"es-orig": [1]}}, ("es", False)),
        ({"subtitles": {"en": [1], "es-ES": [1]}}, ("es-ES", False)),
        ({"automatic_captions": {"es": [1], "es-orig": [1]}}, ("es-orig", True)),
        ({"subtitles": {"en": [1]}, "automatic_captions": {"es": [1]}}, ("es", True)),
        ({"subtitles": {"est": [1]}}, (None, False)),
        ({"subtitles": None}, (None, False)),
    ],
)
def test_elegir_subtitulos(info, esperado):
    assert m.elegir_subtitulos(info, "es") == esperado


def test_validar_acepta_un_video_normal(tmp_path):
    _motor(tmp_path)._validar({"duration": 200, "filesize": 1000})


def test_progreso_suma_video_y_audio():
    avisos: list[m.Avance] = []
    progreso = m._Progreso(avisos.append, threading.Event())
    progreso.empezar(
        {
            "title": "T",
            "requested_formats": [
                {"format_id": "137", "filesize": 900},
                {"format_id": "140", "filesize_approx": 100},
            ],
        }
    )
    assert avisos[-1] == m.Avance("descargando", progreso=0.0, titulo="T")
    progreso.descarga(
        {
            "status": "downloading",
            "downloaded_bytes": 450,
            "total_bytes": 900,
            "speed": 100.0,
            "info_dict": {"format_id": "137"},
        }
    )
    assert avisos[-1].progreso == pytest.approx(0.45)
    assert avisos[-1].eta == 5
    progreso.descarga({"status": "finished", "info_dict": {"format_id": "137"}})
    assert avisos[-1].progreso == pytest.approx(0.9)
    progreso.descarga({"status": "finished", "info_dict": {"format_id": "140"}})
    assert avisos[-1].progreso == 1.0
    progreso.descarga({"status": "error", "info_dict": {}})  # se ignora
    progreso.proceso({"status": "started", "postprocessor": "Merger"})
    assert avisos[-1] == m.Avance("procesando", titulo="T", paso="Uniendo vídeo y audio")
    progreso.proceso({"status": "started", "postprocessor": "MoveFiles"})  # paso sin interés
    assert avisos[-1].paso == "Uniendo vídeo y audio"


def test_progreso_no_satura_con_avisos():
    avisos: list[m.Avance] = []
    progreso = m._Progreso(avisos.append, threading.Event())
    progreso.empezar({"format_id": "18", "filesize": 100})
    for i in range(50):
        progreso.descarga({"status": "downloading", "downloaded_bytes": i, "info_dict": {"format_id": "18"}})
    assert len(avisos) <= 3


def test_progreso_cancelado_corta():
    cancelado = threading.Event()
    progreso = m._Progreso(lambda a: None, cancelado)
    cancelado.set()
    with pytest.raises(m.Cancelado):
        progreso.descarga({"status": "downloading", "info_dict": {}})
    with pytest.raises(m.Cancelado):
        progreso.proceso({"status": "started", "postprocessor": "Merger"})


class _YDLFalso:
    """Imita lo justo de YoutubeDL: extract_info, process_ie_result y los ganchos."""

    comportamiento = "ok"
    patrocinios: ClassVar[list] = []
    ultimas_opciones: ClassVar[dict] = {}

    info: ClassVar[dict] = {}
    ultimo_info: ClassVar[dict] = {}

    def __init__(self, opciones):
        type(self).ultimas_opciones = opciones
        self.opciones = self.params = opciones
        self.anadidos: list = []

    def urlopen(self, url):
        if url == "https://y/429":
            raise HTTPError(Response(io.BytesIO(), url, {}, 429))
        return io.BytesIO(f"WEBVTT {url}".encode())

    def add_post_processor(self, pp, when):
        self.anadidos.append((type(pp).__name__, when))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download):
        assert not download
        if self.comportamiento == "error":
            raise DownloadError("ERROR: [youtube] x: Video unavailable")
        if self.comportamiento == "vacio":
            return None
        return {"title": "Título", "duration": 10, "format_id": "18", "filesize": 10, **self.info}

    def process_ie_result(self, info, download):
        type(self).ultimo_info = info
        if self.comportamiento == "cancelar":
            raise DownloadCancelled
        destino = Path(self.opciones["paths"]["home"])
        for gancho in self.opciones["progress_hooks"]:
            gancho({"status": "finished", "info_dict": {"format_id": "18"}})
        if self.comportamiento == "sin_fichero":
            return {**info, "requested_downloads": []}
        ruta = destino / "Título.mp3"
        ruta.write_bytes(b"x")
        if self.anadidos:
            assert self.anadidos == [("SponsorBlockPP", "after_filter")]
            info = {**info, "sponsorblock_chapters": self.patrocinios}
        return {**info, "requested_downloads": [{"filepath": str(ruta)}]}


@pytest.fixture
def ydl_falso(monkeypatch):
    monkeypatch.setattr(yt_dlp, "YoutubeDL", _YDLFalso)
    monkeypatch.setattr(_YDLFalso, "info", {})
    monkeypatch.setattr(_YDLFalso, "patrocinios", [])
    yield _YDLFalso
    _YDLFalso.comportamiento = "ok"


def _pedir(tmp_path, formato="mp4", **opciones):
    return _motor(tmp_path).descargar(
        "jNQXAC9IVRw", formato, tmp_path, lambda a: None, threading.Event(), Opciones(**opciones)
    )


def test_descargar_con_subtitulos(tmp_path, ydl_falso):
    ydl_falso.info = {
        "subtitles": {"es-ES": [{"ext": "json3", "url": "https://y/j"}, {"ext": "vtt", "url": "https://y/v"}]}
    }
    assert _pedir(tmp_path, subtitulos="es").nota is None
    assert ydl_falso.ultimo_info["subtitles"] == {"es-ES": [{"ext": "vtt", "data": "WEBVTT https://y/v"}]}
    assert ydl_falso.ultimas_opciones["subtitleslangs"] == ["es-ES"]
    ydl_falso.info = {"automatic_captions": {"es": [{"ext": "vtt", "url": "https://y/a"}]}}
    assert "automáticos" in _pedir(tmp_path, subtitulos="es").nota


@pytest.mark.parametrize(
    "info, nota",
    [
        ({}, "El vídeo no tiene subtítulos en español."),
        ({"subtitles": {"es": [{"ext": "json3", "url": "https://y/j"}]}}, "El vídeo no tiene"),
        ({"automatic_captions": {"es": [{"ext": "vtt", "url": "https://y/429"}]}}, "el vídeo va sin ellos"),
    ],
)
def test_sin_subtitulos_el_video_se_entrega_igual(tmp_path, ydl_falso, info, nota):
    ydl_falso.info = info
    resultado = _pedir(tmp_path, subtitulos="es")
    assert nota in resultado.nota and resultado.archivo.is_file()
    assert ydl_falso.ultimo_info["subtitles"] == ydl_falso.ultimo_info["automatic_captions"] == {}


def test_el_recorte_del_mp4_avisa_de_que_no_es_exacto(tmp_path, ydl_falso):
    assert "unos segundos antes" in _pedir(tmp_path, inicio=5).nota
    assert _pedir(tmp_path, fin=5).nota is None
    assert _pedir(tmp_path, "mp3", inicio=5).nota is None


def test_descargar_sin_patrocinios(tmp_path, ydl_falso):
    assert _pedir(tmp_path, "mp3", sin_patrocinios=True).nota == "Nadie ha marcado patrocinios en este vídeo."
    ydl_falso.patrocinios = [{"category": "sponsor"}]
    assert _pedir(tmp_path, "mp3", sin_patrocinios=True).nota == "Se ha quitado un patrocinio."
    ydl_falso.patrocinios = [{"category": "sponsor"}, {"category": "selfpromo"}, {"category": "intro"}]
    assert _pedir(tmp_path, "mp3", sin_patrocinios=True).nota == "Se han quitado 2 patrocinios."


def test_descargar_bien(tmp_path, ydl_falso):
    avisos = []
    resultado = _motor(tmp_path).descargar("jNQXAC9IVRw", "mp3", tmp_path, avisos.append, threading.Event())
    assert resultado.archivo == tmp_path / "Título.mp3"
    assert resultado.titulo == "Título"
    assert [a.fase for a in avisos][:2] == ["preparando", "descargando"]
    assert _codec(ydl_falso.ultimas_opciones) == "mp3"
    assert resultado.nota is None


@pytest.mark.parametrize(
    "comportamiento, excepcion, mensaje",
    [
        ("error", m.ErrorMotor, "no existe"),
        ("vacio", m.ErrorMotor, "No se pudo"),
        ("sin_fichero", m.ErrorMotor, "demasiado grande"),
        ("cancelar", m.Cancelado, None),
    ],
)
def test_descargar_falla(tmp_path, ydl_falso, comportamiento, excepcion, mensaje):
    ydl_falso.comportamiento = comportamiento
    with pytest.raises(excepcion, match=mensaje) as error:
        _motor(tmp_path).descargar("jNQXAC9IVRw", "mp3", tmp_path, lambda a: None, threading.Event())
    if comportamiento == "error":
        assert error.value.averia is False  # «vídeo no disponible» depende del vídeo


def test_error_desconocido_es_averia(tmp_path, ydl_falso, monkeypatch):
    def fallar(self, url, download):
        raise DownloadError("ERROR: [youtube] x: algo que nunca habíamos visto")

    monkeypatch.setattr(_YDLFalso, "extract_info", fallar)
    with pytest.raises(m.ErrorMotor) as error:
        _motor(tmp_path).descargar("jNQXAC9IVRw", "mp3", tmp_path, lambda a: None, threading.Event())
    assert error.value.averia is True


def test_descargar_cancelado_antes_de_bajar(tmp_path, ydl_falso):
    cancelado = threading.Event()
    cancelado.set()
    with pytest.raises(m.Cancelado):
        _motor(tmp_path).descargar("jNQXAC9IVRw", "mp3", tmp_path, lambda a: None, cancelado)


def test_descargar_error_tras_cancelar_es_cancelacion(tmp_path, ydl_falso):
    ydl_falso.comportamiento = "error"
    cancelado = threading.Event()

    def avisar(avance):
        cancelado.set()

    with pytest.raises(m.Cancelado):
        _motor(tmp_path).descargar("jNQXAC9IVRw", "mp3", tmp_path, avisar, cancelado)


def test_formato_desconocido(tmp_path):
    with pytest.raises(m.ErrorMotor, match="Formato"):
        _motor(tmp_path).descargar("jNQXAC9IVRw", "flac", tmp_path, lambda a: None, threading.Event())


def test_registro_solo_escribe_al_depurar(caplog):
    caplog.set_level("DEBUG", logger="bajamar.motor")
    callado = m._Registro(depurar=False)
    for metodo in ("debug", "info", "warning", "error"):
        getattr(callado, metodo)("https://youtu.be/secreto")
    assert not caplog.records
    hablador = m._Registro(depurar=True)
    for metodo in ("debug", "info", "warning", "error"):
        getattr(hablador, metodo)("mensaje")
    assert len(caplog.records) == 4
