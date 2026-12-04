"""El fichero de configuración de la interfaz (interfaz.toml).

Solo presentación: el título, la institución, el contacto de soporte, la red,
un aviso, un enlace de ayuda y un logo.  Un fichero que falta o está mal
escrito nunca tumba el servicio: lo que está mal vuelve a su valor por
defecto, lo demás se aplica, y el registro y /health dicen qué y por qué.
"""
import os
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core import interfaz
from app.main import app

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15"
       b"\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")

BIEN = """
titulo = "Anonimizador municipal"
institucion = "Ajuntament de Prova"
red = "la red municipal"
aviso = "Uso interno."
enlace_ayuda = "https://intranet.ejemplo.es/guia"
logo = "logo.png"

[soporte]
nombre = "el Servei d'Informàtica"
correo = "soporte@ejemplo.es"
telefono = "+34 960 00 00 00"
enlace = "https://soporte.ejemplo.es"
"""


@pytest.fixture
def carpeta(tmp_path, monkeypatch):
    ruta = tmp_path / "interfaz.toml"
    monkeypatch.setattr(interfaz.settings, "interface_config", str(ruta))
    interfaz.olvidar()
    yield tmp_path
    interfaz.olvidar()


def _escribir(carpeta, texto: str) -> None:
    ruta = carpeta / "interfaz.toml"
    ruta.write_text(texto, encoding="utf-8")
    # Que la fecha cambie aunque el sistema de ficheros la redondee.
    t = time.time() + 5 + len(texto) % 97
    os.utime(ruta, (t, t))


# --- lectura y validación ----------------------------------------------------

def test_sin_fichero_todo_por_defecto_y_sin_avisos(carpeta):
    assert interfaz.publico() == interfaz.publico_por_defecto()
    assert interfaz.publico()["institucion"] == "Universitat de València"
    assert interfaz.publico()["logo"] is False
    assert interfaz.avisos() == []


def test_un_fichero_bien_escrito_se_aplica_entero(carpeta):
    (carpeta / "logo.png").write_bytes(PNG)
    _escribir(carpeta, BIEN)
    p = interfaz.publico()
    assert p["titulo"] == "Anonimizador municipal"
    assert p["institucion"] == "Ajuntament de Prova"
    assert p["red"] == "la red municipal"
    assert p["aviso"] == "Uso interno."
    assert p["enlace_ayuda"] == "https://intranet.ejemplo.es/guia"
    assert p["soporte"] == {"nombre": "el Servei d'Informàtica", "correo": "soporte@ejemplo.es",
                            "telefono": "+34 960 00 00 00", "enlace": "https://soporte.ejemplo.es"}
    assert p["logo"] is True
    assert interfaz.avisos() == []


def test_un_toml_que_no_se_puede_leer_deja_todo_por_defecto_y_dice_donde(carpeta):
    _escribir(carpeta, 'titulo = "sin cerrar\ninstitucion = "X"\n')
    assert interfaz.publico() == interfaz.publico_por_defecto()
    [aviso] = interfaz.avisos()
    assert "interfaz.toml" in aviso and "línea 1" in aviso


def test_un_campo_mal_vuelve_a_su_valor_y_el_resto_se_aplica(carpeta):
    _escribir(carpeta, """
titulo = 42
institucion = "Ajuntament de Prova"
enlace_ayuda = "javascript:alert(1)"
color = "rojo"
[soporte]
correo = "esto no es un correo"
telefono = "llamad a Pepe"
nombre = "el CAU"
""")
    p = interfaz.publico()
    defecto = interfaz.publico_por_defecto()
    assert p["institucion"] == "Ajuntament de Prova"
    assert p["soporte"]["nombre"] == "el CAU"
    assert p["titulo"] == defecto["titulo"]
    assert p["enlace_ayuda"] == ""
    assert p["soporte"]["correo"] == "" and p["soporte"]["telefono"] == ""
    texto = " ".join(interfaz.avisos())
    for campo in ("titulo", "enlace_ayuda", "color", "correo", "telefono"):
        assert campo in texto, campo
    assert len(interfaz.avisos()) == 5


def test_demasiado_largo_o_vacio_tampoco_vale(carpeta):
    _escribir(carpeta, f'titulo = "   "\ninstitucion = "{"x" * 500}"\n')
    assert interfaz.publico()["titulo"] == interfaz.publico_por_defecto()["titulo"]
    assert interfaz.publico()["institucion"] == interfaz.publico_por_defecto()["institucion"]
    assert len(interfaz.avisos()) == 2


def test_caracteres_de_control_y_de_direccion_fuera(carpeta):
    _escribir(carpeta, 'institucion = "Ajuntament\\u0007 de\\u202e Prova\\nSegunda"\n')
    assert interfaz.publico()["institucion"] == "Ajuntament de Prova Segunda"


