"""Credenciales: el nombre de usuario y la contraseña, siempre por su etiqueta.

Una contraseña puede ser cualquier cosa ("Valencia2024!", "girasol", "4821"),
asi que no hay regla de forma que la encuentre: la encuentra su etiqueta.  El
tipo PASSWORD cubre contraseñas, PIN y claves o codigos de acceso o activacion;
USER_ID, los nombres de usuario.  Donde puede ir el valor:

  - en la misma linea, tras la etiqueta y dos puntos ("Contraseña: X",
    "Clau d'accés: X", "Datos de acceso: usuario: X, contraseña: Y");
  - en la linea siguiente, si la etiqueta va sola con sus dos puntos;
  - en prosa: "su usuario es X", "accederá con el usuario X", "su contraseña
    provisional X", "amb l'usuari X";
  - en una tabla, bajo su columna ("Usuario", "Contrasenya", "PIN"): ver
    `celdas_de_credenciales`.

Lo que NO es un valor, aunque siga a la etiqueta: lo que va entre parentesis o
corchetes ("(la que usted elija)", "[CONTRASEÑA]", que es lo ya sustituido), una
palabra comun ("Contraseña: la que..."), una palabra del diccionario si la
etiqueta no abre la linea ("Cambio de contraseña: obligatorio", "Tipo de
usuario: administrador") y, en prosa, una palabra del diccionario o, sin el verbo
("su usuario es X"), cualquier valor sin cifras ni simbolos ("el usuario
registrado").  "Clave" sola no es una etiqueta: "Clave: 3" de una clasificacion,
"palabra clave" o "clave catastral" no son contraseñas.

Al nombre de usuario se le pide forma de usuario: una sola palabra sin tildes,
de letras, cifras, punto, guion, guion bajo o arroba.  "Usuario: Marta Gil
Soler" es una persona (el usuario de un servicio social), y se devuelve como tal.
"""
from __future__ import annotations

import functools
import re
from collections.abc import Callable

from app.services.pii.models import PiiEntity

FUENTE = "credencial"

_S = r"[^\S\r\n]"                  # espacio que no es salto de linea
_AP = r"(?:['’´`]" + _S + r"?|" + _S + r")"   # "d'accés", "d’accés", "d accés"


def _alternativas(*formas: str) -> str:
    """Formas escritas con espacios y apostrofos normales -> regex tolerante."""
    salida = []
    for f in sorted(formas, key=len, reverse=True):
        r = re.escape(f).replace(r"\ ", _S + "+").replace("'", _AP)
        salida.append(r)
    return "(?:" + "|".join(salida) + ")"


_CONTRASENA = r"contrase(?:ñ|n|ny)a"
_ACCESO = r"(?:acceso|acc[eé]s)"
_CODIGO = r"(?:c[oó]digo|codi)"
_ACTIVACION = r"(?:activaci[oó]n?)"

ETIQUETA_USUARIO = (
    r"(?:nombre" + _S + r"+de" + _S + r"+usuari[oa]"
    r"|nom" + _S + r"+(?:d" + _AP + r"|de" + _S + r"+)usuari"
    r"|(?:identificador|id)" + _S + r"+(?:de" + _S + r"+|d" + _AP + r")usuari[oa]?"
    r"|usuari[oa]?" + _S + r"+(?:de" + _S + r"+" + _ACCESO + r"|d" + _AP + _ACCESO + r"|interno)"
    r"|user" + _S + r"*(?:id|name)|login"
    r"|usuari[oa]?(?:/a)?|user)"
)
ETIQUETA_PIN = r"(?:(?:" + _CODIGO + _S + r"+|n[uú]mero" + _S + r"+)?pin)"
ETIQUETA_CONTRASENA = (
    r"(?:" + _CONTRASENA + r"(?:" + _S + r"+(?:provisional|temporal|inicial|nueva|nova|actual|personal"
    r"|de" + _S + r"+" + _ACCESO + r"|d" + _AP + _ACCESO + r"|de" + _S + r"+usuari[oa]|d" + _AP + r"usuari))?"
    r"|password|passwd"
    r"|(?:clave|clau)" + _S + r"+(?:de" + _S + r"+" + _ACCESO + r"|d" + _AP + _ACCESO
    + r"|provisional|personal|temporal|de" + _S + r"+usuari[oa]|d" + _AP + r"usuari"
    r"|de" + _S + r"+" + _ACTIVACION + r"|d" + _AP + _ACTIVACION + r")"
    r"|" + _CODIGO + _S + r"+(?:de" + _S + r"+" + _ACCESO + r"|d" + _AP + _ACCESO
    + r"|de" + _S + r"+" + _ACTIVACION + r"|d" + _AP + _ACTIVACION + r")"
    r"|" + ETIQUETA_PIN + r")"
)

