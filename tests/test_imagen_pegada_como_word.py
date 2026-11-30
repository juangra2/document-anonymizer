"""Una imagen pegada en una pagina de PDF se trata como la misma imagen dentro de un Word.

El acta de un pleno llevaba un escrito escaneado pegado en una pagina con texto.
En el Word la imagen pasaba por el camino de las imagenes (MinerU, barras
ajustadas palabra a palabra y a la tinta, red de seguridad) y salia bien.  En el
PDF se leia con EasyOCR por lineas y cada barra se estimaba por la anchura de los
caracteres de la linea: asomaban el principio del DNI y la primera cifra del
telefono, y lo que EasyOCR leia mal ("CI" por "C/", un espacio en el correo, una
letra de la referencia catastral como cifra) no se tapaba.

Ahora una imagen pegada con texto que no es una copia de identidad pasa por el
mismo camino que en un Word y se sustituyen sus pixeles en la pagina.  La copia
de identidad se sigue tapando entera, y una imagen sin texto no se toca.
"""
import io
from pathlib import Path

import fitz
import numpy as np
import pytest
from PIL import Image

from app.services.ocr.models import OcrPage, OcrToken
from app.services.pdf import imagenes_pegadas
from app.services.pii.analyzer import PiiAnalyzer
from app.services.pii.models import PiiEntity

LINEAS = ["ESCRITO DE ALEGACIONES", "", "Dña. Lucía Martí Soler, con DNI 48291735K, con",
          "domicilio en C/ Sant Jaume, 14, 3ª, 46130 Massamagrell (València),",
          "teléfono 623 418 097 y correo lucia.marti@example.com, como vecina afectada,",
          "EXPONE: que la modificación del PGOU afecta a la parcela con referencia",
          "catastral 4917305YJ2741N0001RX de su propiedad, y SOLICITA que se tenga",
          "por presentada esta alegación.", "", "Massamagrell, a 4 de noviembre de 2026"]
DATOS = ["48291735K", "623 418 097", "lucia.marti@example.com", "4917305YJ2741N0001RX", "Lucía Martí Soler"]


def _alegacion_png() -> bytes:
    d = fitz.open()
    p = d.new_page(width=560, height=330)
    for i, linea in enumerate(LINEAS):
        p.insert_text((30, 40 + i * 26), linea, fontsize=11, fontname="tiro")
    return p.get_pixmap(dpi=150, alpha=False).tobytes("png")


def _pdf_con_alegacion(ruta: Path) -> fitz.Rect:
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 72), "ACTA DEL PLENO. Punto 4. Alegaciones presentadas:", fontsize=11)
    p.insert_text((72, 90), "Se incorpora al expediente el escrito siguiente.", fontsize=11)
    caja = fitz.Rect(72, 110, 447, 331)
    p.insert_image(caja, stream=_alegacion_png())
    d.save(ruta)
    return caja


def _lector_de_texto(imagen):
    return OcrPage(0, imagen.width, imagen.height,
                   [OcrToken("ESCRITO DE ALEGACIONES", 0.9, fitz.Rect(10, 10, 300, 30)),
                    OcrToken("Lucía Martí Soler, con DNI 48291735K", 0.9, fitz.Rect(10, 40, 500, 60))])


def test_una_imagen_pegada_con_texto_pasa_por_el_camino_de_las_imagenes(tmp_path):
    ruta = tmp_path / "acta.pdf"
    _pdf_con_alegacion(ruta)
    page = fitz.open(ruta)[0]
    vistas = []

    def procesar(imagen):
        vistas.append(imagen.size)
        negra = Image.new("RGB", imagen.size, "black")
        buf = io.BytesIO()
        negra.save(buf, format="PNG")
        return buf.getvalue(), [PiiEntity("ES_DNI", 0, 0, 0.9, text="48291735K")], False

    revisada, = imagenes_pegadas.revisar_imagenes(page, PiiAnalyzer(), leer=_lector_de_texto,
                                                  procesar=procesar)
    info = page.get_image_info(xrefs=True)[0]
    assert vistas == [(info["width"], info["height"])]       # la imagen entera, a su tamaño
    assert revisada.reemplazo and revisada.xref == info["xref"]
    assert revisada.rects == [] and [e.text for e in revisada.entidades] == ["48291735K"]


def test_una_imagen_sin_texto_no_pasa_por_el_camino_de_las_imagenes(tmp_path):
    ruta = tmp_path / "acta.pdf"
    _pdf_con_alegacion(ruta)
    page = fitz.open(ruta)[0]

    def procesar(imagen):
        raise AssertionError("una imagen sin texto no se procesa")

    assert imagenes_pegadas.revisar_imagenes(page, PiiAnalyzer(), leer=lambda i: OcrPage(0, 1, 1, []),
                                             procesar=procesar) == []


@pytest.fixture(scope="module")
def pipeline():
    from app.services.pdf.pipeline import PdfAnonymizationPipeline

    return PdfAnonymizationPipeline()


def test_la_alegacion_pegada_sale_sin_datos_y_con_el_resto_del_escrito(tmp_path, pipeline):
    from evaluation.lectura_salida import _aplanar, aparece, leer_documento

    entrada, salida = tmp_path / "acta.pdf", tmp_path / "salida.pdf"
    caja = _pdf_con_alegacion(entrada)
    informe = pipeline.process(entrada, salida, "t", "strict", True)
    leido = _aplanar(" ".join(linea.texto for linea in leer_documento(salida)))
    assert [d for d in DATOS if aparece(_aplanar(d), leido)] == []
    assert aparece(_aplanar("ESCRITO DE ALEGACIONES"), leido)        # no se tapa entera
    # Los datos de la imagen constan en el informe, y la imagen sigue en su sitio.
    assert {"ES_DNI", "PHONE_NUMBER", "CADASTRAL_REFERENCE"} <= {e.type for e in informe.detected_entities}
    pagina = fitz.open(salida)[0]
    bbox, = [fitz.Rect(i["bbox"]) for i in pagina.get_image_info()]
    assert abs(bbox.x0 - caja.x0) < 1 and abs(bbox.y0 - caja.y0) < 1 and abs(bbox.x1 - caja.x1) < 1
    negro = np.asarray(Image.open(io.BytesIO(pagina.get_pixmap(clip=caja).tobytes("png"))).convert("L")) < 40
    assert 0.02 < negro.mean() < 0.6
