from typing import Literal

from pydantic import BaseModel, Field


class DetectedEntityInfo(BaseModel):
    text: str
    type: str
    score: float
    source: str


# Codigos estables de los avisos con codigo (`ProcessingReport.coded_warnings`).
PLAN_TITLEBLOCK_ONLY_VERIFIED = "plan_titleblock_only_verified"
PAGES_NOT_VERIFIED = "pages_not_verified"
SAFETY_NET_ACTED = "safety_net_acted"
SAFETY_NET_STILL_READABLE = "safety_net_still_readable"
# Solo quitar metadatos: el contenido sale tal cual, sin revisar.
CONTENT_NOT_REVIEWED = "content_not_reviewed"
# El documento llevaba una firma digital: la limpieza la invalida.
DIGITAL_SIGNATURE_INVALIDATED = "digital_signature_invalidated"
# Solo quitar metadatos en un formato que no tiene (texto, Markdown): sale igual.
FORMAT_WITHOUT_METADATA = "format_without_metadata"
# Texto: la codificacion no estaba clara; hay que mirar las tildes.
TEXT_ENCODING_UNCERTAIN = "text_encoding_uncertain"
# Seudonimizar no es anonimizar: con la tabla se vuelve atras, y los datos
# siguen siendo personales (RGPD, art. 4.5).
PSEUDONYMIZED_NOT_ANONYMOUS = "pseudonymized_not_anonymous"
# La contrasena de la tabla llego sin HTTPS desde otro equipo.
PASSWORD_WITHOUT_HTTPS = "password_without_https"
# Seudonimizar: datos que llevan el marcador de su tipo y no una etiqueta
# (controles, formas, imagenes de un Word): no se podran recuperar.
PSEUDONYM_UNRECOVERABLE = "pseudonym_unrecoverable"
# Seudonimizar: las contraseñas se suprimen ("[CONTRASENA]") y no van en la
# tabla: no se pueden recuperar.
PASSWORDS_NOT_RECOVERABLE = "passwords_not_recoverable"
# Motivos de revision manual (`ProcessingReport.manual_review_reasons`).  Los
# que coinciden con un codigo de aviso (pages_not_verified,
# safety_net_still_readable) los explica ese aviso; el resto, la nota generica.
REVIEW_RESIDUAL_PII = "residual_pii"
REVIEW_VERIFICATION_RISK_HIGH = "verification_risk_high"
REVIEW_PLAN_WITHOUT_TITLEBLOCK = "plan_without_titleblock"
REVIEW_FULL_REDACTION_PAGES = "full_redaction_pages"
REVIEW_LOW_OCR_CONFIDENCE = "low_ocr_confidence"
REVIEW_PAGES_SKIPPED = "pages_skipped"

#: Todos: cada uno necesita su frase en la pantalla (lo comprueba test_web.py).
CODED_WARNING_CODES = (PLAN_TITLEBLOCK_ONLY_VERIFIED, PAGES_NOT_VERIFIED,
                       SAFETY_NET_ACTED, SAFETY_NET_STILL_READABLE,
                       CONTENT_NOT_REVIEWED, DIGITAL_SIGNATURE_INVALIDATED,
                       FORMAT_WITHOUT_METADATA, TEXT_ENCODING_UNCERTAIN,
                       PSEUDONYMIZED_NOT_ANONYMOUS, PASSWORD_WITHOUT_HTTPS, PSEUDONYM_UNRECOVERABLE,
                       PASSWORDS_NOT_RECOVERABLE)


class CodedWarning(BaseModel):
    """Aviso del informe con codigo estable: el frontend lo traduce sin depender
    de la frase en ingles de `warnings`, que se mantiene para quien lee el JSON."""

    code: str = Field(
        description="`plan_titleblock_only_verified` (en las paginas de plano solo se "
                    "verifico el cajetin), `pages_not_verified` (paginas que la "
                    "verificacion final no pudo comprobar; requiere revision manual), "
                    "`safety_net_acted` (la comprobacion tras tachar aun leia datos y "
                    "se taparon) o `safety_net_still_readable` (datos que siguen "
                    "legibles tras la red; requiere revision manual), "
                    "`content_not_reviewed` (solo se quitaron metadatos: el contenido "
                    "no se reviso ni se anonimizo) o `digital_signature_invalidated` "
                    "(el documento llevaba firma digital y deja de ser valida).",
        examples=[PLAN_TITLEBLOCK_ONLY_VERIFIED],
    )
    pages: list[int] = Field(default_factory=list,
                             description="Numeracion de usuario: la primera es la 1.")
    types: list[str] = Field(default_factory=list,
                             description="Tipos de dato implicados, si el aviso los tiene.")
    counts: dict[str, int] = Field(default_factory=dict,
                                   description="Recuentos del aviso (p. ej. `images`, `zones`).")