# Sin letra delante ni detras: "usuario" no es "usuarios", ni "pin" es "pintura".
_ANTES = r"(?<![^\W\d_])"
_DESPUES = r"(?![^\W\d_])"

_CON_DOS_PUNTOS = re.compile(
    _ANTES + r"(?P<etiqueta>" + ETIQUETA_CONTRASENA + "|" + ETIQUETA_USUARIO + r")" + _DESPUES
    # El resto de la linea, sin consumirlo: puede llevar otra etiqueta
    # ("Usuario: jgarcia   Contraseña: X").
    + _S + r"*[:=]" + _S + r"*(?=(?P<resto>[^\r\n]*))", re.IGNORECASE)

# Verbo de "su usuario es X" / "el seu usuari és X".
_ES = r"(?:es|és|ser[aà]|sea|sigui|era)"
_DETERMINANTE = r"(?:su|tu|el|seu|teu|vostre|vostra|nuevo|nou|el" + _S + r"+seu|el" + _S + r"+teu)"
_PROSA_USUARIO = re.compile(
    _ANTES + r"(?:(?P<det>" + _DETERMINANTE + r")" + _S + r"+(?:nombre" + _S + r"+de" + _S + r"+)?usuari[oa]?"
    + _S + r"+" + _ES + _S + r"+(?:el" + _S + r"+|l['’])?"
    + r"|(?:con|amb)" + _S + r"+(?:(?:el|su|tu|el" + _S + r"+seu|el" + _S + r"+teu)" + _S + r"+|l['’])"
    r"usuari[oa]?" + _S + r"+)"
    r"(?P<valor>\S+)", re.IGNORECASE)
_PROSA_CONTRASENA = re.compile(
    _ANTES + r"(?:" + _CONTRASENA + r"|clave|clau|password)"
    r"(?:" + _S + r"+(?P<calif>provisional|temporal|inicial|nueva|nova|de" + _S + r"+" + _ACCESO
    + r"|d['’]" + _ACCESO + r"))?"
    + _S + r"+(?:(?P<verbo>" + _ES + r")" + _S + r"+)?(?P<valor>\S+)", re.IGNORECASE)
_CON_LA_CONTRASENA = re.compile(
    _ANTES + r"(?:con|amb)" + _S + r"+(?:la|su|tu|la" + _S + r"+seua)" + _S + r"+(?:" + _CONTRASENA
    + r"|clave|clau|password)" + _S + r"+(?P<valor>\S+)", re.IGNORECASE)

_ETIQUETA_SOLA = re.compile(r"^" + _S + r"*(?:" + ETIQUETA_CONTRASENA + "|" + ETIQUETA_USUARIO + r")"
                            + _S + r"*:?$", re.IGNORECASE)
_ES_PIN = re.compile(r"^" + _S + r"*" + ETIQUETA_PIN + _S + r"*$", re.IGNORECASE)
_ES_USUARIO = re.compile(r"^" + _S + r"*" + ETIQUETA_USUARIO + _S + r"*$", re.IGNORECASE)

