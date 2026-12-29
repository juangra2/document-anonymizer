"""Fechas que no tienen la forma de siempre ("17/06/2026", "17 de junio de 2026").

En los correos y los tickets se escriben de muchas otras maneras, y la regla es
tachar todas:
  - con el dia de la semana delante, que va con la fecha (con el dia de la
    semana, una fecha sin año dice el año): "miércoles, 17 de junio de 2026",
    "lunes día 1 de junio", "Miercoles 27 de Marzo";
  - sin año, con el dia de la semana: "jueves 13 de junio";
  - con el mes abreviado: "1 jun 2026 11:00", "5 de jun. de 2026";
  - con el año con punto: "14 de junio de 2.024";
  - con la hora detras, que va con la fecha: "17 de junio de 2026 12:50";
  - dia y mes en cifras, sin año, solo con algo delante que diga que es una
    fecha ("el 29/9", "viernes 29/9"): suelto, "29/9" puede ser otra cosa.
  - en cifras con guiones o con el año en dos cifras: "01-03-2025", "1-03-2025",
    "12/03/26", "martes 3-06-2025 a las 9:30";
  - el sello de tiempo de un programa o un registro: "2025-05-12 10:22:33.123456+02",
    "1980-05-12T00:00:00";
  - en una conversacion, la hora suelta con "a las" delante o "h" detras: "a las
    9:30", "9:15 h".
Sin año ni dia de la semana, "el 3 de junio" solo se tapa en un texto con
forma de conversacion ("Usuario: ...", "Soporte: ...", decidido el 21-12-2026):
en un documento administrativo es la fecha de un acto ("con efectos del 2 de
enero"), y en el corpus de prueba no es un dato.  Nunca la de una norma ("Ley
39/2015, de 1 de octubre").
"""
from __future__ import annotations

import re

from app.services.pii.models import PiiEntity

_S = r"[^\S\r\n]"
_SEMANA = (r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo"
           r"|dilluns|dimarts|dimecres|dijous|divendres|dissabte|diumenge)")
_DIA = r"(?:0?[1-9]|[12]\d|3[01])"
_MES_LARGO = (r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre"
              r"|noviembre|diciembre|gener|febrer|mar[çc]|abril|maig|juny|juliol|agost|setembre"
              r"|octubre|novembre|desembre)")
_MES_CORTO = r"(?:ene|feb|febr|mar|abr|may|jun|jul|ago|sep|sept|set|oct|nov|dic|gen|des)\.?"
_AÑO = r"(?:(?:19|20)\d{2}|1\.9\d{2}|2\.0\d{2})"
_HORA = r"(?:,?" + _S + r"+(?:a" + _S + r"+las" + _S + r"+)?(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?!\d))"
# "día" solo tras el dia de la semana ("lunes día 1 de junio"): "el día 2 de enero"
# de un acto administrativo no es de nadie, y "día 9 de junio de 2024" ya se tapa
# sin el "día".
_PREFIJO = r"(?P<semana>" + _SEMANA + r",?" + _S + r"+(?:d[ií]a" + _S + r"+)?)?"

_ESCRITA = re.compile(
    r"(?<![\w/])" + _PREFIJO + _DIA
    + r"(?:" + _S + r"+de" + _S + r"+(?P<largo1>" + _MES_LARGO + r")|" + _S + r"+de" + _S + r"+(?P<corto1>"
    + _MES_CORTO + r")|" + _S + r"+(?P<largo2>" + _MES_LARGO + r")|" + _S + r"+(?P<corto2>" + _MES_CORTO + r"))"
    + r"(?![\w])"
    + r"(?:(?:" + _S + r"+de" + _S + r"+|,?" + _S + r"+)(?P<año>" + _AÑO + r")(?![\d.]\d))?"
    + r"(?P<hora>" + _HORA + r")?",
    re.IGNORECASE)
_NUMERICA_SIN_AÑO = re.compile(
    r"(?<![\w/.])" + _PREFIJO + r"(?P<d>" + _DIA + r")/(?P<m>0?[1-9]|1[0-2])(?![\d/\-]|[.,]\d)"
    + r"(?P<hora>" + _HORA + r")?", re.IGNORECASE)
