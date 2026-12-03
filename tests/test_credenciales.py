"""Credenciales: nombres de usuario y contraseñas, siempre por su etiqueta.

Una contraseña puede ser cualquier cosa, asi que no hay regla de forma: la
detecta su etiqueta ("Contraseña:", "Contrasenya:", "Clave de acceso:", "Clau
d'accés:", "Password:", "PIN:", "Código de activación:"...), con el valor en la
misma linea, en la siguiente, en la celda de al lado o bajo su columna, o en
prosa ("su contraseña provisional es X").  El PIN va dentro del mismo tipo
(PASSWORD).  Al nombre de usuario se le pide ademas forma de usuario: "Usuario
registrado" no es el usuario "registrado".

Lo que fallaba (banco de credenciales, 03-12-2026): ninguna contraseña se
tapaba en ningun formato; el usuario solo con "Usuario:" en castellano y a
principio de linea; "Usuario registrado", "Clau d'accés" y las cabeceras
"Usuari Contrasenya" como dato; y en el escaneado la segunda pasada tachaba
"deberá cambiar la contraseña en el primer acceso" como usuario.
Datos inventados.
"""
from types import SimpleNamespace

import docx
import fitz
import openpyxl
import pytest

from app.services.pii.analyzer import PiiAnalyzer

CREDENCIALES = ("USER_ID", "PASSWORD")


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


def _detectado(analyzer, texto, contexto=None):
    return [(e.entity_type, texto[e.start:e.end])
            for e in analyzer.analyze(texto, mode="strict", context_text=contexto or texto)]


# --- con etiqueta, en la linea siguiente y en prosa -----------------------------------

@pytest.mark.parametrize("texto,esperado", [
    ("Usuario: jgarcia", [("USER_ID", "jgarcia")]),
    ("Login: ana.perez", [("USER_ID", "ana.perez")]),
    ("Nombre de usuario: pmartinez22", [("USER_ID", "pmartinez22")]),
    ("User ID: u48213", [("USER_ID", "u48213")]),
    ("Usuari: mlopez84", [("USER_ID", "mlopez84")]),
    ("Nom d'usuari: vferrer", [("USER_ID", "vferrer")]),
    ("Nombre de usuario:\nrsanchez", [("USER_ID", "rsanchez")]),
    ("La interesada accederá con el usuario cnavarro7 a la sede electrónica.", [("USER_ID", "cnavarro7")]),
    ("Accedirà amb l'usuari aroig91 a la seu electrònica.", [("USER_ID", "aroig91")]),
    ("Contraseña: Valencia2024!", [("PASSWORD", "Valencia2024!")]),
    ("Contrasenya: Torrent#77", [("PASSWORD", "Torrent#77")]),
    ("Clave de acceso: K9x!mP2q", [("PASSWORD", "K9x!mP2q")]),
    ("Clau d'accés: Q7w!rT5z", [("PASSWORD", "Q7w!rT5z")]),
    ("Clau d’accés: Q7w!rT5z", [("PASSWORD", "Q7w!rT5z")]),
    ("Password: Sol3dad*", [("PASSWORD", "Sol3dad*")]),
    ("PIN: 4821", [("PASSWORD", "4821")]),
    ("Codi PIN: 7395", [("PASSWORD", "7395")]),
    ("Clave provisional: Abc12345", [("PASSWORD", "Abc12345")]),
    ("Código de activación: 7Hq2-99Lm", [("PASSWORD", "7Hq2-99Lm")]),
    ("Contraseña:\nBurjassot.19", [("PASSWORD", "Burjassot.19")]),
    ("Contrasenya:\nXativa_2025", [("PASSWORD", "Xativa_2025")]),
    ("Contraseña: girasol", [("PASSWORD", "girasol")]),
    ("Le comunicamos que su usuario es lmorales y su contraseña provisional Paterna2025!, que deberá "
     "cambiar.", [("USER_ID", "lmorales"), ("PASSWORD", "Paterna2025!")]),
    ("El seu usuari és jbosch i la contrasenya provisional Gandia#31.",
     [("USER_ID", "jbosch"), ("PASSWORD", "Gandia#31")]),
    ("Datos de acceso: usuario: jgarcia, contraseña: Valencia2024!",
     [("USER_ID", "jgarcia"), ("PASSWORD", "Valencia2024!")]),
    ("Usuario: jgarcia   Contraseña: Valencia2024!",
     [("USER_ID", "jgarcia"), ("PASSWORD", "Valencia2024!")]),
])
def test_la_credencial_se_detecta_por_su_etiqueta(analyzer, texto, esperado):
    detectado = _detectado(analyzer, texto)
    for dato in esperado:
        assert dato in detectado, (texto, detectado)


