"""Tickets de soporte en texto plano: conversaciones entre quien pide ayuda y el
servicio ("Usuario: ...", "Soporte: ...").

Lo que fallaba (tickets reales de una diputacion, 21-12-2026):
  - fugas: el nombre de pila en saludos y firmas ("Hola X,", "Un saludo, X",
    la firma sola en su linea), nombres en mayusculas con "DE LOS" o tras otras
    palabras en mayusculas, "APELLIDOS, NOMBRE" cuando un apellido es tambien
    nombre de pila, el apellido escrito en minuscula, un expediente con forma de
    DNI en la frase, fechas sin año, con mes abreviado, año con punto o dia de la
    semana delante, y las credenciales de una reunion;
  - de mas: "Usuario:" como si fuera el campo del nombre de usuario, saludos,
    siglas de servicios y trazas de error como personas, y un codigo de
    documento entre corchetes como pasaporte.
Datos inventados, con la misma forma que los reales.
"""
from pathlib import Path

import pytest

from app.services.pii.analyzer import PiiAnalyzer, _no_es_lo_que_parece
from app.services.pii.models import PiiEntity
from app.services.texto.texto import anonimizar_texto


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


def _salida(tmp_path: Path, analyzer, texto: str) -> str:
    entrada, salida = tmp_path / "ticket.txt", tmp_path / "ticket_salida.txt"
    entrada.write_text(texto, encoding="utf-8")
    anonimizar_texto(entrada, salida, analyzer, "t")
    return salida.read_text(encoding="utf-8")


def _detectado(analyzer, texto):
    return [(e.entity_type, texto[e.start:e.end])
            for e in analyzer.analyze(texto, mode="strict", context_text=texto)]


def _ticket(*turnos: str) -> str:
    return ("Asunto: No puedo acceder al padrón\nDepartamento: Informática | Tema: Sistemas\n\n"
            + "\n\n".join(turnos) + "\n")


# --- 1. nombres -------------------------------------------------------------------------

@pytest.mark.parametrize("turno, nombre", [
    ("Soporte: Hola Nuria,\nya tiene acceso.", "Nuria"),
    ("Soporte: Buenos días Lidia\nya está resuelto.", "Lidia"),
    ("Soporte: Buenas tardes, Ramiro:\nle confirmo el alta.", "Ramiro"),
    ("Soporte: Ya está resuelto.\nUn saludo, Ramiro", "Ramiro"),
    ("Usuario: Lo pruebo y le digo.\nGracias,\nTeo", "Teo"),
    ("Soporte: Le adjunto el manual.\nLoren", "Loren"),
])
def test_nombre_de_pila_en_saludos_y_firmas(tmp_path, analyzer, turno, nombre):
    salida = _salida(tmp_path, analyzer, _ticket(turno, "Usuario: De acuerdo."))
    assert nombre not in salida and "[NOMBRE]" in salida


@pytest.mark.parametrize("turno, queda", [
    ("Soporte: Hola,\nya tiene acceso.", "Hola,"),
    ("Soporte: Buenos días,\nya tiene acceso.", "Buenos días,"),
    ("Soporte: Hola equipo,\nya tiene acceso.", "Hola equipo,"),
    ("Soporte: Hola CAU,\nse ha caído el servidor.", "Hola CAU,"),
    ("Soporte: Ya está.\nUn saludo,\nEl equipo de Sistemas", "El equipo de Sistemas"),
])
def test_un_saludo_sin_nombre_se_queda(tmp_path, analyzer, turno, queda):
    assert queda in _salida(tmp_path, analyzer, _ticket(turno))


def test_el_saludo_no_entra_en_el_nombre(tmp_path, analyzer):
    salida = _salida(tmp_path, analyzer, _ticket("Soporte: Hola Nuria, ya tiene acceso."))
    assert "Hola [NOMBRE]," in salida