_FORMA_USUARIO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+\-]*")
_CORREO = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_NOMBRE = re.compile(r"[A-ZÁÉÍÓÚÀÈÒÏÜÑÇ][a-záéíóúàèòïüñç'’\-]+")
_PARTICULAS = {"de", "del", "la", "las", "los", "y", "i"}
_ABRE = tuple("([{<«\"“'")
_PUNTUACION_FINAL = ".,;:"


def _limpia(valor: str) -> str:
    """Sin la puntuacion de la frase al final ("Paterna2025!," -> "Paterna2025!")."""
    while valor and valor[-1] in _PUNTUACION_FINAL:
        valor = valor[:-1]
    # Un parentesis de cierre sin su apertura es de la frase.
    if valor.endswith(")") and valor.count("(") < valor.count(")"):
        valor = valor[:-1]
    return valor


def _solo_letras(valor: str) -> bool:
    return valor.isalpha()


def _fuerte(valor: str) -> bool:
    """Con cifras o simbolos: no es una palabra de la frase."""
    return not _solo_letras(valor)


def _es_comun(valor: str) -> bool:
    from app.services.pii.analyzer import es_palabra_comun

    return es_palabra_comun(valor)


def _vale(valor: str, tipo: str, *, pin: bool, abre_linea: bool, prosa: bool, verbo: bool,
          en_diccionario: Callable[[str], bool]) -> bool:
    if not valor or valor.startswith(_ABRE) or not any(c.isalnum() for c in valor):
        return False
    if len(valor) > 64 or _ETIQUETA_SOLA.match(valor):
        return False
    if pin:
        return valor.isdigit() and 4 <= len(valor) <= 8
    if tipo == "USER_ID":
        if not (_FORMA_USUARIO.fullmatch(valor) or _CORREO.fullmatch(valor)) or len(valor) < 2:
            return False
    elif len(valor) < 3:
        return False
    if _fuerte(valor):
        return True
    # Solo letras: tiene que ser una palabra que no sea de la frase.
    if _es_comun(valor):
        return False
    if prosa:
        return verbo and not en_diccionario(valor)
    return abre_linea or not en_diccionario(valor)


def _tipo_de_etiqueta(etiqueta: str) -> tuple[str, bool]:
    if _ES_PIN.match(etiqueta):
        return "PASSWORD", True
    if _ES_USUARIO.match(etiqueta):
        return "USER_ID", False
    return "PASSWORD", False


def _nombre_de_persona(resto: str) -> tuple[int, int] | None:
    """(inicio, fin) de un nombre propio de dos a seis palabras al principio de `resto`."""
    palabras = list(re.finditer(r"\S+", resto))
    fin = None
    cuenta = 0
    for m in palabras[:8]:
        w = m.group().rstrip(_PUNTUACION_FINAL)
        if _NOMBRE.fullmatch(w):
            cuenta += 1
            fin = m.start() + len(w)
            if w != m.group():
                break
        elif w.lower() in _PARTICULAS and cuenta:
            continue
        else:
            break
    return (palabras[0].start(), fin) if cuenta >= 2 and fin else None


def _sin_diccionario(_: str) -> bool:
    return False


