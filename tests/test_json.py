"""JSON y JSON Lines: se anonimizan por claves y textos, y sale el mismo JSON.

Lo que se fija (datos inventados):
  - lectura estricta (RFC 8259): un JSON roto, con NaN, comas de más o
    comentarios se rechaza diciendo la línea y la columna; también uno
    demasiado profundo o con demasiados valores;
  - se sustituye sobre el texto original: la sangría, el orden de las claves y
    los escapes de lo que no cambia se quedan byte a byte, y la salida es un
    JSON válido con la misma estructura;
  - la clave es la pista, como la cabecera de un Excel (castellano, valenciano
    e inglés, camelCase y plurales); "nombre" solo tapa lo que tiene forma de
    nombre; los textos de frase pasan por el análisis normal; un número bajo
    una clave de dato pasa a la cadena del marcador; un id o un total no se
    tocan;
  - una clave que es un dato se cambia por un marcador numerado, para que no
    se repitan claves;
  - una lista de objetos es una tabla: una clave sin nombre conocido se
    clasifica por su contenido;
  - JSON Lines: línea a línea, con las líneas vacías y los saltos como estaban;
  - solo quitar metadatos lo devuelve tal cual;
  - seudonimizar: etiquetas numeradas, la contraseña sin tabla, y la vuelta
    exacta devuelve el fichero byte a byte, números incluidos.
"""
import json
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import JsonDemasiadoGrandeError, JsonDemasiadoProfundoError, JsonInvalidoError, error_code_for
from app.services.formatos import comprobar, reconocer
from app.services.pii.analyzer import PiiAnalyzer
from app.services.seudonimo.etiquetas import Asignador
from app.services.seudonimo.reconstruir import reconstruir_fichero
from app.services.texto.datos_json import anonimizar_json, leer_json, misma_estructura
from app.services.texto.texto import solo_metadatos_texto

PERSONAS = [
    ("Teresa Navarro Gil", "29384751C", "676410293", "teresa.navarro@correo.es"),
    ("Vicent Ferrer Alandí", "48105627T", "963528104", "vicent.ferrer@correo.es"),
    ("Marina Soler Pastor", "73021984C", "611203945", "marina.soler@correo.es"),
    ("Lucía Ferrando Climent", "53810247E", "654218937", "lucia.ferrando@correo.es"),
]


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


def _anonimizar(tmp_path: Path, analyzer, texto: str, nombre: str = "e.json", asignador=None,
                codificacion: str = "utf-8"):
    entrada, salida = tmp_path / nombre, tmp_path / f"s_{nombre}"
    entrada.write_bytes(texto.encode(codificacion))
    formato = "jsonl" if nombre.endswith(("jsonl", "ndjson")) else "json"
    informe = anonimizar_json(entrada, salida, analyzer, "t", "strict", formato, asignador)
    return salida.read_bytes().decode(codificacion), informe


# --- lectura --------------------------------------------------------------------

@pytest.mark.parametrize("texto, linea, columna", [
    ('{"a": 1,}', 1, 9),
    ('{\n  "a": NaN\n}', 2, 8),
    ('{\n  // comentario\n  "a": 1\n}', 2, 3),
    ("{'a': 1}", 1, 2),
    ('{"a": 01}', 1, 8),
    ('{"a": "sin cerrar}', 1, 7),
    ('{"a": 1} {"b": 2}', 1, 10),
    ('', 1, 1),
])
def test_un_json_mal_escrito_se_rechaza_con_su_linea_y_columna(texto, linea, columna):
    with pytest.raises(JsonInvalidoError) as error:
        leer_json(texto)
    assert (error.value.datos["line"], error.value.datos["column"]) == (linea, columna)
    assert error_code_for(error.value) == "json_invalid"


def test_profundidad_maxima():
    leer_json("[" * 64 + "]" * 64)
    with pytest.raises(JsonDemasiadoProfundoError) as error:
        leer_json("[" * 65 + "]" * 65)
    assert error_code_for(error.value) == "json_too_deep" and error.value.datos["limit_depth"] == 64
    # Hostil: diez mil niveles se rechazan sin agotar la pila.
    with pytest.raises(JsonDemasiadoProfundoError):
        leer_json("[" * 10000 + "]" * 10000)


def test_demasiados_valores(monkeypatch):
    monkeypatch.setattr(settings, "max_office_cells", 10)
    with pytest.raises(JsonDemasiadoGrandeError) as error:
        leer_json(json.dumps(list(range(11))))
    assert error_code_for(error.value) == "json_too_large"


