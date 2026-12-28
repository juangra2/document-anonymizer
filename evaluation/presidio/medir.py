"""Pasa una configuracion de detector por los corpus y la puntua como c13.

Uso:
    python -m evaluation.presidio.medir --config presidio_md
    python -m evaluation.presidio.medir --config nuestro --corpus word,excel --limite 20

Por corpus escribe en evaluation/presidio/resultados/<config>/:
  <corpus>.json   el mismo formato que los resultados de c13 (evaluation.run), asi
                  que se compara con `python -m evaluation.comparar_eval A B`;
  <corpus>.jsonl  el DocResult de cada documento (para ejemplos.py);
  <corpus>_extra.json  tiempo por documento, memoria, GPU, la cuenta con las
                  fechas juntas, la cobertura de direcciones y el F1 por idioma.

Puntua con evaluation.metrics.evaluate_document y el ground truth de c13: mismo
evaluador, mismas exclusiones (fuera de alcance, defectos del corpus).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import statistics
import time
from pathlib import Path

from evaluation.metrics import aggregate_results, evaluate_document
from evaluation.presidio.corpus import CORPUS
from evaluation.presidio.detectores import CONFIGURACIONES, crear
from evaluation.run import save_results_json

SALIDA = Path(__file__).resolve().parent / "resultados"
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

    destino = SALIDA / config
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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True, choices=CONFIGURACIONES)
    ap.add_argument("--corpus", default=",".join(CORPUS), help="Lista separada por comas")
    ap.add_argument("--limite", type=int, default=None, help="Solo los N primeros documentos de cada corpus")
    args = ap.parse_args()
    corpus = [c.strip() for c in args.corpus.split(",") if c.strip()]
    desconocidos = [c for c in corpus if c not in CORPUS]
    if desconocidos:
        raise SystemExit(f"Corpus desconocido: {desconocidos} (hay {', '.join(CORPUS)})")
    medir(args.config, corpus, args.limite)


if __name__ == "__main__":
    main()
