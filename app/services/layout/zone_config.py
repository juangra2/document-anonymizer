from __future__ import annotations

from dataclasses import dataclass

from app.services.layout.models import ZoneType


# ---------------------------------------------------------------------------
# Canonical list of entity types the system REDACTS.
# Keep this in sync with the recognizers in pii/recognizers_es.py and the
# patterns in pii/analyzer.py.
#
# LOCATION and ORGANIZATION are intentionally absent: the ground truth almost
# never annotates them as personal PII (the personal location goes through
# ADDRESS, the person through PERSON), so redacting them would produce hundreds
# of false positives.  They are still DETECTED internally by the
# NER engine (NER_ALLOWED_TYPES in analyzer.py) so they remain available as a
# signal for issuer/institution identification — they are only excluded from the
# redaction output and the verification residual count (see ALL_PII_TYPES use in
# verification/layers.py).
# ---------------------------------------------------------------------------

ALL_PII_TYPES: list[str] = [
    "ES_DNI",
    "ES_NIE",
    "ES_CIF",
    "ES_NSS",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "IBAN_CODE",
    "PERSON",
    "ADDRESS",
    "PASSPORT",
    "CREDIT_CARD",
    "USER_ID",
    # Contraseñas, PIN y claves o codigos de acceso: siempre por su etiqueta
    # (pii/credenciales.py).
    "PASSWORD",
    "IP_ADDRESS",
    "MEDICAL_ID",
    "POLICY_NUMBER",
    "LICENSE_PLATE",
    "CADASTRAL_REFERENCE",
    "CASE_NUMBER",
    "REGISTRY_NUMBER",
    "CERT_SERIAL",
    "CSV",
    # PROFESSIONAL_LICENSE fuera: el numero de colegiado NO se anonimiza
    # (requisito del ayuntamiento).  Se sigue detectando internamente,
    # pero nunca se redacta.
    "POSTAL_CODE",
    "URL",
    "DATE_OF_BIRTH",
    # Lugar de nacimiento: solo con su etiqueta (provincia, municipio, lugar).
    "PLACE_OF_BIRTH",
    "DATE_TIME",
    "CASE_TABLE_ROW",
    "ROLE_TABLE_ROW",
    # Importe economico ligado a persona o cuenta (nomina, transferencia,
    # liquidacion).  Los de un presupuesto de obra son otro tipo, para que se
    # puedan desmarcar por separado.
    "MONEY",
    # Importes de las partidas, mediciones y totales de un presupuesto de obra.
    # El ayuntamiento decidio que no eran dato personal; se detectan igual y se
    # ofrecen como tipo propio, marcado por defecto como todos los demas, para
    # que quien no los quiera ocultar lo desmarque.
    "BUDGET_AMOUNT",
    # Razon social de empresa PRIVADA (requisito del ayuntamiento).  La
    # institucion publica queda excluida por el veto PUBLIC_INSTITUTION_RE.
    "ORGANIZATION",
    # Codigos QR y de barras.  Desactivable, pero un codigo cuyo contenido lleve
    # un tipo obligatorio se redacta igual (services/pii/code_policy.py).
    "QR_CODE",
]


# ---------------------------------------------------------------------------
# Per-zone detection policy
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ZoneDetectorConfig:
    """Specifies how PII detection should be applied to a zone.

    entity_types:
        None   → skip entity detection and redact the entire zone (SIGNATURE,
                 QR_CODE).
        list   → run detection restricted to these entity types.

    apply_layout_analysis:
        Whether the redactor should run sub-layout analysis (label-value
        detection, table column mapping) inside this zone.  Disabled for
        HEADER and FOOTER where the structure is rarely form-like.
    """

    entity_types: list[str] | None
    apply_layout_analysis: bool = True


# Sentinel: entire zone is redacted without running any entity detector.
_REDACT_ZONE = ZoneDetectorConfig(entity_types=None, apply_layout_analysis=False)

# Cabecera: identifiers and actor names are plausible; full layout analysis
# is not useful here because headers are rarely form-like.
# PHONE_NUMBER / ADDRESS / POSTAL_CODE: antes se excluian para no tachar el
# telefono de centralita del membrete, y un dato PERSONAL en la franja de
# cabecera (el destinatario de una carta) no se tachaba nunca.  Ahora se buscan
# y decide el filtro institucional (RedactionPlan.resolve_candidates), el mismo
# en los dos caminos: aparta el contacto de la institucion y deja el resto.
# Ver tests/test_contacto_en_cabecera.py.
_CONTACTO = ["PHONE_NUMBER", "ADDRESS", "POSTAL_CODE"]
# Usuario y contraseña: en cualquier zona, cabecera y pie incluidos.
_CREDENCIALES = ["USER_ID", "PASSWORD"]

