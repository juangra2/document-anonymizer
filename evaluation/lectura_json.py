"""Medicion del corpus de JSON (corpus_json.py): que se elimina, que queda, que
se sustituye de mas, y que la salida es el mismo JSON.

Para cada fichero se pasa el servicio de verdad (formatos.procesar, con las
casillas del catalogo menos las que desmarque su etiqueta) y se mira la salida:
  - FORMA: JSON valido (cada linea en JSON Lines), misma estructura (mismas
    claves en numero y orden, mismas listas), misma codificacion y BOM, mismos
    saltos de linea;
  - cada dato es ELIMINADO si no esta en ninguna cadena, clave o numero de la
    salida, o FUGA si sigue;
  - cada ruta etiquetada: si es de un tipo, todos sus valores llevan el
    marcador del tipo (CLAVE BIEN); si no, no cambian;
  - cada texto legitimo es CONSERVADO si sigue tal cual, o SUSTITUIDO DE MAS;
  - un fichero sin datos tiene que salir IDENTICO, byte a byte;
  - "solo quitar metadatos" lo devuelve identico;
  - los que se marcan para seudonimizar: con etiquetas y sin datos, y la vuelta
    con la tabla devuelve el fichero byte a byte (VUELTA EXACTA);
  - los que no son JSON validos se rechazan con su codigo.

Uso: python -m evaluation.lectura_json [--solo NOMBRE]
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

CORPUS = Path("evaluation/json/corpus")
SALIDAS = Path("evaluation/json/salidas")
RESULTADOS = Path("evaluation/json/resultados.json")


def _saltos(texto: str) -> tuple[int, int]:
    return texto.count("\r\n"), texto.replace("\r\n", "").count("\n")


def _por_ruta(escalares) -> dict[str, list]:
    from app.services.texto.datos_json import _patron, _rotulo

    salida: dict[str, list] = {}
    for e in escalares:
        if e.clase != "clave":
            salida.setdefault(_rotulo(_patron(e.ruta)), []).append(e.valor)
    return salida


def medir(solo: str | None = None) -> dict:
    from app.core.errors import error_code_for
    from app.services.formatos import comprobar, procesar, reconocer
    from app.services.office.docx import marcador
    from app.services.pdf.pipeline import PdfAnonymizationPipeline
    from app.services.pii.entity_catalog import default_disabled_ids
    from app.services.seudonimo.etiquetas import Asignador
    from app.services.seudonimo.reconstruir import reconstruir_fichero
    from app.services.texto.codificacion import leer
    from app.services.texto.datos_json import anonimizar_json, leer_json, misma_estructura
    from app.services.texto.texto import solo_metadatos_texto

    _pipeline = PdfAnonymizationPipeline()
    pipeline = lambda: _pipeline                                    # noqa: E731
    etiquetas = json.loads((CORPUS / "etiquetas.json").read_text(encoding="utf-8"))
    SALIDAS.mkdir(parents=True, exist_ok=True)
    total: Counter = Counter()
    documentos = []
    for e in etiquetas:
        if solo and e["nombre"] != solo:
            continue
        entrada, salida = CORPUS / e["fichero"], SALIDAS / e["fichero"]
        formato = reconocer(entrada, e["fichero"])
        total["ficheros"] += 1
        if e.get("rechazo"):
            try:
                comprobar(entrada, formato)
                codigo = None
            except Exception as error:                              # noqa: BLE001
                codigo = error_code_for(error)
            bien = codigo == e["rechazo"]
            total["rechazos"] += 1
            total["rechazos_bien"] += bien
            documentos.append({"nombre": e["nombre"], "rechazo": codigo})
            print(f"{'OK ' if bien else '!! '}{e['nombre']:<28} rechazado con {codigo} (esperado {e['rechazo']})")
            continue
        comprobar(entrada, formato)
        lineas = formato == "jsonl"
        desactivados = frozenset(default_disabled_ids() | set(e.get("desmarcados", [])))
        informe = procesar(formato, "anonymize", entrada, salida, e["nombre"], pipeline, "strict", desactivados)
        original, nuevo = entrada.read_bytes(), salida.read_bytes()
        le, ls = leer(original), leer(nuevo)
        r = {"nombre": e["nombre"], "estado": informe.status}

        forma = []
        try:
            def registros(t):
                return [json.loads(l) for l in t.split("\n") if l.strip()] if lineas else [json.loads(t)]
            if not all(misma_estructura(a, b) for a, b in zip(registros(le.texto), registros(ls.texto))):
                forma.append("estructura")
        except ValueError:
            forma.append("JSON no valido")
        if (ls.codificacion, ls.bom) != (le.codificacion, le.bom):
            forma.append(f"codificacion {le.codificacion}->{ls.codificacion}")
        if _saltos(ls.texto) != _saltos(le.texto):
            forma.append("saltos")
        r["forma"] = forma

        esc_e, esc_s = leer_json(le.texto, lineas), leer_json(ls.texto, lineas)
        valores_s = [x.valor for x in esc_s if x.clase != "literal"]
        plano = "\n".join(valores_s).casefold()
        r["fugas"] = [d["text"] for d in e["datos"] if d["text"].casefold() in plano]
        r["de_mas"] = [t for t in e["legitimos"] if t not in valores_s and not any(t in v for v in valores_s)]

        mal = []
        rutas_e, rutas_s = _por_ruta(esc_e), _por_ruta(esc_s)
        for ruta, tipo in e["claves"].items():
            antes, despues = rutas_e.get(ruta, []), rutas_s.get(ruta, [])
            if not antes:
                mal.append(f"{ruta}: no esta en el fichero")
            elif tipo is None:
                if antes != despues:
                    mal.append(f"{ruta}: cambiada sin ser personal")
            elif any(v != marcador(tipo) for v in despues):
                mal.append(f"{ruta}: no todas llevan {marcador(tipo)}")
        r["claves_mal"] = mal
        if e["sin_datos"]:
            r["identico"] = nuevo == original

        # Solo quitar metadatos: sale igual.
        meta = SALIDAS / f"meta_{e['fichero']}"
        solo_metadatos_texto(entrada, meta, e["nombre"], formato)
        r["metadatos_identico"] = meta.read_bytes() == original

        # Seudonimizar y volver.
        if e.get("seudonimizar"):
            asignador = Asignador()
            seudo = SALIDAS / f"seudo_{e['fichero']}"
            anonimizar_json(entrada, seudo, _pipeline._analyzer.with_disabled_types(desactivados), e["nombre"],
                            "strict", formato, asignador)
            datos_seudo = seudo.read_bytes()
            texto_seudo = leer(datos_seudo).texto.casefold()
            r["seudo_fugas"] = [d["text"] for d in e["datos"] if d["text"].casefold() in texto_seudo]
            tabla = asignador.tabla(formato, datos_seudo)
            vuelta = reconstruir_fichero(datos_seudo, formato, tabla)
            r["vuelta_exacta"] = vuelta.exacta and vuelta.datos == original
            r["etiquetas"] = len(asignador.etiquetas)
            total["seudonimizados"] += 1
            total["vuelta_exacta"] += r["vuelta_exacta"]
            total["seudo_fugas"] += len(r["seudo_fugas"])
        documentos.append(r)

        total["datos"] += len(e["datos"])
        total["fugas"] += len(r["fugas"])
        total["legitimos"] += len(e["legitimos"])
        total["de_mas"] += len(r["de_mas"])
        total["forma_mal"] += bool(forma)
        total["claves"] += len(e["claves"])
        total["claves_bien"] += len(e["claves"]) - len(mal)
        total["sin_datos_cambiados"] += e["sin_datos"] and not r["identico"]
        total["metadatos_cambiados"] += not r["metadatos_identico"]
        total["revision_manual"] += informe.status == "manual_review_required"
        bien = not (r["fugas"] or r["de_mas"] or forma or mal or (e["sin_datos"] and not r["identico"])
                    or not r["metadatos_identico"] or r.get("seudo_fugas") or r.get("vuelta_exacta") is False)
        print(f"{'OK ' if bien else '!! '}{e['nombre']:<28} {formato:<5}"
              f" datos {len(e['datos']) - len(r['fugas'])}/{len(e['datos'])}  de mas {len(r['de_mas'])}"
              f"  claves {len(e['claves']) - len(mal)}/{len(e['claves'])}  forma {'OK' if not forma else forma}"
              f"{'  identico ' + str(r['identico']) if 'identico' in r else ''}"
              f"{'  vuelta ' + ('exacta' if r['vuelta_exacta'] else 'MAL') if 'vuelta_exacta' in r else ''}"
              f"  [{informe.status}]")
        for x in r["fugas"]:
            print(f"     FUGA: {x}")
        for x in r.get("seudo_fugas", []):
            print(f"     FUGA AL SEUDONIMIZAR: {x}")
        for x in r["de_mas"]:
            print(f"     SUSTITUIDO DE MAS: {x!r}")
        for x in mal:
            print(f"     CLAVE: {x}")
    resultado = {"total": dict(total), "documentos": documentos}
    RESULTADOS.parent.mkdir(parents=True, exist_ok=True)
    RESULTADOS.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\nTOTAL", dict(total))
    return resultado


if __name__ == "__main__":
    medir(sys.argv[sys.argv.index("--solo") + 1] if "--solo" in sys.argv else None)
