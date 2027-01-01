"""Cola de descargas en memoria.

No se guarda nada en disco salvo el fichero mientras se prepara y espera a que el navegador lo recoja.
Al recogerlo, al cancelar o al caducar se borra, y con él toda la información del trabajo.
"""

from __future__ import annotations

import logging
import queue
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .config import Config
from .enlaces import miniatura
from .motor import Avance, Aviso, Cancelado, ErrorMotor, Resultado
from .opciones import SIN_OPCIONES, Opciones

registro = logging.getLogger("bajamar.trabajos")


class Motor(Protocol):
    def descargar(
        self,
        id_video: str,
        formato: str,
        destino: Path,
        avisar: Aviso,
        cancelado: threading.Event,
        pedido: Opciones,
    ) -> Resultado: ...


class Rechazado(Exception):
    def __init__(self, mensaje: str, estado_http: int = 429):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.estado_http = estado_http


ACTIVOS = ("en_cola", "preparando", "descargando", "procesando")

# De lo que puede haber listo y sin recoger, lo más que puede ser de una sola persona: pedir vídeos y no
# guardarlos dejaría sin sitio a las demás.
_PARTE_POR_PERSONA = 1 / 4


@dataclass
class Trabajo:
    id: str
    id_video: str
    formato: str
    cliente: str
    opciones: Opciones = SIN_OPCIONES
    estado: str = "en_cola"
    progreso: float | None = None
    velocidad: float | None = None
    eta: int | None = None
    titulo: str | None = None
    paso: str | None = None
    error: str | None = None
    nota: str | None = None
    carpeta: Path | None = None
    archivo: Path | None = None
    tamano: int = 0
    visto: float = field(default_factory=time.monotonic)
    terminado: float | None = None
    entregando: bool = False
    cancelado: threading.Event = field(default_factory=threading.Event)

    def publico(self, posicion: int | None) -> dict[str, Any]:
        datos: dict[str, Any] = {
            "id": self.id,
            "estado": self.estado,
            "formato": self.formato,
            "titulo": self.titulo,
            "miniatura": miniatura(self.id_video),
            "progreso": self.progreso,
            "velocidad": self.velocidad,
            "eta": self.eta,
            "paso": self.paso,
            "error": self.error,
            "nota": self.nota,
        }
        if posicion is not None:
            datos["posicion"] = posicion
        if self.estado == "listo" and self.archivo:
            datos["nombre"] = self.archivo.name
            datos["tamano"] = self.tamano
        return datos


