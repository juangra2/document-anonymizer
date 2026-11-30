"""Esquemas del trabajo asíncrono de anonimización.

Este es el contrato que consume el frontend: cambiar nombres o forma aquí
obliga a tocarlo también, así que se añaden campos antes que renombrarlos.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.report import CodedWarning, ImageRedactedInFull, PageRedactedByContent, PageRedactedInFull


class JobProgress(BaseModel):
    """Avance por páginas.  La interfaz muestra «página N de M», no un giro."""

    pages_done: int = Field(default=0, description="Páginas ya procesadas.")
    pages_total: int = Field(
        default=0,
        description="Páginas del documento. Vale 0 hasta que se abre el fichero.",
    )
    percent: int = Field(default=0, ge=0, le=100, description="Avance en tanto por ciento.")
    unit: Literal["pages", "parts"] = Field(
        default="pages",
        description="pages: paginas de un PDF.  parts: un Word, que no tiene paginas, avanza por "
                    "partes (cada imagen que se lee, cada bloque de texto, la comprobacion final).",
    )


class JobNotice(BaseModel):
    """Algo que le ha pasado a una página y el usuario debe ver YA.

    `kind` y `reason` son códigos estables, como `error.code`: la frase que se
    enseña la elige el frontend, que es lo que permite traducir la interfaz sin
    tocar el servidor.
    """

    page: int = Field(description="Numeración de usuario: la primera es la 1.")
    kind: str = Field(examples=["page_redacted_in_full"])
    reason: str = Field(examples=["ocr_timeout"])


class JobError(BaseModel):
    """Motivo del fallo.

    `code` es estable y es lo que el frontend traduce a una frase para el
    usuario; `message` es técnico y sirve para el registro y el soporte.
    """

    code: str = Field(examples=["encrypted_pdf"])
    message: str


class JobResultSummary(BaseModel):
    """Resumen de lo hecho, para pintar la pantalla de resultado."""

    status: str = Field(
        description="Resultado del documento: completed, completed_with_warnings, "
                    "manual_review_required o failed.",
    )
    pages: int = Field(default=0, description="Páginas del documento entregado.")
    partial: bool = Field(
        default=False,
        description="El documento se paró a medias: contiene solo las páginas "
                    "1 a `pages` de `pages_total_original`, todas completas.",
    )
    pages_total_original: int | None = Field(
        default=None,
        description="Páginas que tenía el documento subido. Solo en parciales.",
    )
    entities_detected: int = 0
    entities_redacted: int = 0
    manual_review_required: bool = False
    warnings: list[str] = Field(default_factory=list)
    coded_warnings: list[CodedWarning] = Field(
        default_factory=list,
        description="Avisos con codigo estable: la pantalla los traduce a partir del "
                    "codigo, no de la frase en ingles de `warnings`.",
    )
    manual_review_reasons: list[str] = Field(
        default_factory=list,
        description="Codigos de por que se pide revision manual.",
    )
    entity_types_disabled: list[str] = Field(default_factory=list)
    processing_ms: int | None = None
    document_type: str | None = Field(default=None, description="pdf_digital, pdf_scanned, "
                                      "pdf_hybrid o image.")
    pages_redacted_in_full: list[PageRedactedInFull] = Field(
        default_factory=list, description="Paginas tapadas enteras porque no se pudieron leer.")
    pages_redacted_by_content: list[PageRedactedByContent] = Field(
        default_factory=list, description="Paginas tapadas enteras por su contenido (copia de "
                                          "DNI, autoliquidacion).")
    images_redacted_in_full: list[ImageRedactedInFull] = Field(
        default_factory=list, description="Word: imagenes tapadas enteras, donde estan y por que.")
    treatment: Literal["anonymize", "metadata_only", "pseudonymize"] = Field(
        default="anonymize",
        description="metadata_only: solo se quitaron metadatos; el contenido no "
                    "se reviso ni se anonimizo.  pseudonymize: los datos se cambiaron "
                    "por etiquetas; la tabla se descarga en /jobs/{id}/table.",
    )
    pseudonym_labels: int = 0


class JobResponse(BaseModel):
    """Estado completo de un trabajo."""

    job_id: str
    status: Literal["queued", "running", "completed", "failed", "expired"]

    stopping: bool = Field(
        default=False,
        description="Se pidió parar este documento y todavía está soltando la "
                    "página en curso. El estado sigue siendo `running` hasta "
                    "que termina; a partir de ahí el trabajo ya no existe.",
    )

    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime | None = Field(
        default=None,
        description="Momento en que el resultado se borra del servidor. "
                    "Nulo mientras el trabajo no ha terminado.",
    )

    queue_position: int | None = Field(
        default=None,
        description="Documentos por delante en la cola. 0 = es el siguiente. "
                    "Nulo si ya no está esperando.",
    )

    progress: JobProgress = Field(default_factory=JobProgress)

    notices: list[JobNotice] = Field(
        default_factory=list,
        description="Avisos de página según van ocurriendo, para enseñarlos "
                    "durante el proceso. Se corta en 200; el informe final "
                    "lleva la lista completa.",
    )
    notices_total: int = Field(
        default=0,
        description="Cuántos avisos ha habido en total, aunque `notices` esté "
                    "cortada.",
    )
    result: JobResultSummary | None = None
    error: JobError | None = None
