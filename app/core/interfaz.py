"""La configuración de la interfaz: `interfaz.toml`.

Solo presentación (el título, la institución, el contacto de soporte, la red,
un aviso, un enlace de ayuda y un logo); nada de lo que hay aquí cambia cómo se
anonimiza.  Cada instalación la cambia sin tocar el programa ni reconstruir la
imagen: en Docker es una carpeta montada (`/config`), y el fichero se relee
cuando cambia, sin reiniciar.

Un fichero que falta deja los valores por defecto.  Uno mal escrito nunca tumba
el servicio: si el TOML no se puede leer, todo va por defecto; si un campo está
mal, ese campo vuelve a su valor y el resto se aplica.  Cada problema queda en
el registro (una vez, al leerlo) y en /health.

Lo que se lee es texto: se quitan los caracteres de control y de dirección y
los saltos de línea, y la página lo pone siempre como texto.  Los enlaces solo
pueden ser http o https; el logo, un PNG o un JPEG (por su contenido) de la
misma carpeta y de 512 KB como mucho.
"""
from __future__ import annotations

import logging
import re
import threading
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import settings

log = logging.getLogger(__name__)

NOMBRE = "interfaz.toml"
MAX_FICHERO = 64 * 1024
MAX_LOGO = 512 * 1024

POR_DEFECTO = {
    "titulo": "Anonimizador de documentos",
    "institucion": "Universitat de València",
    "red": "la red de la Universitat",
    "aviso": "",
    "enlace_ayuda": "",
    "logo": "",
    "soporte": {"nombre": "el servicio de informática", "correo": "", "telefono": "", "enlace": ""},
}

# Caracteres de control (salvo el espacio) y de dirección del texto (un U+202E
# da la vuelta a lo que sigue y puede disfrazar un enlace).
_RARO = re.compile(r"[\x00-\x1f\x7f-\x9f‎‏‪-‮⁦-⁩]")
_CORREO = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_TELEFONO = re.compile(r"[+0-9 ().-]{3,30}")
_NOMBRE_DE_FICHERO = re.compile(r"[\w.-]+")


def _limpio(valor: str) -> str:
    valor = re.sub(r"[\r\n\t]+", " ", valor)
    return " ".join(_RARO.sub("", valor).split())


def _texto(minimo: int, maximo: int):
    def comprobar(valor):
        if not isinstance(valor, str):
            return None, "tiene que ser un texto entre comillas"
        valor = _limpio(valor)
        if len(valor) < minimo:
            return None, "está vacío"
        if len(valor) > maximo:
            return None, f"tiene más de {maximo} caracteres"
        return valor, None
    return comprobar


def _enlace(valor):
    valor, error = _texto(0, 500)(valor)
    if error or not valor:
        return valor, error
    partes = urlsplit(valor)
    if partes.scheme not in ("http", "https") or not partes.netloc or " " in valor:
        return None, "no es una dirección web (tiene que empezar por https:// o http://)"
    return valor, None


def _correo(valor):
    valor, error = _texto(0, 120)(valor)
    if error or not valor:
        return valor, error
    if not _CORREO.fullmatch(valor):
        return None, "no es un correo válido"
    return valor, None


def _telefono(valor):
    valor, error = _texto(0, 30)(valor)
    if error or not valor:
        return valor, error
    if not _TELEFONO.fullmatch(valor) or sum(c.isdigit() for c in valor) < 3:
        return None, "no es un teléfono (solo cifras, espacios, +, paréntesis, puntos y guiones)"
    return valor, None


def _logo(carpeta: Path):
    def comprobar(valor):
        valor, error = _texto(0, 100)(valor)
        if error or not valor:
            return valor, error
        if not _NOMBRE_DE_FICHERO.fullmatch(valor) or valor.startswith("."):
            return None, "tiene que ser el nombre de un fichero de la misma carpeta, sin rutas"
        ruta = carpeta / valor
        if not ruta.is_file():
            return None, f"el fichero {valor} no existe en {carpeta}"
        if ruta.stat().st_size > MAX_LOGO:
            return None, "pesa más de 512 KB"
        if _tipo_de_imagen(ruta.read_bytes()[:8]) is None:
            return None, "no es un PNG ni JPEG"
        return valor, None
    return comprobar


def _tipo_de_imagen(cabecera: bytes) -> str | None:
    if cabecera.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if cabecera.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def _reglas(carpeta: Path) -> dict:
    return {
        "titulo": _texto(1, 80),
        "institucion": _texto(0, 120),
        "red": _texto(1, 80),
        "aviso": _texto(0, 300),
        "enlace_ayuda": _enlace,
        "logo": _logo(carpeta),
        "soporte": {
            "nombre": _texto(1, 100),
            "correo": _correo,
            "telefono": _telefono,
            "enlace": _enlace,
        },
    }


