"""Columnas de persona en una tabla: la celda bajo "Beneficiario/a" es un nombre.

Un nombre que no esta en el padron ("Oluwaseun Adeyemi") no lo avalan las reglas
de nombres, pero en una tabla lo dice su cabecera.  Es lo que hace el Excel con
sus columnas (xlsx.tipo_por_cabecera), para las tablas de un Word, un Markdown o
un PDF: filas de celdas separadas por tabuladores, una fila por linea.  Igual
con las columnas de credenciales ("Usuario", "Contrasenya", "PIN"): la celda es
el usuario o la contraseña si tiene su forma (pii/credenciales.py).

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


_CREDENCIALES = ("USER_ID", "PASSWORD")


def _tipo_de_columna(celda: str) -> str | None:
    from app.services.office.xlsx import tipo_por_cabecera

    if es_cabecera_de_persona(celda):
        return "PERSON"
    tipo = tipo_por_cabecera(celda)
    return tipo if tipo in _CREDENCIALES else None


def columnas_tipadas(cabeceras: list[str]) -> dict[int, str]:
    """{columna: tipo} de una fila de cabeceras: la primera de persona y las de
    usuario y contraseña.  Vacio si la fila no es de cabeceras."""
    from app.services.office.xlsx import IMPORTES, _normal, tipo_por_cabecera

    if len(cabeceras) < 2 or any(re.search(r"\d", c) for c in cabeceras):
        return {}
    # "Nombre y apellidos:" es el rotulo de un formulario, no la cabecera de una
    # columna: una cabecera de tabla no termina en dos puntos.
    if any(c.strip().endswith(":") for c in cabeceras):
        return {}
    salida: dict[int, str] = {}
    for i, c in enumerate(cabeceras):
        tipo = _tipo_de_columna(c)
        if tipo is None or (tipo == "PERSON" and "PERSON" in salida.values()):
            continue
        otras = [o for j, o in enumerate(cabeceras) if j != i and o.strip()]
        if any(tipo_por_cabecera(o) or _normal(o) in IMPORTES for o in otras):
            salida[i] = tipo
    return salida


def columna_de_persona(cabeceras: list[str]) -> int | None:
    """La columna de persona de una fila de cabeceras, o None si no lo es."""
    return next((i for i, t in columnas_tipadas(cabeceras).items() if t == "PERSON"), None)


def celda_vale(tipo: str, valor: str) -> bool:
    """Si la celda bajo una columna de `tipo` es un dato de ese tipo."""
    if tipo == "PERSON":
        return es_nombre_de_celda(valor)
    from app.services.pii import credenciales

    return credenciales.celda_vale(tipo, valor)


def _celdas(linea: str, inicio: int) -> list[tuple[int, int]]:
    salida, pos = [], inicio
    for trozo in linea.split("\t"):
        salida.append((pos, pos + len(trozo)))
        pos += len(trozo) + 1
    return salida


def es_nombre_de_celda(valor: str) -> bool:
    return (bool(re.search(r"[^\W\d_]{2}", valor)) and not re.search(r"\d", valor)
            and len(valor.split()) <= _MAX_PALABRAS)


def celdas_tipadas(texto: str) -> list[tuple[int, int, str]]:
    """(inicio, fin, tipo) de cada celda bajo una cabecera de persona, de usuario
    o de contraseña, sin los espacios."""
    salida: list[tuple[int, int, str]] = []
    columnas: dict[int, str] = {}
    ancho = 0
    pos = 0
    for linea in texto.split("\n"):
        inicio, pos = pos, pos + len(linea) + 1
        if "\t" not in linea:
            columnas = {}
            continue
        celdas = _celdas(linea, inicio)
        valores = [texto[a:b] for a, b in celdas]
        cabecera = columnas_tipadas(valores)
        if cabecera:
            columnas, ancho = cabecera, len(celdas)
            continue
        if not columnas or len(celdas) != ancho:
            columnas = {}
            continue
        for columna, tipo in columnas.items():
            a, b = celdas[columna]
            valor = texto[a:b]
            if celda_vale(tipo, valor):
                a += len(valor) - len(valor.lstrip())
                b -= len(valor) - len(valor.rstrip())
                salida.append((a, b, tipo))
    return salida


def celdas_de_persona(texto: str) -> list[tuple[int, int]]:
    """(inicio, fin) de cada celda bajo una cabecera de persona, sin los espacios."""
    return [(a, b) for a, b, tipo in celdas_tipadas(texto) if tipo == "PERSON"]
