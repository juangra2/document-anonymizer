"""Nombres en una conversacion escrita (tickets de soporte, correos): el nombre de
pila suelto que el modelo de lenguaje no reconoce.

  - tras un saludo: "Hola Eva,", "Buenos días Rosa", "Buenas tardes, Ramiro:";
  - tras una despedida, en la misma linea o en la siguiente: "Un saludo, Emilio",
    "Gracias,\\nTeo";
  - la firma sola en su linea al final de una intervencion ("Loren"), solo en un
    texto con forma de conversacion ("Usuario: ...", "Soporte: ...").

El nombre tiene que empezar por un nombre de pila del padron: "Hola equipo",
"Hola CAU" o "Un saludo, El equipo de Sistemas" no son nadie.  Siguen, en la
misma linea, los apellidos que haya (palabras del padron con mayuscula).
"""
from __future__ import annotations

import re

from app.services.pii import gazetteer
from app.services.pii.credenciales import CORTESIA
from app.services.pii.models import PiiEntity

FUENTE = "conversacion"

_S = r"[^\S\r\n]"
_PALABRA = r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][a-záéíóúñüàèòïç'’\-]+"
_SALUDO = re.compile(
    r"(?<![\w])(?i:hola|buen[oa]s" + _S + r"+(?:d[ií]as|tardes|noches)|buenas|bon" + _S + r"+dia"
    r"|bona" + _S + r"+(?:tarda|nit)|bones|hello|hi|dear|good" + _S + r"+(?:morning|afternoon))"
    r",?" + _S + r"+(?=" + _PALABRA + r")")
_DESPEDIDA = re.compile(
    r"(?<![\w])(?i:un" + _S + r"+(?:cordial" + _S + r"+)?saludo|saludos(?:" + _S + r"+cordiales)?"
    r"|atentamente|cordialmente|(?:muchas" + _S + r"+)?gracias|salutacions|(?:moltes" + _S + r"+)?gr[aà]cies"
    r"|cordialment|(?:best|kind)" + _S + r"+regards|regards|best|thanks|thank" + _S + r"+you)"
    r"(?:" + _S + r"*[,.:]?" + _S + r"*\r?\n" + _S + r"*|" + _S + r"*,?" + _S + r"+)(?=" + _PALABRA + r")")
# Rotulo de quien habla: el texto es una conversacion.
_HABLANTE = re.compile(
    r"(?im)^" + _S + r"*(?:usuari[oa]?|soporte|suport|t[eé]cnic[oa]?|agente|operador[a]?|cliente"
    r"|ciudadan[oa]|interesad[oa])" + _S + r"*:")
_LINEA_DE_FIRMA = re.compile(r"(?m)^" + _S + r"*(?P<nombre>" + _PALABRA + r"(?:" + _S + r"+" + _PALABRA
                             + r"){0,2})" + _S + r"*$")


def _nombre_en(texto: str, inicio: int) -> tuple[int, int] | None:
    """El nombre que empieza en `inicio`: un nombre de pila y, en la misma linea,
    las palabras del padron que le sigan (hasta cuatro en total)."""
    palabras = []
    for m in re.compile(_PALABRA).finditer(texto, inicio):
        hueco = texto[palabras[-1].end():m.start()] if palabras else texto[inicio:m.start()]
        if hueco.strip() or "\n" in hueco or len(palabras) == 4:
            break
        n = gazetteer.normalize(m.group())
        if n in CORTESIA or not gazetteer.is_person_token(n):
            break
        if not palabras and n not in gazetteer.given_names():
            return None
        palabras.append(m)
    if not palabras:
        return None
    return palabras[0].start(), palabras[-1].end()


def detectar(texto: str) -> list[PiiEntity]:
    salida: list[PiiEntity] = []

    def añadir(span: tuple[int, int] | None) -> None:
        if span:
            salida.append(PiiEntity("PERSON", span[0], span[1], 0.85, source=FUENTE,
                                    text=texto[span[0]:span[1]]))

    for patron in (_SALUDO, _DESPEDIDA):
        for m in patron.finditer(texto):
            añadir(_nombre_en(texto, m.end()))
    if _HABLANTE.search(texto):
        for m in _LINEA_DE_FIRMA.finditer(texto):
            # La ultima linea de la intervencion: la siguiente esta en blanco, es
            # el rotulo de quien habla despues o no hay; y la anterior acaba en
            # una frase terminada.
            detras = texto[m.end():].split("\n", 2)
            siguiente = detras[1] if len(detras) > 1 else ""
            if siguiente.strip() and not _HABLANTE.match(siguiente):
                continue
            delante = texto[:m.start()].rstrip()
            if not delante or delante[-1] not in ".!?,:":
                continue
            añadir(_nombre_en(texto, m.start("nombre")))
    return salida


_SALUDO_DELANTE = re.compile(_SALUDO.pattern.replace(r"(?=" + _PALABRA + r")", "") + r"$")
_DESPEDIDA_DELANTE = re.compile(_DESPEDIDA.pattern.replace(r"(?=" + _PALABRA + r")", "") + r"$")


def presentado(texto: str, inicio: int) -> bool:
    """Si lo que empieza en `inicio` va tras un saludo o una despedida ("Buenos
    días Rosa", "Gracias,\\nRosa") o es la firma sola en su linea de una
    conversacion: es una persona aunque su nombre sea tambien una palabra."""
    delante = texto[max(0, inicio - 60):inicio]
    if _SALUDO_DELANTE.search(delante) or _DESPEDIDA_DELANTE.search(delante):
        return True
    linea = _LINEA_DE_FIRMA.match(texto, texto.rfind("\n", 0, inicio) + 1)
    return bool(linea and linea.start("nombre") == inicio and _HABLANTE.search(texto))


def es_conversacion(texto: str) -> bool:
    """Si el texto tiene forma de conversacion: alguna linea empieza por el rotulo
    de quien habla ("Usuario:", "Soporte:")."""
    return bool(_HABLANTE.search(texto))
