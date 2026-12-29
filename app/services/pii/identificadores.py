"""DNI y numeros de expediente o de registro en las formas que aparecen en los
tickets de soporte y los correos (evaluacion de los tickets reales, 28-12-2026):

  DNI
  - siete cifras y la letra, sin el cero de delante ("4839201R"), si la letra
    cuadra; si no cuadra es un expediente de Segex (ver mas abajo);
  - pegado a su etiqueta ("DNI48392017V");
  - con puntos y espacios de cualquier manera ("48.392017-V", "48.392.017 - V"),
    solo si la letra cuadra;
  - enmascarado en parte tras su etiqueta ("NIF '*****201R'"): lo que se ve
    tambien es del DNI.

  Expediente o registro
  - Segex: siete cifras y una letra que no cuadra como DNI ("2741583K"), y seis
    o siete cifras y letra tras "Segex", "PRE" o "PRO" ("PRE 274158K");
  - con su etiqueta: "N.º de registro 412/2025", "registro de entrada nº 412",
    "entrada de registro 1234 de 2025";
  - letra/numero-año ("E/123456-2025") y siglas y numero/año ("RC 123/2025"),
    sin etiqueta: esas formas no son otra cosa.

Una ley o un decreto ("Ley 39/2015", "Real Decreto 128/2018") nunca.
"""
from __future__ import annotations

import re

from app.services.pii.models import PiiEntity
from app.services.pii.validators_es import DNI_LETTERS

FUENTE = "deterministic_regex"

_S = r"[^\S\r\n]"
_LETRA = r"[A-HJ-NP-TV-Z]"


def _letra_cuadra(cifras: str, letra: str) -> bool:
    return bool(cifras) and DNI_LETTERS[int(cifras) % 23] == letra.upper()


# Siete cifras y una letra mayuscula, como palabra suelta (entre otras dos puede
# ir un guion: "4839201R-7302115Y").
_SIETE_Y_LETRA = re.compile(r"(?<![\w.,/*])(?P<cifras>\d{7})(?P<letra>[A-Z])(?![\w*])")
# Pegado a la etiqueta: "DNI48392017V", "NIF48392017V".
_PEGADO = re.compile(r"(?i:(?<![\w])(?:dni|nif))(?P<valor>\d{8}[A-Za-z])(?![\w])")
# Cifras con puntos o espacios irregulares y la letra tras un guion con espacios:
# "48.392017-V", "48.392.017 - V", "4.839.201-R".
_SUELTO = re.compile(
    r"(?<![\w.,])(?P<valor>\d{1,2}\.?\d{3}\.?\d{3}" + _S + r"*-?" + _S + r"*[A-Z])(?![\w])")
# Enmascarado tras la etiqueta: "NIF '*****201R'", "NIF ******17V", "DNI: 12****78Z".
_ENMASCARADO = re.compile(
    r"(?i:(?<![\w])(?:dni|nif|nie|n\.i\.f\.|d\.n\.i\.))" + _S + r"*:?" + _S + r"*['\"‘’]?"
    r"(?P<valor>(?=[\d*]*\*)(?=[\d*]*\d)[\d*]{6,9}[A-Z*]?)(?![\w*])")
# Segex: el nombre de la aplicacion o el entorno (PRE, PRO) delante.
_SEGEX = re.compile(
    r"(?<![\w])(?:(?i:segex)|PRE|PRO)" + _S + r"*:?" + _S + r"*(?:(?i:n[úu]mero|n\.?[ºo°])" + _S + r"*)?"
    r"(?P<valor>\d{6,7}[A-Z])(?![\w])")
# Registro o expediente con su etiqueta y un numero corto, numero/año o "numero de año".
_ANO = r"(?:19|20)\d{2}"
_CON_ETIQUETA = re.compile(
    r"(?i:(?<![\w])(?:registro(?:" + _S + r"+de" + _S + r"+(?:entrada|salida))?"
    r"|(?:entrada|salida)" + _S + r"+de" + _S + r"+registro|expediente|exp\.|expte\.?))"
    r"(?:" + _S + r"*(?i:n\.?[ºo°]\.?|n[úu]m\.?|n[úu]mero))?" + _S + r"*:?" + _S + r"*"
    r"(?P<valor>\d{1,7}/" + _ANO + r"|\d{1,7}" + _S + r"+de" + _S + r"+" + _ANO
    + r"|\d{2,7}(?!" + _S + r"+de" + _S + r"))(?![\w/])")
