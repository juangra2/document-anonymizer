"""JSON y JSON Lines: el dato se sustituye y sale el mismo JSON, con la misma
estructura.

Lectura: la codificacion como en un texto (codificacion.leer) y un lector
propio, estricto (RFC 8259) y sin recursion, que anota donde empieza y acaba
cada cadena, cada numero y cada clave.  Lo que no es JSON se rechaza con la
linea y la columna (comas de mas, comentarios, comillas simples, NaN, ceros a
la izquierda, dos valores seguidos); tambien mas de MAX_PROFUNDIDAD niveles o
mas valores que MAX_OFFICE_CELLS.  JSON Lines (.jsonl, .ndjson): un valor por
linea, las lineas vacias se respetan.

Que se sustituye:
  - la CLAVE es la pista, como la cabecera de un Excel (xlsx.CABECERAS, con
    camelCase, guiones y plurales): el valor bajo "dni", "telefono",
    "fechaNacimiento", "password" pasa entero al marcador de su tipo.  "nombre",
    "name" o "nom" pueden ser de cualquier cosa ("departamento": {"nombre":
    "Urbanismo"}): bajo ellas, solo lo que tiene forma de nombre de persona;
  - una lista de objetos es una tabla: una clave sin nombre conocido se
    clasifica por su contenido (la misma funcion que el Excel);
  - un numero bajo una clave de dato ("telefono": 963123456) pasa a la cadena
    del marcador ("[TELÉFONO]"); un id, un total o una pagina no se tocan, ni
    true, false o null;
  - el resto de cadenas se analizan por lotes: los textos de frase (25
    caracteres o mas, con espacios, o bajo "observaciones") con el analisis
    completo; los cortos, solo los datos con forma fija (DNI, correo,
    telefono...) y los nombres que lo parecen;
  - una CLAVE que es un dato ({"12345678Z": {...}}) pasa a un marcador
    numerado ("[DNI_1]"), para que dos claves del mismo objeto no queden
    iguales;
  - cada valor quitado se busca despues en todas las cadenas (barrido).

Escritura: se sustituye sobre el texto original; lo que no cambia se queda byte
a byte (sangria, orden, escapes, saltos de linea).  Antes de entregar se
comprueba que la salida es JSON valido con la misma estructura; si no, falla.

Seudonimizar: lo mismo con etiquetas numeradas; la tabla anota si el valor era
un numero (para devolverlo sin comillas) y como iba escrito si llevaba escapes,
asi la vuelta exacta devuelve el fichero byte a byte.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from app.core.config import settings
from app.core.errors import (
    JsonDemasiadoGrandeError,
    JsonDemasiadoProfundoError,
    JsonInvalidoError,
    ProcessingError,
)
from app.schemas.report import TEXT_ENCODING_UNCERTAIN, CodedWarning, ProcessingReport
from app.services.office.paquete import Plazo, apariciones, se_barre
from app.services.texto.codificacion import leer

MAX_PROFUNDIDAD = 64
_ESPACIO = re.compile(r"[ \t\n\r]*")
_NUMERO = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")
_NORMAL = re.compile(r'[^"\\\x00-\x1f]+')
_HEX4 = re.compile(r"[0-9a-fA-F]{4}")
_ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_LITERALES = ("true", "false", "null")


@dataclass(slots=True)
class Escalar:
    clase: str                  # "clave", "cadena", "numero" o "literal"
    inicio: int                 # en el texto, con las comillas
    fin: int
    valor: str                  # la cadena ya decodificada, o el numero tal cual
    ruta: tuple                 # claves y posiciones hasta el (la de una clave, incluida ella)
    origen: list | None = None  # cadena con escapes: posicion en el texto de cada caracter, y del final

    def crudo(self, i: int, j: int) -> tuple[int, int]:
        """Del trozo [i, j) del valor decodificado al trozo del texto."""
        if self.clase == "numero":
            return self.inicio, self.fin
        if self.origen is None:
            return self.inicio + 1 + i, self.inicio + 1 + j
        return self.origen[i], self.origen[j]


# --- lectura -----------------------------------------------------------------------

def _error(texto: str, pos: int, que: str):
    linea = texto.count("\n", 0, pos) + 1
    columna = pos - (texto.rfind("\n", 0, pos) + 1) + 1
    raise JsonInvalidoError(f"Invalid JSON: {que} (line {linea}, column {columna}).", linea, columna)


def _cadena(texto: str, pos: int, fin: int) -> tuple[int, str, list | None]:
    inicio = pos
    pos += 1
    trozos: list[str] = []
    origen: list | None = None
    while True:
        m = _NORMAL.match(texto, pos, fin)
        if m:
            if origen is not None:
                origen.extend(range(m.start(), m.end()))
            trozos.append(m.group())
            pos = m.end()
        if pos >= fin:
            _error(texto, inicio, "unterminated string")
        c = texto[pos]
        if c == '"':
            if origen is not None:
                origen.append(pos)
            return pos + 1, "".join(trozos), origen
        if c != "\\":
            _error(texto, pos, "control character inside a string")
        if origen is None:
            # Primer escape: hasta aqui, cada caracter en su sitio.
            origen = list(range(inicio + 1, pos))
        e = texto[pos + 1] if pos + 1 < fin else ""
        if e in _ESCAPES and e:
            trozos.append(_ESCAPES[e])
            origen.append(pos)
            pos += 2
        elif e == "u" and _HEX4.fullmatch(texto, pos + 2, min(pos + 6, fin)):
            cp, largo = int(texto[pos + 2:pos + 6], 16), 6
            if (0xD800 <= cp < 0xDC00 and texto.startswith("\\u", pos + 6)
                    and _HEX4.fullmatch(texto, pos + 8, min(pos + 12, fin))):
                bajo = int(texto[pos + 8:pos + 12], 16)
                if 0xDC00 <= bajo < 0xE000:
                    cp, largo = 0x10000 + ((cp - 0xD800) << 10) + (bajo - 0xDC00), 12
            trozos.append(chr(cp))
            origen.append(pos)
            pos += largo
        else:
            _error(texto, pos, "invalid escape")


def _valor(texto: str, pos: int, fin: int, prefijo: tuple, escalares: list, limite: int) -> int:
    """Lee un valor JSON de texto[pos:fin] y deja sus escalares en *escalares*."""
    pila: list[list] = []          # [tipo "o"/"a", ruta, siguiente posicion]
    ruta = prefijo
    estado = "valor"

    def anotar(e: Escalar) -> None:
        escalares.append(e)
        if len(escalares) > limite:
            raise JsonDemasiadoGrandeError(f"The JSON has more than {limite} values.", limite)

    while True:
        pos = _ESPACIO.match(texto, pos, fin).end()
        if estado == "valor":
            c = texto[pos] if pos < fin else ""
            if c in ("{", "["):
                if len(pila) >= MAX_PROFUNDIDAD:
                    raise JsonDemasiadoProfundoError(
                        f"The JSON is nested more than {MAX_PROFUNDIDAD} levels deep.", MAX_PROFUNDIDAD)
                pila.append(["o" if c == "{" else "a", ruta, 0])
                pos = _ESPACIO.match(texto, pos + 1, fin).end()
                cierre = "}" if c == "{" else "]"
                if pos < fin and texto[pos] == cierre:
                    pila.pop()
                    pos += 1
                    estado = "despues"
                elif c == "{":
                    estado = "clave"
                else:
                    ruta = ruta + (0,)
                continue
            if c == '"':
                nuevo, valor, origen = _cadena(texto, pos, fin)
                anotar(Escalar("cadena", pos, nuevo, valor, ruta, origen))
                pos = nuevo
            elif c and (c == "-" or c.isdigit()):
                m = _NUMERO.match(texto, pos, fin)
                if not m:
                    _error(texto, pos, "invalid number")
                anotar(Escalar("numero", pos, m.end(), m.group(), ruta))
                pos = m.end()
            else:
                literal = next((l for l in _LITERALES if texto.startswith(l, pos, fin)), None)
                if literal is None:
                    _error(texto, pos, "unexpected character" if c else "a value was expected")
                anotar(Escalar("literal", pos, pos + len(literal), literal, ruta))
                pos += len(literal)
            estado = "despues"
        elif estado == "clave":
            if pos >= fin or texto[pos] != '"':
                _error(texto, pos, "a key in double quotes was expected")
            nuevo, clave, origen = _cadena(texto, pos, fin)
            ruta = pila[-1][1] + (clave,)
            anotar(Escalar("clave", pos, nuevo, clave, ruta, origen))
            pos = _ESPACIO.match(texto, nuevo, fin).end()
            if pos >= fin or texto[pos] != ":":
                _error(texto, pos, "':' was expected after the key")
            pos += 1
            estado = "valor"
        else:                                           # despues de un valor
            if not pila:
                return pos
            marco = pila[-1]
            c = texto[pos] if pos < fin else ""
            if c == ",":
                pos += 1
                if marco[0] == "o":
                    estado = "clave"
                else:
                    marco[2] += 1
                    ruta = marco[1] + (marco[2],)
                    estado = "valor"
            elif (c == "}" and marco[0] == "o") or (c == "]" and marco[0] == "a"):
                pila.pop()
                pos += 1
            else:
                _error(texto, pos, "',' or the end of the object or list was expected")


def leer_json(texto: str, lineas: bool = False) -> list[Escalar]:
    """Los escalares del JSON, en orden.  Lanza JsonInvalidoError (con linea y
    columna), JsonDemasiadoProfundoError o JsonDemasiadoGrandeError."""
    escalares: list[Escalar] = []
    limite = settings.max_office_cells
    if not lineas:
        fin = _valor(texto, 0, len(texto), (), escalares, limite)
        fin = _ESPACIO.match(texto, fin).end()
        if fin < len(texto):
            _error(texto, fin, "unexpected data after the JSON value")
        return escalares
    n, pos = 0, 0
    while pos <= len(texto):
        salto = texto.find("\n", pos)
        fin = len(texto) if salto < 0 else salto
        if texto[pos:fin].strip(" \t\r"):
            final = _valor(texto, pos, fin, (n,), escalares, limite)
            final = _ESPACIO.match(texto, final, fin).end()
            if final < fin:
                _error(texto, final, "unexpected data after the JSON value of this line")
            n += 1
        if salto < 0:
            break
        pos = salto + 1
    return escalares


def comprobar_json(ruta: Path, formato: str) -> None:
    """Antes de encolar: que se lee y que es JSON."""
    leer_json(leer(Path(ruta).read_bytes()).texto, formato == "jsonl")


def misma_estructura(a, b) -> bool:
    """Mismo arbol: mismas claves en numero y orden, mismas longitudes de lista,
    literales iguales; un numero puede haber pasado a la cadena de un marcador."""
    pila = [(a, b)]
    while pila:
        x, y = pila.pop()
        if isinstance(x, dict):
            if not isinstance(y, dict) or len(x) != len(y):
                return False
            pila.extend(zip(x.values(), y.values()))
        elif isinstance(x, list):
            if not isinstance(y, list) or len(x) != len(y):
                return False
            pila.extend(zip(x, y))
        elif isinstance(x, bool) or x is None:
            if x is not y:
                return False
        elif isinstance(x, (int, float)):
            if not ((type(y) is type(x) and x == y) or (isinstance(y, str) and y.startswith("["))):
                return False
        elif not isinstance(y, str):
            return False
    return True


def _registros(texto: str, lineas: bool) -> list:
    if not lineas:
        return [json.loads(texto)]
    return [json.loads(l) for l in texto.split("\n") if l.strip(" \t\r")]


# --- clasificacion --------------------------------------------------------------

#: Palabras de CABECERAS que no dicen de quien es el nombre.
_GENERICAS = {"nombre", "nombres", "name", "nom"}
#: Tipos que no se toman de un numero: un id numerico no es un usuario, ni un
#: total un importe de nadie.
_NO_DE_NUMERO = {"USER_ID", "MONEY", "BUDGET_AMOUNT", "DATE_TIME", "PERSON", "ORGANIZATION"}
#: En una cadena corta, de lo que da el analisis, lo que no tiene forma fija.
_SOLO_EN_FRASE = {"PERSON", "ORGANIZATION", "LOCATION"}


def _normal_de_clave(clave: str) -> str:
    from app.services.office.xlsx import _normal

    t = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", clave)
    t = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", t)
    return _normal(t)


def tipo_de_clave(clave: str) -> tuple[str | None, bool]:
    """(tipo, generico): el tipo que da el nombre de la clave y si es de los que
    no dicen de quien ("nombre")."""
    from app.services.office.xlsx import tipo_y_palabra

    n = _normal_de_clave(clave)
    tipo, palabra = tipo_y_palabra(n)
    if tipo is None:
        for quitar in ("s", "es"):
            singular = " ".join(p[:-len(quitar)] if p.endswith(quitar) and len(p) > len(quitar) + 2 else p
                                for p in n.split())
            if singular != n:
                tipo, palabra = tipo_y_palabra(singular)
                if tipo:
                    break
    return tipo, tipo == "PERSON" and palabra in _GENERICAS


def _parece_persona(valor: str) -> bool:
    from app.services.office.xlsx import _es_nombre
    from app.services.pii.gazetteer import given_names, normalize, surnames

    valor = valor.strip()
    if _es_nombre(valor):
        return True
    return (bool(re.fullmatch(r"[^\W\d_]{2,}", valor)) and valor[0].isupper()
            and (normalize(valor) in given_names() or normalize(valor) in surnames()))


def _patron(ruta: tuple) -> tuple:
    return tuple("[]" if isinstance(p, int) else p for p in ruta)


def _rotulo(patron: tuple) -> str:
    salida = ""
    for p in patron:
        salida += "[]" if p == "[]" else (f".{p}" if salida else p)
    return salida or "$"


def _clave_de(ruta: tuple) -> str | None:
    return next((p for p in reversed(ruta) if isinstance(p, str)), None)


def _es_frase(valor: str) -> bool:
    return len(valor) >= 25 and " " in valor.strip()


def _analizar(textos: list[str], analyzer, mode: str, plazo) -> list[list[tuple[int, int, str]]]:
    """Los datos de cada texto, analizados por lotes de unos 4000 caracteres."""
    from app.services.office.docx import _spans
    from app.services.texto.texto import _trozos

    salida: list[list] = [[] for _ in textos]
    lote: list[tuple[int, int]] = []           # (indice del texto, desde donde en el lote)
    partes: list[str] = []
    largo = 0

    def analizar_lote() -> None:
        nonlocal lote, partes, largo
        if not lote:
            return
        plazo.comprobar()
        junto = "".join(partes)
        for a, b, tipo in _spans(SimpleNamespace(texto=junto), analyzer, mode):
            for n, desde in lote:
                hasta = desde + len(textos[n])
                i, j = max(a, desde), min(b, hasta)
                if i < j:
                    salida[n].append((i - desde, j - desde, tipo))
        lote, partes, largo = [], [], 0

    for n, texto in enumerate(textos):
        if not texto.strip():
            continue
        if len(texto) > 4000:
            for a, b in _trozos(texto):
                plazo.comprobar()
                for i, j, tipo in _spans(SimpleNamespace(texto=texto[a:b]), analyzer, mode):
                    salida[n].append((a + i, a + j, tipo))
            continue
        if largo + len(texto) > 4000:
            analizar_lote()
        lote.append((n, largo))
        partes.append(texto + "\n\n")
        largo += len(texto) + 2
    analizar_lote()
    return salida


def _sin_solapes(spans: list[tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    salida: list[tuple[int, int, str]] = []
    for s in sorted(spans, key=lambda x: (x[0], -(x[1] - x[0]))):
        if salida and s[0] < salida[-1][1]:
            if s[1] - s[0] > salida[-1][1] - salida[-1][0]:
                salida[-1] = s
            continue
        salida.append(s)
    return salida


def _barrer(textos: dict[int, str], valores: dict[str, str], plazo) -> dict[int, list[tuple[int, int, str]]]:
    """Cada valor quitado, donde mas aparezca (como palabra entera), en una
    pasada por texto con todos los valores juntos."""
    from app.services.office.paquete import _corta

    buenos = sorted((v for v, t in valores.items() if se_barre(v, t)), key=len, reverse=True)
    salida: dict[int, list] = {}
    if not buenos:
        return salida
    por_minusculas = {v.casefold(): valores[v] for v in buenos}
    for desde in range(0, len(buenos), 500):
        patron = re.compile("|".join(re.escape(v) for v in buenos[desde:desde + 500]), re.IGNORECASE)
        for n, texto in textos.items():
            if n % 2000 == 0:
                plazo.comprobar()
            for m in patron.finditer(texto):
                if not _corta(texto, m.start(), m.end()):
                    tipo = por_minusculas.get(m.group().casefold())
                    if tipo:
                        salida.setdefault(n, []).append((m.start(), m.end(), tipo))
    return salida


# --- anonimizar ---------------------------------------------------------------------

def _escribir_marca(marca: str, lectura) -> str:
    """El marcador como contenido de una cadena JSON en la codificacion del fichero."""
    contenido = json.dumps(marca, ensure_ascii=False)[1:-1]
    return contenido if lectura.cabe(contenido) else json.dumps(marca)[1:-1]


def anonimizar_json(entrada: Path, salida: Path, analyzer, job_id: str, mode: str = "strict",
                    formato: str = "json", asignador=None) -> ProcessingReport:
    from app.services.office import xlsx
    from app.services.office.docx import marcador
    from app.services.seudonimo.etiquetas import normalizar

    empezado = perf_counter()
    plazo = Plazo()
    lectura = leer(Path(entrada).read_bytes())
    texto = lectura.texto
    lineas = formato == "jsonl"
    escalares = leer_json(texto, lineas)
    desactivados = analyzer.disabled_types

    # 1. El tipo de cada columna de una tabla (lista de objetos o de valores)
    #    cuya clave no lo dice, por su contenido.
    por_columna: dict[tuple, list[str]] = {}
    for e in escalares:
        if e.clase == "cadena" and "[]" in (p := _patron(e.ruta)):
            clave = _clave_de(e.ruta)
            if clave is None or tipo_de_clave(clave)[0] is None:
                por_columna.setdefault(p, []).append(e.valor)
    tipo_columna = {p: t for p, vs in por_columna.items() if (t := xlsx.tipo_por_contenido(vs))}

    # 2. Cada escalar: entero por su clave o su columna, o a analizar.
    enteros: dict[int, str] = {}                    # indice -> tipo
    a_analizar: list[int] = []
    claves: list[int] = []
    columnas: dict[tuple, dict] = {}
    for n, e in enumerate(escalares):
        if n % 5000 == 0:
            plazo.comprobar()
        if e.clase == "clave":
            claves.append(n)
            continue
        if e.clase == "literal":
            continue
        clave = _clave_de(e.ruta)
        tipo, generico = tipo_de_clave(clave) if clave else (None, False)
        if tipo is None:
            tipo = tipo_columna.get(_patron(e.ruta))
        if tipo == xlsx.TEXTO_LIBRE:
            if e.clase == "cadena":
                a_analizar.append(n)
            continue
        if tipo in desactivados:
            continue
        if tipo and e.clase == "numero":
            if tipo not in _NO_DE_NUMERO:
                enteros[n] = tipo
            continue
        if e.clase == "numero":
            continue
        if tipo and re.search(r"\w", e.valor) and not (generico and not _parece_persona(e.valor)):
            enteros[n] = tipo
            continue
        a_analizar.append(n)

    for n, tipo in enteros.items():
        p = _patron(escalares[n].ruta)
        info = columnas.setdefault((p, tipo), {"sheet": formato.upper(), "header": _rotulo(p), "type": tipo,
                                              "cells": 0})
        info["cells"] += 1

    # 3. El analisis de los textos y de las claves, por lotes.
    spans: dict[int, list] = {}
    for n, encontrados in zip(a_analizar, _analizar([escalares[n].valor for n in a_analizar],
                                                    analyzer, mode, plazo)):
        valor = escalares[n].valor
        frase = _es_frase(valor) or tipo_de_clave(_clave_de(escalares[n].ruta) or "")[0] == xlsx.TEXTO_LIBRE
        buenos = [(i, j, t) for i, j, t in encontrados
                  if frase or t not in _SOLO_EN_FRASE or (t == "PERSON" and _parece_persona(valor[i:j]))]
        if buenos:
            spans[n] = buenos
    for n, encontrados in zip(claves, _analizar([escalares[n].valor for n in claves], analyzer, mode, plazo)):
        valor = escalares[n].valor
        buenos = [(i, j, t) for i, j, t in encontrados
                  if t not in _SOLO_EN_FRASE | {"DATE_TIME", "URL"}
                  or (t == "PERSON" and _parece_persona(valor[i:j]))]
        if buenos:
            spans[n] = buenos

    # 4. El barrido: lo quitado, en las demas cadenas.
    valores: dict[str, str] = {}
    for n, tipo in enteros.items():
        v = escalares[n].valor.strip()
        if len(v) >= 4 and not re.fullmatch(r"\d{1,5}", v):
            valores.setdefault(v, tipo)
    for n, encontrados in spans.items():
        for i, j, tipo in encontrados:
            v = escalares[n].valor[i:j].strip()
            if len(v) >= 4:
                valores.setdefault(v, tipo)
    cadenas = {n: e.valor for n, e in enumerate(escalares)
               if e.clase in ("cadena", "clave") and n not in enteros}
    for n, encontrados in _barrer(cadenas, valores, plazo).items():
        spans[n] = _sin_solapes(spans.get(n, []) + encontrados)

    # 5. Las sustituciones, en el orden del texto.
    cambios: list[tuple[int, int, str, Escalar, int, int]] = []   # (desde, hasta, tipo, escalar, i, j)
    for n, tipo in enteros.items():
        e = escalares[n]
        # Un numero entero (pasa a cadena); una cadena, su contenido entre comillas.
        desde, hasta = (e.inicio, e.fin) if e.clase == "numero" else (e.inicio + 1, e.fin - 1)
        cambios.append((desde, hasta, tipo, e, 0, len(e.valor)))
    for n, encontrados in spans.items():
        e = escalares[n]
        for i, j, tipo in _sin_solapes(encontrados):
            a, b = e.crudo(i, j)
            cambios.append((a, b, tipo, e, i, j))
    cambios.sort(key=lambda c: c[0])

    tipos: Counter = Counter()
    numerados: dict[tuple[str, str], str] = {}
    cuenta_de: Counter = Counter()
    piezas: list[str] = []
    pos = 0
    for desde, hasta, tipo, e, i, j in cambios:
        if desde < pos:
            continue
        valor = e.valor[i:j]
        if asignador is not None:
            extra: dict = {}
            if e.clase == "numero":
                extra["numero"] = True
            elif texto[desde:hasta] != valor:
                extra["crudo"] = texto[desde:hasta]          # iba con escapes
            marca = asignador.anotar(tipo, valor, None, extra or None)
        elif e.clase == "clave":
            nombre = marcador(tipo)[1:-1]
            clave_n = (nombre, normalizar(tipo, valor))
            if clave_n not in numerados:
                cuenta_de[nombre] += 1
                numerados[clave_n] = f"[{nombre}_{cuenta_de[nombre]}]"
            marca = numerados[clave_n]
        else:
            marca = marcador(tipo)
        escrita = _escribir_marca(marca, lectura)
        if e.clase == "numero":
            escrita = f'"{escrita}"'
        piezas += [texto[pos:desde], escrita]
        pos = hasta
        tipos[tipo] += 1
    nuevo = "".join(piezas) + texto[pos:]

    # 6. Comprobar antes de entregar: JSON valido, misma estructura.
    try:
        bien = all(misma_estructura(a, b) for a, b in zip(_registros(texto, lineas), _registros(nuevo, lineas)))
        bien = bien and len(_registros(texto, lineas)) == len(_registros(nuevo, lineas))
    except ValueError:
        bien = False
    if not bien:
        raise ProcessingError("The anonymized JSON would not keep the structure of the original.")
    Path(salida).write_bytes(lectura.escribir(nuevo) if lectura.cabe(nuevo) else nuevo.encode("utf-8"))

    residuales, avisos, motivos = _revisar(nuevo, lineas, analyzer, mode, list(valores), plazo)
    codificados = []
    if lectura.dudosa:
        avisos.append(f"The text encoding was not clear; it was read as {lectura.nombre}. "
                      "Check that accents and special letters look right.")
        codificados.append(CodedWarning(code=TEXT_ENCODING_UNCERTAIN))
    return ProcessingReport(
        job_id=job_id,
        status="manual_review_required" if residuales else ("completed_with_warnings" if avisos else "completed"),
        document_type=formato,
        pages=1,
        entities_detected=sum(tipos.values()),
        entities_redacted=sum(tipos.values()),
        entities_by_type=dict(tipos),
        residual_entities=residuales,
        manual_review_required=bool(residuales),
        manual_review_reasons=motivos,
        warnings=avisos,
        coded_warnings=codificados,
        text_encoding=lectura.codificacion,
        replaced_columns=list(columnas.values()),
        treatment="pseudonymize" if asignador is not None else "anonymize",
        redaction_strategy="text_replacement",
        processing_ms=int((perf_counter() - empezado) * 1000),
    )


def _revisar(texto: str, lineas: bool, analyzer, mode: str, valores: list[str], plazo):
    """Valores quitados que siguen en alguna cadena de la salida, y segunda
    opinion sobre los textos de frase."""
    from app.schemas.report import REVIEW_RESIDUAL_PII
    from app.services.office.verificador import _tipos_en

    cadenas = [e.valor for e in leer_json(texto, lineas) if e.clase in ("cadena", "clave")]
    junto = "\n".join(cadenas)
    quedan = [v for v in valores if len(v) >= 4 and se_barre(v) and next(apariciones(v, junto), None)]
    sospechas: Counter = Counter()
    frases = [c for c in cadenas if _es_frase(c)]
    lote: list[str] = []
    for frase in frases + [None]:
        if frase is not None and sum(map(len, lote)) + len(frase) < 4000:
            lote.append(frase)
            continue
        if lote:
            plazo.comprobar()
            _tipos_en("\n\n".join(lote), analyzer, mode, sospechas)
        lote = [frase] if frase is not None else []
    avisos = []
    if quedan:
        avisos.append(f"{len(quedan)} replaced values still found in the output.")
    if sospechas:
        detalle = ", ".join(f"{t}: {n}" for t, n in sorted(sospechas.items()))
        avisos.append(f"Independent check: {sum(sospechas.values())} possible personal data still "
                      f"readable in the output ({detalle}).")
    residuales = len(quedan) + sum(sospechas.values())
    return residuales, avisos, [REVIEW_RESIDUAL_PII] if residuales else []