class Gestor:
    def __init__(self, config: Config, motor: Motor):
        self.config = config
        self.motor = motor
        self._trabajos: dict[str, Trabajo] = {}
        self._cola: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._parar = threading.Event()
        self._hilos: list[threading.Thread] = []
        # Fallos seguidos que no dependen del vídeo. Solo un número: nada sobre qué se pidió.
        self.averias_seguidas = 0

    # --- ciclo de vida ------------------------------------------------------------------------------
    def iniciar(self) -> None:
        self._vaciar_carpeta()
        for i in range(self.config.simultaneas):
            hilo = threading.Thread(target=self._trabajar, name=f"descarga-{i}", daemon=True)
            hilo.start()
            self._hilos.append(hilo)
        hilo = threading.Thread(target=self._limpiar_periodicamente, name="limpieza", daemon=True)
        hilo.start()
        self._hilos.append(hilo)

    def parar(self) -> None:
        self._parar.set()
        with self._lock:
            for t in self._trabajos.values():
                t.cancelado.set()
        for _ in range(self.config.simultaneas):
            self._cola.put(None)
        for hilo in self._hilos:
            hilo.join(timeout=10)
        self._vaciar_carpeta()

    def _vaciar_carpeta(self) -> None:
        """Al arrancar y al parar no queda nada de descargas anteriores."""
        base = self.config.dir_trabajo
        base.mkdir(parents=True, exist_ok=True)
        for hijo in base.iterdir():
            if hijo.name.startswith("t-"):
                shutil.rmtree(hijo, ignore_errors=True)

    # --- API ----------------------------------------------------------------------------------------
    def crear(self, id_video: str, formato: str, cliente: str, opciones: Opciones = SIN_OPCIONES) -> Trabajo:
        with self._lock:
            activos = [t for t in self._trabajos.values() if t.estado in ACTIVOS]
            if sum(1 for t in activos if t.cliente == cliente) >= self.config.max_por_ip:
                raise Rechazado("Ya tienes descargas en marcha. Espera a que terminen.")
            if self._sin_recoger(cliente) >= self.config.espera_max * _PARTE_POR_PERSONA:
                raise Rechazado("Tienes ficheros listos sin guardar. Guárdalos o espera a que se borren.")
            if len(activos) >= self.config.max_cola:
                raise Rechazado("El servidor está ocupado. Prueba en unos minutos.", 503)
            if not self._hay_sitio(len(activos) + 1):
                raise Rechazado("El servidor no tiene sitio ahora mismo. Prueba en unos minutos.", 503)
            trabajo = Trabajo(
                id=secrets.token_urlsafe(18),
                id_video=id_video,
                formato=formato,
                cliente=cliente,
                opciones=opciones,
            )
            self._trabajos[trabajo.id] = trabajo
        self._cola.put(trabajo.id)
        return trabajo

    def _sin_recoger(self, cliente: str) -> int:
        """Bytes listos que esta persona ha dejado sin guardar; lo que se está enviando no cuenta."""
        return sum(t.tamano for t in self._trabajos.values() if t.cliente == cliente and not t.entregando)

    def _hay_sitio(self, descargas: int) -> bool:
        """Con el disco lleno no falla solo Bajamar, sino todo lo que haya en el equipo: se cuenta con lo
        más que pueden ocupar las descargas en marcha y con lo que espera a que alguien lo recoja."""
        if sum(t.tamano for t in self._trabajos.values()) >= self.config.espera_max:
            return False
        try:
            libre = shutil.disk_usage(self.config.dir_trabajo).free
        except OSError:
            return True
        return libre >= descargas * self.config.tamano_max

    def consultar(self, id_trabajo: str) -> dict[str, Any] | None:
        with self._lock:
            trabajo = self._trabajos.get(id_trabajo)
            if not trabajo:
                return None
            trabajo.visto = time.monotonic()
            posicion = None
            if trabajo.estado == "en_cola":
                # El diccionario conserva el orden de llegada.
                en_cola = [t.id for t in self._trabajos.values() if t.estado == "en_cola"]
                posicion = en_cola.index(trabajo.id) + 1
            return trabajo.publico(posicion)

    def cancelar(self, id_trabajo: str) -> bool:
        with self._lock:
            trabajo = self._trabajos.get(id_trabajo)
            if not trabajo:
                return False
            trabajo.cancelado.set()
            if trabajo.estado not in ACTIVOS or trabajo.estado == "en_cola":
                self._olvidar(trabajo)
            return True

    def archivo_para_entregar(self, id_trabajo: str) -> Trabajo | None:
        with self._lock:
            trabajo = self._trabajos.get(id_trabajo)
            if not trabajo or trabajo.estado != "listo" or not trabajo.archivo:
                return None
            trabajo.entregando = True
            return trabajo

    def entregado(self, trabajo: Trabajo, completo: bool) -> None:
        """Tras enviar el fichero entero se borra; si se cortó, se puede reintentar hasta caducar."""
        with self._lock:
            trabajo.entregando = False
            if completo:
                self._olvidar(trabajo)

    def resumen(self) -> dict[str, int]:
        with self._lock:
            estados = [t.estado for t in self._trabajos.values()]
        return {
            "activos": sum(1 for e in estados if e in ACTIVOS),
            "listos": estados.count("listo"),
            "averias_seguidas": self.averias_seguidas,
        }

    # --- interno ------------------------------------------------------------------------------------
    def _olvidar(self, trabajo: Trabajo) -> None:
        """Con el lock tomado: borra el fichero y el registro del trabajo."""
        self._trabajos.pop(trabajo.id, None)
        if trabajo.carpeta:
            shutil.rmtree(trabajo.carpeta, ignore_errors=True)
            trabajo.carpeta = None
            trabajo.archivo = None

    def _trabajar(self) -> None:
        while not self._parar.is_set():
            id_trabajo = self._cola.get()
            if id_trabajo is None:
                return
            with self._lock:
                trabajo = self._trabajos.get(id_trabajo)
                if not trabajo or trabajo.cancelado.is_set():
                    continue
                trabajo.estado = "preparando"
                trabajo.carpeta = self.config.dir_trabajo / f"t-{secrets.token_hex(8)}"
            self._ejecutar(trabajo)

    def _ejecutar(self, trabajo: Trabajo) -> None:
        if trabajo.carpeta is None:
            return

        def avisar(avance: Avance) -> None:
            with self._lock:
                trabajo.estado = avance.fase
                trabajo.progreso = avance.progreso
                trabajo.velocidad = avance.velocidad
                trabajo.eta = avance.eta
                trabajo.paso = avance.paso
                if avance.titulo:
                    trabajo.titulo = avance.titulo

        inicio = time.monotonic()
        try:
            # Dentro del try: con el disco lleno falla esta descarga, no el hilo que atiende la cola.
            trabajo.carpeta.mkdir(parents=True)
            resultado = self.motor.descargar(
                trabajo.id_video,
                trabajo.formato,
                trabajo.carpeta,
                avisar,
                trabajo.cancelado,
                trabajo.opciones,
            )
        except Cancelado:
            with self._lock:
                self._olvidar(trabajo)
            return
        except ErrorMotor as exc:
            if exc.averia:
                self.averias_seguidas += 1
            self._fallar(trabajo, exc.mensaje)
            return
        except Exception as exc:  # noqa: BLE001 — cualquier fallo inesperado acaba en un mensaje
            self.averias_seguidas += 1
            registro.error("Fallo inesperado en una descarga (%s)", type(exc).__name__)
            if self.config.depurar:
                registro.exception("Detalle")
            self._fallar(trabajo, "Error inesperado en el servidor.")
            return
        tamano = resultado.archivo.stat().st_size
        with self._lock:
            if trabajo.cancelado.is_set():
                self._olvidar(trabajo)
                return
            self.averias_seguidas = 0
            trabajo.estado = "listo"
            trabajo.archivo = resultado.archivo
            trabajo.tamano = tamano
            trabajo.titulo = resultado.titulo
            trabajo.nota = resultado.nota
            trabajo.progreso = 1.0
            trabajo.paso = trabajo.velocidad = trabajo.eta = None
            trabajo.terminado = time.monotonic()
        # Ni siquiera esto queda en el registro salvo al depurar: nada sobre las descargas hechas.
        registro.debug("Descarga %s preparada en %.0f s", trabajo.formato, time.monotonic() - inicio)

    def _fallar(self, trabajo: Trabajo, mensaje: str) -> None:
        with self._lock:
            trabajo.estado = "error"
            trabajo.error = mensaje
            trabajo.terminado = time.monotonic()
            if trabajo.carpeta:
                shutil.rmtree(trabajo.carpeta, ignore_errors=True)
                trabajo.carpeta = None
        registro.debug("Descarga %s fallida: %s", trabajo.formato, mensaje)

    def limpiar(self, ahora: float | None = None) -> None:
        ahora = time.monotonic() if ahora is None else ahora
        with self._lock:
            for trabajo in list(self._trabajos.values()):
                if trabajo.estado in ACTIVOS:
                    if ahora - trabajo.visto > self.config.abandono:
                        trabajo.cancelado.set()
                        if trabajo.estado == "en_cola":
                            self._olvidar(trabajo)
                elif (
                    trabajo.terminado
                    and not trabajo.entregando
                    and ahora - trabajo.terminado > self.config.caducidad
                ):
                    self._olvidar(trabajo)

    def _limpiar_periodicamente(self) -> None:
        while not self._parar.wait(10):
            self.limpiar()
