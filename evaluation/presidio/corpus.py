"""El texto de cada corpus de evaluacion y su ground truth, sin pasar por el servicio.

Cada cargador devuelve documentos con el texto plano que veria un detector que no
conoce el formato (sin celdas, sin claves, sin zonas): asi Presidio de serie y
nuestro analizador reciben exactamente lo mismo.  El ground truth es el de c13:
las etiquetas del generador para los PDF y `etiquetas.json` para los demas.

Solo corpus inventados: nada de data/samples/.
"""
from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

RAIZ = Path(__file__).resolve().parents[2]
GENERADOR = RAIZ.parent / "corpus-generator" / "output"
EVAL = RAIZ / "evaluation"


@dataclass
class Documento:
    doc_id: str
    #: Texto por pagina (los PDF) o un solo bloque (el resto).
    paginas: list[str]
    gt: list[dict]
    doc_type: str = "unknown"
    language: str = "unknown"
    extra: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- PDF

def pdf_digital(limite: int | None = None) -> list[Documento]:
    import fitz

    pdfs = sorted((GENERADOR / "pdfs").glob("*.pdf"))[:limite]
    docs = []
    for pdf in pdfs:
        etiqueta = GENERADOR / "labels" / f"{pdf.stem}.json"
        if not etiqueta.exists():
            continue
        gt = json.loads(etiqueta.read_text(encoding="utf-8"))
        with fitz.open(pdf) as d:
            paginas = [p.get_text("text") for p in d]
        docs.append(Documento(pdf.stem, paginas, gt.get("entities", []),
                              gt.get("document_type", "unknown"), gt.get("language", "unknown")))
    return docs


# --------------------------------------------------------------------------- Word

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_PARTES_WORD = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml$")


def _texto_docx(ruta: Path) -> str:
    """Cada parrafo de cada parte (cuerpo, cabeceras, pies, notas, comentarios,
    cuadros de texto y celdas) en su linea, con los tabuladores y saltos."""
    lineas = []
    with zipfile.ZipFile(ruta) as z:
        for nombre in sorted(n for n in z.namelist() if _PARTES_WORD.match(n)):
            raiz = ET.fromstring(z.read(nombre))
            for p in raiz.iter(f"{_W}p"):
                trozos = []
                for nodo in p.iter():
                    if nodo.tag == f"{_W}t" and nodo.text:
                        trozos.append(nodo.text)
                    elif nodo.tag == f"{_W}tab":
                        trozos.append("\t")
                    elif nodo.tag in (f"{_W}br", f"{_W}cr"):
                        trozos.append("\n")
                linea = "".join(trozos)
                if linea.strip():
                    lineas.append(linea)
    return "\n".join(lineas)


def word() -> list[Documento]:
    base = EVAL / "word" / "corpus"
    docs = []
    for e in json.loads((base / "etiquetas.json").read_text(encoding="utf-8")):
        ruta = base / e["documento"]
        if not ruta.exists():
            continue
        try:
            texto = _texto_docx(ruta)
        except (zipfile.BadZipFile, ET.ParseError, KeyError):
            continue  # entrada mal formada a proposito: el servicio la rechaza
        docs.append(Documento(ruta.stem, [texto], e.get("datos", []), e.get("tipo", "word"),
                              e.get("idioma", "es")))
    return docs


# --------------------------------------------------------------------------- Excel

def _celda(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%d/%m/%Y") if (v.hour, v.minute, v.second) == (0, 0, 0) else v.strftime("%d/%m/%Y %H:%M")
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def excel() -> list[Documento]:
    from openpyxl import load_workbook

    base = EVAL / "excel" / "corpus"
    docs = []
    for e in json.loads((base / "etiquetas.json").read_text(encoding="utf-8")):
        ruta = base / e["documento"]
        if not ruta.exists():
            continue
        libro = load_workbook(ruta, data_only=True, read_only=False)
        bloques = []
        for hoja in libro.worksheets:
            filas = ["\t".join(_celda(c.value) for c in fila) for fila in hoja.iter_rows()]
            bloques.append("\n".join(f for f in filas if f.strip()))
        docs.append(Documento(ruta.stem, ["\n\n".join(bloques)], e.get("datos", []), "excel"))
    return docs


# --------------------------------------------------------------------------- texto, CSV y JSON

def _leer(ruta: Path, codificacion: str | None, bom: bool | None) -> str:
    datos = ruta.read_bytes()
    cod = (codificacion or "utf-8").lower()
    if cod == "utf-16":
        return datos.decode("utf-16")
    if cod in ("utf-8", "utf8"):
        return datos.decode("utf-8-sig")
    return datos.decode(cod)


def _planos(carpeta: str, tipo: str) -> list[Documento]:
    base = EVAL / carpeta / "corpus"
    docs = []
    for e in json.loads((base / "etiquetas.json").read_text(encoding="utf-8")):
        ruta = base / e["fichero"]
        if not ruta.exists():
            continue
        try:
            texto = _leer(ruta, e.get("codificacion"), e.get("bom"))
        except UnicodeDecodeError:
            continue
        docs.append(Documento(ruta.stem, [texto], e.get("datos", []), tipo, e.get("idioma", "es")))
    return docs


def texto() -> list[Documento]:
    return _planos("texto", "texto")


def tabla_csv() -> list[Documento]:
    return _planos("csv", "csv")


def datos_json() -> list[Documento]:
    return _planos("json", "json")


CORPUS = {
    "pdf_digital": pdf_digital,
    "word": word,
    "excel": excel,
    "csv": tabla_csv,
    "texto": texto,
    "json": datos_json,
}


# Para que nadie apunte esto a las muestras reales por descuido.
assert "samples" not in str(GENERADOR) and "samples" not in str(EVAL)
