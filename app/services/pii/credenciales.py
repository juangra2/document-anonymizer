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
    r"|de" + _S + r"+(?:encriptaci[oó]n|cifrado|firma|seguridad|entrada|api)"
    r"|d" + _AP + r"(?:encriptaci[oó]|xifratge|entrada|api)|de" + _S + r"+(?:signatura|seguretat)"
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
    # Un complemento corto entre la etiqueta y los dos puntos: "Código de acceso
    # a la reunión:", "Contraseña de la sesión:", "PIN de la llamada:".  Una sola
    # palabra tras la preposicion y el articulo: una frase larga no es una etiqueta.
    + r"(?P<complemento>" + _S + r"+(?:a|al|de|del|para|en)(?:" + _S + r"+(?:la|el|los|las|l['’]))?"
    + _S + r"*[^\W\d_][\w'’\-]{1,24})?"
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


# "Cl@ve Móvil", "Cl@ve PIN", "Cl@ve Permanente": el sistema de identificacion, no un valor.
_CL_AVE = re.compile(r"(?i)^(?:m[oó]vil|permanente|cl@ve)\W*$")


def _vale(valor: str, tipo: str, *, pin: bool, abre_linea: bool, prosa: bool, verbo: bool,
          en_diccionario: Callable[[str], bool]) -> bool:
    if _CL_AVE.match(valor):
        return False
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


# "Usuario:" a secas, el rotulo de quien habla en una conversacion ("Usuario:
# Buenos días, ...", "Soporte: ...").
_ES_HABLANTE = re.compile(r"^(?:usuari[oa]?(?:/a)?|user)$", re.IGNORECASE)
#: Saludos y despedidas: nunca el nombre de usuario ni de nadie.
CORTESIA = frozenset({
    "HOLA", "BUENOS", "BUENAS", "BUEN", "DIAS", "TARDES", "NOCHES", "GRACIAS", "MUCHAS", "SALUDOS",
    "SALUDO", "ATENTAMENTE", "CORDIALMENTE", "UN", "BON", "BONA", "BONES", "DIA", "TARDA", "NIT",
    "GRACIES", "MOLTES", "SALUTACIONS", "CORDIALMENT", "ADEU", "ADIOS", "HELLO", "HI", "DEAR",
    "BEST", "REGARDS", "THANKS", "THANK", "KIND", "GOOD", "MORNING", "AFTERNOON",
})


def _es_intervencion(resto: str, en_diccionario: Callable[[str], bool]) -> bool:
    """Si tras "Usuario:" viene lo que alguien dice y no un valor: varias palabras,
    y la primera es un saludo o una palabra del diccionario que no es un nombre de
    pila ("consulta sobre...", "Necesitamos...", "Hola Eva,").  "Usuario: jgarcia"
    y "Usuario: Marta Gil Soler" siguen siendo un valor."""
    from app.services.pii import gazetteer

    palabras = resto.split()
    if len(palabras) < 2:
        return False
    primera = palabras[0].strip(_PUNTUACION_FINAL + "!¡?¿")
    n = gazetteer.normalize(primera)
    if not n:
        return False
    if n in CORTESIA:
        return True
    return (primera.isalpha() and n not in gazetteer.given_names()
            and (_es_comun(primera) or en_diccionario(primera)))


# Otro rotulo de quien habla, o la cabecera de un ticket: el texto es una conversacion.
_OTRO_HABLANTE = re.compile(
    r"(?im)^" + _S + r"*(?:soporte|suport|t[eé]cnic[oa]?|agente|operador[a]?|asunto|departamento)" + _S + r"*:")
_CONTRASENA_DETRAS = re.compile(r"(?i)" + _S + r"*(?:contrase|contrasenya|clave|clau|password|pin\b)")


def _abre_un_turno(texto: str, inicio: int) -> bool:
    """Si el "Usuario:" que empieza en `inicio` abre un turno de una conversacion
    (tickets de soporte): va tras una linea en blanco, al principio o tras la
    cabecera, y la linea siguiente no es la contraseña de unas credenciales.
    "Usuario: Hola.\nDesde ayer...", "Usuario: zoom": quien habla, no un valor."""
    if not _OTRO_HABLANTE.search(texto):
        return False
    delante = texto[:inicio].rstrip(" \t").split("\n")
    anterior = delante[-2] if len(delante) > 1 else ""
    if delante[-1].strip() or (len(delante) > 1 and anterior.strip()
                               and not re.match(r"(?i)" + _S + r"*departamento" + _S + r"*:", anterior)):
        return False
    fin = texto.find("\n", inicio)
    siguiente = texto[fin + 1:texto.find("\n", fin + 1) if texto.find("\n", fin + 1) != -1 else None] \
        if fin != -1 else ""
    return not _CONTRASENA_DETRAS.match(siguiente)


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
        if m.group("complemento") and tipo == "USER_ID":
            continue
        resto, inicio = m.group("resto"), m.start("resto")
        # El valor acaba donde empieza la etiqueta siguiente de la misma linea.
        siguiente = _CON_DOS_PUNTOS.search(texto, inicio, inicio + len(resto))
        if siguiente:
            resto = resto[:siguiente.start() - inicio]
        if (tipo == "USER_ID" and abre_linea and _ES_HABLANTE.match(m.group("etiqueta"))
                and (_es_intervencion(resto, en_diccionario) or _abre_un_turno(texto, m.start()))):
            continue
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

    salida.extend(en_la_frase(texto, en_diccionario))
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