@pytest.mark.parametrize("frase, nombre, queda", [
    # "DE LOS" en mayusculas contaba como dos palabras del nombre.
    ("Hay que dar de alta a MARÍA DE LOS ÁNGELES RUBIO TALENS en el padrón.",
     "MARÍA DE LOS ÁNGELES RUBIO TALENS", "en el padrón"),
    # Tras otras palabras en mayusculas, el ultimo apellido se quedaba fuera.
    ("ALTA DE USUARIO ALBERTO SAN JUAN BELDA", "ALBERTO SAN JUAN BELDA", "ALTA DE USUARIO"),
    # "APELLIDOS, NOMBRE" cuando un apellido es tambien nombre de pila (ARNAU, LEON).
    ("El usuario GÓMEZ ARNAU, LUIS no tiene acceso.", "GÓMEZ ARNAU, LUIS", "no tiene acceso"),
    ("El usuario LEÓN ESCRIVÁ, PABLO no tiene acceso.", "LEÓN ESCRIVÁ, PABLO", "no tiene acceso"),
    # El apellido en minuscula.
    ("Lo ha pedido Antonio Ferrer gisbert esta mañana.", "Antonio Ferrer gisbert", "esta mañana"),
])
def test_nombres_completos(tmp_path, analyzer, frase, nombre, queda):
    salida = _salida(tmp_path, analyzer, _ticket("Usuario: " + frase))
    for palabra in nombre.replace(",", "").split():
        if palabra not in ("DE", "LOS"):
            assert palabra not in salida, palabra
    assert queda in salida


def test_apellidos_nombre_en_minusculas_sigue_sin_unir_dos_personas(analyzer):
    texto = "Votan a favor García Lluch, Ana Pérez Sanz y Pedro Gil Mora."
    personas = [v for t, v in _detectado(analyzer, texto) if t == "PERSON"]
    assert "García Lluch, Ana" not in personas


# --- 2. expediente --------------------------------------------------------------------

@pytest.mark.parametrize("frase, valor", [
    ("revisamos el expediente 2741583K ayer.", "2741583K"),
    ("en el expediente nº 2023/00412 consta.", "2023/00412"),
    ("Sobre el exp. 58213-B, le informo.", "58213-B"),
])
def test_codigo_tras_expediente_es_numero_de_expediente(analyzer, frase, valor):
    assert ("CASE_NUMBER", valor) in _detectado(analyzer, frase)


@pytest.mark.parametrize("frase", [
    "Los expedientes de 2023 están cerrados.",
    "El expediente de alta está en trámite.",
])
def test_expediente_sin_codigo_no_es_nada(analyzer, frase):
    assert not [t for t, _ in _detectado(analyzer, frase) if t == "CASE_NUMBER"]


# --- 3. fechas ------------------------------------------------------------------------

@pytest.mark.parametrize("frase, fecha", [
    ("Le llamamos el lunes día 1 de junio por la mañana.", "lunes día 1 de junio"),
    ("La cita es el Miercoles 27 de Marzo en la sede.", "Miercoles 27 de Marzo"),
    ("Quedamos el jueves 13 de junio.", "jueves 13 de junio"),
    ("Lo tendrá listo el 29/9 sin falta.", "29/9"),
    ("La cita es el lunes o el 29/9.", "29/9"),
    ("Reunión: 1 jun 2026 11:00 Madrid", "1 jun 2026 11:00"),
    ("Alta el 14 de junio de 2.024 en el servicio.", "14 de junio de 2.024"),
    ("Enviado el miércoles, 17 de junio de 2026 12:50.", "miércoles, 17 de junio de 2026 12:50"),
    ("Enviado: viernes, 5 de jun. de 2026 9:05", "viernes, 5 de jun. de 2026 9:05"),
])
def test_fechas_en_otros_formatos(analyzer, frase, fecha):
    fechas = [v for t, v in _detectado(analyzer, frase) if t == "DATE_TIME"]
    assert fecha in fechas, fechas


@pytest.mark.parametrize("frase", [
    "Según la Ley 39/2015, de 1 de octubre, del Procedimiento Administrativo Común.",
    "Real Decreto 203/2021, de 30 de marzo, por el que se aprueba el Reglamento.",
    "La proporción es 29/9 en la tabla.",
    "El valor medio fue del 29/9.5 en la serie.",
    "Nos vemos el lunes.",
    "Página 3/4",
])
def test_lo_que_no_es_una_fecha_de_nadie(analyzer, frase):
    assert not [v for t, v in _detectado(analyzer, frase) if t == "DATE_TIME"]


