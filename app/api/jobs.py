"""Anonimización asíncrona: se sube el documento y se consulta por su id.

Solo acepta PDF.  Las imágenes sueltas siguen atendidas por `POST /anonymize`,
que procesa en la propia petición; la interfaz del ayuntamiento trabaja con
expedientes en PDF.

No hay endpoint que liste trabajos, y es a propósito: el servicio no lleva
control de acceso, así que un listado dejaría a cualquiera ver —y descargar—
los documentos de los demás.  Sin él, hace falta conocer el identificador.
"""
from __future__ import annotations

import zipfile
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.errors import (
    DocumentTooLargeError,
    EmptyPdfError,
    EncryptedPdfError,
    FileValidationError,
    LegacyOfficeError,
    OfficeMacrosError,
    PseudonymizeUnsupportedError,
    TooManyPagesError,
    error_code_for,
)
from app.schemas.entity_types import EntityType
from app.schemas.jobs import (
    JobError,
    JobNotice,
    JobProgress,
    JobResponse,
    JobResultSummary,
)
from app.schemas.report import InputFileInfo, ProcessingReport
from app.services.formatos import FORMATOS, comprobar, comprobar_seudonimizable, reconocer
from app.services.informe_pdf import generar_informe_pdf
from app.services.jobs import Job, QueueFullError, job_store
from app.utils.files import (
    download_filename,
    save_upload_to_path,
)

router = APIRouter(prefix="/jobs", tags=["trabajos"])


# Tipos que declara el navegador y se admiten; el formato real se decide despues
# por el contenido (un .pdf que es un JPEG se trata como JPEG).
_CONTENT_TYPES = {"application/pdf", "application/octet-stream",
                  "image/jpeg", "image/png", "image/tiff",
                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                  "application/msword", "application/vnd.ms-excel", "application/zip", "application/x-zip-compressed",
                  # Texto y Markdown: los navegadores declaran cualquiera de estos,
                  # o nada, para un .md.
                  "text/plain", "text/markdown", "text/x-markdown", "", None,
                  # CSV: Windows lo declara como application/vnd.ms-excel (ya esta arriba).
                  "text/csv", "application/csv", "text/comma-separated-values",
                  # JSON y JSON Lines.
                  "application/json", "text/json", "application/x-ndjson", "application/jsonl",
                  "application/x-jsonlines", "application/ndjson"}


# Desde el propio equipo la contrasena no sale a la red ("testclient" es el
# cliente de los tests).
_EQUIPO_LOCAL = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def sin_https(request: Request) -> bool:
    """La peticion llego sin cifrar desde otro equipo (detras de un proxy con
    HTTPS, este lo dice en X-Forwarded-Proto)."""
    protocolo = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    cliente = request.client.host if request.client else ""
    return protocolo != "https" and cliente not in _EQUIPO_LOCAL


def exigir_seudonimizacion() -> None:
    if not settings.pseudonymization_enabled:
        raise HTTPException(status_code=403, detail={
            "code": "pseudonymization_disabled",
            "message": "Pseudonymization is disabled in this service (PSEUDONYMIZATION_ENABLED)."})


def _percent(done: int, total: int) -> int:
    if total <= 0:
        return 0
    return max(0, min(100, round(100 * done / total)))


def _to_response(job: Job) -> JobResponse:
    result = None
    if job.status == "completed" and job.report is not None:
        result = JobResultSummary(
            status=job.report.status,
            pages=job.report.pages,
            partial=job.report.partial,
            pages_total_original=job.report.pages_total_original,
            entities_detected=job.report.entities_detected,
            entities_redacted=job.report.entities_redacted,
            manual_review_required=job.report.manual_review_required,
            warnings=job.report.warnings,
            coded_warnings=job.report.coded_warnings,
            manual_review_reasons=job.report.manual_review_reasons,
            entity_types_disabled=job.report.entity_types_disabled,
            processing_ms=job.report.processing_ms,
            treatment=job.report.treatment,
            pseudonym_labels=job.report.pseudonym_labels,
            document_type=job.report.document_type,
            pages_redacted_in_full=job.report.pages_redacted_in_full,
            pages_redacted_by_content=job.report.pages_redacted_by_content,
            images_redacted_in_full=job.report.images_redacted_in_full,
        )

    error = None
    if job.error_code:
        error = JobError(code=job.error_code, message=job.error_message or "")

    return JobResponse(
        job_id=job.id,
        status=job.status,
        stopping=job.stop_mode is not None and job.status == "running",
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        expires_at=job.expires_at,
        queue_position=job_store.queue_position(job),
        progress=JobProgress(
            pages_done=job.pages_done,
            pages_total=job.pages_total,
            percent=_percent(job.pages_done, job.pages_total),
            unit=job.progress_unit,
        ),
        notices=[
            JobNotice(page=n.page, kind=n.kind, reason=n.reason)
            for n in job.page_notices
        ],
        notices_total=job.notices_total,
        result=result,
        error=error,
    )