# --- en la frase, sin etiqueta con dos puntos (tickets de soporte) ----------------

_PALABRA_CONTRASENA = r"(?:" + _CONTRASENA + r"|clave|clau|password)"
_ENTRE_COMILLAS = r"[\"“'‘](?P<entre>[^\"”'’\r\n]{2,64}?)[\"”'’]"
# "La contraseña del usuario configurado es "fresas."", "La Clave de entrada como
# 'usuario' para ordenadores nuevos es : #kQWrt58", "la nueva Contraseña es .: X",
# "La contraseña generada es:\nKLmQ47#tzpR" (el valor en la linea siguiente).
_CONTRASENA_ES = re.compile(
    _ANTES + _PALABRA_CONTRASENA + r"(?P<medio>[^\r\n.!?]{0,60}?)" + _S + r"+(?:es|és|ser[aà])"
    + _S + r"*[.:]*" + _S + r"*(?:\r?\n" + _S + r"*)?(?:" + _ENTRE_COMILLAS + r"|(?P<suelto>\S+))",
    re.IGNORECASE)
# "con la contraseña\nAbCD12abcdefGHij%AB": el valor en la linea siguiente.
_CON_LA_CONTRASENA_DEBAJO = re.compile(
    _ANTES + r"(?:con|amb)" + _S + r"+(?:la|su|tu)" + _S + r"+" + _PALABRA_CONTRASENA + _S + r"*:?"
    + _S + r"*\r?\n" + _S + r"*(?P<suelto>\S+)" + _S + r"*(?=\r?\n|$)", re.IGNORECASE)
# La etiqueta sola en una fila de una tabla y el valor en la siguiente:
# "Clave de firma\n| ab3CdeFGhIjK123LMnoP4q\n|".
_ETIQUETA_Y_VALOR_EN_TABLA = re.compile(
    r"(?im)^" + _S + r"*\|?" + _S + r"*(?:" + ETIQUETA_CONTRASENA + r")" + _S + r"*\|?" + _S + r"*\r?\n"
    + _S + r"*\|" + _S + r"*(?P<suelto>\S+)" + _S + r"*\|?" + _S + r"*$")
# Clave y valor de un programa: "usrPassword: 'X'", "password='X'", "\"usrName\":\"X\"".
_CLAVE_DE_PROGRAMA = re.compile(
    r"(?<![\w])(?P<clave>\w*(?i:pass(?:word)?|pwd|contrase(?:ñ|n)a|user(?:name)?|usr(?:name)?|login)\w*)"
    r"[\"']?" + _S + r"*[:=]" + _S + r"*[\"'](?P<valor>[^\"'\s]{2,128})[\"']")
# "Cambiados permisos a usuario jperezg.", "al usuario jperezg".
_A_USUARIO = re.compile(
    _ANTES + r"(?:a|al|del|para" + _S + r"+el)" + _S + r"+usuari[oa]" + _S + r"+(?P<suelto>\S+)",
    re.IGNORECASE)
# "Usuario en Wgial JPEREZGIL", "usuario de Sical 02310-juan".
_USUARIO_EN_APLICACION = re.compile(
    _ANTES + r"(?i:usuari[oa])" + _S + r"+(?i:en|de|del)" + _S + r"+(?P<app>[A-Z][\w@]{2,})" + _S
    + r"+(?P<suelto>\S+)")
# "Alta del acceso a Wgial 02310-JuanPe ,": acceso o alta a una aplicacion y un codigo con cifras.
_ACCESO_A_APLICACION = re.compile(
    _ANTES + r"(?i:acceso|alta)" + _S + r"+(?i:a|en)" + _S + r"+(?:la" + _S + r"+)?[A-Z][\w@]{2,}" + _S
    + r"+(?P<suelto>[A-Za-z0-9][\w.\-]*\d[\w.\-]*|\d[\w.\-]*[A-Za-z][\w.\-]*)")
# 'El usuario del equipo es "conserjeria.almansa"'.
_USUARIO_ES_ENTRE_COMILLAS = re.compile(
    _ANTES + r"(?i:usuari[oa])(?P<medio>[^\r\n.!?\"]{0,40}?)" + _S + r"+(?i:es|és|ser[aà])" + _S
    + r"*:?" + _S + r"*" + _ENTRE_COMILLAS)
# "tiene la siguiente cuenta admin.sede asociada al correo": la cuenta con un punto o
# un guion bajo dentro, que no es un dominio.
_CUENTA = re.compile(
    _ANTES + r"(?i:cuenta|compte)" + _S + r"+(?P<suelto>[a-z0-9][a-z0-9\-]*[._][a-z0-9][a-z0-9._\-]*)"
    r"(?![\w@.])")
