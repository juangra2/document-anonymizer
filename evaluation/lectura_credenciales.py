"""Medicion del banco de credenciales (corpus_credenciales.py): que se tapa, que
queda a la vista y que se tapa de mas, en cada formato.

Se pasa el servicio de verdad (formatos.procesar, con las casillas por defecto)
y se lee el fichero de SALIDA:
  - PDF digital y escaneado: los pixeles.  Cada palabra del documento (su sitio
    sale del PDF digital de entrada, que tiene la misma geometria que el
    escaneado) esta TAPADA si mas del 80 % de su caja sale en negro.  Un secreto
    esta tapado si lo estan todas sus palabras; una palabra tapada que no es de
    ningun secreto ni de las tablas es SOBRE-REDACCION;
  - Word, texto, Excel y CSV: el texto.  Un secreto es FUGA si sigue en el texto
    de salida; un texto que tiene que quedar ("quedan", las cabeceras de las
    tablas) es SUSTITUIDO DE MAS si ya no esta.
Y, en los PDF, con que tipo se detecto cada secreto (`detectado_como`).

Uso: python -m evaluation.lectura_credenciales [--sin-escaneado]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from evaluation.corpus_credenciales import (
    CASOS,
    DESTINO as CORPUS,
    FICHEROS,
    TABLAS,
    nombres_de_tabla,
    secretos_de_tabla,
)

SALIDAS = Path("evaluation/credenciales/salidas")
RESULTADOS = Path("evaluation/credenciales/resultados.json")
_OSCURO = 70          # gris por debajo del cual un pixel es de la barra
_TAPADA = 0.8         # fraccion de la caja de una palabra en negro


def _palabras_tapadas(origen: Path, salida: Path) -> list[tuple[int, str, bool]]:
    """(pagina, palabra, tapada) de cada palabra del PDF digital de entrada."""
    import fitz

    src, out = fitz.open(origen), fitz.open(salida)
    res = []
    esc = 100 / 72
    for n, page in enumerate(src):
        pix = out[n].get_pixmap(dpi=100, colorspace=fitz.csGRAY)
        for w in page.get_text("words"):
            r = fitz.Rect(w[:4])
            x0, x1 = int(r.x0 * esc) + 1, int(r.x1 * esc) - 1
            y0, y1 = int((r.y0 + r.height * 0.25) * esc), int((r.y1 - r.height * 0.15) * esc)
            total = oscuros = 0
            for y in range(max(0, y0), min(pix.height, y1)):
                fila = y * pix.stride
                for x in range(max(0, x0), min(pix.width, x1)):
                    total += 1
                    oscuros += pix.samples[fila + x] < _OSCURO
            res.append((n, w[4], bool(total) and oscuros / total > _TAPADA))
    return res


def _sin_puntuacion(w: str) -> str:
    return w.strip(".,;:()")


def _medir_pdf(version: str, pipeline, disabled) -> dict:
    from app.services.formatos import procesar

    entrada = CORPUS / FICHEROS[version]
    salida = SALIDAS / FICHEROS[version]
    informe = procesar("pdf", "anonymize", entrada, salida, f"cred_{version}", pipeline, "strict",
                       disabled, include_entities=True)
    entidades = [(e.type, e.text) for e in informe.detected_entities or []]
    palabras = _palabras_tapadas(CORPUS / FICHEROS["digital"], salida)
    tapada: dict[str, list[bool]] = {}
    for _, w, t in palabras:
        tapada.setdefault(_sin_puntuacion(w), []).append(t)

    def esta_tapado(valor: str) -> bool:
        trozos = [_sin_puntuacion(t) for t in valor.split()]
        return all(trozo in tapada and all(tapada[trozo]) for trozo in trozos)

    def tipos_de(valor: str) -> list[str]:
        return sorted({tipo for tipo, texto in entidades if valor in texto})

    permitidas: set[str] = set()
    casos = {}
    for caso in CASOS:
        secretos = []
        for s in caso["secretos"]:
            permitidas.update(_sin_puntuacion(t) for t in s["texto"].split())
            secretos.append({**s, "tapado": esta_tapado(s["texto"]), "detectado_como": tipos_de(s["texto"])})
        casos[caso["id"]] = {"secretos": secretos}
    for tabla in TABLAS:
        secretos = [{**s, "tapado": esta_tapado(s["texto"]), "detectado_como": tipos_de(s["texto"])}
                    for s in secretos_de_tabla(tabla)]
        for f in tabla["filas"]:
            for v in f:
                permitidas.update(_sin_puntuacion(t) for t in v.split())
        casos[tabla["id"]] = {"secretos": secretos,
                              "nombres_tapados": sum(esta_tapado(n) for n in nombres_de_tabla(tabla)),
                              "nombres": len(tabla["filas"])}
    de_mas = sorted({w for _, w, t in palabras if t and _sin_puntuacion(w) not in permitidas})
    return {"estado": informe.status, "casos": casos, "tapado_de_mas": de_mas}


def _medir_texto(version: str, formato: str, pipeline, disabled) -> dict:
    from app.services.formatos import procesar

    entrada = CORPUS / FICHEROS[version]
    salida = SALIDAS / FICHEROS[version]
    informe = procesar(formato, "anonymize", entrada, salida, f"cred_{version}", pipeline, "strict",
                       disabled)
    if formato == "docx":
        from app.services.office.paquete import texto_de_todas_las_partes

        texto = texto_de_todas_las_partes(salida)
    elif formato == "xlsx":
        import openpyxl

        texto = "\n".join(str(c.value) for h in openpyxl.load_workbook(salida) for f in h.iter_rows()
                          for c in f if c.value is not None)
    else:
        texto = salida.read_text(encoding="utf-8")
    plano = " ".join(texto.split())
    con_casos = formato in ("docx", "txt")
    casos = {}
    if con_casos:
        for caso in CASOS:
            casos[caso["id"]] = {
                "secretos": [{**s, "tapado": s["texto"].casefold() not in texto.casefold()}
                             for s in caso["secretos"]],
                "de_mas": [q for q in caso["quedan"] if " ".join(q.split()) not in plano],
            }
    for tabla in TABLAS:
        if formato == "csv" and tabla["id"] != "TES":
            cabecera = []          # el CSV lleva las dos tablas bajo la cabecera de la primera
        else:
            cabecera = tabla["cabecera"]
        casos[tabla["id"]] = {
            "secretos": [{**s, "tapado": s["texto"] not in texto} for s in secretos_de_tabla(tabla)],
            "de_mas": [c for c in cabecera if c not in texto],
            "nombres_tapados": sum(n not in texto for n in nombres_de_tabla(tabla)),
            "nombres": len(tabla["filas"]),
        }
    return {"estado": informe.status, "casos": casos}


def _resumen(r: dict) -> dict:
    secretos = [s for c in r["casos"].values() for s in c["secretos"]]
    return {
        "secretos": len(secretos),
        "tapados": sum(s["tapado"] for s in secretos),
        "fugas": [s["texto"] for s in secretos if not s["tapado"]],
        "de_mas": r.get("tapado_de_mas") or [q for c in r["casos"].values() for q in c.get("de_mas", [])],
    }


def medir(con_escaneado: bool = True) -> dict:
    from app.services.pdf.pipeline import PdfAnonymizationPipeline
    from app.services.pii.entity_catalog import default_disabled_ids

    if not (CORPUS / "etiquetas.json").exists():
        from evaluation.corpus_credenciales import fabricar

        fabricar()
    SALIDAS.mkdir(parents=True, exist_ok=True)
    disabled = default_disabled_ids()
    unico = PdfAnonymizationPipeline()

    def pipeline():
        return unico

    resultado = {}
    resultado["digital"] = _medir_pdf("digital", pipeline, disabled)
    if con_escaneado:
        resultado["escaneado"] = _medir_pdf("escaneado", pipeline, disabled)
    resultado["word"] = _medir_texto("word", "docx", pipeline, disabled)
    resultado["texto"] = _medir_texto("texto", "txt", pipeline, disabled)
    resultado["excel"] = _medir_texto("excel", "xlsx", pipeline, disabled)
    resultado["csv"] = _medir_texto("csv", "csv", pipeline, disabled)
    total = {formato: _resumen(r) for formato, r in resultado.items()}
    RESULTADOS.write_text(json.dumps({"total": total, "formatos": resultado}, ensure_ascii=False, indent=1),
                          encoding="utf-8")

    formatos = list(resultado)
    print(f"{'caso':5s} " + " ".join(f"{f:>10s}" for f in formatos))
    ids = [c["id"] for c in CASOS] + [t["id"] for t in TABLAS]
    for id_ in ids:
        celdas = []
        for f in formatos:
            c = resultado[f]["casos"].get(id_)
            if c is None:
                celdas.append(f"{'-':>10s}")
                continue
            n = len(c["secretos"])
            t = sum(s["tapado"] for s in c["secretos"])
            marca = "" if t == n and not c.get("de_mas") else " !"
            celdas.append(f"{(f'{t}/{n}' if n else 'trampa') + marca:>10s}")
        print(f"{id_:5s} " + " ".join(celdas))
    print()
    for f, t in total.items():
        print(f"{f:10s} tapados {t['tapados']}/{t['secretos']}  fugas {len(t['fugas'])}  de mas {len(t['de_mas'])}")
        if t["fugas"]:
            print(f"           FUGAS: {t['fugas']}")
        if t["de_mas"]:
            print(f"           DE MAS: {t['de_mas']}")
    return resultado


if __name__ == "__main__":
    medir(con_escaneado="--sin-escaneado" not in sys.argv)
