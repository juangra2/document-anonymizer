"""Sobre-redaccion en el acta de un pleno: un cargo no es una persona, y el pie
del ayuntamiento no se tacha porque un vecino viva en el mismo municipio.

  - "Primer Teniente de Alcalde" salia como "Primer [PERSONA_2]": "Teniente" y
    "Alcalde" estan en el padron, y "Teniente" no contaba como vocabulario
    administrativo.  Los cargos (teniente, concejal, regidor, secretario...)
    son vocabulario, como "Alcalde".
  - En el pie del PDF ("Plaça de l'Ajuntament, 1 · 46999 Vilanova de l'Horta ·
    Tel. ...") el filtro institucional apartaba la direccion y el codigo
    postal, pero un vecino del mismo municipio tenia su domicilio en la pagina
    siguiente, y el barrido de todas las apariciones de su direccion tachaba
    "46999 Vilanova de l'Horta" tambien en el pie.  El barrido ya no tacha
    donde el filtro aparto un contacto institucional.
Datos inventados.
"""
import fitz
import pytest

from app.services.pii.analyzer import PiiAnalyzer


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


@pytest.mark.parametrize("texto", [
    "El Primer Teniente de Alcalde da cuenta del informe.",
    "Asisten: la Alcaldesa-Presidenta, el Segundo Teniente de Alcalde y la Concejala de Hacienda.",
    "El Tinent d'Alcalde de Urbanisme presenta la proposta.",
    "Actúa como Secretario General Accidental el funcionario designado.",
])
def test_un_cargo_no_es_una_persona(analyzer, texto):
    personas = [texto[e.start:e.end] for e in analyzer.analyze(texto, mode="strict", context_text=texto)
                if e.entity_type == "PERSON"]
    assert personas == []


def test_el_nombre_que_sigue_al_cargo_si_es_una_persona(analyzer):
    texto = "Primer Teniente de Alcalde, D. Vicent Peris Mora."
    personas = [texto[e.start:e.end] for e in analyzer.analyze(texto, mode="strict", context_text=texto)
                if e.entity_type == "PERSON"]
    assert personas == ["Vicent Peris Mora"]


_PIE = "Plaça de l'Ajuntament, 1 · 46999 Vilanova de l'Horta · Tel. 961 000 000 · Página {n}"


def _acta(ruta) -> None:
    doc = fitz.open()
    for n, cuerpo in enumerate([
        ["Orden del día:", "1. Ayudas al alquiler."],
        ["Se deniega la solicitud de D. Iván Ortega Sanz, domiciliado en",
         "Avda. de la Constitución, 112, pta. 9, 46999 Vilanova de l'Horta, por superar el límite."],
    ], start=1):
        p = doc.new_page()
        p.insert_text((72, 50), "AJUNTAMENT DE VILANOVA DE L'HORTA · Secretaria General   Expedient 2026/PLE-0042",
                      fontsize=9)
        # Como lo exporta Word: la cabecera y el pie, y despues el cuerpo.
        p.insert_text((72, 800), _PIE.format(n=n), fontsize=8)
        p.insert_text((72, 64), "ACTA DE LA SESIÓN ORDINARIA DEL PLENO MUNICIPAL", fontsize=9)
        for i, linea in enumerate(cuerpo):
            p.insert_text((72, 110 + 16 * i), linea, fontsize=10)
    doc.save(ruta)


def test_el_pie_del_ayuntamiento_no_se_tacha_por_el_domicilio_de_un_vecino(tmp_path, analyzer):
    from app.services.pdf.redactor import redact_pdf_digital

    entrada, salida = tmp_path / "acta.pdf", tmp_path / "s.pdf"
    _acta(entrada)
    redact_pdf_digital(entrada, salida, "t", analyzer, "strict", True)
    out = fitz.open(salida)
    for page in out:
        pie = page.get_text(clip=fitz.Rect(0, 780, page.rect.width, page.rect.height))
        assert "46999" in pie and "Vilanova de l" in pie and "961 000 000" in pie, pie
    cuerpo = out[1].get_text(clip=fitz.Rect(0, 90, out[1].rect.width, 200))
    assert "Constitución" not in cuerpo and "Iván Ortega" not in cuerpo


# El arreglo del pie dejo de tachar en el barrido todo lo que el filtro aparto
# por institucional, y un telefono del solicitante tras "ante Ajuntament de
# Sueca" (que el filtro toma por el del ayuntamiento) se quedo a la vista: antes
# lo tapaba el barrido, porque el mismo telefono estaba en los datos del
# solicitante.  El barrido respeta el contacto institucional solo para el codigo
# postal y los trozos de direccion (un vecino comparte municipio); un telefono,
# un correo o un DNI detectado como dato personal es el mismo dato en todas partes.

def _solicitud(ruta) -> None:
    doc = fitz.open()
    p = doc.new_page()
    for i, linea in enumerate(["Ajuntament de Sueca", "Oficina Municipal d'Atenció al Ciutadà",
                               "FORMULARIO DE SOLICITUD", "EXPONE"]):
        p.insert_text((72, 60 + 14 * i), linea, fontsize=10)
    cuerpo = [
        "D./Dña. Laura Pons Ribes, con Documento de identidad 63018472J, nacida el 12/03/1985 y con",
        "domicilio en C/ de la Mar, 14, 46410 Sueca, presenta la presente solicitud ante Ajuntament de",
        "Sueca. Correo electrónico: laura.pons@example.com. Teléfono: +34-655-201-847.",
        "DATOS DEL SOLICITANTE",
        "Nombre y apellidos:Laura Pons Ribes Documento de identidad:63018472J",
        "Domicilio:C/ de la Mar, 14, 46410 Sueca Código postal:46410 Municipio:Sueca Contacto",
        "tel.:+34-655-201-847 Dir. electrónica:laura.pons@example.com Pasaporte:PZ9327808",
    ]
    for i, linea in enumerate(cuerpo):
        p.insert_text((72, 140 + 14 * i), linea, fontsize=9)
    doc.save(ruta)


def test_el_telefono_del_solicitante_se_tapa_aunque_vaya_tras_el_ayuntamiento(tmp_path, analyzer):
    from app.services.pdf.redactor import redact_pdf_digital

    entrada, salida = tmp_path / "solicitud.pdf", tmp_path / "s.pdf"
    _solicitud(entrada)
    redact_pdf_digital(entrada, salida, "t", analyzer, "strict", True)
    texto = fitz.open(salida)[0].get_text()
    assert "655-201-847" not in texto and "laura.pons@example.com" not in texto
    assert "Ajuntament de Sueca" in texto