class PageRedactedInFull(BaseModel):
    """Página tachada entera porque el OCR no pudo leerla.

    No incluye las que se tachan por decisión de contenido (copia de DNI,
    autoliquidación): esas son intencionadas y van en sus propios avisos.
    """

    page: int = Field(description="Numeración de usuario: la primera es la 1.")
    reason: str = Field(
        description="`ocr_unreadable` (ilegible en todos los giros) o "
                    "`ocr_timeout` (agotó el presupuesto de la página).",
        examples=["ocr_timeout"],
    )


class OcrInfo(BaseModel):
    enabled: bool = False
    engine: str | None = None
    pages_ocr_processed: int = 0
    images_processed: int = 0
    ocr_confidence_avg: float | None = None
    low_confidence_pages: list[int] = Field(default_factory=list)
    second_pass_verification: bool = False
    # Paginas con texto e imagen que el criterio de superficie decidio NO mirar
    # (ver ocr_imagen_pagina_completa).  No es un aviso al usuario: es el numero donde se
    # veria que una imagen relevante era pequena, antes que en una fuga.
    pages_with_image_not_ocr: int = 0
    # De ellas, las de la zona gris: alguna imagen por encima del minimo por
    # imagen pero sin llegar al umbral de la pagina.  Un DNI pegado a escala
    # reducida caeria aqui.
    pages_image_grey_zone: int = 0
    # Red de seguridad: lo que la segunda pasada todavia leia tras tachar y se
    # tapo antes de entregar.  Si estos numeros suben, la primera pasada esta
    # dejando cosas a la vista y conviene saber donde.
    safety_net_images_redacted: int = 0
    safety_net_zones_repainted: int = 0
    safety_net_still_readable: int = 0


class PageRedactedByContent(BaseModel):
    """Página tachada entera por lo que es: copia de un documento de identidad o
    autoliquidación.  Intencionada, no un fallo de lectura."""

    page: int = Field(description="Numeración de usuario: la primera es la 1.")
    reason: str = Field(description="`dni_scan` (copia de DNI u otro documento de "
                                    "identidad) o `tax_form` (autoliquidación).")


class ImageRedactedInFull(BaseModel):
    """Imagen de un Word tapada entera: por lo que es (copia de DNI) o porque no
    se pudo leer.  Un Word no tiene paginas: se dice que imagen es."""

    part: str = Field(description="`header`, `footer`, `body` o `notes`: donde esta la imagen.")
    index: int = Field(description="Que imagen de esa parte es, en orden: la primera es la 1.")
    reason: str = Field(description="`dni_scan`, `tax_form`, `ocr_unreadable` u `ocr_timeout`.")


class InputFileInfo(BaseModel):
    # El nombre del fichero original no figura aquí a propósito: el informe se
    # conserva horas y ese nombre suele llevar el del interesado.
    content_type: str | None = None
    size_bytes: int | None = None


class ProcessingLimits(BaseModel):
    max_upload_mb: int
    max_pdf_pages: int
    min_digital_text_chars: int


class SecurityChecks(BaseModel):
    physical_redaction_applied: bool = True
    post_redaction_verification_enabled: bool = True

    metadata_cleanup_attempted: bool = True
    xml_metadata_cleanup_attempted: bool = True
    annotations_cleanup_attempted: bool = True
    embedded_files_cleanup_attempted: bool = True
    attached_files_cleanup_attempted: bool = True
    form_fields_cleanup_attempted: bool = True
    hidden_text_cleanup_attempted: bool = True
    javascript_cleanup_attempted: bool = True
    links_cleanup_attempted: bool = True

    report_contains_pii_values: bool = False


class VerificationSummary(BaseModel):
    """Compact summary of post-redaction verification results included in the report."""

    overall_risk_score: float
    risk_level: Literal["none", "low", "medium", "high"]
    layers_run: list[str] = Field(default_factory=list)
    critical_pages: list[int] = Field(default_factory=list)
    entities_by_layer: dict[str, int] = Field(default_factory=dict)
    total_residual_entities: int = 0
    passed: bool = True