def test_json_lines_dice_la_linea_que_falla():
    with pytest.raises(JsonInvalidoError) as error:
        leer_json('{"a": 1}\n\n{"b": 2\n{"c": 3}\n', lineas=True)
    assert error.value.datos["line"] == 3


def test_reconocer_y_comprobar(tmp_path):
    for nombre, formato in (("a.json", "json"), ("a.JSONL", "jsonl"), ("a.ndjson", "jsonl")):
        ruta = tmp_path / nombre
        ruta.write_text('{"a": 1}\n', encoding="utf-8")
        assert reconocer(ruta, nombre) == formato
        comprobar(ruta, formato)
    roto = tmp_path / "roto.json"
    roto.write_text('{"a": }', encoding="utf-8")
    with pytest.raises(JsonInvalidoError):
        comprobar(roto, reconocer(roto, "roto.json"))


# --- anonimizar -------------------------------------------------------------------

FICHA = """{
  "id": 4821,
  "solicitante": {
    "nombre": "Teresa Navarro Gil",
    "dni": "29384751C",
    "telefono": 676410293,
    "email": "teresa.navarro@correo.es",
    "fechaNacimiento": "1984-03-12"
  },
  "acceso": {"usuario": "tnavarro84", "password": "Xativa_2025!"},
  "observaciones": "Llamó Vicent Ferrer Alandí para aportar la escritura del local.",
  "estado": "en tramite",
  "pagina": 1,
  "urgente": false,
  "notas": null
}
"""


def test_por_claves_y_textos_y_sale_el_mismo_json(tmp_path, analyzer):
    salida, informe = _anonimizar(tmp_path, analyzer, FICHA)
    datos = json.loads(salida)
    assert misma_estructura(json.loads(FICHA), datos)
    s = datos["solicitante"]
    assert s["nombre"] == "[NOMBRE]" and s["dni"] == "[DNI]" and s["email"] == "[CORREO]"
    assert s["telefono"] == "[TELÉFONO]"                        # el número pasa a cadena
    assert s["fechaNacimiento"] == "[FECHA DE NACIMIENTO]"
    assert datos["acceso"] == {"usuario": "[USUARIO]", "password": "[CONTRASEÑA]"}
    assert "Vicent Ferrer" not in datos["observaciones"] and "escritura del local" in datos["observaciones"]
    # Lo técnico no se toca.
    assert (datos["id"], datos["estado"], datos["pagina"], datos["urgente"], datos["notas"]) == \
        (4821, "en tramite", 1, False, None)
    for persona in PERSONAS[:2]:
        assert persona[0] not in salida and persona[1] not in salida
    # La forma: mismas líneas, solo cambian las que llevan datos.
    for antes, despues in zip(FICHA.splitlines(), salida.splitlines()):
        if not any(v in antes for v in ("Teresa", "2938", "6764", "teresa", "1984", "tnavarro", "Xativa",
                                        "Vicent")):
            assert antes == despues
    assert informe.entities_by_type["PHONE_NUMBER"] == 1 and informe.document_type == "json"
    assert any(c["header"] == "solicitante.dni" and c["type"] == "ES_DNI" for c in informe.replaced_columns)


def test_nombre_solo_tapa_lo_que_tiene_forma_de_nombre(tmp_path, analyzer):
    texto = json.dumps({"departamento": {"nombre": "Licencias de obra"}, "tramite": {"name": "Alta en el padrón"},
                        "interesada": {"nombre": "Marina Soler Pastor"}}, ensure_ascii=False, indent=2)
    datos = json.loads(_anonimizar(tmp_path, analyzer, texto)[0])
    assert datos["departamento"]["nombre"] == "Licencias de obra"
    assert datos["tramite"]["name"] == "Alta en el padrón"
    assert datos["interesada"]["nombre"] == "[NOMBRE]"