def test_un_correo_como_usuario_se_tapa(analyzer):
    texto = "Usuario: laura.pons@example.com"
    assert any(v == "laura.pons@example.com" for _, v in _detectado(analyzer, texto))


@pytest.mark.parametrize("texto", [
    "El usuario deberá cambiar la contraseña en el primer acceso.",
    # Lo que lee la segunda pasada del escaneado, sin el articulo.
    "usuario deberá cambiar la contraseña en el primer acceso",
    "Contraseña: (la que usted elija)",
    "Usuario registrado",
    "Usuari registrat",
    "Consulte la clave catastral del inmueble en la Sede del Catastro.",
    "Palabras clave: subvención, alquiler, vivienda",
    "Código de clasificación - Clave: 3 - Serie: 112",
    "L'usuari haurà de canviar la contrasenya en el primer accés.",
    "Cambio de contraseña: obligatorio",
    "Tipo de usuario: administrador",
    "El usuario registrado podrá consultar el expediente.",
    "L'usuari registrat podrà consultar l'expedient.",
    "Su contraseña es personal e intransferible.",
    "Contraseña: ********",
    # Lo que ya se ha sustituido no es una credencial.
    "Usuario: [USUARIO]",
    "Contraseña: [CONTRASEÑA]",
    "Contraseña: [CONTRASENA]",
    "Usuario: [USUARIO_1]",
])
def test_lo_que_no_es_una_credencial_no_se_tapa(analyzer, texto):
    detectado = _detectado(analyzer, texto)
    assert [d for d in detectado if d[0] in CREDENCIALES + ("PERSON",)] == [], detectado


@pytest.mark.parametrize("texto", [
    "Clau d'accés: Q7w!rT5z",
    "Nom i cognoms\tUsuari\tContrasenya",
    "Nombre y apellidos\tUsuario\tContraseña",
    "Nom i cognoms Usuari Contrasenya",
])
def test_las_etiquetas_de_credenciales_no_son_personas(analyzer, texto):
    assert [d for d in _detectado(analyzer, texto) if d[0] == "PERSON"] == []


# --- en una tabla -------------------------------------------------------------------

_TABLA = ("Nombre y apellidos\tUsuario\tContraseña\n"
          "Marta Gil Soler\tmgil\tRibarroja!3\n"
          "Pau Climent Vives\tpcliment\tAlzira_2024\n")
_TAULA = ("Nom i cognoms\tUsuari\tContrasenya\n"
          "Joan Puig Ferrer\tjpuig\tCullera.55\n"
          "Neus Albert Mora\tnalbert\tSueca%21\n")


@pytest.mark.parametrize("tabla,esperado", [
    (_TABLA, [("USER_ID", "mgil"), ("PASSWORD", "Ribarroja!3"), ("USER_ID", "pcliment"),
              ("PASSWORD", "Alzira_2024")]),
    (_TAULA, [("USER_ID", "jpuig"), ("PASSWORD", "Cullera.55"), ("USER_ID", "nalbert"),
              ("PASSWORD", "Sueca%21")]),
])
def test_bajo_su_columna_cada_celda_es_una_credencial(analyzer, tabla, esperado):
    detectado = _detectado(analyzer, tabla)
    for dato in esperado:
        assert dato in detectado, detectado


def test_una_fila_suelta_se_lee_con_la_cabecera_de_la_pagina(analyzer):
    """En el escaneado cada fila de la tabla puede caer en su zona: la cabecera
    esta en el texto de la pagina."""
    fila = "Marta Gil Soler\tmgil\tRibarroja!3"
    detectado = _detectado(analyzer, fila, contexto=_TABLA)
    assert ("USER_ID", "mgil") in detectado and ("PASSWORD", "Ribarroja!3") in detectado