def detectar(texto: str, en_diccionario: Callable[[str], bool] | None = None) -> list[PiiEntity]:
    """Credenciales de `texto`: por etiqueta (misma linea o siguiente) y en prosa."""
    en_diccionario = en_diccionario or _sin_diccionario
    salida: list[PiiEntity] = []

    def añadir(tipo: str, inicio: int, fin: int, puntuacion: float = 0.97) -> None:
        salida.append(PiiEntity(tipo, inicio, fin, puntuacion, source=FUENTE, text=texto[inicio:fin]))

    for m in _CON_DOS_PUNTOS.finditer(texto):
        tipo, pin = _tipo_de_etiqueta(m.group("etiqueta"))
        linea = texto[texto.rfind("\n", 0, m.start()) + 1:m.start()]
        abre_linea = not re.search(r"[^\W\d_]", linea)
        resto, inicio = m.group("resto"), m.start("resto")
        # El valor acaba donde empieza la etiqueta siguiente de la misma linea.
        siguiente = _CON_DOS_PUNTOS.search(texto, inicio, inicio + len(resto))
        if siguiente:
            resto = resto[:siguiente.start() - inicio]
        if not resto.strip():
            # La etiqueta sola: el valor, en la linea siguiente.
            fin = m.end() + len(m.group("resto"))
            if not abre_linea or texto[fin:fin + 1] not in ("\r", "\n"):
                continue
            sig = re.match(r"\r?\n" + _S + r"*(?P<v>[^\r\n]+)", texto[fin:])
            if not sig:
                continue
            valor_linea = sig.group("v").rstrip()
            if len(valor_linea.split()) != 1:
                continue
            valor = _limpia(valor_linea)
            if _vale(valor, tipo, pin=pin, abre_linea=True, prosa=False, verbo=False,
                     en_diccionario=en_diccionario):
                a = fin + sig.start("v")
                añadir(tipo, a, a + len(valor))
            continue
        if tipo == "USER_ID":
            # "Usuario: Marta Gil Soler": el usuario de un servicio, una persona.
            # Antes que el usuario: si no, "Marta" seria el usuario y el resto
            # del nombre se quedaria a la vista.
            nombre = _nombre_de_persona(resto)
            if nombre:
                añadir("PERSON", inicio + nombre[0], inicio + nombre[1], 0.9)
                continue
        primera = re.match(r"\s*(\S+)", resto)
        valor = _limpia(primera.group(1))
        a = inicio + primera.start(1)
        if _vale(valor, tipo, pin=pin, abre_linea=abre_linea, prosa=False, verbo=False,
                 en_diccionario=en_diccionario):
            añadir(tipo, a, a + len(valor))

    for patron, tipo in ((_PROSA_USUARIO, "USER_ID"), (_PROSA_CONTRASENA, "PASSWORD"),
                         (_CON_LA_CONTRASENA, "PASSWORD")):
        for m in patron.finditer(texto):
            valor = _limpia(m.group("valor"))
            grupos = m.groupdict()
            if patron is _PROSA_USUARIO:
                verbo = bool(grupos.get("det"))
            elif patron is _PROSA_CONTRASENA:
                verbo = bool(grupos.get("verbo"))
                # "contraseña X" sin calificativo ni verbo es la frase ("la contraseña en ...").
                if not verbo and not grupos.get("calif"):
                    continue
            else:
                verbo = False
            if _vale(valor, tipo, pin=False, abre_linea=False, prosa=True, verbo=verbo,
                     en_diccionario=en_diccionario):
                a = m.start("valor")
                añadir(tipo, a, a + len(valor), 0.9)
    return salida


_DE_LA_PAGINA: dict[str, tuple[tuple[str, str], ...]] = {}