# --- 4. credenciales de reuniones -----------------------------------------------------

@pytest.mark.parametrize("linea, valor", [
    ("Código de acceso a la reunión: 582913", "582913"),
    ("Contraseña de la sesión: Tq7#pLm2", "Tq7#pLm2"),
    ("PIN de la llamada: 4471", "4471"),
    ("Clave de acceso al portal: Rv8!kq", "Rv8!kq"),
])
def test_etiqueta_con_un_complemento_corto(analyzer, linea, valor):
    assert ("PASSWORD", valor) in _detectado(analyzer, linea)


def test_una_frase_larga_no_es_una_etiqueta(analyzer):
    linea = "Contraseña que le enviamos por correo la semana pasada: no la encuentro"
    assert not [t for t, _ in _detectado(analyzer, linea) if t == "PASSWORD"]


ZOOM = "https://zoom.us/j/81234567890?pwd=QWxhZGRpbjpvcGVuIHNlc2FtZQ09"


def test_un_enlace_de_reunion_es_tambien_una_contrasena(analyzer):
    linea = f"Enlace de invitación: {ZOOM}"
    assert ("PASSWORD", ZOOM) in _detectado(analyzer, linea)
    # Desmarcando solo la web, sigue tapado.
    solo = analyzer.with_disabled_types({"URL"})
    assert ("PASSWORD", ZOOM) in _detectado(solo, linea)


@pytest.mark.parametrize("enlace", [
    "https://us02web.zoom.us/j/81234567890?pwd=QWxhZGRpbjpvcGVuIHNlc2FtZQ09#success",
    "https://teams.microsoft.com/l/meetup-join/19%3ameeting_NjQ5ZTVk%40thread.v2/0?context=%7b%22Tid%22%7d",
    "https://meet.google.com/abc-defg-hij",
    "https://ajuntament.webex.com/meet/jgarcia",
])
def test_enlaces_de_reunion(analyzer, enlace):
    assert ("PASSWORD", enlace) in _detectado(analyzer, f"Únase aquí: {enlace}")


def test_un_enlace_cualquiera_no_es_una_contrasena(analyzer):
    texto = "Más información en https://www.dipalba.es/tramites/padron"
    assert not [t for t, _ in _detectado(analyzer, texto) if t == "PASSWORD"]


def test_enlace_de_reunion_partido_por_el_correo(tmp_path, analyzer):
    """El correo parte las lineas largas: el trozo de la linea siguiente no puede
    quedar a la vista."""
    corte = ZOOM[:50]
    resto = ZOOM[50:]
    salida = _salida(tmp_path, analyzer, _ticket(f"Soporte: Enlace de invitación: {corte}\n{resto}\nUn saludo."))
    assert resto not in salida and "pwd=" not in salida
    assert "Un saludo." in salida


# --- 5. "Usuario:" es quien habla -----------------------------------------------------

@pytest.mark.parametrize("turno, queda", [
    ("Usuario: consulta sobre modificaciones del padrón.", "consulta sobre modificaciones"),
    ("Usuario: Necesitamos dar de alta un certificado.", "Necesitamos dar de alta"),
    ("Usuario: Intento entrar y da error.", "Intento entrar"),
    ("Usuario: Hola, no puedo acceder.", "Hola, no puedo"),
    ("Usuario: Buenos días, no puedo acceder.", "Buenos días, no puedo"),
])
def test_usuario_al_empezar_una_intervencion_no_es_un_nombre_de_usuario(tmp_path, analyzer, turno, queda):
    salida = _salida(tmp_path, analyzer, _ticket(turno, "Soporte: Lo revisamos."))
    assert queda in salida and "[USUARIO]" not in salida


def test_hola_y_el_nombre_tras_usuario(tmp_path, analyzer):
    salida = _salida(tmp_path, analyzer, _ticket("Usuario: Hola Nuria, gracias por la ayuda."))
    assert "Usuario: Hola [NOMBRE], gracias" in salida


