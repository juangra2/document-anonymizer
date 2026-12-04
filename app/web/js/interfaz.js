/**
 * La configuración de cada instalación (interfaz.toml, servida en /interface):
 * título, institución, red, un aviso, un enlace de ayuda, el logo y a quién
 * avisar cuando algo falla.
 *
 * Todo lo que llega del fichero se pone como TEXTO (textContent), nunca como
 * HTML: un «<img onerror=…>» en el fichero sale escrito tal cual.  Los enlaces
 * se construyen elemento a elemento y solo con http, https, mailto o tel.  Si
 * la configuración no llega, se queda lo de siempre (texts/es.js).
 *
 * Las frases llevan dos huecos que se rellenan aquí: `[soporte]` (el nombre,
 * con el correo, el teléfono y la web como enlaces) y `[red]`.
 */
import { TEXTOS as T } from "./texts/index.js";

const $ = (id) => document.getElementById(id);

const conf = {
  titulo: T.app.titulo,
  institucion: T.app.organizacion,
  red: T.app.red,
  aviso: "",
  enlace_ayuda: "",
  logo: false,
  soporte: { nombre: T.app.soporte, correo: "", telefono: "", enlace: "" },
};

const texto = (v) => typeof v === "string";

/** Mezcla lo que dice el servidor; un campo de otro tipo se ignora. */
export function aplicar(nueva) {
  if (!nueva || typeof nueva !== "object") return;
  ["titulo", "institucion", "red", "aviso", "enlace_ayuda"].forEach((k) => {
    if (texto(nueva[k])) conf[k] = nueva[k];
  });
  if (typeof nueva.logo === "boolean") conf.logo = nueva.logo;
  if (nueva.soporte && typeof nueva.soporte === "object") {
    ["nombre", "correo", "telefono", "enlace"].forEach((k) => {
      if (texto(nueva.soporte[k])) conf.soporte[k] = nueva.soporte[k];
    });
  }
  if (!conf.titulo) conf.titulo = T.app.titulo;
  if (!conf.red) conf.red = T.app.red;
  if (!conf.soporte.nombre) conf.soporte.nombre = T.app.soporte;
  pintarCabecera();
}

function web(direccion) {
  try {
    const url = new URL(direccion);
    return ["http:", "https:"].includes(url.protocol) ? url : null;
  } catch {
    return null;
  }
}

function enlace(href, visible) {
  const a = document.createElement("a");
  a.href = href;
  a.textContent = visible;
  a.rel = "noopener noreferrer";
  return a;
}

export function pintarCabecera() {
  $("titulo").textContent = conf.titulo;
  document.title = conf.titulo;
  $("organizacion").textContent = conf.institucion;
  $("organizacion").classList.toggle("hidden", !conf.institucion);

  const ayuda = web(conf.enlace_ayuda);
  $("avisoInstitucionTexto").textContent = conf.aviso;
  const enlaceAyuda = $("enlaceAyuda");
  enlaceAyuda.classList.toggle("hidden", !ayuda);
  if (ayuda) {
    enlaceAyuda.href = ayuda.href;
    enlaceAyuda.textContent = T.app.ayuda;
    enlaceAyuda.target = "_blank";
    enlaceAyuda.rel = "noopener noreferrer";
  }
  $("avisoInstitucion").classList.toggle("hidden", !conf.aviso && !ayuda);

  const logo = $("logo");
  logo.classList.toggle("hidden", !conf.logo);
  if (conf.logo) {
    logo.alt = conf.institucion || conf.titulo;
    logo.src = `interface/logo?v=${Date.now()}`;
  } else {
    logo.removeAttribute("src");
  }
}

/** El contacto de soporte como nodos: «nombre (correo, teléfono, web)». */
function contacto() {
  const { nombre, correo, telefono, enlace: direccion } = conf.soporte;
  const nodos = [document.createTextNode(nombre)];
  const extras = [];
  if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(correo)) extras.push(enlace(`mailto:${correo}`, correo));
  const cifras = telefono.replace(/[^+0-9]/g, "");
  if (cifras.replace("+", "").length >= 3) extras.push(enlace(`tel:${cifras}`, telefono));
  const url = web(direccion);
  if (url) {
    const a = enlace(url.href, url.host);
    a.target = "_blank";
    extras.push(a);
  }
  if (extras.length) {
    nodos.push(document.createTextNode(" ("));
    extras.forEach((nodo, i) => {
      if (i) nodos.push(document.createTextNode(", "));
      nodos.push(nodo);
    });
    nodos.push(document.createTextNode(")"));
  }
  return nodos;
}

/** La frase en *elemento*, como texto, con [red] y [soporte] rellenos. */
export function pintarTexto(elemento, frase) {
  const partes = String(frase ?? "").replaceAll("[red]", conf.red).split("[soporte]");
  elemento.textContent = "";
  partes.forEach((parte, i) => {
    if (i) elemento.append(...contacto());
    elemento.append(document.createTextNode(parte));
  });
}

/** La misma frase como texto plano (para donde no caben enlaces). */
export function textoPlano(frase) {
  const caja = document.createElement("span");
  pintarTexto(caja, frase);
  return caja.textContent;
}
