"""Configuracion d): nuestra pipeline completa con otro modelo de NER, medida como c13.

Uso:
    python -m evaluation.presidio.pipeline_completa --modelo lg
    python -m evaluation.presidio.pipeline_completa --modelo trf --solo-lecturas

El interruptor es solo de esta prueba: el servicio ya lee el modelo de las
variables NER_SPACY_MODEL / NER_ENGINE / NER_TRANSFORMERS_MODEL, y aqui se ponen
en el entorno del servidor que arranca el script (y de las lecturas), no en
.env ni en app/.  Sin ellas el servicio sigue con es_core_news_md.

Mide lo mismo que c13:
  - PDF digital por la API (evaluation.run), frente a evaluation/reference/c13/;
  - Word, Excel, CSV, texto y JSON con sus lecturas de la salida.
Las lecturas escriben en evaluation/<corpus>/resultados.json y salidas/, que son
las de c13: se guardan antes y se restauran al acabar, pase lo que pase.
Todo lo medido queda en evaluation/presidio/resultados/pipeline_<modelo>/.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from evaluation.presidio.detectores import SPACY_LG, TRF

RAIZ = Path(__file__).resolve().parents[2]
RES = Path(__file__).resolve().parent / "resultados"
GENERADOR = RAIZ.parent / "corpus-generator" / "output"
LECTURAS = ["word", "excel", "csv", "texto", "json"]
PUERTO = 8000

MODELOS = {
    "lg": {"NER_ENGINE": "spacy", "NER_SPACY_MODEL": str(SPACY_LG)},
    "trf": {"NER_ENGINE": "transformers", "NER_TRANSFORMERS_MODEL": str(TRF)},
}


def _entorno(modelo: str) -> dict:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    env.update(MODELOS[modelo])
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


def _pdf_digital(modelo: str, destino: Path, py: str) -> None:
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


def _lecturas(modelo: str, destino: Path, py: str) -> None:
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
    ap.add_argument("--modelo", required=True, choices=sorted(MODELOS))
    ap.add_argument("--solo-lecturas", action="store_true")
    ap.add_argument("--solo-pdf", action="store_true")
    args = ap.parse_args()
    for ruta in (SPACY_LG if args.modelo == "lg" else TRF,):
        if not ruta.exists():
            raise SystemExit(f"Falta el modelo en {ruta}")
    destino = RES / f"pipeline_{args.modelo}"
    destino.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    if not args.solo_lecturas:
        _pdf_digital(args.modelo, destino, py)
    if not args.solo_pdf:
        _lecturas(args.modelo, destino, py)


if __name__ == "__main__":
    main()