_HEADER_CONFIG = ZoneDetectorConfig(
    entity_types=[
        *_CONTACTO,
        "PERSON",
        "ES_DNI",
        "ES_NIE",
        "ES_CIF",
        "CASE_NUMBER",
        "DATE_OF_BIRTH",
        "DATE_TIME",
        "EMAIL_ADDRESS",
        # Un IBAN nunca es contacto institucional de membrete: es dato
        # financiero y se redacta siempre.  La franja superior de una página
        # interior ("FORMA DE PAGO … IBAN: …") se clasifica como header y sin
        # este tipo el IBAN se perdería (regex de alta precisión: mod-97).
        "IBAN_CODE",
        # En la franja superior de las paginas interiores van el CSV, la IP de
        # acceso y la URL de verificacion, y el pasaporte junto al DNI y el NIE.
        "CSV",
        # Numero de registro de entrada de un formulario ("Núm. registre / Nº
        # registro"), arriba a la derecha.  Exige su etiqueta.
        "REGISTRY_NUMBER",
        "IP_ADDRESS",
        "URL",
        "PASSPORT",
        # Importes: el "LIQUIDO A PERCIBIR" de una nomina puede caer arriba de la
        # pagina siguiente.  El detector de importes sigue exigiendo su etiqueta.
        "MONEY",
        # Credenciales: nunca son de la institucion, y exigen su etiqueta.
        *_CREDENCIALES,
    ],
    apply_layout_analysis=False,
)

# Pie de página: case references, URLs, and the electronic-signature block
# (certificate serials and output-register numbers).  CERT_SERIAL and
# REGISTRY_NUMBER are high-precision deterministic patterns, so enabling them in
# the footer does not add false positives.
_FOOTER_CONFIG = ZoneDetectorConfig(
    # IBAN_CODE: mismo criterio que en cabecera — dato financiero, nunca
    # contacto de plantilla; el mod-97 evita falsos positivos.
    # DATE_TIME / DATE_OF_BIRTH: por requisito del ayuntamiento se anonimiza
    # TODA fecha, sin excepcion — tambien la del bloque de firma electronica y
    # la del pie de pagina.
    # Contacto: igual que en la cabecera, decide el filtro institucional.
    # IP de acceso, documentos de identidad y NOMBRES: el bloque de firmas cae
    # en el pie, con el DNI y el nombre de quien firma.  Los cargos que firman
    # tambien se tachan,
    # como en el cuerpo; si algun dia se dejan visibles, sera con una regla que
    # distinga cargo de particular, no por la posicion en la pagina.
    entity_types=["CASE_NUMBER", "URL", "CERT_SERIAL", "REGISTRY_NUMBER", "CSV",
                  "IBAN_CODE", "DATE_TIME", "DATE_OF_BIRTH", *_CONTACTO,
                  "IP_ADDRESS", "ES_DNI", "ES_NIE", "PASSPORT", "PERSON",
                  # "TOTAL DEDUCCIONES 746,01" de una nomina caia en el pie.
                  "MONEY", *_CREDENCIALES],
    apply_layout_analysis=False,
)

# Anotaciones marginales: sparse, low-structure text.
_MARGINALIA_CONFIG = ZoneDetectorConfig(
    entity_types=[
        "PERSON",
        "ES_DNI",
        "ES_NIE",
        "EMAIL_ADDRESS",
        "PHONE_NUMBER",
        # Toda fecha se anonimiza, tambien en anotaciones marginales.
        "DATE_TIME",
        "DATE_OF_BIRTH",
        *_CREDENCIALES,
    ],
    apply_layout_analysis=False,
)

# Zones where every entity type is relevant and layout sub-analysis applies.
_ALL_TYPES_CONFIG = ZoneDetectorConfig(entity_types=ALL_PII_TYPES)

_BODY_CONFIG = ZoneDetectorConfig(entity_types=list(ALL_PII_TYPES))


ZONE_DETECTOR_CONFIG: dict[ZoneType, ZoneDetectorConfig] = {
    ZoneType.HEADER:     _HEADER_CONFIG,
    ZoneType.FOOTER:     _FOOTER_CONFIG,
    ZoneType.FORM:       _ALL_TYPES_CONFIG,
    ZoneType.TABLE:      _ALL_TYPES_CONFIG,
    ZoneType.BODY:       _BODY_CONFIG,
    ZoneType.SIGNATURE:  _REDACT_ZONE,
    ZoneType.QR_CODE:    _REDACT_ZONE,
    ZoneType.MARGINALIA: _MARGINALIA_CONFIG,
    ZoneType.UNKNOWN:    _ALL_TYPES_CONFIG,
}


def get_detector_config(zone_type: ZoneType) -> ZoneDetectorConfig:
    """Return the detection policy for the given zone type."""
    return ZONE_DETECTOR_CONFIG.get(zone_type, _ALL_TYPES_CONFIG)
