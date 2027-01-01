"""Reconoce enlaces de YouTube y los reduce a la forma canónica de un único vídeo.

Solo se aceptan vídeos de YouTube: así el servidor no puede usarse para descargar de cualquier sitio
ni para hacer peticiones a direcciones arbitrarias (por ejemplo, a la red local).
"""

import re
from urllib.parse import parse_qs, urlsplit

_ID = re.compile(r"[A-Za-z0-9_-]{11}")
# Once letras seguidas, o un teléfono, también tienen forma de identificador. Uno de verdad que sea así
# sale una vez de cada miles, y con el enlace entero se acepta igual.
_PALABRA_O_NUMERO = re.compile(r"[A-Z]?[a-z_-]+|[A-Z_-]+|[0-9-]+")
_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtube-nocookie.com",
    "youtube-nocookie.com",
}
# Rutas con el identificador como primer segmento tras el prefijo: /shorts/ID, /live/ID, /embed/ID…
_PREFIJOS = ("shorts", "live", "embed", "v", "e", "watch")
# Lo que se pega al final de un enlace escrito en una frase y nunca es parte de él.
_CIERRES = ".,;:!?…)]}>»\"'”’"
# Primer enlace dentro de un texto compartido («Mira esto: https://youtu.be/…»).
_URL_EN_TEXTO = re.compile(
    r"https?://\S+|(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/\S+", re.IGNORECASE
)


class EnlaceNoValido(ValueError):
    """El texto no contiene un enlace a un vídeo de YouTube."""


def extraer_id(texto: str) -> str:
    """Devuelve el identificador de 11 caracteres del vídeo o lanza EnlaceNoValido."""
    texto = (texto or "").strip()
    if len(texto) > 2048:
        raise EnlaceNoValido("El enlace es demasiado largo.")
    if _ID.fullmatch(texto) and not _PALABRA_O_NUMERO.fullmatch(texto):
        return texto

    encontrado = _URL_EN_TEXTO.search(texto)
    if not encontrado:
        raise EnlaceNoValido("Pega un enlace de YouTube.")
    url = encontrado.group(0).rstrip(_CIERRES)
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url

    try:
        partes = urlsplit(url)
    except ValueError:  # un «[» suelto, por ejemplo
        raise EnlaceNoValido("Ese enlace está mal escrito. Cópialo otra vez de YouTube.") from None
    host = (partes.hostname or "").lower()
    if host not in _HOSTS:
        raise EnlaceNoValido("Solo se admiten enlaces de YouTube.")

    segmentos = [s for s in partes.path.split("/") if s]
    candidato = None
    if host == "youtu.be":
        candidato = segmentos[0] if segmentos else None
    elif segmentos == ["watch"]:
        candidato = (parse_qs(partes.query).get("v") or [None])[0]
    elif len(segmentos) >= 2 and segmentos[0] in _PREFIJOS:
        candidato = segmentos[1]

    if candidato and _ID.fullmatch(candidato):
        return candidato
    if segmentos[:1] == ["playlist"]:
        raise EnlaceNoValido("Las listas de reproducción no se admiten: pega el enlace de un vídeo.")
    raise EnlaceNoValido("No encuentro el vídeo en ese enlace.")


def url_canonica(id_video: str) -> str:
    return f"https://www.youtube.com/watch?v={id_video}"


def miniatura(id_video: str) -> str:
    return f"https://i.ytimg.com/vi/{id_video}/mqdefault.jpg"
