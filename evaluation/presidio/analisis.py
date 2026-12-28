"""Tablas frente a c13 y ejemplos de lo que coge cada configuracion y no la otra.

Uso:
    python -m evaluation.presidio.analisis [--base nuestro] [--salida evaluation/presidio/resultados/informe.md]

Lee lo que escribio medir.py en evaluation/presidio/resultados/<config>/ y la
referencia c13 (evaluation/reference/c13/ para el PDF digital; para el resto, la
lectura de la salida de c13: evaluation/<corpus>/resultados.json).

Ademas del F1 del evaluador (por valor y con el tipo exacto) da:
  - "tapado": la parte de los datos etiquetados que quedaria tapada aunque el tipo
    no coincida (una deteccion de cualquier tipo que contiene el valor).  Es lo que
    mide la lectura de c13 en Word, Excel, CSV, texto y JSON;
  - "fechas juntas": el F1 sin distinguir fecha de nacimiento de otra fecha, que
    Presidio no sabe separar.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from evaluation.presidio.corpus import CORPUS
from evaluation.presidio.detectores import CONFIGURACIONES

RAIZ = Path(__file__).resolve().parents[2]
RES = Path(__file__).resolve().parent / "resultados"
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
    docs_gt = {d.doc_id: d for d in CORPUS[corpus]()} if corpus != "pdf_digital" else None
    if docs_gt is None:
        from evaluation.presidio.corpus import pdf_digital
        docs_gt = {d.doc_id: d for d in pdf_digital()}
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
    from evaluation.presidio.corpus import pdf_digital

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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="nuestro")
    ap.add_argument("--salida", type=Path, default=RES / "informe.md")
    args = ap.parse_args()
    configs = [c for c in CONFIGURACIONES if (RES / c).exists()]
    lineas = ["# Presidio de serie frente a c13", ""]
    lineas += tabla_global(configs)
    lineas += tabla_tipos(configs)
    lineas += persona_por_idioma(configs)
    lineas += ejemplos(configs, args.base)
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    args.salida.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print(f"Informe -> {args.salida}")


if __name__ == "__main__":
    main()
