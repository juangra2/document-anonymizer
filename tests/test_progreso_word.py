"""Un Word avisa de su avance: "parte N de M", con imagenes y bloques de texto.

Un PDF avisa de cada pagina y la pantalla dice "pagina 34 de 118".  Un Word no
avisaba de nada: con un acta de varias paginas y cuatro imagenes (cada una pasa
por el OCR, unos veinte segundos) la pantalla se quedaba en "abriendo el
documento" hasta el final.  Un Word no tiene paginas, asi que avanza por partes:
cada imagen que se lee, cada bloque de texto que se analiza y la comprobacion
final.  La unidad viaja con el avance para que la pantalla no diga "pagina".
"""
import io
from types import SimpleNamespace

import docx
from docx.shared import Cm
from PIL import Image

from app.services import progress
from app.services.office.docx import anonimizar_docx
from app.services.pii.analyzer import PiiAnalyzer


def _png(gris: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), (gris, gris, gris)).save(buf, format="PNG")
    return buf.getvalue()


def test_un_word_avanza_por_partes_hasta_el_final(tmp_path):
    d = docx.Document()
    for i in range(3):
        d.add_paragraph(f"Punto {i + 1} del orden del día: aprobación del acta anterior. " * 20)
        d.add_picture(io.BytesIO(_png(80 + 40 * i)), width=Cm(10))
    entrada, salida = tmp_path / "acta.docx", tmp_path / "s.docx"
    d.save(entrada)
    vistos = []

    def procesar(e, s, formato):
        s.write_bytes(e.read_bytes())
        return SimpleNamespace()

    with progress.track(lambda hechas, total: vistos.append((hechas, total, progress.unidad()))):
        anonimizar_docx(entrada, salida, PiiAnalyzer(), procesar, "t")
    total = vistos[0][1]
    assert total >= 3 + 1 + 1                         # tres imagenes, el texto y la comprobacion
    assert {u for _, _, u in vistos} == {"parts"}
    hechas = [h for h, _, _ in vistos]
    assert hechas == sorted(hechas) and hechas[0] == 0 and hechas[-1] == total - 1


def test_fuera_de_un_word_la_unidad_son_paginas():
    with progress.track(lambda hechas, total: None):
        progress.claim(3)
        assert progress.unidad() == "pages"