# "N.º de registro 412/2025": la etiqueta delante del tipo.
_NUMERO_DE_REGISTRO = re.compile(
    r"(?i:(?<![\w])(?:n\.?[ºo°]\.?|n[úu]m\.?|n[úu]mero)" + _S + r"+de" + _S + r"+(?:registro|entrada|expediente))"
    + _S + r"*:?" + _S + r"*(?P<valor>\d{1,7}(?:/" + _ANO + r")?)(?![\w/])")
# Sin etiqueta: letra/numero-año y siglas y numero/año.
_LETRA_NUMERO_ANO = re.compile(r"(?<![\w/])(?P<valor>[A-Z]/\d{3,7}-" + _ANO + r")(?![\w/])")
_SIGLAS_NUMERO_ANO = re.compile(
    r"(?<![\w])(?P<siglas>[A-Z]{2,5})" + _S + r"+(?P<valor>\d{1,7}/" + _ANO + r")(?![\w/])")
# Una norma no es un expediente.
_NORMAS = frozenset({"LEY", "RD", "RDL", "DL", "LO", "BOE", "DOGV", "DOCV", "BOP", "DOUE", "CE", "UE"})
_NORMA_DELANTE = re.compile(
    r"(?i)(?:ley|decreto|real" + _S + r"+decreto|orden|reglamento|directiva|resoluci[oó]n|instrucci[oó]n"
    r"|circular|llei|ordre|art[ií]culo|art\.)" + _S + r"*(?:org[aá]nica|legislativo|ley)?" + _S + r"*$")


def _ent(tipo: str, texto: str, a: int, b: int) -> PiiEntity:
    return PiiEntity(tipo, a, b, 0.9, source=FUENTE, text=texto[a:b])


def detectar(texto: str) -> list[PiiEntity]:
    salida: list[PiiEntity] = []
    for m in _SIETE_Y_LETRA.finditer(texto):
        tipo = "ES_DNI" if _letra_cuadra(m.group("cifras"), m.group("letra")) else "CASE_NUMBER"
        salida.append(_ent(tipo, texto, m.start(), m.end()))
    for m in _PEGADO.finditer(texto):
        salida.append(_ent("ES_DNI", texto, m.start("valor"), m.end("valor")))
    for m in _SUELTO.finditer(texto):
        valor = m.group("valor")
        cifras = re.sub(r"\D", "", valor)
        # Lo que ya es un DNI corriente lo cogen los otros detectores.
        if re.fullmatch(r"\d{8}[A-Z]|\d{2}\.\d{3}\.\d{3}-?[A-Z]", valor):
            continue
        if _letra_cuadra(cifras, valor[-1]):
            salida.append(_ent("ES_DNI", texto, m.start("valor"), m.end("valor")))
    for m in _ENMASCARADO.finditer(texto):
        salida.append(_ent("ES_DNI", texto, m.start("valor"), m.end("valor")))
    for m in _SEGEX.finditer(texto):
        salida.append(_ent("CASE_NUMBER", texto, m.start("valor"), m.end("valor")))
    for patron in (_CON_ETIQUETA, _NUMERO_DE_REGISTRO, _LETRA_NUMERO_ANO):
        for m in patron.finditer(texto):
            # Un año solo no es un numero: "el expediente 2023".
            if re.fullmatch(_ANO, m.group("valor")):
                continue
            salida.append(_ent("CASE_NUMBER", texto, m.start("valor"), m.end("valor")))
    for m in _SIGLAS_NUMERO_ANO.finditer(texto):
        if m.group("siglas") in _NORMAS or _NORMA_DELANTE.search(texto[max(0, m.start() - 30):m.start()]):
            continue
        salida.append(_ent("CASE_NUMBER", texto, m.start("valor"), m.end("valor")))
    return salida
