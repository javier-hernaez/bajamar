"use strict";

const $ = (id) => document.getElementById(id);
const formulario = $("formulario");
const campoUrl = $("url");
const campoClave = $("clave");
const bloqueClave = $("bloque-clave");
const aviso = $("aviso");
const tarjeta = $("tarjeta");
const barra = $("barra");
const estado = $("estado");
const botonesFormato = formulario.querySelectorAll("button[name=formato]");

const CLAVE_GUARDADA = "bajamar.clave";
const ACTIVOS = ["en_cola", "preparando", "descargando", "procesando"];
const numero = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

let trabajo = null; // { id, estado }
let temporizador = null;

function leerClave() {
  try { return localStorage.getItem(CLAVE_GUARDADA) || ""; } catch { return ""; }
}
function guardarClave(valor) {
  try { valor ? localStorage.setItem(CLAVE_GUARDADA, valor) : localStorage.removeItem(CLAVE_GUARDADA); } catch { /* sin almacenamiento */ }
}

function tamano(bytes) {
  if (!bytes && bytes !== 0) return "";
  const unidades = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (bytes >= 1024 && i < unidades.length - 1) { bytes /= 1024; i++; }
  return `${numero.format(bytes)} ${unidades[i]}`;
}

function tiempo(segundos) {
  if (segundos == null) return "";
  if (segundos < 60) return `${segundos} s`;
  const m = Math.floor(segundos / 60);
  return m < 60 ? `${m} min ${segundos % 60} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

function mostrarAviso(texto) {
  aviso.textContent = texto || "";
  aviso.hidden = !texto;
}

function ocupado(si) {
  botonesFormato.forEach((b) => { b.disabled = si; });
  campoUrl.readOnly = si;
}

function pintarBarra(progreso) {
  const relleno = barra.firstElementChild;
  if (progreso == null) {
    barra.classList.add("indeterminada");
    barra.removeAttribute("aria-valuenow");
    relleno.style.width = "";
  } else {
    const pct = Math.round(progreso * 100);
    barra.classList.remove("indeterminada");
    barra.setAttribute("aria-valuenow", String(pct));
    relleno.style.width = `${pct}%`;
  }
}

function pintar(datos) {
  tarjeta.hidden = false;
  $("titulo").textContent = datos.titulo || "Preparando…";
  if (datos.miniatura && $("miniatura").src !== datos.miniatura) $("miniatura").src = datos.miniatura;
  estado.classList.toggle("error", datos.estado === "error");
  $("cancelar").hidden = !ACTIVOS.includes(datos.estado);
  $("otro").hidden = ACTIVOS.includes(datos.estado);
  $("enlace").hidden = datos.estado !== "listo";

  switch (datos.estado) {
    case "en_cola":
      pintarBarra(null);
      estado.textContent = datos.posicion > 1 ? `En cola: hay ${datos.posicion - 1} delante` : "Empezando…";
      break;
    case "preparando":
      pintarBarra(null);
      estado.textContent = "Buscando el vídeo…";
      break;
    case "descargando": {
      pintarBarra(datos.progreso);
      const partes = ["Descargando"];
      if (datos.progreso != null) partes[0] += ` ${Math.round(datos.progreso * 100)} %`;
      if (datos.velocidad) partes.push(`${tamano(datos.velocidad)}/s`);
      if (datos.eta != null) partes.push(`quedan ${tiempo(datos.eta)}`);
      estado.textContent = partes.join(" · ");
      break;
    }
    case "procesando":
      pintarBarra(null);
      estado.textContent = `${datos.paso || "Procesando"}…`;
      break;
    case "listo":
      pintarBarra(1);
      estado.textContent = `Listo: ${datos.nombre} (${tamano(datos.tamano)})`;
      break;
    case "error":
      pintarBarra(0);
      estado.textContent = datos.error || "No se pudo descargar.";
      break;
  }
}

function descargarFichero(id) {
  const enlace = $("enlace");
  enlace.href = `/api/trabajos/${id}/archivo`;
  enlace.setAttribute("download", "");
  enlace.click();
}

async function consultar() {
  if (!trabajo) return;
  const consultado = trabajo;
  let respuesta;
  let datos;
  try {
    respuesta = await fetch(`/api/trabajos/${consultado.id}`, { cache: "no-store" });
    if (respuesta.status !== 404) {
      // Con el servidor parado, el proxy contesta por él con una página de error, no con JSON.
      if (!respuesta.ok) throw new Error(`Error ${respuesta.status}`);
      datos = await respuesta.json();
    }
  } catch {
    if (trabajo !== consultado) return;
    pintarBarra(null);
    estado.textContent = "El servidor no responde. Reintentando…";
    temporizador = setTimeout(consultar, 2500);
    return;
  }
  if (trabajo !== consultado) return; // se canceló, o se pidió otra, mientras llegaba la respuesta
  if (respuesta.status === 404) {
    terminar();
    pintar({ estado: "error", error: "La descarga se ha perdido (¿se reinició el servidor?). Vuelve a pedirla." });
    return;
  }
  trabajo.estado = datos.estado;
  pintar(datos);
  if (datos.estado === "listo") {
    terminar();
    descargarFichero(trabajo.id);
  } else if (datos.estado === "error") {
    terminar();
  } else {
    temporizador = setTimeout(consultar, datos.estado === "en_cola" ? 1500 : 700);
  }
}

function terminar() {
  clearTimeout(temporizador);
  temporizador = null;
  ocupado(false);
}

async function empezar(formato) {
  mostrarAviso("");
  const url = campoUrl.value.trim();
  if (!url) {
    mostrarAviso("Pega primero el enlace del vídeo.");
    campoUrl.focus();
    return;
  }
  ocupado(true);
  const clave = campoClave.value || leerClave();
  let respuesta;
  try {
    respuesta = await fetch("/api/trabajos", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Clave": clave },
      body: JSON.stringify({ url, formato }),
    });
  } catch {
    ocupado(false);
    mostrarAviso("No hay conexión con el servidor.");
    return;
  }
  const datos = await respuesta.json().catch(() => ({}));
  if (respuesta.status === 401) {
    guardarClave("");
    bloqueClave.hidden = false;
    campoClave.focus();
    ocupado(false);
    mostrarAviso(campoClave.value ? "Clave incorrecta." : "Escribe la clave de acceso.");
    return;
  }
  if (!respuesta.ok) {
    ocupado(false);
    mostrarAviso(datos.error || "No se pudo empezar la descarga.");
    return;
  }
  if (clave) guardarClave(clave);
  bloqueClave.hidden = true;
  trabajo = { id: datos.id, estado: "en_cola" };
  pintar({ estado: "en_cola", posicion: 1 });
  consultar();
}

formulario.addEventListener("submit", (evento) => {
  evento.preventDefault();
  const formato = evento.submitter?.value || "mp4";
  empezar(formato);
});

$("cancelar").addEventListener("click", () => {
  if (!trabajo) return;
  fetch(`/api/trabajos/${trabajo.id}`, { method: "DELETE" }).catch(() => {});
  trabajo = null;
  terminar();
  tarjeta.hidden = true;
  campoUrl.focus();
});

$("otro").addEventListener("click", () => {
  trabajo = null;
  tarjeta.hidden = true;
  campoUrl.value = "";
  campoUrl.focus();
});

// Si se cierra la página a medias, el servidor deja de trabajar en esa descarga.
window.addEventListener("pagehide", () => {
  if (trabajo && ACTIVOS.includes(trabajo.estado)) {
    navigator.sendBeacon(`/api/trabajos/${trabajo.id}/cancelar`);
  }
});

// Enlace recibido al compartir desde otra app (?url=… o ?text=…) o desde un marcador.
(function alCargar() {
  const parametros = new URLSearchParams(location.search);
  const recibido = parametros.get("url") || parametros.get("text") || "";
  if (recibido) {
    campoUrl.value = recibido.trim();
    history.replaceState(null, "", "/");
  }
  fetch("/api/config")
    .then((r) => r.json())
    .then((config) => {
      if (config.clave && !leerClave()) bloqueClave.hidden = false;
    })
    .catch(() => {});
})();
