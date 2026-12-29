"""Nombres en una conversacion escrita (tickets de soporte, correos): el nombre de
pila suelto que el modelo de lenguaje no reconoce.

  - tras un saludo: "Hola Eva,", "Buenos días Rosa", "Buenas tardes, Ramiro:";
  - tras una despedida, en la misma linea o en la siguiente: "Un saludo, Emilio",
    "Gracias,\\nTeo";
  - la firma sola en su linea al final de una intervencion ("Loren"), solo en un
    texto con forma de conversacion ("Usuario: ...", "Soporte: ...").

Tambien (tickets reales, 28-12-2026): el nombre en mayusculas y con una inicial
("Buenos días JUAN M GARCÍA LÓPEZ"), tras "A/A" ("A/A ROSARIO"), la firma con la
barra de una tabla detras ("Un saludo, |\nRosario |") y el nombre entre parentesis
tras una extension o un telefono ("ext. 41234(Rosario)").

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
_PALABRA = (r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ](?:[a-záéíóúñüàèòïç'’\-]+|[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ'’\-]+)")
# Una inicial en medio de un nombre en mayusculas: "JUAN M GARCÍA", "Juan M. García".
_INICIAL = r"[A-ZÁÉÍÓÚÑ]\.?"
_SALUDO = re.compile(
    r"(?<![\w])(?i:hola|buen[oa]s" + _S + r"+(?:d[ií]as|tardes|noches)|buenas|bon" + _S + r"+dia"
    r"|a/a|a" + _S + r"+la" + _S + r"+atenci[oó]n" + _S + r"+de"
    r"|bona" + _S + r"+(?:tarda|nit)|bones|hello|hi|dear|good" + _S + r"+(?:morning|afternoon))"
    r",?" + _S + r"+(?=" + _PALABRA + r")")
_DESPEDIDA = re.compile(
    r"(?<![\w])(?i:un" + _S + r"+(?:cordial" + _S + r"+)?saludo|saludos(?:" + _S + r"+cordiales)?"
    r"|atentamente|cordialmente|(?:muchas" + _S + r"+)?gracias|salutacions|(?:moltes" + _S + r"+)?gr[aà]cies"
    r"|cordialment|(?:best|kind)" + _S + r"+regards|regards|best|thanks|thank" + _S + r"+you)"
    r"(?:" + _S + r"*[,.:]?" + _S + r"*\|?" + _S + r"*\r?\n" + _S + r"*\|?" + _S + r"*|" + _S + r"*,?" + _S + r"+)"
    r"(?=" + _PALABRA + r")")
# Rotulo de quien habla: el texto es una conversacion.
_HABLANTE = re.compile(
    r"(?im)^" + _S + r"*(?:usuari[oa]?|soporte|suport|t[eé]cnic[oa]?|agente|operador[a]?|cliente"
    r"|ciudadan[oa]|interesad[oa])" + _S + r"*:")
_LINEA_DE_FIRMA = re.compile(r"(?m)^" + _S + r"*(?P<nombre>" + _PALABRA + r"(?:" + _S + r"+" + _PALABRA
                             + r"){0,2})" + _S + r"*$")


_PALABRA_O_INICIAL = re.compile(_PALABRA + r"|(?<![\w])" + _INICIAL + r"(?![\w])")


def _nombre_en(texto: str, inicio: int) -> tuple[int, int] | None:
    """El nombre que empieza en `inicio`: un nombre de pila y, en la misma linea,
    las palabras del padron que le sigan (hasta cuatro en total, sin contar las
    iniciales de en medio)."""
    palabras = []
    for m in _PALABRA_O_INICIAL.finditer(texto, inicio):
        hueco = texto[palabras[-1].end():m.start()] if palabras else texto[inicio:m.start()]
        if hueco.strip() or "\n" in hueco or len(palabras) == 5:
            break
        if len(m.group().rstrip(".")) == 1:
            # Una inicial, solo detras del nombre de pila y con algo detras.
            if not palabras:
                return None
            palabras.append(m)
            continue
        n = gazetteer.normalize(m.group())
        if n in CORTESIA or not gazetteer.is_person_token(n):
            break
        if not palabras and n not in gazetteer.given_names():
            return None
        palabras.append(m)
    while palabras and len(palabras[-1].group().rstrip(".")) == 1:
        palabras.pop()
    if not palabras:
        return None
    return palabras[0].start(), palabras[-1].end()


_CON_INICIALES = re.compile(
    r"(?<![\w.])(?P<n>" + _PALABRA + r"(?:" + _S + r"+" + _PALABRA + r"){0,3})" + _S
    + r"+(?P<i>[A-ZÁÉÍÓÚÑ]\." + _S + r"[A-ZÁÉÍÓÚÑ]\.)(?![\w])")
# El nombre entre parentesis tras una extension o un telefono: "ext. 41234(Rosario)",
# "41235 (Ana Ruiz)".
_TRAS_UN_NUMERO = re.compile(
    r"(?i:ext\.?|extensi[oó]n)?" + _S + r"*\d{4,}" + _S + r"*\(" + _S + r"*(?=" + _PALABRA + r")")


def detectar(texto: str) -> list[PiiEntity]:
    salida: list[PiiEntity] = []

    def añadir(span: tuple[int, int] | None) -> None:
        if span:
            salida.append(PiiEntity("PERSON", span[0], span[1], 0.85, source=FUENTE,
                                    text=texto[span[0]:span[1]]))

    # Un apellido (o nombre y apellidos) del padron con dos iniciales: "GARCÍA M. P."
    for m in _CON_INICIALES.finditer(texto):
        palabras = m.group("n").split()
        if (" ".join(m.group("i").split()) not in ("S. L.", "S. A.", "C. B.", "S. C.")
                and all(gazetteer.is_person_token(gazetteer.normalize(p)) for p in palabras)
                and gazetteer.normalize(palabras[0]) not in CORTESIA):
            añadir((m.start(), m.end()))
    for patron in (_SALUDO, _DESPEDIDA, _TRAS_UN_NUMERO):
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
