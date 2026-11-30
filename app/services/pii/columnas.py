"""Columnas de persona en una tabla: la celda bajo "Beneficiario/a" es un nombre.

Un nombre que no esta en el padron ("Oluwaseun Adeyemi") no lo avalan las reglas
de nombres, pero en una tabla lo dice su cabecera.  Es lo que hace el Excel con
sus columnas (xlsx.tipo_por_cabecera), para las tablas de un Word, un Markdown o
un PDF: filas de celdas separadas por tabuladores, una fila por linea.

Una cabecera de persona es una celda hecha solo de palabras de persona
("Beneficiario/a", "Nombre y apellidos", "Nom i cognoms"): "Nombre del curso" o
"Responsable del servicio" no lo son.  Y la fila es de cabeceras solo si otra de
sus celdas tambien lo es ("DNI/NIE", "Cuenta (IBAN)", "Importe"): en un
formulario vertical ("Nombre ⇥ Teresa Navarro", "DNI / NIF ⇥ 29.384.751-K") la
celda de al lado es el valor, y la columna de los rotulos no es de nombres.  Bajo ella, cada fila con el mismo numero
de celdas da su celda de esa columna, si tiene letras y ninguna cifra.  La
tabla acaba en la primera linea sin tabuladores o con otro numero de celdas.
"""
from __future__ import annotations

import re

#: Palabras que pueden formar una cabecera de persona, normalizadas como el Excel.
_DE_PERSONA = {
    "nombre", "nombres", "apellidos", "apellido", "nom", "cognoms", "cognom", "persona",
    "interesado", "interesada", "interessat", "interessada", "solicitante", "sollicitant", "sol", "licitant",
    "titular", "beneficiario", "beneficiaria", "beneficiari", "beneficiaris", "beneficiarios",
    "inscrito", "inscrita", "inscrit", "firmante", "signant", "socio", "socia", "soci",
    "representante", "representant", "alumno", "alumna", "alumne",
}
_ENLACES = {"y", "i", "e", "a", "o", "de", "del", "la", "el", "completo", "completa", "complet", "s", "es"}
_MAX_PALABRAS = 6


def es_cabecera_de_persona(celda: str) -> bool:
    from app.services.office.xlsx import _normal

    palabras = _normal(celda).split()
    return (bool(palabras) and any(p in _DE_PERSONA for p in palabras)
            and all(p in _DE_PERSONA or p in _ENLACES for p in palabras))


def columna_de_persona(cabeceras: list[str]) -> int | None:
    """La columna de persona de una fila de cabeceras, o None si no lo es."""
    from app.services.office.xlsx import IMPORTES, _normal, tipo_por_cabecera

    if len(cabeceras) < 2 or any(re.search(r"\d", c) for c in cabeceras):
        return None
    # "Nombre y apellidos:" es el rotulo de un formulario, no la cabecera de una
    # columna: una cabecera de tabla no termina en dos puntos.
    if any(c.strip().endswith(":") for c in cabeceras):
        return None
    columna = next((i for i, c in enumerate(cabeceras) if es_cabecera_de_persona(c)), None)
    if columna is None:
        return None
    otras = [c for i, c in enumerate(cabeceras) if i != columna and c.strip()]
    conocidas = [c for c in otras if tipo_por_cabecera(c) or _normal(c) in IMPORTES]
    return columna if conocidas else None


def _celdas(linea: str, inicio: int) -> list[tuple[int, int]]:
    salida, pos = [], inicio
    for trozo in linea.split("\t"):
        salida.append((pos, pos + len(trozo)))
        pos += len(trozo) + 1
    return salida


def es_nombre_de_celda(valor: str) -> bool:
    return (bool(re.search(r"[^\W\d_]{2}", valor)) and not re.search(r"\d", valor)
            and len(valor.split()) <= _MAX_PALABRAS)


def celdas_de_persona(texto: str) -> list[tuple[int, int]]:
    """(inicio, fin) de cada celda bajo una cabecera de persona, sin los espacios."""
    salida: list[tuple[int, int]] = []
    columna, ancho = None, 0
    pos = 0
    for linea in texto.split("\n"):
        inicio, pos = pos, pos + len(linea) + 1
        if "\t" not in linea:
            columna = None
            continue
        celdas = _celdas(linea, inicio)
        valores = [texto[a:b] for a, b in celdas]
        cabecera = columna_de_persona(valores)
        if cabecera is not None:
            columna, ancho = cabecera, len(celdas)
            continue
        if columna is None or len(celdas) != ancho:
            columna = None
            continue
        a, b = celdas[columna]
        valor = texto[a:b]
        if es_nombre_de_celda(valor):
            a += len(valor) - len(valor.lstrip())
            b -= len(valor) - len(valor.rstrip())
            salida.append((a, b))
    return salida
