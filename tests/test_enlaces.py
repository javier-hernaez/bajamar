import pytest

from bajamar.enlaces import EnlaceNoValido, extraer_id, miniatura, url_canonica

ID = "jNQXAC9IVRw"


@pytest.mark.parametrize(
    "texto",
    [
        ID,
        f"https://www.youtube.com/watch?v={ID}",
        f"https://youtube.com/watch?v={ID}&t=10s",
        f"http://m.youtube.com/watch?feature=share&v={ID}",
        f"https://music.youtube.com/watch?v={ID}&list=RDAMVM",
        f"https://www.youtube.com/watch?v={ID}&list=PL1234567890",
        f"https://youtu.be/{ID}?si=abcdef",
        f"https://www.youtube.com/shorts/{ID}",
        f"https://www.youtube.com/live/{ID}?feature=shared",
        f"https://www.youtube.com/embed/{ID}",
        f"https://www.youtube-nocookie.com/embed/{ID}",
        f"youtube.com/watch?v={ID}",
        f"youtu.be/{ID}",
        f"  https://youtu.be/{ID}  ",
        f"Mira este vídeo: https://youtu.be/{ID}. ¡Es el primero!",
        f"«https://youtu.be/{ID}»",
        f"HTTPS://WWW.YOUTUBE.COM/watch?v={ID}",
        f"https://www.youtube.com/watch/{ID}",
        f"https://www.youtube.com/watch?v={ID}…",
        f"(https://youtu.be/{ID}!)",
        f"[{ID}](https://youtu.be/{ID})",
    ],
)
def test_reconoce_enlaces_de_youtube(texto):
    assert extraer_id(texto) == ID


def test_un_identificador_que_parece_una_palabra_se_acepta_con_el_enlace():
    assert extraer_id("https://youtu.be/descargalos") == "descargalos"


@pytest.mark.parametrize(
    "texto, mensaje",
    [
        ("", "Pega"),
        ("hola", "Pega"),
        ("descargalos", "Pega"),
        ("Descargalos", "Pega"),
        ("DESCARGALOS", "Pega"),
        ("34612345678", "Pega"),
        ("https://[youtube.com/watch?v=" + ID, "mal escrito"),
        ("https://[", "mal escrito"),
        ("https://www.youtube.com/watch", "No encuentro"),
        (f"https://vimeo.com/{ID}", "Solo se admiten"),
        (f"https://youtube.com.ejemplo.net/watch?v={ID}", "Solo se admiten"),
        (f"https://youtube.com@127.0.0.1/watch?v={ID}", "Solo se admiten"),
        (f"http://127.0.0.1:8030/watch?v={ID}", "Solo se admiten"),
        ("https://www.youtube.com/watch?v=corto", "No encuentro"),
        ("https://www.youtube.com/@canal", "No encuentro"),
        ("https://www.youtube.com/playlist?list=PL1234567890", "listas"),
        ("https://youtu.be/", "No encuentro"),
        ("https://youtu.be/" + "a" * 3000, "demasiado largo"),
    ],
)
def test_rechaza_lo_que_no_es_un_video(texto, mensaje):
    with pytest.raises(EnlaceNoValido, match=mensaje):
        extraer_id(texto)


def test_urls_derivadas():
    assert url_canonica(ID) == f"https://www.youtube.com/watch?v={ID}"
    assert miniatura(ID) == f"https://i.ytimg.com/vi/{ID}/mqdefault.jpg"