def detectar_en(texto: str, contexto: str | None,
                en_diccionario: Callable[[str], bool] | None = None) -> list[PiiEntity]:
    """Como `detectar`, y ademas lo que la etiqueta anuncia en otra zona de la pagina.

    En un PDF la etiqueta y su valor pueden caer en zonas distintas
    ("Contrasenya:" en una linea de la cabecera y el valor en la siguiente): se
    detecta en el texto de la pagina (`contexto`) y se busca el valor en `texto`.
    Un valor de solo letras, solo si es la linea entera: como palabra suelta
    estaria tambien en las frases."""
    salida = detectar(texto, en_diccionario)
    if not contexto or contexto == texto:
        return salida
    if contexto not in _DE_LA_PAGINA:
        if len(_DE_LA_PAGINA) > 32:
            _DE_LA_PAGINA.clear()
        _DE_LA_PAGINA[contexto] = tuple(
            (e.entity_type, e.text) for e in detectar(contexto, en_diccionario)
            if e.entity_type in ("USER_ID", "PASSWORD"))
    vistos = {(e.start, e.end) for e in salida}
    for tipo, valor in _DE_LA_PAGINA[contexto]:
        for m in re.finditer(r"(?<!\S)" + re.escape(valor) + r"(?=[.,;:)]?(?:\s|$))", texto):
            if (m.start(), m.end()) in vistos:
                continue
            if valor.isalpha():
                linea_ini = texto.rfind("\n", 0, m.start()) + 1
                linea_fin = texto.find("\n", m.end())
                linea = texto[linea_ini:len(texto) if linea_fin == -1 else linea_fin]
                if linea.strip() != valor:
                    continue
            vistos.add((m.start(), m.end()))
            salida.append(PiiEntity(tipo, m.start(), m.end(), 0.95, source=FUENTE, text=valor))
    return salida


# --- tablas --------------------------------------------------------------------------

def es_usuario_de_celda(valor: str) -> bool:
    valor = valor.strip()
    return (bool(_FORMA_USUARIO.fullmatch(valor) or _CORREO.fullmatch(valor)) and len(valor) >= 2
            and not _es_comun(valor))


def es_contrasena_de_celda(valor: str) -> bool:
    valor = valor.strip()
    return (bool(valor) and len(valor.split()) == 1 and any(c.isalnum() for c in valor)
            and not valor.startswith(_ABRE) and len(valor) <= 64 and not _es_comun(valor))


def celda_vale(tipo: str, valor: str) -> bool:
    from app.services.pii import gazetteer

    if gazetteer.normalize(valor.strip()) in PALABRAS_DE_ETIQUETA:
        return False                # la cabecera de otra tabla, no un valor
    if tipo == "USER_ID":
        return es_usuario_de_celda(valor)
    if tipo == "PASSWORD":
        return es_contrasena_de_celda(valor)
    return False


@functools.lru_cache(maxsize=64)
def _celdas_de_la_pagina(contexto: str) -> tuple[tuple[str, str], ...]:
    from app.services.pii.columnas import celdas_tipadas

    return tuple((tipo, contexto[a:b]) for a, b, tipo in celdas_tipadas(contexto)
                 if tipo in ("USER_ID", "PASSWORD"))


def celdas_de_credenciales(texto: str, contexto: str | None = None) -> list[PiiEntity]:
    """Celdas bajo una columna de usuario o de contraseña (filas con tabuladores).

    Con `contexto` (el texto de la pagina), la cabecera puede estar fuera de
    `texto`: en el escaneado cada fila de una tabla puede caer en su zona."""
    from app.services.pii.columnas import celdas_tipadas

    salida: list[PiiEntity] = []
    if contexto is None or contexto == texto:
        for a, b, tipo in celdas_tipadas(texto):
            if tipo in ("USER_ID", "PASSWORD"):
                salida.append(PiiEntity(tipo, a, b, 0.95, source=FUENTE, text=texto[a:b]))
        return salida
    if "\t" not in contexto:
        return salida
    for tipo, valor in _celdas_de_la_pagina(contexto):
        for m in re.finditer(r"(?<!\S)" + re.escape(valor) + r"(?!\S)", texto):
            salida.append(PiiEntity(tipo, m.start(), m.end(), 0.95, source=FUENTE, text=valor))
    return salida


#: Palabras de las etiquetas: una "persona" que lleva una no es una persona
#: ("Clau d'accés", "Usuari Contrasenya" en una cabecera).
PALABRAS_DE_ETIQUETA = frozenset({
    "USUARIO", "USUARIA", "USUARI", "USUARIOS", "USUARIS", "CONTRASENA", "CONTRASENYA",
    "CONTRASENAS", "CONTRASENYES", "PASSWORD", "LOGIN", "CLAU", "CLAVE", "PIN",
})