_NUMERICA_CON_SEMANA = re.compile(
    r"(?<![\w/])" + _SEMANA + r",?" + _S + r"+" + _DIA + r"/(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}"
    + r"(?:" + _HORA + r")?(?!\d)", re.IGNORECASE)

# En cifras con guiones ("01-03-2025", "1-03-2025") o barras con el año en dos
# cifras ("12/03/26"); con puntos, solo con el año entero ("12.03.2025").
_NUMERICA_OTRAS = re.compile(
    r"(?<![\w/.\-])" + _PREFIJO + _DIA
    + r"(?:-(?:0?[1-9]|1[0-2])-(?:(?:19|20)\d{2}|\d{2})|/(?:0?[1-9]|1[0-2])/\d{2}"
    r"|\.(?:0?[1-9]|1[0-2])\.(?:19|20)\d{2})(?![\w/\-]|[.,]\d)"
    + r"(?P<hora>" + _HORA + r")?", re.IGNORECASE)
# Sello de tiempo ISO: "2025-05-12", "2025-05-12 10:22:33.123456+02", "1980-05-12T00:00:00Z".
_ISO = re.compile(
    r"(?<![\w\-])(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"(?:[T ](?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:[.,]\d{1,9})?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?)?(?![\w\-])")
# La hora suelta, en una conversacion: "a las 9:30", "9:15 h", "10:00 horas".
_HORA_SUELTA = re.compile(
    r"(?i)(?:(?<![\w])a" + _S + r"+las" + _S + r"+(?P<h1>(?:[01]?\d|2[0-3]):[0-5]\d)(?:" + _S + r"*h(?:oras|rs?)?\b)?"
    r"|(?<![\d:])(?P<h2>(?:[01]?\d|2[0-3]):[0-5]\d)" + _S + r"*h(?:oras|rs?)?\b)")

# La fecha de una norma: "Ley 39/2015, de 1 de octubre", "Real Decreto 203/2021, de 30 de marzo".
_NORMA_DELANTE = re.compile(
    r"(?i)(?:\d+/(?:19|20)\d{2}|\b(?:ley|llei|decreto|decret|orden|ordre|resoluci[oó]n?|reglamento|reglament"
    r"|instrucci[oó]n?|circular|acuerdo|acord|sentencia|edicto|edicte))\b[^\n;]{0,60}?,?"
    + _S + r"*de" + _S + r"+$")
# Lo que dice que "29/9" es una fecha: la palabra justo delante.
_DELANTE_DE_FECHA = re.compile(r"(?i)(?<![\w])(?:el|del|al|hasta|desde|antes|despu[eé]s|d[ií]a)" + _S + r"+$")


def detectar(texto: str) -> list[PiiEntity]:
    from app.services.pii.conversacion import es_conversacion

    salida: list[PiiEntity] = []
    conversacion = es_conversacion(texto)

    def añadir(a: int, b: int) -> None:
        salida.append(PiiEntity("DATE_TIME", a, b, 0.88, source="deterministic_regex", text=texto[a:b]))

    for m in _ESCRITA.finditer(texto):
        # Sin año, con el dia de la semana delante ("jueves 13 de junio") o en
        # una conversacion ("le llamo el 3 de junio"; "3 jun", sin "de", no).
        if m.group("año") or m.group("semana"):
            añadir(m.start(), m.end())
        elif (conversacion and not m.group("corto2")
              and not _NORMA_DELANTE.search(texto[max(0, m.start() - 90):m.start()])):
            añadir(m.start(), m.end())
    for m in _NUMERICA_SIN_AÑO.finditer(texto):
        if not m.group("semana") and not _DELANTE_DE_FECHA.search(texto[max(0, m.start() - 12):m.start()]):
            continue
        añadir(m.start(), m.end())
    for m in _NUMERICA_CON_SEMANA.finditer(texto):
        añadir(m.start(), m.end())
    for m in _NUMERICA_OTRAS.finditer(texto):
        añadir(m.start(), m.end())
    for m in _ISO.finditer(texto):
        añadir(m.start(), m.end())
    if conversacion:
        for m in _HORA_SUELTA.finditer(texto):
            a = m.start("h1") if m.group("h1") else m.start("h2")
            añadir(a, m.end())
    return salida