def _validar(datos: dict, reglas: dict, por_defecto: dict, avisos: list[str], prefijo: str = "") -> dict:
    salida = {k: (dict(v) if isinstance(v, dict) else v) for k, v in por_defecto.items()}
    for clave, valor in datos.items():
        nombre = f"«{clave}»" + (f" de [{prefijo}]" if prefijo else "")
        if clave not in reglas:
            avisos.append(f"{NOMBRE}: {nombre} no es un campo conocido; se ignora.")
            continue
        regla = reglas[clave]
        if isinstance(regla, dict):
            if not isinstance(valor, dict):
                avisos.append(f"{NOMBRE}: [{clave}] tiene que ser una sección; se usa el valor por defecto.")
                continue
            salida[clave] = _validar(valor, regla, por_defecto[clave], avisos, clave)
            continue
        if isinstance(valor, dict):
            avisos.append(f"{NOMBRE}: {nombre} tiene que ser un texto, no una sección; "
                          "se usa el valor por defecto.")
            continue
        bueno, error = regla(valor)
        if error:
            avisos.append(f"{NOMBRE}: {nombre} {error}; se usa el valor por defecto.")
        else:
            salida[clave] = bueno
    return salida


def cargar(ruta: Path) -> tuple[dict, list[str]]:
    """(valores, avisos) de *ruta*.  Nunca lanza."""
    avisos: list[str] = []
    try:
        if ruta.is_dir():
            return _copia(POR_DEFECTO), [f"{ruta} es una carpeta, no un fichero: se usan los valores "
                                         "por defecto (en Docker se monta la carpeta, no el fichero)."]
        if not ruta.exists():
            return _copia(POR_DEFECTO), []
        datos = ruta.read_bytes()
        if len(datos) > MAX_FICHERO:
            return _copia(POR_DEFECTO), [f"{NOMBRE} pesa más de 64 KB: se usan todos los valores por defecto."]
        contenido = tomllib.loads(datos.decode("utf-8-sig"))
    except tomllib.TOMLDecodeError as error:
        donde = re.search(r"line (\d+), column (\d+)", str(error))
        sitio = f" (línea {donde.group(1)}, columna {donde.group(2)})" if donde else ""
        return _copia(POR_DEFECTO), [f"{NOMBRE} no se puede leer{sitio}: se usan todos los valores "
                                     "por defecto."]
    except UnicodeDecodeError:
        return _copia(POR_DEFECTO), [f"{NOMBRE} no está en UTF-8: se usan todos los valores por defecto."]
    except OSError as error:
        return _copia(POR_DEFECTO), [f"{NOMBRE} no se puede abrir ({error.strerror}): se usan todos los "
                                     "valores por defecto."]
    valores = _validar(contenido, _reglas(ruta.parent), POR_DEFECTO, avisos)
    return valores, avisos


def _copia(d: dict) -> dict:
    return {k: (dict(v) if isinstance(v, dict) else v) for k, v in d.items()}


# --- la configuración vigente, releída cuando cambia el fichero ---------------

_cerrojo = threading.Lock()
_vigente: dict = {"firma": None, "valores": _copia(POR_DEFECTO), "avisos": []}


def _ruta() -> Path:
    return Path(settings.interface_config)


def _firma(ruta: Path):
    try:
        estado = ruta.stat()
        return (str(ruta), estado.st_mtime_ns, estado.st_size, ruta.is_dir())
    except OSError:
        return (str(ruta), None)


def _actual() -> dict:
    ruta = _ruta()
    firma = _firma(ruta)
    with _cerrojo:
        if firma != _vigente["firma"]:
            valores, avisos = cargar(ruta)
            _vigente.update(firma=firma, valores=valores, avisos=avisos)
            if avisos:
                for aviso in avisos:
                    log.warning("Configuracion de la interfaz: %s", aviso)
            elif ruta.is_file():
                log.info("Configuracion de la interfaz leida de %s", ruta)
            else:
                log.info("Sin %s en %s: interfaz con los valores por defecto", NOMBRE, ruta.parent)
        return _vigente


def olvidar() -> None:
    """Para las pruebas: la siguiente consulta vuelve a leer el fichero."""
    with _cerrojo:
        _vigente.update(firma=None, valores=_copia(POR_DEFECTO), avisos=[])


def valores() -> dict:
    return _actual()["valores"]


def avisos() -> list[str]:
    return list(_actual()["avisos"])


def _publico(v: dict) -> dict:
    return {
        "titulo": v["titulo"], "institucion": v["institucion"], "red": v["red"],
        "aviso": v["aviso"], "enlace_ayuda": v["enlace_ayuda"], "logo": bool(v["logo"]),
        "soporte": dict(v["soporte"]),
    }


def publico() -> dict:
    """Lo que se envía a la página (sin rutas del servidor)."""
    return _publico(valores())


def publico_por_defecto() -> dict:
    return _publico(POR_DEFECTO)


def logo() -> tuple[bytes, str] | None:
    """(contenido, tipo) del logo, comprobado otra vez al servirlo."""
    nombre = valores()["logo"]
    if not nombre:
        return None
    try:
        datos = (_ruta().parent / nombre).read_bytes()
    except OSError:
        return None
    tipo = _tipo_de_imagen(datos[:8])
    if tipo is None or len(datos) > MAX_LOGO:
        return None
    return datos, tipo