def test_una_tabla_de_minerU_con_cabecera_de_credenciales_conserva_las_celdas(analyzer):
    from app.services.ocr.mineru_engine import _parse_html_table_tokens

    html = ("<table><tr><td>Nombre y apellidos</td><td>Usuario</td><td>Contraseña</td></tr>"
            "<tr><td>Marta Gil Soler</td><td>mgil</td><td>Ribarroja!3</td></tr>"
            "<tr><td>Pau Climent Vives</td><td>pcliment</td><td>Alzira_2024</td></tr></table>")
    tokens = _parse_html_table_tokens(html, fitz.Rect(0, 0, 500, 60))
    pagina = "\n".join(t.text for t in tokens)
    detectado = _detectado(analyzer, pagina)
    for dato in [("USER_ID", "mgil"), ("PASSWORD", "Ribarroja!3"), ("USER_ID", "pcliment"),
                 ("PASSWORD", "Alzira_2024")]:
        assert dato in detectado, (pagina, detectado)


def test_una_tabla_de_minerU_de_rotulo_y_valor_no_cambia():
    """La tabla de un formulario ("DNI | 12345678Z") sigue saliendo como "rotulo: valor"."""
    from app.services.ocr.mineru_engine import _parse_html_table_tokens

    html = "<table><tr><td>Nombre</td><td>Teresa Navarro</td></tr><tr><td>DNI</td><td>29384751C</td></tr></table>"
    assert [t.text for t in _parse_html_table_tokens(html, fitz.Rect(0, 0, 500, 40))] == [
        "Nombre: Teresa Navarro", "DNI: 29384751C"]


# --- desmarcar -------------------------------------------------------------------------

def test_desmarcar_contrasena_deja_la_contrasena_y_tapa_el_usuario(analyzer):
    texto = "Usuario: jgarcia\nContraseña: Valencia2024!"
    detectado = _detectado(analyzer.with_disabled_types({"PASSWORD"}), texto)
    assert ("USER_ID", "jgarcia") in detectado
    assert [d for d in detectado if d[0] == "PASSWORD" or "Valencia" in d[1]] == []


def test_la_contrasena_esta_en_el_catalogo_marcada_por_defecto():
    from app.services.layout.zone_config import ALL_PII_TYPES
    from app.services.pii.entity_catalog import default_disabled_ids, entity_catalog

    catalogo = {t.id: t for t in entity_catalog()}
    assert "PASSWORD" in catalogo and "PASSWORD" in ALL_PII_TYPES
    assert "PASSWORD" not in default_disabled_ids()
    assert "PIN" in catalogo["PASSWORD"].description


def test_la_contrasena_va_en_el_grupo_de_acceso():
    from pathlib import Path

    js = Path("app/web/js/categorias.js").read_text(encoding="utf-8")
    grupo = js[js.index("Acceso y datos técnicos"):]
    grupo = grupo[:grupo.index("]")]
    assert '"PASSWORD"' in grupo and '"USER_ID"' in grupo


# --- en cada formato -------------------------------------------------------------------

_LINEAS = [
    "Usuario: jgarcia",
    "Contraseña: Valencia2024!",
    "Contrasenya:",
    "Xativa_2025",
    "El usuario deberá cambiar la contraseña en el primer acceso.",
    "Contraseña: (la que usted elija)",
    "Usuario registrado",
    "Recuerde que la clave Valencia2024! caduca a los treinta días.",
]
_SECRETOS = ["jgarcia", "Valencia2024!", "Xativa_2025", "mgil", "Ribarroja!3", "pcliment", "Alzira_2024"]
_SE_QUEDAN = ["El usuario deberá cambiar la contraseña en el primer acceso.",
              "Contraseña: (la que usted elija)", "Usuario registrado", "Nombre y apellidos", "Usuario",
              "Contraseña"]


def test_en_un_pdf_digital_se_tapan_tambien_en_la_cabecera_y_bajo_su_columna(tmp_path, analyzer):
    from app.services.pdf.redactor import redact_pdf_digital

    doc = fitz.open()
    p = doc.new_page()
    y = 40                                  # la primera linea cae en la franja de cabecera
    for linea in _LINEAS:
        p.insert_text((50, y), linea, fontsize=10)
        y += 18
    y += 20
    for x, c in zip((50, 230, 360), ("Nombre y apellidos", "Usuario", "Contraseña")):
        p.insert_text((x, y), c, fontsize=10)
    for fila in (("Marta Gil Soler", "mgil", "Ribarroja!3"), ("Pau Climent Vives", "pcliment", "Alzira_2024")):
        y += 16
        for x, c in zip((50, 230, 360), fila):
            p.insert_text((x, y), c, fontsize=10)
    entrada, salida = tmp_path / "alta.pdf", tmp_path / "s.pdf"
    doc.save(entrada)
    redact_pdf_digital(entrada, salida, "t", analyzer, "strict", True)
    texto = fitz.open(salida)[0].get_text()
    assert [s for s in _SECRETOS if s in texto] == []
    plano = " ".join(texto.split())
    assert [s for s in _SE_QUEDAN if s not in plano] == []


