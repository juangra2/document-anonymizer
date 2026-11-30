"""Imagenes pegadas en una pagina con texto: se leen recortadas y se tachan en su sitio.

Mandar la pagina entera al OCR, o no mirar sus imagenes, falla en los dos
sentidos: una copia pequena o girada no se lee, y una a tamano real hace tapar
la pagina entera con el oficio que la acompana.

Por eso cada imagen que cubre al menos `ocr_imagen_minima` se lee sola, con sus
propios pixeles (sin el texto digital que pueda ir encima) y probando los giros
como el camino escaneado.  Si su texto es el de una copia de identidad, se tapa
la imagen entera.  Si lleva otro texto, pasa por el MISMO camino que una imagen
dentro de un Word (`procesador_de_imagenes`: MinerU, barras ajustadas palabra a
palabra y a la tinta, red de seguridad) y sus pixeles se sustituyen en la
pagina por los ya tachados: antes se tachaba con la lectura por lineas de
EasyOCR y barras estimadas por la anchura de los caracteres, y asomaban trozos
de los datos.  Una imagen sin texto no se toca.  El texto de la pagina sigue
siendo seleccionable.

Sin `procesar` (las pruebas que fijan la lectura), lo de antes: solo los datos
que se leen, y una segunda lectura del recorte tachado que lo tapa entero si aun
se lee un dato fiable, salvo que parezca una firma.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import fitz
from PIL import Image, ImageDraw

from app.core.config import settings
from app.services.ocr.models import OcrPage
from app.services.pii.models import PiiEntity

# Lector: imagen PIL -> OcrPage con cajas en pixeles de esa imagen.
Lector = Callable[[Image.Image], OcrPage]


# Camino de las imagenes: imagen PIL -> (PNG ya tachado, datos que llevaba, si
# era una copia de identidad).
Procesador = Callable[[Image.Image], "tuple[bytes, list[PiiEntity], bool]"]


@dataclass
class ImagenRevisada:
    bbox: fitz.Rect                         # en la pagina
    xref: int = 0
    reemplazo: bytes | None = None          # la imagen ya tachada (PNG), para sustituirla
    copia: bool = False                     # copia de identidad: se tapa entera
    entera: bool = False                    # se tapa entera (copia o red)
    rects: list[fitz.Rect] = field(default_factory=list)   # en la pagina
    entidades: list[PiiEntity] = field(default_factory=list)
    giro: int = 0


def lector_por_defecto() -> Lector:
    """EasyOCR de palabras, el motor rapido (ver ocr/factory)."""
    from app.services.ocr.factory import get_word_ocr_engine
    from app.services.storage.temp_storage import scratch_dir

    motor = get_word_ocr_engine(None)

    def leer(imagen: Image.Image) -> OcrPage:
        with scratch_dir(prefix="imagen_pegada_") as tmp:
            ruta = Path(tmp) / "recorte.png"
            imagen.save(ruta)
            return motor.analyze_image(image_path=ruta, page_index=0)

    return leer


def procesador_de_imagenes(analyzer, mode: str = "strict") -> Procesador:
    """La imagen por el camino de las imagenes sueltas, el mismo que sigue una
    imagen dentro de un Word (image/imagen.anonimizar_imagen + camino escaneado)."""
    from app.services.image.imagen import anonimizar_imagen
    from app.services.pdf.full_redaction import DNI_SCAN
    from app.services.pdf.scanned_redactor import redact_pdf_scanned
    from app.services.storage.temp_storage import scratch_dir

    def procesar(imagen: Image.Image) -> tuple[bytes, list[PiiEntity], bool]:
        with scratch_dir(prefix="imagen_pegada_") as tmp:
            entrada, salida = Path(tmp) / "pegada.png", Path(tmp) / "tapada.png"
            imagen.save(entrada)
            informe = anonimizar_imagen(entrada, salida, "png", lambda pe, ps: redact_pdf_scanned(
                pe, ps, "imagen_pegada", analyzer, mode, collect_entities=True))
            tapada = salida.read_bytes()
        datos = [PiiEntity(d.type, 0, 0, d.score, source="imagen_pegada", text=d.text)
                 for d in informe.detected_entities]
        copia = any(p.reason == DNI_SCAN for p in informe.pages_redacted_by_content)
        return tapada, datos, copia

    return procesar


def imagenes_de_la_pagina(page: fitz.Page) -> list[dict]:
    """Imagenes que cubren al menos `ocr_imagen_minima` de la pagina."""
    area = page.rect.width * page.rect.height
    if area <= 0:
        return []
    out = []
    for info in page.get_image_info(xrefs=True):
        if not info.get("xref"):
            continue
        visible = fitz.Rect(info["bbox"]) & page.rect
        if visible.is_empty or visible.get_area() / area < settings.ocr_imagen_minima:
            continue
        out.append(info)
    return out


def _pixeles(doc: fitz.Document, xref: int) -> Image.Image:
    pix = fitz.Pixmap(doc, xref)
    if pix.alpha or pix.colorspace is None or pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _deshacer_giro(r: fitz.Rect, giro: int, ancho: int, alto: int) -> fitz.Rect:
    """Rect en la imagen girada `giro` grados (PIL, antihorario, expand) -> imagen original."""
    def punto(u, v):
        if giro == 90:
            return ancho - v, u
        if giro == 180:
            return ancho - u, alto - v
        if giro == 270:
            return v, alto - u
        return u, v
    a, b = punto(r.x0, r.y0), punto(r.x1, r.y1)
    return fitz.Rect(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def _a_pagina(r: fitz.Rect, ancho: int, alto: int, transform) -> fitz.Rect:
    m = fitz.Matrix(transform)
    esquinas = [fitz.Point(x / ancho, y / alto) * m for x in (r.x0, r.x1) for y in (r.y0, r.y1)]
    return fitz.Rect(min(p.x for p in esquinas), min(p.y for p in esquinas),
                     max(p.x for p in esquinas), max(p.y for p in esquinas))


def _datos(ocr: OcrPage, analyzer, mode: str) -> list[tuple[PiiEntity, list[fitz.Rect]]]:
    """Entidades del texto leido, con sus cajas en pixeles de la imagen leida."""
    from app.services.layout.models import PageZone, ZoneType
    from app.services.layout.segmenters import _build_ocr_zone_text_and_tokens
    from app.services.pdf.redaction_plan import RedactionPlan
    from app.services.pdf.scanned_redactor import _entity_rects_from_zone

    if not ocr.tokens:
        return []
    texto, tokens = _build_ocr_zone_text_and_tokens(ocr.tokens)
    zona = PageZone(zone_type=ZoneType.BODY, rect=fitz.Rect(0, 0, ocr.width, ocr.height),
                    text=texto, tokens=tokens, source="ocr")
    plan = RedactionPlan(disabled_types=frozenset(analyzer.disabled_types))
    out = []
    for e in analyzer.analyze(texto, mode=mode, context_text=texto):
        if not plan.admits(e.entity_type):
            continue
        rects = _entity_rects_from_zone(e, zona)
        if rects:
            out.append((PiiEntity(e.entity_type, e.start, e.end, e.score, source="imagen_pegada",
                                  text=texto[e.start:e.end]), rects))
    return out


def revisar_imagenes(page: fitz.Page, analyzer, mode: str = "strict",
                     leer: Lector | None = None,
                     procesar: Procesador | None = None) -> list[ImagenRevisada]:
    """Lee cada imagen pegada de la pagina y decide que tachar en ella."""
    from app.services.ocr.orientation import resolve_orientation
    from app.services.pdf.full_redaction import DNI_SCAN, classify_page
    from app.services.pdf.scanned_redactor import TIPOS_FIABLES_RED
    from app.services.vision.scanned_marks import parece_firma

    infos = imagenes_de_la_pagina(page)
    if not infos:
        return []
    leer = leer or lector_por_defecto()
    revisadas = []
    for info in infos:
        try:
            original = _pixeles(page.parent, info["xref"])
        except Exception:
            continue
        completa = original
        # Tope de pixeles, como en el camino escaneado.
        escala = 1.0
        tope = settings.ocr_max_megapixels * 1e6
        if tope > 0 and original.width * original.height > tope:
            escala = (tope / (original.width * original.height)) ** 0.5
            original = original.resize((max(1, int(original.width * escala)),
                                        max(1, int(original.height * escala))))
        ancho, alto = original.size
        bbox = fitz.Rect(info["bbox"])
        orient = resolve_orientation(original, leer)
        leida = original.rotate(orient.angle, expand=True) if orient.angle else original
        ocr = orient.ocr_page
        r = ImagenRevisada(bbox=bbox, xref=info["xref"], giro=orient.angle)

        def a_pagina(rect_leido: fitz.Rect) -> fitz.Rect:
            return _a_pagina(_deshacer_giro(rect_leido, orient.angle, ancho, alto),
                             ancho, alto, info["transform"])

        if classify_page(ocr.text) == DNI_SCAN:
            r.copia = r.entera = True
            r.rects = [bbox]
            # Se tapa entera, pero el informe dice que datos llevaba: sin esto
            # solo constaria "una copia", y ni el evaluador ni quien lea el
            # informe verian el nombre ni el DNI que se han tapado.
            leidos = [e for e, _ in _datos(ocr, analyzer, mode)]
            r.entidades = leidos or [PiiEntity("ES_DNI", 0, 0, 0.99, source="imagen_pegada_copia")]
            revisadas.append(r)
            continue

        if procesar is not None:
            # Con texto, como dentro de un Word; sin texto, no se toca.
            if ocr.tokens:
                r.reemplazo, r.entidades, r.copia = procesar(completa)
                r.entera = r.copia
                revisadas.append(r)
            continue

        datos = _datos(ocr, analyzer, mode)
        if not datos:
            if ocr.tokens:
                revisadas.append(r)
            continue
        r.entidades = [e for e, _ in datos]
        # Segunda lectura del recorte ya tachado (la red de seguridad, en pequeno).
        tachada = leida.copy()
        dibujo = ImageDraw.Draw(tachada)
        for _, rects in datos:
            for x in rects:
                dibujo.rectangle([int(x.x0) - 2, int(x.y0) - 2, int(x.x1) + 2, int(x.y1) + 2], fill="black")
        residuos = _datos(leer(tachada), analyzer, mode)
        fiable = any(e.entity_type in TIPOS_FIABLES_RED for e, _ in residuos)
        if residuos and (fiable or len(residuos) >= 2) and not parece_firma(
                leida, fitz.Rect(0, 0, *leida.size)):
            r.entera = True
            r.rects = [bbox]
        else:
            r.rects = [a_pagina(x) for _, rects in datos + residuos for x in rects]
        revisadas.append(r)
    return revisadas
