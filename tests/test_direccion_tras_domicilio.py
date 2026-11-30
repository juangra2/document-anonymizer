"""Domicilio en prosa sin codigo postal ni "número": "reside en C/ dels Tarongers, 3, bajo".

El acta de un pleno decia "reside en C/ dels Tarongers, 3, bajo" y "amb domicili
al carrer de la Séquia, 21", y las dos salian a la vista en Word y en PDF.  No
era el "dels": una direccion en una frase solo se reconocia con codigo postal o
con la palabra "número" delante del portal, que es lo que la separa de "la calle
estaba cortada".  Tras un verbo de residencia ("reside en", "con domicilio en",
"domiciliado en", "amb domicili al", "viu a") la frase ya dice que es un
domicilio: basta el tipo de via, el nombre con mayuscula y el portal tras una
coma.  Datos inventados.
"""
import pytest

from app.services.pii.analyzer import PiiAnalyzer


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


def _direcciones(analyzer, texto):
    return [texto[e.start:e.end] for e in analyzer.analyze(texto, mode="strict", context_text=texto)
            if e.entity_type == "ADDRESS"]


@pytest.mark.parametrize("texto,direccion", [
    ("La interesada reside en C/ dels Til·lers, 7, bajo, y solicita la ayuda.", "C/ dels Til·lers, 7, bajo"),
    ("El veí, amb domicili al carrer de la Font, 21, sol·licita la llicència.", "carrer de la Font, 21"),
    ("El vecino, con domicilio en la calle de la Acequia, 15, solicita la licencia.",
     "calle de la Acequia, 15"),
    ("domiciliado en Avda. del Puerto, 112, pta. 9, presenta recurso.", "Avda. del Puerto, 112, pta. 9"),
    ("La sol·licitant viu al carrer Major, 4, 2a, de Moncada.", "carrer Major, 4, 2a"),
    ("La solicitante, residente en la plaza de la Virgen, 3, 1º, expone:", "plaza de la Virgen, 3, 1º"),
])
def test_domicilio_tras_un_verbo_de_residencia(analyzer, texto, direccion):
    assert direccion in _direcciones(analyzer, texto)


@pytest.mark.parametrize("texto", [
    "La calle estaba cortada por obras el día 3.",
    "Reside en Valencia desde 2019 y trabaja en la calle Colón.",
    "Con domicilio en la calle indicada en la solicitud, 2 copias.",
    "El acto se celebró en la Plaza del Ayuntamiento, 1, sede municipal.",
])
def test_sin_verbo_de_residencia_o_sin_portal_no_hay_domicilio(analyzer, texto):
    assert _direcciones(analyzer, texto) == []
