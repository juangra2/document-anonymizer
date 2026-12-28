"""Prueba de Presidio de serie como detector alternativo, puntuada como c13.

Solo para repetir la prueba del 28-12-2026 (ver LEEME.md): no forma parte del
servicio ni de sus dependencias.  Tres órdenes:

    python -m evaluation.presidio.medir detector --config presidio_md
    python -m evaluation.presidio.medir detector --config nuestro --corpus word,excel --limite 20
    python -m evaluation.presidio.medir informe
    python -m evaluation.presidio.medir pipeline --modelo lg

detector  pasa una configuración por los corpus sobre el texto plano y la puntúa con
          evaluation.metrics.evaluate_document y el ground truth de c13.  Por corpus
          escribe en resultados/<config>/: <corpus>.json (el formato de evaluation.run),
          <corpus>.jsonl (cada DocResult) y <corpus>_extra.json (tiempo, memoria, GPU,
          fechas juntas, cobertura de direcciones, F1 por idioma).
            nuestro       PiiAnalyzer tal como lo usa el servicio (es_core_news_md).
            presidio_md   AnalyzerEngine de serie: los reconocedores predefinidos para
                          "es" y es_core_news_md, sin umbral y con el NER por defecto.
            presidio_lg   lo mismo con es_core_news_lg.
            presidio_trf  lo mismo con transformers y Davlan/xlm-roberta-base-ner-hrl.
informe   escribe resultados/informe.md: tablas frente a c13 (F1, «tapado» aunque el
          tipo no coincida, fechas juntas), F1 por tipo, PERSON por idioma y ejemplos.
pipeline  configuración d): nuestra pipeline completa con otro NER, por las variables
          NER_* del servidor que arranca el script (ni .env ni app/).  PDF digital por
          la API y las lecturas de Word, Excel, CSV, texto y JSON; las lecturas de c13
          (evaluation/<corpus>/resultados.json y salidas/) se guardan y se restauran.

Los modelos se cargan de data/model/ sin red.  Solo corpus inventados: nada de
data/samples/.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.request
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from evaluation.metrics import aggregate_results, evaluate_document
from evaluation.run import save_results_json

RAIZ = Path(__file__).resolve().parents[2]
GENERADOR = RAIZ.parent / "corpus-generator" / "output"
EVAL = RAIZ / "evaluation"
RES = Path(__file__).resolve().parent / "resultados"
DIR_MODELOS = RAIZ / "data" / "model"
SPACY_LG = DIR_MODELOS / "es_core_news_lg-3.8.0"
TRF = DIR_MODELOS / "xlm-roberta-base-ner-hrl"


# =========================================================================== corpus: el texto de cada corpus y su ground truth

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


# =========================================================================== configuraciones y tabla de tipos

# Tipos de Presidio -> tipos nuestros (los del ground truth).  Lo que Presidio no
# tiene (expediente, NSS, pasaporte, CIF, matricula, codigo postal, direccion,
# fecha de nacimiento, importe, CSV, QR, contrasena, usuario...) no se puede
# inventar: queda como falso negativo.
TIPOS = {
    "PERSON": "PERSON",
    # El NER de serie no tiene "direccion": da LOC, que en nuestro sistema es
    # LOCATION y queda fuera de la metrica global (como siempre).  Cuanto de una
    # direccion etiquetada cubre se mide aparte (cobertura_direcciones).
    "LOCATION": "LOCATION",
    "ORGANIZATION": "ORGANIZATION",
    "NRP": "NRP",
    # Presidio no distingue la fecha de nacimiento: toda fecha es DATE_TIME.  Por
    # eso se publica tambien la cuenta "con las fechas juntas".
    "DATE_TIME": "DATE_TIME",
    "EMAIL_ADDRESS": "EMAIL_ADDRESS",
    "PHONE_NUMBER": "PHONE_NUMBER",
    "IBAN_CODE": "IBAN_CODE",
    "URL": "URL",
    "IP_ADDRESS": "IP_ADDRESS",
    "CREDIT_CARD": "CREDIT_CARD",
    # EsNifRecognizer solo reconoce el NIF de persona (8 cifras y letra, con
    # digito de control): es nuestro ES_DNI.
    "ES_NIF": "ES_DNI",
    "ES_NIE": "ES_NIE",
    # Sin equivalente: se quedan con su nombre y, si salen, cuentan como falso
    # positivo.
    "CRYPTO": "CRYPTO",
    "MAC_ADDRESS": "MAC_ADDRESS",
    "MEDICAL_LICENSE": "MEDICAL_LICENSE",
}

CONFIGURACIONES = ("nuestro", "presidio_md", "presidio_lg", "presidio_trf")


class _Nuestro:
    nombre = "nuestro"

    def __init__(self) -> None:
        from app.services.pii.analyzer import PiiAnalyzer

        self._a = PiiAnalyzer()

    def detectar(self, texto: str) -> list[dict]:
        return [{"text": texto[e.start:e.end], "type": e.entity_type, "score": e.score,
                 "source": e.source, "start": e.start, "end": e.end}
                for e in self._a.analyze(texto)]


class _PresidioSerie:
    def __init__(self, nombre: str, nlp_configuracion: dict) -> None:
        from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        self.nombre = nombre
        nlp = NlpEngineProvider(nlp_configuration=nlp_configuracion).create_engine()
        registro = RecognizerRegistry(supported_languages=["es"])
        registro.load_predefined_recognizers(languages=["es"], nlp_engine=nlp)
        self._motor = AnalyzerEngine(nlp_engine=nlp, registry=registro, supported_languages=["es"])
        self.reconocedores = sorted({r.name for r in registro.recognizers})

    def detectar(self, texto: str) -> list[dict]:
        return [{"text": texto[r.start:r.end], "type": TIPOS.get(r.entity_type, r.entity_type),
                 "score": r.score, "source": "presidio:" + r.entity_type, "start": r.start, "end": r.end}
                for r in self._motor.analyze(text=texto, language="es")]


def _existe(ruta: Path) -> str:
    if not ruta.exists():
        raise SystemExit(f"Falta el modelo en {ruta}: ver evaluation/presidio/LEEME.md")
    return str(ruta)


def crear(nombre: str):
    # Ni Presidio ni transformers pueden ir a buscar nada a la red.
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    if nombre == "nuestro":
        return _Nuestro()
    if nombre == "presidio_md":
        return _PresidioSerie(nombre, {"nlp_engine_name": "spacy",
                                       "models": [{"lang_code": "es", "model_name": "es_core_news_md"}]})
    if nombre == "presidio_lg":
        return _PresidioSerie(nombre, {"nlp_engine_name": "spacy",
                                       "models": [{"lang_code": "es", "model_name": _existe(SPACY_LG)}]})
    if nombre == "presidio_trf":
        return _PresidioSerie(nombre, {
            "nlp_engine_name": "transformers",
            "models": [{"lang_code": "es", "model_name": {"spacy": "es_core_news_md",
                                                          "transformers": _existe(TRF)}}],
        })
    raise SystemExit(f"Configuracion desconocida: {nombre} (hay {', '.join(CONFIGURACIONES)})")


# =========================================================================== detector: medir una configuración

_FECHAS = {"DATE_OF_BIRTH": "DATE_TIME"}


def _fechas_juntas(entidades: list[dict]) -> list[dict]:
    return [{**e, "type": _FECHAS.get(e["type"], e["type"])} for e in entidades]


def _cobertura_direcciones(gt: list[dict], det: list[dict]) -> tuple[int, int, int]:
    """(direcciones etiquetadas, tapadas enteras por un ADDRESS, tocadas por algo
    de tipo ADDRESS o LOCATION).  Por valor y sin distinguir mayusculas."""
    direcciones = {" ".join(e["text"].lower().split()) for e in gt if e["type"] == "ADDRESS"}
    enteras = tocadas = 0
    for d in direcciones:
        if any(x["type"] == "ADDRESS" and d in " ".join(x["text"].lower().split()) for x in det):
            enteras += 1
        if any(x["type"] in ("ADDRESS", "LOCATION") and len(x["text"].strip()) >= 3
               and " ".join(x["text"].lower().split()) in d for x in det):
            tocadas += 1
    return len(direcciones), enteras, tocadas


def _resumen(docs) -> dict:
    agg = aggregate_results(docs)
    o = agg["overall"]
    return {"precision": round(o.precision(), 4), "recall": round(o.recall(), 4), "f1": round(o.f1(), 4),
            "tp": o.tp, "fn": o.fn_count, "fp": o.fp_count}


def medir(config: str, corpus: list[str], limite: int | None) -> None:
    import psutil

    proceso = psutil.Process(os.getpid())
    rss_antes = proceso.memory_info().rss
    t0 = time.perf_counter()
    detector = crear(config)
    carga_s = time.perf_counter() - t0
    gpu = None
    try:
        import torch

        if torch.cuda.is_available() and torch.cuda.is_initialized():
            torch.cuda.reset_peak_memory_stats()
            gpu = True
    except ImportError:
        pass

    destino = RES / config
    destino.mkdir(parents=True, exist_ok=True)
    for nombre in corpus:
        cargar = CORPUS[nombre]
        docs = cargar(limite) if nombre == "pdf_digital" else cargar()[:limite]
        resultados, juntas, tiempos = [], [], []
        dir_total = dir_enteras = dir_tocadas = 0
        rss_pico = proceso.memory_info().rss
        with open(destino / f"{nombre}.jsonl", "w", encoding="utf-8") as jl:
            for i, doc in enumerate(docs, 1):
                t = time.perf_counter()
                det = []
                for pagina in doc.paginas:
                    det.extend(detector.detectar(pagina))
                ms = int((time.perf_counter() - t) * 1000)
                tiempos.append(ms)
                rss_pico = max(rss_pico, proceso.memory_info().rss)
                comun = dict(doc_id=doc.doc_id, doc_type=doc.doc_type, language=doc.language,
                             quality="digital", api_status="completed", processing_ms=ms,
                             camino=nombre)
                r = evaluate_document(gt_entities=doc.gt, detected_entities=det, **comun)
                resultados.append(r)
                juntas.append(evaluate_document(gt_entities=_fechas_juntas(doc.gt),
                                                detected_entities=_fechas_juntas(det), **comun))
                n, e, c = _cobertura_direcciones(doc.gt, det)
                dir_total, dir_enteras, dir_tocadas = dir_total + n, dir_enteras + e, dir_tocadas + c
                jl.write(json.dumps(dataclasses.asdict(r), ensure_ascii=False) + "\n")
                if i % 50 == 0:
                    print(f"  {nombre}: {i}/{len(docs)}", flush=True)
        if not resultados:
            print(f"{nombre}: sin documentos")
            continue
        save_results_json(resultados, aggregate_results(resultados), destino / f"{nombre}.json")
        por_idioma = {}
        for idioma in sorted({r.language for r in resultados}):
            por_idioma[idioma] = _resumen([r for r in resultados if r.language == idioma])
        extra = {
            "config": config,
            "corpus": nombre,
            "documentos": len(resultados),
            "carga_modelo_s": round(carga_s, 1),
            "ms_por_documento": {"media": round(statistics.mean(tiempos)), "mediana": round(statistics.median(tiempos)),
                                 "maximo": max(tiempos)},
            "memoria_mb": {"proceso_pico": round(rss_pico / 2**20), "modelo_y_motor": round((rss_pico - rss_antes) / 2**20)},
            "gpu_mb_pico": None,
            "fechas_juntas": _resumen(juntas),
            "direcciones": {"etiquetadas": dir_total, "tapadas_enteras": dir_enteras,
                            "tocadas_por_ADDRESS_o_LOCATION": dir_tocadas},
            "por_idioma": por_idioma,
            "reconocedores": getattr(detector, "reconocedores", None),
        }
        if gpu:
            import torch

            extra["gpu_mb_pico"] = round(torch.cuda.max_memory_allocated() / 2**20)
        (destino / f"{nombre}_extra.json").write_text(json.dumps(extra, ensure_ascii=False, indent=1) + "\n",
                                                      encoding="utf-8")
        g = json.loads((destino / f"{nombre}.json").read_text(encoding="utf-8"))["summary"]
        print(f"{config} {nombre}: P={g['overall_precision']} R={g['overall_recall']} F1={g['overall_f1']} "
              f"({len(resultados)} docs, {extra['ms_por_documento']['media']} ms/doc)", flush=True)


# =========================================================================== informe: tablas frente a c13 y ejemplos

TIPOS_CLAVE = ["PERSON", "ADDRESS", "POSTAL_CODE", "ES_DNI", "ES_NIE", "PHONE_NUMBER", "EMAIL_ADDRESS",
               "IBAN_CODE", "DATE_OF_BIRTH", "DATE_TIME", "ORGANIZATION", "URL", "IP_ADDRESS", "CASE_NUMBER",
               "ES_NSS", "PASSPORT", "ES_CIF", "LICENSE_PLATE", "MONEY", "LOCATION"]
ORGANISMO_O_CARGO = re.compile(
    r"\b(ayuntamiento|ajuntament|ayto|ajunt|diputaci[oó]n?|generalitat|conseller[ií]a|consejer[ií]a|"
    r"ministerio|universi(dad|tat)|juzgado|jutjat|servicio|servei|secci[oó]n?|negociado|"
    r"alcalde(sa)?|concejal[a]?|regidor[a]?|secretari[oa]?|interventor[a]?|tesorer[oa]?|"
    r"president[ea]?|director[a]?|jef[ea]|t[eé]cnic[oa]|tinent|teniente)\b", re.IGNORECASE)


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def _leer_jsonl(ruta: Path) -> dict[str, dict]:
    if not ruta.exists():
        return {}
    return {d["doc_id"]: d for d in map(json.loads, ruta.read_text(encoding="utf-8").splitlines()) if d}


def _tapado(doc: dict) -> tuple[int, int]:
    """(valores en alcance, tapados aunque sea con otro tipo)."""
    det = [_norm(d["text"]) for d in doc["detectados"]]
    fn = doc["fn"]
    total = doc["tp_exact"] + doc["tp_partial"] + len(fn)
    rescatados = sum(1 for e in fn if any(_norm(e["text"]) in d for d in det))
    return total, doc["tp_exact"] + doc["tp_partial"] + rescatados


def _fmt(x) -> str:
    return "—" if x is None else (f"{x:.3f}".replace(".", ",") if isinstance(x, float) else str(x))


def _c13_lectura(corpus: str) -> str:
    """La cifra de c13 en los corpus que se miden leyendo la salida."""
    carpeta = {"word": "word", "excel": "excel", "csv": "csv", "texto": "texto", "json": "json"}.get(corpus)
    ruta = RAIZ / "evaluation" / (carpeta or "") / "resultados.json"
    if not carpeta or not ruta.exists():
        return "—"
    d = json.loads(ruta.read_text(encoding="utf-8"))
    if isinstance(d, dict):
        t = d["total"]
        datos = t["datos"]
        fugas = t.get("fugas", datos - t.get("eliminados", datos))
        return f"{datos - fugas}/{datos} tapados, {t.get('de_mas', 0)} textos legítimos tocados"
    datos = [x for doc in d for x in doc.get("datos", [])]
    ok = sum(1 for x in datos if x[2] == "eliminado")
    de_mas = sum(1 for doc in d for x in doc.get("legitimos", []) if x[1] != "conservado")
    return f"{ok}/{len(datos)} tapados, {de_mas} textos legítimos tocados"


def tabla_global(configs: list[str]) -> list[str]:
    out = ["## Resultado global por corpus", "",
           "P, R y F1 del evaluador de c13 (por valor, con el tipo exacto). «Fechas juntas»: sin separar "
           "fecha de nacimiento de otra fecha. «Tapado»: valores etiquetados que quedarían tapados aunque "
           "el tipo no coincida.", ""]
    for corpus in CORPUS:
        out += [f"### {corpus}", "",
                "| Configuración | Precisión | Recall | F1 | F1 fechas juntas | Tapado | ms/doc | Memoria (MB) |",
                "|---|---|---|---|---|---|---|---|"]
        if corpus == "pdf_digital":
            ref = json.loads((RAIZ / "evaluation/reference/c13/resultados_digital.json").read_text(encoding="utf-8"))
            s = ref["summary"]
            out.append(f"| **c13 (servicio completo)** | {_fmt(s['overall_precision'])} | {_fmt(s['overall_recall'])} | "
                       f"**{_fmt(s['overall_f1'])}** | — | — | — | — |")
        else:
            out.append(f"| **c13 (lectura de la salida)** | | | | | {_c13_lectura(corpus)} | | |")
        for c in configs:
            ruta = RES / c / f"{corpus}.json"
            if not ruta.exists():
                continue
            s = json.loads(ruta.read_text(encoding="utf-8"))["summary"]
            x = json.loads((RES / c / f"{corpus}_extra.json").read_text(encoding="utf-8"))
            docs = _leer_jsonl(RES / c / f"{corpus}.jsonl").values()
            tot = tap = 0
            for d in docs:
                a, b = _tapado(d)
                tot, tap = tot + a, tap + b
            out.append(f"| {c} | {_fmt(s['overall_precision'])} | {_fmt(s['overall_recall'])} | **{_fmt(s['overall_f1'])}** | "
                       f"{_fmt(x['fechas_juntas']['f1'])} | {tap}/{tot} ({100 * tap / tot:.1f} %) | "
                       f"{x['ms_por_documento']['media']} | {x['memoria_mb']['proceso_pico']} |")
        out.append("")
    return out


def tabla_tipos(configs: list[str], corpus: str = "pdf_digital") -> list[str]:
    out = [f"## F1 por tipo ({corpus})", "", "Entre paréntesis, los valores que no se detectan (FN) y las "
           "detecciones de más (FP).", "",
           "| Tipo | " + " | ".join(["c13"] + configs) + " |", "|---|" + "---|" * (len(configs) + 1)]
    datos = {}
    if corpus == "pdf_digital":
        datos["c13"] = json.loads((RAIZ / "evaluation/reference/c13/resultados_digital.json").read_text(encoding="utf-8"))["by_type"]
    for c in configs:
        ruta = RES / c / f"{corpus}.json"
        if ruta.exists():
            datos[c] = json.loads(ruta.read_text(encoding="utf-8"))["by_type"]
    for t in TIPOS_CLAVE:
        celdas = []
        for c in ["c13"] + configs:
            bt = datos.get(c, {}).get(t)
            celdas.append("—" if not bt else f"{_fmt(bt['f1'])} ({bt.get('fn_count', bt.get('fn', 0))}/{bt.get('fp_count', bt.get('fp', 0))})")
        out.append(f"| {t} | " + " | ".join(celdas) + " |")
    return out + [""]


def _fn_fp_por_tipo(doc: dict, tipo: str) -> tuple[set, list]:
    bt = doc["by_type"].get(tipo) or {}
    return {_norm(e["text"]) for e in bt.get("fn", [])}, [e["text"] for e in bt.get("fp", [])]


def ejemplos(configs: list[str], base: str, corpus: str = "pdf_digital", n: int = 8) -> list[str]:
    docs_gt = {d.doc_id: d for d in CORPUS[corpus]()}
    b = _leer_jsonl(RES / base / f"{corpus}.jsonl")
    out = [f"## Ejemplos ({corpus}, frente a «{base}»)", ""]
    for c in configs:
        if c == base:
            continue
        x = _leer_jsonl(RES / c / f"{corpus}.jsonl")
        if not x:
            continue
        cats = defaultdict(list)
        cuenta = Counter()
        for doc_id, dx in x.items():
            db = b.get(doc_id)
            gt = docs_gt.get(doc_id)
            if not db or not gt:
                continue
            va = gt.language in ("va", "mixed")
            for tipo in ("PERSON", "ADDRESS"):
                fn_x, fp_x = _fn_fp_por_tipo(dx, tipo)
                fn_b, fp_b = _fn_fp_por_tipo(db, tipo)
                valores = {_norm(e["text"]): e["text"] for e in gt.gt if e["type"] == tipo}
                for k, v in valores.items():
                    if k in fn_b and k not in fn_x:
                        clave = f"{tipo}: lo coge {c} y no {base}"
                    elif k in fn_x and k not in fn_b:
                        clave = f"{tipo}: lo coge {base} y no {c}"
                    else:
                        continue
                    if tipo == "PERSON" and v.isupper():
                        clave += " (en mayúsculas)"
                    elif tipo == "PERSON" and va:
                        clave += " (documento en valenciano o mixto)"
                    cuenta[clave] += 1
                    cats[clave].append(f"«{v}» ({doc_id})")
                if tipo == "PERSON":
                    for etiqueta, fps in ((c, fp_x), (base, fp_b)):
                        for f in fps:
                            if ORGANISMO_O_CARGO.search(f):
                                cuenta[f"PERSON de más con organismo o cargo: {etiqueta}"] += 1
                                cats[f"PERSON de más con organismo o cargo: {etiqueta}"].append(f"«{f}» ({doc_id})")
                            elif f.isupper():
                                cuenta[f"PERSON de más en mayúsculas: {etiqueta}"] += 1
                                cats[f"PERSON de más en mayúsculas: {etiqueta}"].append(f"«{f}» ({doc_id})")
        out += [f"### {c}", ""]
        for clave in sorted(cuenta):
            vistos = list(dict.fromkeys(cats[clave]))[:n]
            out.append(f"- **{clave}**: {cuenta[clave]}. " + "; ".join(vistos))
        out.append("")
    return out


def persona_por_idioma(configs: list[str]) -> list[str]:
    idioma = {d.doc_id: d.language for d in pdf_digital()}
    out = ["## PERSON por idioma del documento (pdf_digital)", "",
           "| Configuración | " + " | ".join(["es", "va", "mixed"]) + " |", "|---|---|---|---|"]
    for c in configs:
        docs = _leer_jsonl(RES / c / "pdf_digital.jsonl")
        if not docs:
            continue
        acum = defaultdict(lambda: [0, 0, 0])
        for d in docs.values():
            bt = d["by_type"].get("PERSON")
            if not bt:
                continue
            a = acum[idioma.get(d["doc_id"], "?")]
            a[0] += bt["tp_exact"] + bt["tp_partial"]
            a[1] += len(bt["fn"])
            a[2] += len(bt["fp"])
        celdas = []
        for lang in ("es", "va", "mixed"):
            tp, fn, fp = acum[lang]
            p = tp / (tp + fp) if tp + fp else 0
            r = tp / (tp + fn) if tp + fn else 0
            f = 2 * p * r / (p + r) if p + r else 0
            celdas.append(f"F1 {_fmt(f)} (R {_fmt(r)}, P {_fmt(p)})")
        out.append(f"| {c} | " + " | ".join(celdas) + " |")
    return out + [""]


# =========================================================================== pipeline: configuración d)

LECTURAS = ["word", "excel", "csv", "texto", "json"]
PUERTO = 8000

NER_PIPELINE = {
    "lg": {"NER_ENGINE": "spacy", "NER_SPACY_MODEL": str(SPACY_LG)},
    "trf": {"NER_ENGINE": "transformers", "NER_TRANSFORMERS_MODEL": str(TRF)},
}


def _entorno(modelo: str) -> dict:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    env.update(NER_PIPELINE[modelo])
    return env


def _listo(salud: dict) -> bool:
    """Listo, o con un unico pero: /health busca el modelo de spaCy como paquete
    instalado (spacy.util.is_package) y una ruta a data/model/ la da por ausente,
    aunque el analizador la carga bien.  Ese aviso se acepta si la ruta existe."""
    if salud.get("ready"):
        return True
    m = salud.get("models", {})
    return (not m.get("spacy", {}).get("present") and Path(m.get("spacy", {}).get("name", "")).exists()
            and m.get("easyocr", {}).get("present") and salud.get("queue", {}).get("healthy"))


def _esperar_servicio(segundos: int = 300) -> None:
    import json

    fin = time.time() + segundos
    while time.time() < fin:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/health", timeout=3) as r:
                if _listo(json.loads(r.read())):
                    return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise SystemExit("El servicio no arranco")


def _pipeline_pdf(modelo: str, destino: Path, py: str) -> None:
    env = _entorno(modelo)
    log = open(destino / "servidor.log", "w", encoding="utf-8")
    servidor = subprocess.Popen([py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                 "--port", str(PUERTO)], cwd=RAIZ, env=env, stdout=log, stderr=log)
    try:
        _esperar_servicio()
        subprocess.run([py, "-m", "evaluation.run", "--input-pdfs", str(GENERADOR / "pdfs"),
                        "--input-labels", str(GENERADOR / "labels"),
                        "--output", str(destino / "digital.html"),
                        "--results-json", str(destino / "resultados_digital.json"),
                        "--checkpoint", str(destino / "digital.jsonl"), "--resume",
                        "--timeout", "900"], cwd=RAIZ, env=env, check=True)
    finally:
        servidor.terminate()
        try:
            servidor.wait(30)
        except subprocess.TimeoutExpired:
            servidor.kill()
        log.close()


def _pipeline_lecturas(modelo: str, destino: Path, py: str) -> None:
    copia = destino / "_c13_guardado"
    copia.mkdir(parents=True, exist_ok=True)
    for c in LECTURAS:
        base = RAIZ / "evaluation" / c
        if (base / "resultados.json").exists():
            shutil.copy2(base / "resultados.json", copia / f"{c}_resultados.json")
        if (base / "salidas").exists() and not (copia / f"{c}_salidas").exists():
            shutil.copytree(base / "salidas", copia / f"{c}_salidas")
    try:
        for c in LECTURAS:
            with open(destino / f"lectura_{c}.log", "w", encoding="utf-8") as log:
                subprocess.run([py, "-m", f"evaluation.lectura_{c}"], cwd=RAIZ, env=_entorno(modelo),
                               stdout=log, stderr=subprocess.STDOUT, check=False)
            shutil.copy2(RAIZ / "evaluation" / c / "resultados.json", destino / f"lectura_{c}.json")
    finally:
        for c in LECTURAS:
            base = RAIZ / "evaluation" / c
            if (copia / f"{c}_resultados.json").exists():
                shutil.copy2(copia / f"{c}_resultados.json", base / "resultados.json")
            if (copia / f"{c}_salidas").exists():
                shutil.rmtree(base / "salidas", ignore_errors=True)
                shutil.copytree(copia / f"{c}_salidas", base / "salidas")
        shutil.rmtree(copia)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="orden", required=True)
    d = sub.add_parser("detector", help="Mide una configuración sobre el texto de los corpus")
    d.add_argument("--config", required=True, choices=CONFIGURACIONES)
    d.add_argument("--corpus", default=",".join(CORPUS), help="Lista separada por comas")
    d.add_argument("--limite", type=int, default=None, help="Solo los N primeros documentos de cada corpus")
    i = sub.add_parser("informe", help="Tablas frente a c13 y ejemplos")
    i.add_argument("--base", default="nuestro")
    i.add_argument("--salida", type=Path, default=RES / "informe.md")
    p = sub.add_parser("pipeline", help="Nuestra pipeline completa con otro NER")
    p.add_argument("--modelo", required=True, choices=sorted(NER_PIPELINE))
    p.add_argument("--solo-lecturas", action="store_true")
    p.add_argument("--solo-pdf", action="store_true")
    args = ap.parse_args()

    if args.orden == "detector":
        corpus = [c.strip() for c in args.corpus.split(",") if c.strip()]
        desconocidos = [c for c in corpus if c not in CORPUS]
        if desconocidos:
            raise SystemExit(f"Corpus desconocido: {desconocidos} (hay {', '.join(CORPUS)})")
        medir(args.config, corpus, args.limite)
    elif args.orden == "informe":
        configs = [c for c in CONFIGURACIONES if (RES / c).exists()]
        lineas = ["# Presidio de serie frente a c13", ""]
        lineas += tabla_global(configs)
        lineas += tabla_tipos(configs)
        lineas += persona_por_idioma(configs)
        lineas += ejemplos(configs, args.base)
        args.salida.parent.mkdir(parents=True, exist_ok=True)
        args.salida.write_text("\n".join(lineas) + "\n", encoding="utf-8")
        print(f"Informe -> {args.salida}")
    else:
        _existe(SPACY_LG if args.modelo == "lg" else TRF)
        destino = RES / f"pipeline_{args.modelo}"
        destino.mkdir(parents=True, exist_ok=True)
        if not args.solo_lecturas:
            _pipeline_pdf(args.modelo, destino, sys.executable)
        if not args.solo_pdf:
            _pipeline_lecturas(args.modelo, destino, sys.executable)


if __name__ == "__main__":
    main()