@pytest.mark.parametrize("clave, tipo", [
    ("fechaNacimiento", "[FECHA DE NACIMIENTO]"), ("FECHA-NACIMIENTO", "[FECHA DE NACIMIENTO]"),
    ("first_name", "[NOMBRE]"), ("lastName", "[NOMBRE]"), ("cognoms", "[NOMBRE]"),
    ("telèfon", "[TELÉFONO]"), ("mobilePhone", "[TELÉFONO]"), ("telefonos", "[TELÉFONO]"),
    ("birth_date", "[FECHA DE NACIMIENTO]"), ("zipCode", "[CÓDIGO POSTAL]"), ("pwd", "[CONTRASEÑA]"),
    ("username", "[USUARIO]"), ("home_address", "[DIRECCIÓN]"), ("correu", "[CORREO]"),
])
def test_claves_en_valenciano_ingles_camelcase_y_plural(tmp_path, analyzer, clave, tipo):
    valores = {"[FECHA DE NACIMIENTO]": "12/03/1984", "[NOMBRE]": "Navarro", "[TELÉFONO]": "676410293",
               "[CÓDIGO POSTAL]": "46001", "[CONTRASEÑA]": "Xativa_2025!", "[USUARIO]": "tnavarro84",
               "[DIRECCIÓN]": "Carrer de la Pau 7", "[CORREO]": "teresa.navarro@correo.es"}
    valor = valores[tipo]
    datos = json.loads(_anonimizar(tmp_path, analyzer, json.dumps({clave: valor}, ensure_ascii=False))[0])
    assert datos[clave] == tipo


def test_lista_de_cadenas_bajo_una_clave_de_dato(tmp_path, analyzer):
    texto = '{"telefonos": ["676410293", 963528104], "etiquetas": ["urgente", "obra menor"]}'
    datos = json.loads(_anonimizar(tmp_path, analyzer, texto)[0])
    assert datos == {"telefonos": ["[TELÉFONO]", "[TELÉFONO]"], "etiquetas": ["urgente", "obra menor"]}


def test_ids_y_totales_numericos_no_se_tocan(tmp_path, analyzer):
    texto = '{"user_id": 4821, "total": 963528104, "results": [{"id": 1, "userId": 77}], "next": null}'
    salida, _ = _anonimizar(tmp_path, analyzer, texto)
    assert salida == texto


def test_lista_de_objetos_es_una_tabla_y_se_clasifica_por_contenido(tmp_path, analyzer):
    filas = [{"ref": f"R-{n}", "doc": dni, "importe": 120 + n} for n, (_, dni, _, _) in enumerate(PERSONAS)]
    texto = json.dumps({"registros": filas}, indent=1)
    datos = json.loads(_anonimizar(tmp_path, analyzer, texto)[0])
    assert all(f["doc"] == "[DNI]" for f in datos["registros"])
    assert [f["ref"] for f in datos["registros"]] == [f["ref"] for f in filas]
    assert [f["importe"] for f in datos["registros"]] == [f["importe"] for f in filas]


def test_claves_que_son_datos_llevan_marcador_numerado(tmp_path, analyzer):
    texto = json.dumps({PERSONAS[0][1]: {"plazas": 2}, PERSONAS[1][1]: {"plazas": 1},
                        PERSONAS[2][3]: 3, "total": 6})
    salida, _ = _anonimizar(tmp_path, analyzer, texto)
    datos = json.loads(salida)
    assert list(datos) == ["[DNI_1]", "[DNI_2]", "[CORREO_1]", "total"]
    assert datos["[DNI_1]"] == {"plazas": 2}
    assert PERSONAS[0][1] not in salida


def test_el_valor_de_una_clave_se_busca_tambien_en_los_demas_textos(tmp_path, analyzer):
    texto = json.dumps({"dni": PERSONAS[3][1], "ref": f"Exp. {PERSONAS[3][1]}"})
    datos = json.loads(_anonimizar(tmp_path, analyzer, texto)[0])
    assert PERSONAS[3][1] not in json.dumps(datos)


def test_escapes_dentro_y_fuera_del_dato(tmp_path, analyzer):
    texto = '{"nombre": "Luc\\u00eda Ferrando Climent", "lema": "Dijo \\"hola\\" y se fue\\n", "x": "\\u00e9"}'
    salida, _ = _anonimizar(tmp_path, analyzer, texto)
    assert salida == '{"nombre": "[NOMBRE]", "lema": "Dijo \\"hola\\" y se fue\\n", "x": "\\u00e9"}'


def test_una_casilla_desmarcada_se_respeta(tmp_path, analyzer):
    texto = '{"telefono": 676410293, "dni": "29384751C"}'
    datos = json.loads(_anonimizar(tmp_path, analyzer.with_disabled_types({"PHONE_NUMBER"}), texto)[0])
    assert datos == {"telefono": 676410293, "dni": "[DNI]"}


