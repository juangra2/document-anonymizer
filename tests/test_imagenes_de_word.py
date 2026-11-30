"""Imagenes de un Word: un logo pequeno no se tapa, y el aviso habla de imagenes, no de paginas.

Al seudonimizar el acta de un pleno salio "pagina 1 tachada entera porque no se
pudo leer", y no era verdad: era el emblema de la cabecera (240x240, 1,1 cm),
que el camino de las imagenes tapaba entero por ilegible (tinta sin texto).
  - En un PDF una imagen que cubre menos de `ocr_imagen_minima` de la pagina no
    se lee: es un logo.  En un Word, igual, por el tamaño con que se ve en el
    documento.  Se le quitan los metadatos, nada mas.
  - Un Word no tiene paginas: cada imagen pasaba por el camino escaneado como un
    PDF de una pagina y su aviso decia "pagina 1".  Ahora no hay aviso de pagina;
    el informe dice que imagen se tapo entera ("la de la cabecera", "la 2 del
    cuerpo") y por que.
"""
import io
from types import SimpleNamespace

import docx
from docx.shared import Cm
from PIL import Image, ImageDraw

from app.schemas.report import PageRedactedByContent, PageRedactedInFull
from app.services import notices
from app.services.office.docx import anonimizar_docx
from app.services.pii.analyzer import PiiAnalyzer


def _png(tamano: int, color: str) -> bytes:
    img = Image.new("RGB", (tamano, tamano), "white")
    ImageDraw.Draw(img).ellipse([10, 10, tamano - 10, tamano - 10], fill=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _word(ruta) -> None:
    d = docx.Document()
    d.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(_png(240, "darkred")), width=Cm(1.1))
    d.add_paragraph("Acta de la sesión ordinaria del Pleno.")
    d.add_picture(io.BytesIO(_png(600, "navy")), width=Cm(12))
    d.add_paragraph("Documentación aportada:")
    d.add_picture(io.BytesIO(_png(500, "black")), width=Cm(8))
    d.save(ruta)


def test_un_logo_pequeno_no_pasa_por_el_camino_de_las_imagenes(tmp_path):
    entrada, salida = tmp_path / "acta.docx", tmp_path / "s.docx"
    _word(entrada)
    tamanos = []

    def procesar(e, s, formato):
        tamanos.append(Image.open(e).size)
        s.write_bytes(e.read_bytes())
        return SimpleNamespace()

    anonimizar_docx(entrada, salida, PiiAnalyzer(), procesar, "t")
    assert sorted(tamanos) == [(500, 500), (600, 600)]


def test_una_imagen_tapada_entera_no_avisa_de_una_pagina_y_el_informe_dice_cual(tmp_path):
    entrada, salida = tmp_path / "acta.docx", tmp_path / "s.docx"
    _word(entrada)

    def procesar(e, s, formato):
        s.write_bytes(e.read_bytes())
        if Image.open(e).size == (500, 500):            # la segunda imagen del cuerpo
            notices.page_redacted_in_full(0, notices.OCR_UNREADABLE)
            return SimpleNamespace(pages_redacted_in_full=[PageRedactedInFull(page=1, reason="ocr_unreadable")],
                                   pages_redacted_by_content=[])
        return SimpleNamespace(pages_redacted_in_full=[],
                               pages_redacted_by_content=[PageRedactedByContent(page=1, reason="dni_scan")])

    avisos = []
    with notices.track(avisos.append):
        informe = anonimizar_docx(entrada, salida, PiiAnalyzer(), procesar, "t")
    assert avisos == []
    assert [(i.part, i.index, i.reason) for i in informe.images_redacted_in_full] == [
        ("body", 1, "dni_scan"), ("body", 2, "ocr_unreadable")]


def test_como_se_nombra_cada_imagen_en_el_informe():
    from app.services.informe_pdf import imagen_de_word

    assert imagen_de_word("header", 1) == "La imagen de la cabecera"
    assert imagen_de_word("header", 2) == "La imagen 2 de la cabecera"
    assert imagen_de_word("body", 1) == "La imagen 1 del cuerpo"
    assert imagen_de_word("footer", 1) == "La imagen del pie de página"