def test_el_html_se_guarda_tal_cual_como_texto(carpeta):
    """El servidor no lo interpreta ni lo «limpia»: la página lo pone como texto."""
    _escribir(carpeta, 'aviso = "<img src=x onerror=alert(1)>"\n')
    assert interfaz.publico()["aviso"] == "<img src=x onerror=alert(1)>"
    assert interfaz.avisos() == []


@pytest.mark.parametrize("contenido, motivo", [
    (None, "no existe"),
    (b"GIF89a" + b"\x00" * 20, "PNG ni JPEG"),
    (b"\x89PNG\r\n\x1a\n" + b"\x00" * (600 * 1024), "512 KB"),
], ids=["no_existe", "gif", "grande"])
def test_un_logo_que_no_vale_se_ignora(carpeta, contenido, motivo):
    if contenido is not None:
        (carpeta / "logo.png").write_bytes(contenido)
    _escribir(carpeta, 'logo = "logo.png"\n')
    assert interfaz.publico()["logo"] is False
    assert motivo in " ".join(interfaz.avisos())


def test_el_logo_no_puede_salir_de_su_carpeta(carpeta):
    (carpeta.parent / "fuera.png").write_bytes(PNG)
    _escribir(carpeta, 'logo = "../fuera.png"\n')
    assert interfaz.publico()["logo"] is False and interfaz.avisos()


def test_se_relee_al_cambiar_sin_reiniciar(carpeta):
    _escribir(carpeta, 'institucion = "Primera"\n')
    assert interfaz.publico()["institucion"] == "Primera"
    _escribir(carpeta, 'institucion = "Segunda versión"\n')
    assert interfaz.publico()["institucion"] == "Segunda versión"
    (carpeta / "interfaz.toml").unlink()
    assert interfaz.publico() == interfaz.publico_por_defecto()


def test_una_carpeta_en_lugar_del_fichero_no_rompe_nada(carpeta):
    (carpeta / "interfaz.toml").mkdir()
    assert interfaz.publico() == interfaz.publico_por_defecto()
    assert "carpeta" in " ".join(interfaz.avisos())


# --- servidor ----------------------------------------------------------------

def test_la_api_da_la_configuracion_y_el_logo(carpeta):
    (carpeta / "logo.png").write_bytes(PNG)
    _escribir(carpeta, BIEN)
    client = TestClient(app)
    r = client.get("/interface")
    assert r.status_code == 200 and r.json()["institucion"] == "Ajuntament de Prova"
    logo = client.get("/interface/logo")
    assert logo.status_code == 200 and logo.content == PNG
    assert logo.headers["content-type"] == "image/png"
    assert logo.headers["x-content-type-options"] == "nosniff"


def test_sin_logo_la_api_responde_404(carpeta):
    assert TestClient(app).get("/interface/logo").status_code == 404


def test_health_lo_avisa_sin_dejar_de_estar_listo(carpeta):
    _escribir(carpeta, "titulo = 42\n")
    datos = TestClient(app).get("/health").json()
    assert any("interfaz.toml" in i for i in datos["issues"])
    assert datos["interface_config"]["ok"] is False
    # Un fallo de presentacion no cambia si el servicio esta listo ni su estado.
    interfaz.olvidar()
    (carpeta / "interfaz.toml").unlink()
    limpio = TestClient(app).get("/health").json()
    assert (datos["ready"], datos["status"]) == (limpio["ready"], limpio["status"])


def test_el_informe_pdf_lleva_la_institucion_escapada(carpeta):
    import fitz

    from tests.test_informe_pdf import _informe
    from app.services.informe_pdf import _html, generar_informe_pdf

    _escribir(carpeta, 'institucion = "Ajuntament <b>de</b> Prova"\n')
    fecha = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    html = _html(_informe(), fecha)
    assert "Ajuntament &lt;b&gt;de&lt;/b&gt; Prova" in html and "<b>de</b>" not in html
    pdf = fitz.open(stream=generar_informe_pdf(_informe(), fecha), filetype="pdf")
    assert "Ajuntament <b>de</b> Prova ·" in pdf[0].get_text()


def test_el_ejemplo_del_repositorio_se_lee_sin_avisos(tmp_path, monkeypatch):
    """El ejemplo que se entrega tiene que ser válido tal cual."""
    from pathlib import Path

    ejemplo = Path(__file__).resolve().parents[1] / "config" / "interfaz.ejemplo.toml"
    destino = tmp_path / "interfaz.toml"
    destino.write_text(ejemplo.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(interfaz.settings, "interface_config", str(destino))
    interfaz.olvidar()
    try:
        assert [a for a in interfaz.avisos() if "logo" not in a] == []
        assert interfaz.publico()["institucion"] != interfaz.publico_por_defecto()["institucion"]
    finally:
        interfaz.olvidar()