@pytest.mark.parametrize("linea, esperado", [
    ("Usuario: jgarcia", ("USER_ID", "jgarcia")),
    ("Usuario: administrador", ("USER_ID", "administrador")),
    ("Usuario: jgarcia   Contraseña: Xativa_2025!", ("USER_ID", "jgarcia")),
    ("Usuario: Marta Gil Soler", ("PERSON", "Marta Gil Soler")),
])
def test_el_campo_usuario_sigue_valiendo(analyzer, linea, esperado):
    assert esperado in _detectado(analyzer, linea)


# --- 6. tachado de mas como persona ---------------------------------------------------

@pytest.mark.parametrize("valor", [
    "Buenos días", "Buenos", "Gracias", "Best", "Best regards", "CAU", "Red SARA",
    "CAU de la Diputación de Albacete", "Dada de alta", "de este correo",
    "no válida en System.Web.Services.Protocols.SoapHttpClientProtocol.ReadResponse(SoapClientMessage",
])
def test_lo_que_no_es_una_persona(valor):
    texto = f"Usuario: {valor} y sigue."
    inicio = texto.index(valor)
    e = PiiEntity("PERSON", inicio, inicio + len(valor), 0.85, source="presidio")
    assert _no_es_lo_que_parece(e, texto)


@pytest.mark.parametrize("valor", ["Rosa Blanco", "Sara Martín Gil", "Juan García", "Ana", "J.M. García"])
def test_y_lo_que_si(valor):
    texto = f"Lo firma {valor} y sigue."
    inicio = texto.index(valor)
    e = PiiEntity("PERSON", inicio, inicio + len(valor), 0.85, source="presidio")
    assert not _no_es_lo_que_parece(e, texto)


def test_un_ticket_entero_sin_personas_de_mas(tmp_path, analyzer):
    salida = _salida(tmp_path, analyzer, _ticket(
        "Usuario: Buenos días\nDada de alta la petición en el CAU y en Red SARA.\nGracias,",
        "Soporte: Buenos,\nlo ha revisado el CAU de la Diputación de Albacete.\nBest,",
        "Usuario: Error: no válida en System.Web.Services.Protocols.SoapHttpClientProtocol"
        ".ReadResponse(SoapClientMessage message)\nPuede responder a la dirección de este correo."))
    assert "[NOMBRE]" not in salida


# --- 7. codigo interno entre corchetes ------------------------------------------------

def test_codigo_de_documento_entre_corchetes_no_es_un_pasaporte(analyzer):
    assert not [t for t, _ in _detectado(analyzer, "Referencia [GESDOC 4417203] del registro.")
                if t == "PASSPORT"]


@pytest.mark.parametrize("texto, valor", [
    ("Pasaporte: PZ3849201", "PZ3849201"),
    ("con pasaporte AB1234567 en vigor", "AB1234567"),
])
def test_los_pasaportes_siguen(analyzer, texto, valor):
    assert ("PASSPORT", valor) in _detectado(analyzer, texto)


# --- fechas sin año ni dia de la semana: solo en una conversacion --------------------

@pytest.mark.parametrize("frase, fecha", [
    ("le llamo el 3 de junio por la tarde.", "3 de junio"),
    ("lo tendrá el 14 de març.", "14 de març"),
    ("se cerró el día 2 de enero.", "2 de enero"),
])
def test_fecha_sin_año_en_una_conversacion(tmp_path, analyzer, frase, fecha):
    salida = _salida(tmp_path, analyzer, _ticket(f"Soporte: Buenas, {frase}", "Usuario: Gracias."))
    assert fecha not in salida and "[FECHA]" in salida


def test_fecha_sin_año_fuera_de_una_conversacion(analyzer):
    texto = "Con efectos del día 2 de enero, se aprueba la adscripción."
    assert not [v for t, v in _detectado(analyzer, texto) if t == "DATE_TIME"]


def test_la_fecha_de_una_norma_tampoco_en_una_conversacion(tmp_path, analyzer):
    salida = _salida(tmp_path, analyzer, _ticket(
        "Usuario: Según la Ley 39/2015, de 1 de octubre, tengo derecho.", "Soporte: Correcto."))
    assert "de 1 de octubre" in salida
