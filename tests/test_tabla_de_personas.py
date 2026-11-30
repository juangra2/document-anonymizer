"""Tablas de personas: la celda bajo una cabecera de persona es un nombre, y un
DNI o NIE con letra de control valida se detecta siempre.

El acta de un pleno llevaba la tabla de beneficiarios de una convocatoria
(Beneficiario/a | DNI/NIE | Cuenta | Importe).  En el PDF cada fila llega como
una linea con las celdas separadas por espacios, y salian a la vista:
  - nombres que no estan en el padron ("Hamza El Idrissi"): las reglas de
    nombres juntaban el nombre con el NIE y el IBAN de la fila ("Ionela Popescu
    Y2654193F ES08"), y esa persona de cuatro palabras se perdia;
  - el NIE de esa fila: al resolver los solapes, la persona falsa se comia el
    NIE y el IBAN se comia a la persona;
  - el "Mª" de "Mª Desamparados Gil Peris", que no esta en el padron.
Datos inventados.
"""
from types import SimpleNamespace

import docx
import fitz
import pytest

from app.services.pii.analyzer import PiiAnalyzer
from app.services.pii.columnas import celdas_de_persona

CABECERA = "Beneficiario/a\tDNI/NIE\tCuenta (IBAN)\tImporte"
FILAS = [("Oluwaseun Adeyemi", "X4092716G", "ES93 0049 1876 1723 1004 5789", "1.200,00 €"),
         ("Mihaela Ionescu", "Y3418207F", "ES08 2038 9902 5760 0041 2257", "1.080,00 €"),
         ("Mª Desamparados Ferrer Gil", "41827360C", "ES03 0182 5621 9902 0159 3344", "1.440,00 €")]


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


def _de_tipo(analyzer, texto, tipo):
    return [texto[e.start:e.end] for e in analyzer.analyze(texto, mode="strict", context_text=texto)
            if e.entity_type == tipo]


# --- Analizador ------------------------------------------------------------------

def test_un_nie_valido_se_detecta_aunque_una_persona_lo_pise(analyzer):
    fila = "Mihaela Ionescu Y3418207F ES08 2038 9902 5760 0041 2257 1.080,00 €"
    assert _de_tipo(analyzer, fila, "ES_NIE") == ["Y3418207F"]
    assert all("Y3418207F" not in p for p in _de_tipo(analyzer, fila, "PERSON"))


def test_una_palabra_con_cifras_corta_un_nombre(analyzer):
    fila = "Carmen Lloret Sanchis X4092716G ES93 0049 1876 1723 1004 5789"
    assert _de_tipo(analyzer, fila, "PERSON") == ["Carmen Lloret Sanchis"]


def test_la_abreviatura_de_maria_va_con_el_nombre(analyzer):
    for texto in ("Mª Desamparados Ferrer Gil 41827360C", "Comparece M.ª Desamparados Ferrer Gil."):
        assert any(p.startswith("M") and "ª" in p for p in _de_tipo(analyzer, texto, "PERSON")), texto


# --- Columnas de persona en texto con tabuladores (Word, Markdown) ---------------

def _tabla() -> str:
    return "\n".join([CABECERA, *("\t".join(f) for f in FILAS), "Se aprueba por unanimidad."])


def test_las_celdas_bajo_una_cabecera_de_persona_son_nombres():
    texto = _tabla()
    assert [texto[a:b] for a, b in celdas_de_persona(texto)] == [f[0] for f in FILAS]


@pytest.mark.parametrize("cabecera", ["Nombre del curso\tHoras\tLugar", "Concepto\tImporte",
                                      "Asunto\tResponsable del servicio\tFecha"])
def test_una_cabecera_que_no_es_de_persona_no_marca_nada(cabecera):
    texto = cabecera + "\nTaller de cerámica\t20\tCentro cívico"
    assert celdas_de_persona(texto) == []


def test_una_celda_con_cifras_no_es_un_nombre():
    texto = "Nombre\tDNI\nAna Gil Mas\t27390514K\n46001 València\t63018472J"
    assert [texto[a:b] for a, b in celdas_de_persona(texto)] == ["Ana Gil Mas"]


def test_en_un_word_la_columna_de_beneficiarios_se_sustituye(tmp_path, analyzer):
    from app.services.office.docx import anonimizar_docx
    from app.services.office.paquete import texto_de_todas_las_partes

    d = docx.Document()
    d.add_paragraph("Se conceden las ayudas a las siguientes personas:")
    tabla = d.add_table(rows=1 + len(FILAS), cols=4)
    for celda, t in zip(tabla.rows[0].cells, CABECERA.split("\t")):
        celda.text = t
    for fila, valores in zip(tabla.rows[1:], FILAS):
        for celda, t in zip(fila.cells, valores):
            celda.text = t
    entrada, salida = tmp_path / "acta.docx", tmp_path / "s.docx"
    d.save(entrada)
    anonimizar_docx(entrada, salida, analyzer, lambda e, s, f: SimpleNamespace(), "t")
    texto = texto_de_todas_las_partes(salida)
    assert [v for f in FILAS for v in f[:2] if v in texto] == []
    assert "Mª" not in texto and "Beneficiario/a" in texto


# --- Columnas de persona en un PDF digital ---------------------------------------

def _pdf_con_tabla(ruta) -> None:
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((72, 80), "2. Resolución de la convocatoria de ayudas al alquiler.", fontsize=10)
    columnas = (72, 210, 300, 470)
    y = 110
    for x, t in zip(columnas, CABECERA.split("\t")):
        p.insert_text((x, y), t, fontsize=9)
    for nombre, nie, iban, importe in FILAS:
        y += 16
        if nombre.startswith("Mª"):
            p.insert_text((72, y), "Mª Desamparados Ferrer", fontsize=9)
            p.insert_text((72, y + 11), "Gil", fontsize=9)
        else:
            p.insert_text((72, y), nombre, fontsize=9)
        for x, t in zip(columnas[1:], (nie, iban, importe)):
            p.insert_text((x, y), t, fontsize=9)
    p.insert_text((72, y + 40), "Se deniega la solicitud de D. Iván Ortega Sanz por superar el límite.",
                  fontsize=10)
    doc.save(ruta)


def test_en_un_pdf_la_columna_de_beneficiarios_se_tacha(tmp_path, analyzer):
    from app.services.pdf.redactor import redact_pdf_digital

    entrada, salida = tmp_path / "acta.pdf", tmp_path / "s.pdf"
    _pdf_con_tabla(entrada)
    redact_pdf_digital(entrada, salida, "t", analyzer, "strict", True)
    texto = fitz.open(salida)[0].get_text()
    quedan = [v for v in ("Oluwaseun", "Adeyemi", "Mihaela", "Ionescu", "Mª", "Desamparados", "Gil",
                          "X4092716G", "Y3418207F", "41827360C") if v in texto]
    assert quedan == []
    assert "Beneficiario/a" in texto and "Importe" in texto and "Se deniega la solicitud" in texto


def test_un_formulario_vertical_no_es_una_tabla_de_personas():
    texto = "Nom / Nombre\tTeresa Navarro Gil\nDNI / NIF\t29.384.751-K\nAdreça / Dirección\tC/ Sant Vicent, 4"
    assert celdas_de_persona(texto) == []


def test_los_rotulos_con_dos_puntos_no_son_cabeceras_de_tabla():
    texto = "Nom i cognoms:\tJordi Alapont\tNombre y apellidos:\tJordi Alapont\nDNI/NIE:\t29184735K\tDNI/NIE:\t29184735K"
    assert celdas_de_persona(texto) == []