def _require_job(job_id: str) -> Job:
    job = job_store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Trabajo desconocido o ya borrado.")
    return job


def _require_finished_report(job: Job) -> ProcessingReport:
    """Comprueba que hay resultado descargable y lo devuelve."""
    if job.status == "expired":
        raise HTTPException(
            status_code=410,
            detail="El resultado ha caducado y se ha borrado del servidor.",
        )
    if job.status == "failed":
        raise HTTPException(
            status_code=409,
            detail=f"El trabajo fallo ({job.error_code}): {job.error_message}",
        )
    if job.status != "completed" or job.report is None:
        raise HTTPException(
            status_code=409,
            detail=f"El trabajo aun no ha terminado (estado: {job.status}).",
        )
    return job.report


@router.post("", status_code=202, response_model=JobResponse)
async def create_job(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    disabled_types: list[EntityType] | None = Query(
        default=None,
        description=(
            "Tipos de dato que NO se anonimizan en esta peticion. Cada valor va en su "
            "propio parametro: ?disabled_types=DATE_TIME&disabled_types=URL. "
            "Se normaliza antes de validar: se quitan los espacios sobrantes, se "
            "pasa a mayúsculas (date_time equivale a DATE_TIME) y se ignoran los "
            "valores vacíos, de modo que una lista vacía (?disabled_types=) equivale "
            "a no enviar el parametro. Se rechaza con 422, sin procesar nada, un "
            "tipo inexistente. No se admite separar varios valores con comas."
        ),
    ),
    enabled_types: list[EntityType] | None = Query(
        default=None,
        description=(
            "Tipos que vienen apagados en el catalogo (default_enabled falso) y "
            "SI se anonimizan en esta peticion: ?enabled_types=CASE_NUMBER. Sin "
            "este parametro se aplica el catalogo, igual que en la interfaz. Se "
            "normaliza como disabled_types; un tipo en las dos listas da 422."
        ),
    ),
    treatment: Literal["anonymize", "metadata_only", "pseudonymize"] = Query(
        default="anonymize",
        description=(
            "anonymize: se buscan y se borran los datos personales. metadata_only: "
            "solo se quitan metadatos, comentarios y texto oculto, y los campos de "
            "formulario pasan a la pagina; lo que se ve NO se revisa ni se anonimiza. "
            "pseudonymize (solo Word, Markdown y texto, y solo si el servicio lo tiene "
            "activado): los datos se cambian por etiquetas numeradas y la tabla para "
            "deshacerlo se descarga cifrada en /jobs/{id}/table; pide `password`."
        ),
    ),
    password: str | None = Form(
        default=None,
        description="Solo con treatment=pseudonymize: la contrasena con la que se cifra la "
                    "tabla (12 caracteres como minimo). Va en el cuerpo, nunca en la URL. No "
                    "se guarda ni se registra: si se pierde, la tabla no se puede abrir.",
    ),
) -> JobResponse:
    """Encola un PDF para anonimizar y devuelve el trabajo con su identificador.

    Responde 202 al terminar la subida, no al terminar el proceso.  La cabecera
    `Location` apunta al estado, que hay que consultar hasta que pase a
    `completed` o `failed`.
    """
    # Se importa aqui para no crear una dependencia circular entre los dos
    # modulos de rutas; la validacion de tipos es la misma en ambos caminos.
    from app.api.routes import _parse_disabled_types

    if file.content_type not in _CONTENT_TYPES:
        raise HTTPException(status_code=415,
                            detail="Solo se admiten ficheros PDF, JPEG, PNG, TIFF, Word (.docx), Excel (.xlsx), "
                                   "texto (.txt), Markdown (.md), CSV (.csv) o JSON (.json, .jsonl).")

    disabled = _parse_disabled_types(disabled_types, enabled_types)

    cifrador = None
    if treatment == "pseudonymize":
        from app.core.errors import ContrasenaCortaError
        from app.services.seudonimo.tabla import MINIMO, Cifrador

        exigir_seudonimizacion()
        try:
            # Aqui se deriva la clave y la contrasena se suelta: en el trabajo
            # solo queda la clave, en memoria.
            cifrador = await run_in_threadpool(Cifrador, password or "")
        except ContrasenaCortaError as exc:
            raise HTTPException(status_code=422, detail={
                "code": error_code_for(exc), "message": str(exc), "min_length": MINIMO}) from exc

    try:
        # El nombre del fichero NO se guarda: suele llevar el del interesado.
        job = job_store.create(content_type=file.content_type)
    except QueueFullError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
            headers={"Retry-After": "60"},
        ) from exc

    try:
        subida = job.directory / "subida"
        size_bytes = await save_upload_to_path(file, subida)
        job.formato = reconocer(subida, file.filename)
        if treatment == "pseudonymize":
            comprobar_seudonimizable(job.formato)
        subida.rename(job.input_path)
        # Se comprueba AQUÍ, no al procesarlo: abrir el documento cuesta
        # milisegundos y así uno de 400 páginas se rechaza ahora, no cuando le
        # toque el turno, que puede ser horas después.
        comprobar(job.input_path, job.formato)
    except DocumentTooLargeError as exc:
        job_store.discard(job)
        raise HTTPException(
            status_code=413,
            detail={
                "code": error_code_for(exc),
                "message": str(exc),
                "limit_mb": settings.max_upload_mb,
                **getattr(exc, "datos", {}),
            },
        ) from exc
    except TooManyPagesError as exc:
        job_store.discard(job)
        raise HTTPException(
            status_code=422,
            detail={
                "code": error_code_for(exc),
                "message": str(exc),
                "limit_pages": settings.max_pdf_pages,
            },
        ) from exc
    except (LegacyOfficeError, OfficeMacrosError, PseudonymizeUnsupportedError) as exc:
        job_store.discard(job)
        raise HTTPException(
            status_code=415,
            detail={"code": error_code_for(exc), "message": str(exc)},
        ) from exc
    except (EncryptedPdfError, EmptyPdfError) as exc:
        job_store.discard(job)
        raise HTTPException(
            status_code=422,
            detail={"code": error_code_for(exc), "message": str(exc)},
        ) from exc
    except FileValidationError as exc:
        job_store.discard(job)
        raise HTTPException(
            status_code=400,
            detail={"code": error_code_for(exc), "message": str(exc), **getattr(exc, "datos", {})},
        ) from exc
    except Exception:
        job_store.discard(job)
        raise

    job_store.enqueue(
        job,
        size_bytes=size_bytes,
        disabled_types=disabled,
        treatment=treatment,
        cifrador=cifrador,
        sin_https=cifrador is not None and sin_https(request),
    )

    # Ruta relativa al prefijo servido: tras un proxy inverso, una URL absoluta
    # construida aqui apuntaria al host interno.
    root = request.scope.get("root_path", "") or settings.root_path
    response.headers["Location"] = f"{root}/jobs/{job.id}"
    return _to_response(job)


