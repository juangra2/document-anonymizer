/**
 * El ojo de las contraseñas: un botón junto a cada campo para verla u ocultarla.
 *
 * Se pone solo a todos los `input[type=password]` de la página, así que un
 * campo nuevo lo lleva sin tocar nada.  El botón dice en su nombre lo que hará
 * al pulsarlo («Mostrar contraseña» / «Ocultar contraseña»), que es lo que lee
 * el lector de pantalla; es un <button>, así que va con el tabulador, Intro y la
 * barra espaciadora.  Vista, la contraseña no pasa por el corrector ortográfico.
 *
 * Se vuelve a ocultar al enviar, al cambiar de pestaña (`ocultarOjos`) y cuando
 * la página deja de verse (otra pestaña del navegador, el equipo bloqueado).
 */
import { TEXTOS as T } from "./texts/index.js";

const campos = [];

/** El ojo abierto (mostrar) o tachado (ocultar), del color del texto. */
function icono(tachado) {
  const svg = document.getElementById("iconoOjo").content.firstElementChild.cloneNode(true);
  if (!tachado) svg.querySelector(".tachon").remove();
  return svg;
}

/** Cambia el tipo del campo sin mover el cursor: el navegador lo lleva al
 * principio, y lo que se siguiera escribiendo entraría delante. */
function cambiar(campo, boton, tipo) {
  const desde = campo.selectionStart;
  const hasta = campo.selectionEnd;
  campo.type = tipo;
  if (desde !== null) campo.setSelectionRange(desde, hasta);
  pintar(campo, boton);
}

function pintar(campo, boton) {
  const vista = campo.type === "text";
  const nombre = vista ? T.ojo.ocultar : T.ojo.mostrar;
  boton.setAttribute("aria-label", nombre);
  boton.title = nombre;
  boton.classList.toggle("on", vista);
  boton.replaceChildren(icono(vista));
}

export function ponerOjos(raiz = document) {
  raiz.querySelectorAll('input[type="password"]').forEach((campo) => {
    if (campo.dataset.ojo) return;
    campo.dataset.ojo = "si";
    campo.spellcheck = false;
    campo.setAttribute("autocapitalize", "off");
    const caja = document.createElement("span");
    caja.className = "con-ojo";
    campo.replaceWith(caja);
    caja.append(campo);
    const boton = document.createElement("button");
    boton.type = "button";
    boton.className = "ojo";
    boton.setAttribute("aria-controls", campo.id);
    boton.onclick = () => cambiar(campo, boton, campo.type === "password" ? "text" : "password");
    caja.append(boton);
    campos.push([campo, boton]);
    pintar(campo, boton);
  });
}

export function ocultarOjos() {
  campos.forEach(([campo, boton]) => {
    if (campo.type !== "password") cambiar(campo, boton, "password");
  });
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") ocultarOjos();
});