class ProcessingReport(BaseModel):
    job_id: str

    status: Literal[
        "completed",
        "completed_with_warnings",
        "failed",
        "manual_review_required",
    ]

    document_type: Literal[
        "pdf_digital",
        "pdf_scanned",
        "pdf_hybrid",
        "pdf_scanned_or_image_only",
        "image",
        "docx",
        "xlsx",
        "txt",
        "md",
        "csv",
        "json",
        "jsonl",
        "pdf_empty",
        "unsupported",
    ] = "pdf_digital"

    language_detected: list[str] = Field(default_factory=lambda: ["es"])

    input: InputFileInfo = Field(default_factory=InputFileInfo)

    limits: ProcessingLimits | None = None

    pages: int = 0
    # Documento parado a medias: `pages` son las páginas ENTREGADAS y
    # `pages_total_original` las que tenía el documento subido.
    partial: bool = False
    pages_total_original: int | None = None
    selectable_text_chars: int = 0

    entities_detected: int = 0
    entities_redacted: int = 0
    residual_entities: int = 0

    entities_by_type: dict[str, int] = Field(default_factory=dict)
    entities_by_page: dict[int, dict[str, int]] = Field(
        default_factory=dict,
        description="Datos encontrados por pagina (numeracion de usuario, desde 1) y "
                    "tipo; solo las paginas con alguno.  Suma lo mismo que "
                    "entities_by_type.",
    )
    # Redacciones estructurales (valor tras una etiqueta de formulario, columna
    # sensible de tabla) que no se atribuyen a ningún tipo del catálogo.  Van
    # aparte de entities_by_type para que ese resumen cuadre con
    # entity_types_applied / entity_types_disabled: antes se contaban bajo una
    # clave LAYOUT_VALUE que no era ningún tipo.
    structural_redactions_untyped: int = 0
    residual_entities_by_type: dict[str, int] = Field(default_factory=dict)

    manual_review_required: bool = False
    warnings: list[str] = Field(default_factory=list)
    coded_warnings: list[CodedWarning] = Field(
        default_factory=list,
        description="Avisos con codigo estable, ademas de su frase en `warnings`.",
    )
    manual_review_reasons: list[str] = Field(
        default_factory=list,
        description="Por que se pide revision manual, con codigos estables. Si todos "
                    "tienen su aviso en `coded_warnings`, la pantalla no necesita la "
                    "nota generica.",
    )
    pages_redacted_in_full: list[PageRedactedInFull] = Field(
        default_factory=list,
        description="Páginas tachadas enteras porque el OCR no pudo leerlas, "
                    "con el motivo de cada una.",
    )

    treatment: Literal["anonymize", "metadata_only", "pseudonymize"] = Field(
        default="anonymize",
        description="pseudonymize: los datos se cambian por etiquetas numeradas que se pueden "
                    "deshacer con la tabla; los datos siguen siendo personales. "
                    "anonymize: se buscan y se borran los datos personales. "
                    "metadata_only: solo se quitan metadatos y contenido oculto; "
                    "lo que se ve en la pagina NO se revisa.",
    )
    metadata_removed: dict[str, int] = Field(
        default_factory=dict,
        description="Lo que el documento de entrada llevaba fuera del contenido "
                    "visible y no sale en el entregado, por categoria (document_info, "
                    "xmp, comments, form_fields, bookmarks, javascript, attachments, "
                    "photo_metadata, thumbnails, links, accessibility_tags, "
                    "text_copies, previous_versions, hidden_text).  Solo recuentos.",
    )

    images_redacted_in_full: list[ImageRedactedInFull] = Field(
        default_factory=list,
        description="Word: imagenes tapadas enteras, con donde estan y el motivo.",
    )
    pages_redacted_by_content: list[PageRedactedByContent] = Field(
        default_factory=list,
        description="Páginas tachadas enteras por su contenido (copia de DNI, "
                    "autoliquidación), con el motivo.",
    )

    replaced_columns: list[dict] = Field(
        default_factory=list,
        description="Excel: columnas cuyas celdas se sustituyeron por el marcador de su "
                    "tipo, con la hoja, la cabecera, el tipo y cuantas celdas.",
    )

    pseudonym_labels: int = Field(
        default=0,
        description="Seudonimizar: cuantas etiquetas distintas lleva el documento (y la tabla).",
    )
    pseudonym_unrecoverable: dict[str, int] = Field(
        default_factory=dict,
        description="Seudonimizar: datos, por tipo, que no llevan etiqueta sino el marcador de su "
                    "tipo (texto de controles y formas de un Word) o se taparon en una imagen: "
                    "no se pueden recuperar con la tabla.",
    )
    pseudonym_passwords_removed: int = Field(
        default=0,
        description="Seudonimizar: contraseñas (y PIN y claves de acceso) suprimidas como "
                    "`[CONTRASENA]`, sin etiqueta numerada ni entrada en la tabla: no se pueden "
                    "recuperar.",
    )
    text_encoding: str | None = Field(
        default=None,
        description="Texto y Markdown: codificacion en que se leyo el fichero y en la que "
                    "se escribe la salida (utf-8, utf-16-le, cp1252, cp850...).",
    )
    redaction_strategy: str = "physical_pdf_redaction"
    redaction_mode: Literal["strict"] = "strict"

    # Configuración de tipos aplicada en esta petición.  Permite al
    # usuario ver el efecto de su selección: qué se buscó y qué se dejó fuera.
    entity_types_applied: list[str] = Field(default_factory=list)
    entity_types_disabled: list[str] = Field(default_factory=list)
    output_format: Literal["pdf", "zip"] = "pdf"

    security_checks: SecurityChecks = Field(default_factory=SecurityChecks)

    processing_ms: int | None = None

    ocr: OcrInfo = Field(default_factory=OcrInfo)

    # Populated after post-redaction verification runs.
    verification: VerificationSummary | None = None

    # Solo con include_entities (evaluacion): nombres sin dos puntos que la regla
    # del padron descarto.  Sirve para medir si se pierde algun nombre real.
    descartes_padron: list[str] = Field(default_factory=list)

    # Populated only when ?include_entities=true is requested (evaluation / audit use).
    detected_entities: list[DetectedEntityInfo] = Field(default_factory=list)