def test_la_cabecera_de_la_tabla_siguiente_no_es_una_fila_de_la_anterior(tmp_path, analyzer):
    """Dos tablas seguidas: la cabecera de la segunda ("Nom i cognoms | Usuari |
    Contrasenya") se tachaba como una fila de datos de la primera."""
    from app.services.pdf.redactor import redact_pdf_digital

    doc = fitz.open()
    p = doc.new_page()
    y = 300
    for cabecera, filas in (
            (("Nombre y apellidos", "Usuario", "Contraseña"),
             [("Marta Gil Soler", "mgil", "Ribarroja!3"), ("Pau Climent Vives", "pcliment", "Alzira_2024")]),
            (("Nom i cognoms", "Usuari", "Contrasenya"),
             [("Joan Puig Ferrer", "jpuig", "Cullera.55"), ("Neus Albert Mora", "nalbert", "Sueca%21")])):
        for x, c in zip((50, 230, 360), cabecera):
            p.insert_text((x, y), c, fontsize=10)
        y += 18
        for fila in filas:
            for x, c in zip((50, 230, 360), fila):
                p.insert_text((x, y), c, fontsize=10)
            y += 16
        y += 14
    entrada, salida = tmp_path / "altas.pdf", tmp_path / "s.pdf"
    doc.save(entrada)
    redact_pdf_digital(entrada, salida, "t", analyzer, "strict", True)
    texto = " ".join(fitz.open(salida)[0].get_text().split())
    assert "Nom i cognoms" in texto and "Usuari" in texto and "Contrasenya" in texto, texto
    assert [s for s in ("mgil", "Ribarroja!3", "jpuig", "Cullera.55", "nalbert", "Sueca%21") if s in texto] == []


def test_en_un_word_llevan_su_marcador(tmp_path, analyzer):
    from app.services.office.docx import anonimizar_docx
    from app.services.office.paquete import texto_de_todas_las_partes

    d = docx.Document()
    for linea in _LINEAS:
        d.add_paragraph(linea)
    t = d.add_table(rows=3, cols=3)
    for fila, valores in zip(t.rows, [("Nombre y apellidos", "Usuario", "Contraseña"),
                                      ("Marta Gil Soler", "mgil", "Ribarroja!3"),
                                      ("Pau Climent Vives", "pcliment", "Alzira_2024")]):
        for celda, v in zip(fila.cells, valores):
            celda.text = v
    entrada, salida = tmp_path / "alta.docx", tmp_path / "s.docx"
    d.save(entrada)
    anonimizar_docx(entrada, salida, analyzer, lambda e, s, f: SimpleNamespace(), "t")
    texto = texto_de_todas_las_partes(salida)
    assert [s for s in _SECRETOS if s in texto] == []
    assert "Contraseña: [CONTRASEÑA]" in texto and "Usuario: [USUARIO]" in texto
    assert [s for s in _SE_QUEDAN if s not in texto] == []


def test_en_un_texto_llevan_su_marcador(tmp_path, analyzer):
    from app.services.texto.texto import anonimizar_texto

    entrada, salida = tmp_path / "alta.txt", tmp_path / "s.txt"
    entrada.write_text("\n".join(_LINEAS) + "\n\n" + _TABLA, encoding="utf-8")
    anonimizar_texto(entrada, salida, analyzer, "t")
    texto = salida.read_text(encoding="utf-8")
    assert [s for s in _SECRETOS if s in texto] == []
    assert "Contraseña: [CONTRASEÑA]" in texto
    assert [s for s in _SE_QUEDAN if s not in texto] == []