@router.get("/{job_id}", response_model=JobResponse)
async def get_job(job_id: str) -> JobResponse:
    """Estado del trabajo: cola, avance por páginas, resultado o error."""
    return _to_response(_require_job(job_id))


@router.get("/{job_id}/result")
async def get_job_result(
    job_id: str,
    output: Literal["pdf", "zip"] = Query(
        default="pdf",
        description="pdf: solo el documento. zip: documento e informe.",
    ),
) -> Response:
    """Descarga el documento anonimizado."""
    job = _require_job(job_id)
    report = _require_finished_report(job)

    # Un parcial lo dice ya en el nombre, además de en su última página y en
    # el informe: es lo primero que ve quien lo recibe.
    parcial = (
        (report.pages, report.pages_total_original)
        if report.partial and report.pages_total_original
        else None
    )
    solo_metadatos = report.treatment == "metadata_only"
    seudonimizado = report.treatment == "pseudonymize"
    extension, tipo = FORMATOS[job.formato]
    pdf_filename = download_filename(extension, partial_pages=parcial, metadata_only=solo_metadatos,
                                     pseudonymized=seudonimizado)
    headers = {
        "X-Job-Id": job.id,
        "X-Anonymization-Status": report.status,
        "X-Entities-Redacted": str(report.entities_redacted),
    }

    if output == "zip":
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(job.output_path, arcname=pdf_filename)
            if seudonimizado:
                zf.write(job.table_path, arcname=download_filename("tabla", pseudonymized=True))
            zf.writestr("report.json", report.model_dump_json(indent=2) + "\n")
            zf.writestr("informe.pdf", generar_informe_pdf(report, job.finished_at or job.created_at))
        zip_filename = download_filename("zip", partial_pages=parcial,
                                         metadata_only=solo_metadatos, pseudonymized=seudonimizado)
        return Response(
            content=buffer.getvalue(),
            media_type="application/zip",
            headers={
                **headers,
                "Content-Disposition": f'attachment; filename="{zip_filename}"',
            },
        )

    # Se envía en flujo desde el disco: con expedientes de cientos de páginas el
    # PDF de salida pesa decenas de MB y cargarlo entero en memoria por cada
    # descarga no aporta nada.
    return FileResponse(
        path=job.output_path,
        media_type=tipo,
        filename=pdf_filename,
        headers=headers,
    )