def test_sin_datos_sale_identico(tmp_path, analyzer):
    texto = '{\r\n\t"version": "2.1",\r\n\t"items": [1, 2.5e3, -0.0, true],\r\n\t"vacio": {}\r\n}\r\n'
    salida, informe = _anonimizar(tmp_path, analyzer, texto)
    assert salida == texto and informe.entities_redacted == 0


def test_otra_codificacion_y_bom(tmp_path, analyzer):
    texto = '﻿{"nombre": "Lucía Ferrando Climent", "municipio": "València"}'
    entrada, salida = tmp_path / "b.json", tmp_path / "s_b.json"
    entrada.write_bytes(texto.encode("utf-8"))
    anonimizar_json(entrada, salida, analyzer, "t")
    leido = salida.read_bytes()
    assert leido.startswith(b"\xef\xbb\xbf") and json.loads(leido.decode("utf-8-sig"))["municipio"] == "València"


def test_json_lines(tmp_path, analyzer):
    lineas = [json.dumps({"nombre": n, "dni": d, "tel": t}, ensure_ascii=False) for n, d, t, _ in PERSONAS[:3]]
    texto = lineas[0] + "\r\n\r\n" + "\r\n".join(lineas[1:]) + "\r\n"
    salida, informe = _anonimizar(tmp_path, analyzer, texto, "e.jsonl")
    partes = salida.split("\r\n")
    assert partes[1] == "" and len(partes) == len(texto.split("\r\n"))
    filas = [json.loads(p) for p in partes if p]
    assert all(f == {"nombre": "[NOMBRE]", "dni": "[DNI]", "tel": "[TELÉFONO]"} for f in filas)
    assert informe.document_type == "jsonl"


def test_solo_metadatos_lo_devuelve_tal_cual(tmp_path):
    entrada, salida = tmp_path / "e.json", tmp_path / "s.json"
    entrada.write_text(FICHA, encoding="utf-8")
    informe = solo_metadatos_texto(entrada, salida, "t", "json")
    assert salida.read_bytes() == entrada.read_bytes() and informe.document_type == "json"


# --- seudonimizar ---------------------------------------------------------------------

def test_seudonimizar_y_vuelta_exacta(tmp_path, analyzer):
    texto = json.dumps({"solicitante": {"nombre": "Teresa Navarro Gil", "dni": "29384751C", "telefono": 676410293,
                                        "apodo": "Lucía"},
                        "otra": {"nombre": "Lucía Ferrando Climent", "telefono": "676 410 293"},
                        PERSONAS[1][1]: True,
                        "nota": "Teresa Navarro Gil aporta la escritura."}, indent=2)
    asignador = Asignador()
    salida, informe = _anonimizar(tmp_path, analyzer, texto, asignador=asignador)
    datos = json.loads(salida)
    assert datos["solicitante"]["nombre"] == "[PERSONA_1]" and datos["solicitante"]["telefono"] == "[TELEFONO_1]"
    assert datos["otra"]["telefono"] == "[TELEFONO_1]"            # el mismo teléfono, la misma etiqueta
    assert "[DNI_2]" in datos and "[PERSONA_1]" in datos["nota"]
    tabla = asignador.tabla("json", salida.encode("utf-8"))
    vuelta = reconstruir_fichero(salida.encode("utf-8"), "json", tabla)
    assert vuelta.exacta and vuelta.datos == texto.encode("utf-8")


def test_vuelta_exacta_con_escapes(tmp_path, analyzer):
    texto = '{"nombre": "Luc\\u00eda Ferrando Climent", "tel\\u00e9fono": 676410293}\n'
    asignador = Asignador()
    salida, _ = _anonimizar(tmp_path, analyzer, texto, asignador=asignador)
    tabla = asignador.tabla("json", salida.encode("utf-8"))
    assert reconstruir_fichero(salida.encode("utf-8"), "json", tabla).datos == texto.encode("utf-8")


def test_seudonimizar_json_lines_y_contrasena(tmp_path, analyzer):
    texto = ('{"usuario": "tnavarro84", "password": "Xativa_2025!", "tel": 676410293}\n'
             '{"usuario": "vferrer", "password": "Russafa*99", "tel": 963528104}\n')
    asignador = Asignador()
    salida, informe = _anonimizar(tmp_path, analyzer, texto, "e.jsonl", asignador=asignador)
    filas = [json.loads(l) for l in salida.splitlines()]
    assert [f["password"] for f in filas] == ["[CONTRASENA]", "[CONTRASENA]"]
    assert asignador.suprimidos == {"PASSWORD": 2}
    tabla = asignador.tabla("jsonl", salida.encode("utf-8"))
    assert "Xativa" not in json.dumps(tabla)
    vuelta = reconstruir_fichero(salida.encode("utf-8"), "jsonl", tabla)
    filas = [json.loads(l) for l in vuelta.datos.decode("utf-8").splitlines()]
    assert filas[0] == {"usuario": "tnavarro84", "password": "[CONTRASENA]", "tel": 676410293}


