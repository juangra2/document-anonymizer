import re
from pathlib import Path

from fastapi import UploadFile

from app.core.config import settings
from app.core.errors import DocumentTooLargeError


class FileTooLargeError(DocumentTooLargeError):
    pass


async def save_upload_to_path(upload: UploadFile, destination: Path) -> int:
    max_bytes = settings.max_upload_mb * 1024 * 1024
    written = 0

    with destination.open("wb") as out:
        while True:
            chunk = await upload.read(1024 * 1024)

            if not chunk:
                break

            written += len(chunk)

            if written > max_bytes:
                raise FileTooLargeError(
                    f"File exceeds max size of {settings.max_upload_mb} MB"
                )

            out.write(chunk)

    return written


DOWNLOAD_STEM = "documento_anonimizado"
# Solo se quitaron metadatos: el nombre lo dice, porque el documento sigue
# llevando los datos personales que tuviera.
METADATA_ONLY_STEM = "documento_sin_metadatos"


PSEUDONYMIZED_STEM = "documento_seudonimizado"


def download_filename(extension: str, *, partial_pages: tuple[int, int] | None = None,
                      metadata_only: bool = False, pseudonymized: bool = False) -> str:
    """Nombre GENÉRICO con el que se sirve la descarga.

    El servidor no conoce el nombre del fichero que subió el usuario y no debe
    conocerlo: en el ayuntamiento los nombres de expediente suelen llevar el
    del interesado, y ese nombre acabaría en el informe y en el disco durante
    horas.  Quien descarga desde la interfaz le pone el nombre que tiene en
    memoria; quien llama a la API directamente recibe este.
    """
    if pseudonymized:
        return f"{PSEUDONYMIZED_STEM}.{extension}"
    if metadata_only:
        return f"{METADATA_ONLY_STEM}.{extension}"
    if partial_pages:
        hasta, total = partial_pages
        return f"{DOWNLOAD_STEM}_parcial_1-{hasta}_de_{total}.{extension}"
    return f"{DOWNLOAD_STEM}.{extension}"