@router.get("/{job_id}/table")
async def get_job_table(job_id: str) -> Response:
    """La tabla de un documento seudonimizado, cifrada con la contrasena que se
    dio al subirlo.  Caduca y se borra con el documento."""
    job = _require_job(job_id)
    report = _require_finished_report(job)
    if report.treatment != "pseudonymize" or not job.table_path.exists():
        raise HTTPException(status_code=404, detail="Este trabajo no tiene tabla: no es de seudonimizar.")
    return FileResponse(path=job.table_path, media_type="application/octet-stream",
                        filename=download_filename("tabla", pseudonymized=True))


@router.get("/{job_id}/report.pdf")
async def get_job_report_pdf(job_id: str) -> Response:
    """Informe en PDF, en castellano, para quien no lee el JSON.  Sin ningun
    valor de los datos ocultados ni el nombre del fichero."""
    job = _require_job(job_id)
    report = _require_finished_report(job)
    pdf = generar_informe_pdf(report, job.finished_at or job.created_at)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="informe_anonimizacion.pdf"'},
    )


@router.get("/{job_id}/report", response_model=ProcessingReport)
async def get_job_report(job_id: str) -> ProcessingReport:
    """Informe completo del proceso, en JSON."""
    job = _require_job(job_id)
    report = _require_finished_report(job)
    report.input = InputFileInfo(
        content_type=job.content_type,
        size_bytes=job.size_bytes,
    )
    return report


@router.post(
    "/{job_id}/stop",
    status_code=202,
    responses={
        202: {"description": "Se está parando: entregará las páginas ya procesadas."},
        404: {"description": "Trabajo desconocido o ya borrado."},
        409: {"description": "Todavía en cola, o ya había terminado."},
    },
)
async def stop_job(job_id: str) -> Response:
    """Para el trabajo y entrega lo procesado hasta ahora.

    Es la otra intención frente a `DELETE`: «no quiero esperar más, dame lo que
    haya».  El PDF resultante contiene solo páginas COMPLETAS —la que estaba en
    curso no se incluye— y lo dicen su última página, su nombre y el informe
    (`partial: true`).

    Sin ninguna página terminada no hay nada que entregar: entonces el trabajo
    se elimina, y quien pidió la parada sabe explicarlo.
    """
    outcome = job_store.stop(job_id)
    if outcome == "missing":
        raise HTTPException(status_code=404, detail="Trabajo desconocido o ya borrado.")
    if outcome == "nothing_yet":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "nothing_processed_yet",
                "message": "El documento aun espera turno: no hay ninguna pagina "
                           "procesada que entregar.",
            },
        )
    if outcome == "too_late":
        raise HTTPException(
            status_code=409,
            detail={
                "code": "already_finished",
                "message": "El documento ya habia terminado.",
            },
        )
    return Response(status_code=202)


@router.delete(
    "/{job_id}",
    status_code=204,
    responses={
        202: {"description": "Se está procesando: se ha pedido la parada y "
                             "terminará de soltar la página en curso."},
        204: {"description": "Parado y borrado."},
        404: {"description": "Trabajo desconocido o ya borrado."},
    },
)
async def delete_job(job_id: str) -> Response:
    """Elimina el trabajo: lo para y borra sus ficheros, sin entregar nada.

    En cola o terminado el borrado es inmediato (204).  Si se está procesando
    no se puede cortar a mitad de página: se responde 202, el estado pasa a
    `stopping` y el trabajo desaparece en cuanto suelte la página que tiene
    entre manos —como mucho, el presupuesto por página—.  Pedirlo dos veces
    responde lo mismo la segunda vez.
    """
    outcome = job_store.delete(job_id)
    if outcome == "missing":
        raise HTTPException(status_code=404, detail="Trabajo desconocido o ya borrado.")
    return Response(status_code=202 if outcome == "stopping" else 204)