def test_vuelta_tolerante_deja_un_json_valido(tmp_path, analyzer):
    texto = '{"nombre": "Teresa Navarro Gil", "dni": "29384751C"}'
    asignador = Asignador()
    salida, _ = _anonimizar(tmp_path, analyzer, texto, asignador=asignador)
    tabla = asignador.tabla("json", salida.encode("utf-8"))
    # Un modelo lo devuelve con otra forma y una comilla en el texto.
    editado = '{"resumen": "Solicita [PERSONA_1] (\\"DNI\\": [DNI_1])"}'
    vuelta = reconstruir_fichero(editado.encode("utf-8"), "json", tabla)
    assert json.loads(vuelta.datos)["resumen"] == 'Solicita Teresa Navarro Gil ("DNI": 29384751C)'


# --- por la cola ------------------------------------------------------------------------

from io import BytesIO  # noqa: E402
import time  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _esperar(job_id: str, segundos: float = 120) -> dict:
    fin = time.time() + segundos
    while time.time() < fin:
        estado = client.get(f"/jobs/{job_id}").json()
        if estado["status"] in ("completed", "failed"):
            return estado
        time.sleep(0.3)
    raise AssertionError("no termino")


@pytest.mark.parametrize("nombre, tipo", [("ficha.json", "application/json"), ("filas.ndjson", "")])
def test_por_la_cola_un_json_vuelve_json(nombre, tipo):
    r = client.post("/jobs", files={"file": (nombre, BytesIO(FICHA.replace("\n", " ").encode("utf-8") + b"\n"),
                                             tipo)})
    assert r.status_code == 202, r.text
    estado = _esperar(r.json()["job_id"])
    assert estado["status"] in ("completed", "completed_with_warnings"), estado
    descarga = client.get(f"/jobs/{r.json()['job_id']}/result")
    extension = ".jsonl" if nombre.endswith("ndjson") else ".json"
    assert extension in descarga.headers["content-disposition"]
    assert "Teresa" not in descarga.content.decode("utf-8")
    json.loads(descarga.content.decode("utf-8"))
    assert client.get(f"/jobs/{r.json()['job_id']}/report.pdf").status_code == 200


def test_por_la_cola_un_json_roto_dice_donde():
    r = client.post("/jobs", files={"file": ("roto.json", BytesIO(b'{\n  "a": 1,\n}'), "application/json")})
    assert r.status_code == 400
    detalle = r.json()["detail"]
    assert (detalle["code"], detalle["line"], detalle["column"]) == ("json_invalid", 3, 1)


def test_por_la_cola_un_json_se_puede_seudonimizar(monkeypatch):
    monkeypatch.setattr(settings, "pseudonymization_enabled", True)
    r = client.post("/jobs?treatment=pseudonymize", data={"password": "clave-larga-de-prueba"},
                    files={"file": ("ficha.json", BytesIO(FICHA.encode("utf-8")), "application/json")})
    assert r.status_code == 202, r.text
    estado = _esperar(r.json()["job_id"])
    assert estado["status"] != "failed", estado
    texto = client.get(f"/jobs/{r.json()['job_id']}/result").content.decode("utf-8")
    assert "[PERSONA_1]" in texto and "Teresa" not in texto


@pytest.mark.parametrize("clave", ["lastName", "last_name", "familyName", "givenName", "fullName", "first_name"])
def test_clave_de_nombre_concreta_no_pide_que_el_valor_parezca_persona(tmp_path, analyzer, clave):
    """«last name» dice de quien es el nombre: dos apellidos solos tambien se tapan,
    aunque ninguno este en el diccionario."""
    texto = json.dumps({"items": [{clave: "Ferrandis Alcover"}, {clave: "Quilis Benlloch"}]})
    datos = json.loads(_anonimizar(tmp_path, analyzer, texto)[0])
    assert [x[clave] for x in datos["items"]] == ["[NOMBRE]", "[NOMBRE]"]
