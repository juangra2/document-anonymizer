"""Las configuraciones que se miden y la tabla que pasa los tipos de Presidio a los nuestros.

  nuestro        PiiAnalyzer tal como lo usa el servicio (es_core_news_md), sobre el
                 mismo texto plano que reciben las demas: la comparacion justa.
  presidio_md    AnalyzerEngine de serie: todos los reconocedores predefinidos que
                 Presidio carga para "es" y es_core_news_md, sin umbral (score 0) y
                 con la configuracion de NER por defecto de Presidio.
  presidio_lg    Lo mismo con es_core_news_lg.
  presidio_trf   Lo mismo con el motor de transformers y Davlan/xlm-roberta-base-ner-hrl.

Los modelos se cargan de data/model/ (sin red): ver LEEME.md.
"""
from __future__ import annotations

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
MODELOS = RAIZ / "data" / "model"
SPACY_LG = MODELOS / "es_core_news_lg-3.8.0"
TRF = MODELOS / "xlm-roberta-base-ner-hrl"

# Tipos de Presidio -> tipos nuestros (los del ground truth).  Lo que Presidio no
# tiene (expediente, NSS, pasaporte, CIF, matricula, codigo postal, direccion,
# fecha de nacimiento, importe, CSV, QR, contrasena, usuario...) no se puede
# inventar: queda como falso negativo.
TIPOS = {
    "PERSON": "PERSON",
    # El NER de serie no tiene "direccion": da LOC, que en nuestro sistema es
    # LOCATION y queda fuera de la metrica global (como siempre).  Cuanto de una
    # direccion etiquetada cubre se mide aparte (cobertura_direcciones).
    "LOCATION": "LOCATION",
    "ORGANIZATION": "ORGANIZATION",
    "NRP": "NRP",
    # Presidio no distingue la fecha de nacimiento: toda fecha es DATE_TIME.  Por
    # eso se publica tambien la cuenta "con las fechas juntas".
    "DATE_TIME": "DATE_TIME",
    "EMAIL_ADDRESS": "EMAIL_ADDRESS",
    "PHONE_NUMBER": "PHONE_NUMBER",
    "IBAN_CODE": "IBAN_CODE",
    "URL": "URL",
    "IP_ADDRESS": "IP_ADDRESS",
    "CREDIT_CARD": "CREDIT_CARD",
    # EsNifRecognizer solo reconoce el NIF de persona (8 cifras y letra, con
    # digito de control): es nuestro ES_DNI.
    "ES_NIF": "ES_DNI",
    "ES_NIE": "ES_NIE",
    # Sin equivalente: se quedan con su nombre y, si salen, cuentan como falso
    # positivo.
    "CRYPTO": "CRYPTO",
    "MAC_ADDRESS": "MAC_ADDRESS",
    "MEDICAL_LICENSE": "MEDICAL_LICENSE",
}

CONFIGURACIONES = ("nuestro", "presidio_md", "presidio_lg", "presidio_trf")


class _Nuestro:
    nombre = "nuestro"

    def __init__(self) -> None:
        from app.services.pii.analyzer import PiiAnalyzer

        self._a = PiiAnalyzer()

    def detectar(self, texto: str) -> list[dict]:
        return [{"text": texto[e.start:e.end], "type": e.entity_type, "score": e.score,
                 "source": e.source, "start": e.start, "end": e.end}
                for e in self._a.analyze(texto)]


class _PresidioSerie:
    def __init__(self, nombre: str, nlp_configuracion: dict) -> None:
        from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
        from presidio_analyzer.nlp_engine import NlpEngineProvider

        self.nombre = nombre
        nlp = NlpEngineProvider(nlp_configuration=nlp_configuracion).create_engine()
        registro = RecognizerRegistry(supported_languages=["es"])
        registro.load_predefined_recognizers(languages=["es"], nlp_engine=nlp)
        self._motor = AnalyzerEngine(nlp_engine=nlp, registry=registro, supported_languages=["es"])
        self.reconocedores = sorted({r.name for r in registro.recognizers})

    def detectar(self, texto: str) -> list[dict]:
        return [{"text": texto[r.start:r.end], "type": TIPOS.get(r.entity_type, r.entity_type),
                 "score": r.score, "source": "presidio:" + r.entity_type, "start": r.start, "end": r.end}
                for r in self._motor.analyze(text=texto, language="es")]


def _existe(ruta: Path) -> str:
    if not ruta.exists():
        raise SystemExit(f"Falta el modelo en {ruta}: ver evaluation/presidio/LEEME.md")
    return str(ruta)


def crear(nombre: str):
    # Ni Presidio ni transformers pueden ir a buscar nada a la red.
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    if nombre == "nuestro":
        return _Nuestro()
    if nombre == "presidio_md":
        return _PresidioSerie(nombre, {"nlp_engine_name": "spacy",
                                       "models": [{"lang_code": "es", "model_name": "es_core_news_md"}]})
    if nombre == "presidio_lg":
        return _PresidioSerie(nombre, {"nlp_engine_name": "spacy",
                                       "models": [{"lang_code": "es", "model_name": _existe(SPACY_LG)}]})
    if nombre == "presidio_trf":
        return _PresidioSerie(nombre, {
            "nlp_engine_name": "transformers",
            "models": [{"lang_code": "es", "model_name": {"spacy": "es_core_news_md",
                                                          "transformers": _existe(TRF)}}],
        })
    raise SystemExit(f"Configuracion desconocida: {nombre} (hay {', '.join(CONFIGURACIONES)})")
