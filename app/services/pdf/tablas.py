"""Columnas de persona en una tabla de un PDF digital.

En un PDF una tabla no es una tabla: son palabras colocadas en filas, y el texto
de cada fila llega al analizador con las celdas separadas por espacios ("Hamza
El Idrissi X9127345W ES93 0049..."), sin saber que el nombre esta bajo
"Beneficiario/a".  Aqui se rehacen las columnas por la posicion de las palabras
y se aplica la misma regla que en un Word (pii/columnas.py): la celda bajo una
cabecera de persona es un nombre, este o no en el padron.

  - filas: palabras con el centro vertical a la misma altura;
  - celdas de una fila: palabras separadas por un hueco mayor que su altura;
  - cabecera: una fila sin cifras con una celda de persona; las columnas empiezan
    donde empieza cada una de sus celdas;
  - la tabla acaba en una fila con una palabra que cruza el borde de una columna
    (un parrafo) o tras un hueco vertical de mas de dos filas y media.
Una celda de varias lineas ("Mª Desamparados Ferrer" / "Gil") son dos filas con
palabras solo en esa columna: cuenta cada una.
"""
from __future__ import annotations

import fitz

from app.services.pii.columnas import columna_de_persona, es_nombre_de_celda
from app.services.pii.models import PiiEntity

_HUECO_DE_CELDA = 1.0          # en alturas de palabra
_HUECO_DE_TABLA = 2.5          # en alturas de fila


def _filas(page: fitz.Page) -> list[list[tuple]]:
    palabras = sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    filas: list[list[tuple]] = []
    for w in palabras:
        centro = (w[1] + w[3]) / 2
        if filas:
            ultima = filas[-1]
            arriba, abajo = min(x[1] for x in ultima), max(x[3] for x in ultima)
            if arriba <= centro <= abajo:
                ultima.append(w)
                continue
        filas.append([w])
    return [sorted(f, key=lambda w: w[0]) for f in filas]


def _celdas(fila: list[tuple]) -> list[list[tuple]]:
    celdas = [[fila[0]]]
    for w in fila[1:]:
        anterior = celdas[-1][-1]
        alto = max(w[3] - w[1], anterior[3] - anterior[1])
        if w[0] - anterior[2] > _HUECO_DE_CELDA * alto:
            celdas.append([w])
        else:
            celdas[-1].append(w)
    return celdas


def _texto(palabras: list[tuple]) -> str:
    return " ".join(w[4] for w in palabras)


def _rect(palabras: list[tuple]) -> fitz.Rect:
    r = fitz.Rect(palabras[0][:4])
    for w in palabras[1:]:
        r |= fitz.Rect(w[:4])
    return r


def celdas_de_persona_en_pagina(page: fitz.Page) -> list[tuple[PiiEntity, list[fitz.Rect]]]:
    salida: list[tuple[PiiEntity, list[fitz.Rect]]] = []
    filas = _filas(page)
    i = 0
    while i < len(filas):
        celdas = _celdas(filas[i])
        textos = [_texto(c) for c in celdas]
        columna = columna_de_persona(textos)
        if columna is None:
            i += 1
            continue
        inicios = [c[0][0] for c in celdas]
        bordes = inicios[1:]
        desde = inicios[columna] - 2
        hasta = inicios[columna + 1] - 2 if columna + 1 < len(inicios) else float("inf")
        alto_fila = max(w[3] - w[1] for w in filas[i])
        abajo = max(w[3] for w in filas[i])
        i += 1
        while i < len(filas):
            fila = filas[i]
            arriba = min(w[1] for w in fila)
            if arriba - abajo > _HUECO_DE_TABLA * alto_fila:
                break
            if any(w[0] < b - 1 < w[2] for w in fila for b in bordes):
                break                                   # un parrafo cruza las columnas
            suyas = [w for w in fila if desde <= w[0] < hasta]
            if suyas:
                valor = _texto(suyas)
                if es_nombre_de_celda(valor):
                    salida.append((PiiEntity("PERSON", 0, len(valor), 0.9, source="columna_de_persona",
                                             text=valor), [_rect(suyas)]))
            abajo = max(w[3] for w in fila)
            i += 1
    return salida