def test_en_un_excel_las_columnas_de_usuario_y_contrasena(tmp_path, analyzer):
    from app.services.office.xlsx import anonimizar_xlsx

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Nombre y apellidos", "Usuario", "Contraseña", "Distrito"])
    ws.append(["Marta Gil Soler", "mgil", "Ribarroja!3", "Russafa"])
    ws.append(["Pau Climent Vives", "pcliment", "Alzira_2024", "Benimaclet"])
    ws2 = wb.create_sheet("Altes")
    ws2.append(["Nom i cognoms", "Usuari", "Contrasenya", "PIN"])
    ws2.append(["Joan Puig Ferrer", "jpuig", "Cullera.55", "4821"])
    entrada, salida = tmp_path / "altas.xlsx", tmp_path / "s.xlsx"
    wb.save(entrada)
    anonimizar_xlsx(entrada, salida, analyzer, lambda e, s, f: SimpleNamespace(), "t")
    valores = [str(c.value) for h in openpyxl.load_workbook(salida) for f in h.iter_rows() for c in f]
    assert [s for s in _SECRETOS + ["jpuig", "Cullera.55", "4821"] if s in valores] == []
    assert "[CONTRASEÑA]" in valores and "[USUARIO]" in valores
    assert "Russafa" in valores and "Contraseña" in valores and "Usuari" in valores


def test_en_un_csv_las_columnas_de_usuario_y_contrasena(tmp_path, analyzer):
    from app.services.texto.tabla_csv import anonimizar_csv

    entrada, salida = tmp_path / "altas.csv", tmp_path / "s.csv"
    entrada.write_text("Nombre y apellidos;Usuario;Contraseña;Distrito\r\n"
                       "Marta Gil Soler;mgil;Ribarroja!3;Russafa\r\n"
                       "Pau Climent Vives;pcliment;Alzira_2024;Benimaclet\r\n", encoding="utf-8")
    anonimizar_csv(entrada, salida, analyzer, "t")
    texto = salida.read_text(encoding="utf-8")
    assert [s for s in _SECRETOS[3:] if s in texto] == []
    assert "[CONTRASEÑA]" in texto and "Russafa" in texto


# --- seudonimizar: la contrasena no se puede recuperar ----------------------------------

def test_seudonimizar_suprime_la_contrasena_sin_guardarla(tmp_path, analyzer):
    import json

    from app.services.formatos import procesar
    from app.services.seudonimo.reconstruir import reconstruir_fichero
    from app.services.seudonimo.tabla import Cifrador, abrir_tabla

    clave = "una clave larga de prueba"
    entrada, salida, tabla = tmp_path / "e.txt", tmp_path / "s.txt", tmp_path / "t.tabla"
    entrada.write_text("Usuario: jgarcia\nContraseña: Valencia2024!\nPIN: 4821\n"
                       "Recuerde que la clave Valencia2024! caduca.\n", encoding="utf-8")
    pipeline = type("P", (), {"_analyzer": analyzer})
    informe = procesar("txt", "pseudonymize", entrada, salida, "t", pipeline, "strict", frozenset(),
                       cifrador=Cifrador(clave), tabla=tabla)
    texto = salida.read_text(encoding="utf-8")
    assert "Valencia2024!" not in texto and "4821" not in texto and "jgarcia" not in texto
    assert texto.count("[CONTRASENA]") == 3 and "[CONTRASENA_" not in texto
    assert "[USUARIO_1]" in texto
    abierta = abrir_tabla(tabla.read_bytes(), clave)
    plano = json.dumps(abierta, ensure_ascii=False)
    assert "Valencia2024!" not in plano and "4821" not in plano and "CONTRASENA" not in plano
    assert informe.pseudonym_passwords_removed == 3
    aviso = next(a for a in informe.coded_warnings if a.code == "passwords_not_recoverable")
    assert aviso.counts == {"PASSWORD": 3}
    r = reconstruir_fichero(salida.read_bytes(), "txt", abierta)
    devuelto = r.datos.decode("utf-8")
    assert "jgarcia" in devuelto and devuelto.count("[CONTRASENA]") == 3
    assert not r.no_resueltas


def test_el_aviso_de_contrasenas_suprimidas_tiene_su_frase():
    from pathlib import Path

    from app.schemas.report import CODED_WARNING_CODES

    assert "passwords_not_recoverable" in CODED_WARNING_CODES
    assert "passwords_not_recoverable:" in Path("app/web/js/texts/es.js").read_text(encoding="utf-8")