_DOMINIO = re.compile(r"(?i)\.(?:es|com|org|net|eu|gob|gva|cat|info)$")


def en_la_frase(texto: str, en_diccionario: Callable[[str], bool] | None = None) -> list[PiiEntity]:
    """Usuarios y contraseñas en la frase, sin "Usuario:" ni "Contraseña:" delante
    (tickets de soporte reales, 28-12-2026).  Entre comillas vale cualquier
    valor; suelto, tiene que tener cifras o simbolos, o no ser una palabra."""
    en_diccionario = en_diccionario or _sin_diccionario
    salida: list[PiiEntity] = []

    def añadir(tipo: str, inicio: int, fin: int) -> None:
        salida.append(PiiEntity(tipo, inicio, fin, 0.9, source=FUENTE, text=texto[inicio:fin]))

    def suelto(m, tipo: str, solo_fuerte: bool) -> None:
        valor = _limpia(m.group("suelto").strip("|"))
        if not valor or _CL_AVE.match(valor) or len(valor) < 3 or valor.startswith(_ABRE):
            return
        if _fuerte(valor) or (not solo_fuerte and not _es_comun(valor) and not en_diccionario(valor)):
            a = m.start("suelto") + m.group("suelto").find(valor)
            añadir(tipo, a, a + len(valor))

    for m in _CONTRASENA_ES.finditer(texto):
        if m.group("entre"):
            añadir("PASSWORD", m.start("entre"), m.end("entre"))
        else:
            suelto(m, "PASSWORD", solo_fuerte=True)
    for patron in (_CON_LA_CONTRASENA_DEBAJO, _ETIQUETA_Y_VALOR_EN_TABLA):
        for m in patron.finditer(texto):
            suelto(m, "PASSWORD", solo_fuerte=True)
    for m in _CLAVE_DE_PROGRAMA.finditer(texto):
        clave = m.group("clave").lower()
        tipo = "PASSWORD" if re.search(r"pass|pwd|contrase", clave) else "USER_ID"
        añadir(tipo, m.start("valor"), m.end("valor"))
    for patron in (_A_USUARIO, _USUARIO_EN_APLICACION, _ACCESO_A_APLICACION, _CUENTA):
        for m in patron.finditer(texto):
            if patron is _CUENTA and _DOMINIO.search(m.group("suelto")):
                continue
            valor = _limpia(m.group("suelto"))
            if not _FORMA_USUARIO.fullmatch(valor):
                continue
            suelto(m, "USER_ID", solo_fuerte=False)
    for m in _USUARIO_ES_ENTRE_COMILLAS.finditer(texto):
        añadir("USER_ID", m.start("entre"), m.end("entre"))
    return salida


# --- enlaces de reunion -----------------------------------------------------------

# Un enlace de reunion (Zoom, Teams, Meet, Webex...) lleva el identificador de la
# sala y a veces la contraseña ("pwd=", "passcode="): con el basta para entrar.
# Es una contraseña, y no solo una web: desmarcando la web sigue tapado.
_ENLACE_DE_REUNION = re.compile(
    r"(?i)\bhttps?://(?:[\w\-]+\.)*(?:zoom\.us|zoom\.com|zoomgov\.com|teams\.microsoft\.com|teams\.live\.com"
    r"|meet\.google\.com|webex\.com|gotomeeting\.com|meet\.goto\.com|whereby\.com|meet\.jit\.si"
    r"|bluejeans\.com|join\.skype\.com)/[^\s<>()]*[^\s<>().,;:!?]")
# El trozo de un enlace largo que el correo pasa a la linea siguiente: la linea
# entera es un solo trozo con forma de enlace (cifras, "=", "%"... o mayusculas
# y minusculas mezcladas), no una palabra.
_TROZO_DE_ENLACE = re.compile(r"\r?\n(?P<trozo>[A-Za-z0-9%=&?/_.\-#+~]{4,})(?=[^\S\r\n]*(?:\r?\n|$))")


def enlaces_de_reunion(texto: str) -> list[PiiEntity]:
    salida: list[PiiEntity] = []
    for m in _ENLACE_DE_REUNION.finditer(texto):
        salida.append(PiiEntity("PASSWORD", m.start(), m.end(), 0.97, source=FUENTE, text=m.group()))
        sigue = _TROZO_DE_ENLACE.match(texto, m.end())
        if sigue:
            trozo = sigue.group("trozo")
            if (any(c.isdigit() for c in trozo) or any(c in "=%&/?_" for c in trozo)
                    or (trozo != trozo.lower() and trozo != trozo.upper() and not trozo.istitle())):
                a, b = sigue.start("trozo"), sigue.end("trozo")
                for tipo in ("PASSWORD", "URL"):
                    salida.append(PiiEntity(tipo, a, b, 0.97, source=FUENTE, text=trozo))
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
