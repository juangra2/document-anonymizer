"""La configuracion de la interfaz para la pagina: GET /interface y su logo.

Solo presentacion, ya validada (app/core/interfaz.py).  Los textos van como
datos JSON: la pagina los pone siempre como texto, nunca como HTML.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from app.core import interfaz

router = APIRouter()

_SIN_CACHE = {"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}


@router.get("/interface")
def configuracion_de_la_interfaz(response: Response) -> dict[str, Any]:
    """Título, institución, red, aviso, enlace de ayuda, contacto de soporte y si hay logo."""
    response.headers.update(_SIN_CACHE)
    return interfaz.publico()


@router.get("/interface/logo")
def logo_de_la_interfaz() -> Response:
    """El logo (PNG o JPEG), o 404 si no hay."""
    datos = interfaz.logo()
    if datos is None:
        return Response(status_code=404, headers=_SIN_CACHE)
    contenido, tipo = datos
    return Response(content=contenido, media_type=tipo, headers=_SIN_CACHE)
