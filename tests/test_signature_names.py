"""Textual signature-block PERSON attribution (Fdo. / Signat per / Firmado por)."""
import pytest
from app.services.pii.analyzer import PiiAnalyzer

analyzer = PiiAnalyzer()


def _persons(text):
    return [
        text[e.start:e.end]
        for e in analyzer.analyze(text, mode="strict", zone_type="body")
        if e.entity_type == "PERSON"
    ]


def test_fdo_prefix_name():
    assert "LOLA ROMERA MARTINEZ" in _persons("Fdo.: LOLA ROMERA MARTINEZ")


def test_signat_electronicament_per():
    out = _persons("Signat electrònicament per LUIS PRADOS DE LA GUARDIA, Arquitecte")
    assert "LUIS PRADOS DE LA GUARDIA" in out


def test_firmado_por():
    assert "Lara Maria Perez Bessone" in _persons(
        "Firmado electrónicamente por Lara Maria Perez Bessone"
    )


def test_role_title_not_person():
    assert _persons("Fdo.: El Secretario General") == []


def test_institution_not_person():
    assert _persons("Firmado por la Universitat Politècnica de Llevant") == []


def test_three_fdo_blocks_on_same_line():
    # Bloques de firma en columnas: tres "Fdo.: NOMBRE" en la misma línea de
    # texto extraído.  Cada nombre debe detectarse por separado y el valor no
    # debe absorber el "Fdo" del bloque siguiente (dejaba el nombre contiguo
    # sin redactar).
    text = "Fdo.: MARIA LOPEZ GARCIA   Fdo.: LUIS ORTENBACH ALONSO   Fdo.: ANA RUIZ SANZ"
    out = _persons(text)
    assert "MARIA LOPEZ GARCIA" in out
    assert "LUIS ORTENBACH ALONSO" in out
    assert "ANA RUIZ SANZ" in out
    assert not any("Fdo" in v for v in out), "el valor no puede contener 'Fdo'"


def test_two_consecutive_fdo_blocks():
    out = _persons("Fdo.: JUAN PEREZ RUIZ  Fdo.: LOLA ROMERA MARTINEZ")
    assert "JUAN PEREZ RUIZ" in out
    assert "LOLA ROMERA MARTINEZ" in out


def test_unknown_name_without_gazetteer_evidence_skipped():
    # No INE-known token → not emitted (precision guard).
    assert _persons("Fdo.: Zzqx Wnbk") == []


def test_varias_firmas_seguidas_en_una_fila():
    """Bloque de firmas de un acta: "Fdo.: Ana López Ferrer   Pedro Gil Marco
    Carmen Soler Pons".  El patron de firma se quedaba con cinco palabras y el
    padron con las tres ultimas: "Marco" quedaba a la vista entre los dos."""
    texto = "Fdo.: Ana López Ferrer   Pedro Gil Marco   Carmen Soler Pons"
    cubierto = set()
    for e in analyzer.analyze(texto, mode="strict", zone_type="body"):
        if e.entity_type == "PERSON":
            cubierto |= set(range(e.start, e.end))
    for nombre in ("Ana López Ferrer", "Pedro Gil Marco", "Carmen Soler Pons"):
        ini = texto.index(nombre)
        assert set(range(ini, ini + len(nombre))) <= cubierto, nombre


def test_el_cargo_detras_de_la_firma_no_entra_en_el_nombre():
    out = _persons("Fdo.: Juan Pérez García Alcalde del Ajuntament de Sueca")
    assert any("Juan Pérez García" in p for p in out)
    assert not any("Ajuntament" in p or "Alcalde" in p for p in out)


# Pie de un certificado: en el PDF la zona llega en una sola linea, con los
# saltos hechos espacios.  El municipio detras de "Ayuntamiento de" no es un
# apellido y el organismo corta el nombre.  (Datos inventados.)
_PIE_UNA_LINEA = ("Rosa Lerma Peris | 12345678Z AJUNT. ALBAIDA La Secretaria del Ayuntamiento "
                  "Marta Gisbert Ferrando Ayuntamiento de Albaida Ayuntamiento de Albaida — "
                  "Plaça Major, 3, 46860 Albaida Núm. PAD/2019/1234")


def test_el_pie_del_certificado_no_hace_una_persona_del_ayuntamiento():
    out = _persons(_PIE_UNA_LINEA)
    assert not any("Ayuntamiento" in p or "Albaida" in p for p in out), out


def test_el_pie_del_certificado_conserva_las_personas():
    out = _persons(_PIE_UNA_LINEA)
    assert "Rosa Lerma Peris" in out
    assert "Marta Gisbert Ferrando" in out


def test_el_pie_del_certificado_con_saltos_de_linea():
    texto = _PIE_UNA_LINEA.replace(" Marta", "\nMarta").replace(" Ayuntamiento de", "\nAyuntamiento de")
    out = _persons(texto)
    assert "Marta Gisbert Ferrando" in out
    assert not any("Ayuntamiento" in p or "Albaida" in p for p in out), out


@pytest.mark.parametrize("organismo", [
    "Ajuntament de Sueca", "Ayuntamiento de Oliva", "Diputación de Teruel",
    "Diputació de València", "Ayto. de Torrent", "Ajunt. d'Alzira",
])
def test_el_municipio_tras_el_organismo_no_es_un_apellido(organismo):
    out = _persons(f"La Jefa de Servicio Pilar Soriano Bellver {organismo} {organismo}")
    assert "Pilar Soriano Bellver" in out
    assert not any(p != "Pilar Soriano Bellver" for p in out), out
