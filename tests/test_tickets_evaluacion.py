"""Evaluacion de los tickets de soporte reales (28-12-2026, version c13 en Docker,
contra un ground truth hecho con un modelo de lenguaje): lo que se escapaba y lo
que se tapaba de mas, reproducido con datos inventados con la misma forma que los
reales.  Un apartado por punto de la revision:

  1. DNI y telefonos personales a la vista;
  2. marcadores internos en la salida ("[ROLE TABLE ROW]");
  3. "Usuario:" como quien habla, con el saludo solo en su linea;
  4. usuarios y contraseñas en la frase, sin etiqueta;
  5. numeros de expediente y de registro;
  6. fechas y horas en otras formas;
  7. nombres que se escapaban;
  8. frases, siglas y aplicaciones tapadas como nombres;
  9. pasaportes, matriculas, NIE, DNI, contraseñas e IP de mas.

Ver tambien tests/test_tickets_soporte.py (la primera tanda).
"""
from pathlib import Path

import pytest

from app.services.layout.zone_config import ALL_PII_TYPES
from app.services.office.docx import MARCADORES, marcador
from app.services.pii.analyzer import PiiAnalyzer
from app.services.texto.texto import anonimizar_texto


@pytest.fixture(scope="module")
def analyzer():
    return PiiAnalyzer()


def _ticket(*turnos: str) -> str:
    return ("Asunto: Consulta\nDepartamento: Informática | Tema: Sistemas\n\n"
            + "\n\n".join(turnos) + "\n")


def _salida(tmp_path: Path, analyzer, texto: str) -> str:
    entrada, salida = tmp_path / "ticket.txt", tmp_path / "ticket_salida.txt"
    entrada.write_text(texto, encoding="utf-8")
    anonimizar_texto(entrada, salida, analyzer, "t")
    return salida.read_text(encoding="utf-8")


def _turno(tmp_path, analyzer, turno: str) -> str:
    """La salida de un ticket con ese turno y una respuesta corta."""
    return _salida(tmp_path, analyzer, _ticket(turno, "Soporte: Lo revisamos."))


def _detectado(analyzer, texto):
    return [(e.entity_type, texto[e.start:e.end])
            for e in analyzer.analyze(texto, mode="strict", context_text=texto)]


def _tipos(analyzer, texto, tipo):
    return [v for t, v in _detectado(analyzer, texto) if t == tipo]


# --- 1. DNI y telefonos ------------------------------------------------------------------

@pytest.mark.parametrize("turno, valor", [
    # La letra en minuscula.
    ("Usuario: Es una persona solamente.\nDNI 48392017v : 4839201R\nrol de un compañero", "48392017v"),
    # Siete cifras: el cero de delante no se escribe (la letra cuadra).
    ("Usuario: Necesito el expediente de la trabajadora, con DNI 4839201R", "4839201R"),
    ("Asunto: ERROR COMPROBACION AEAT 4839201R-7302115Y", "4839201R"),
    ("Asunto: ERROR COMPROBACION AEAT 4839201R-7302115Y", "7302115Y"),
    # Pegado a la etiqueta.
    ("Usuario: Solicito alta a nuevo secretario con DNI48392017V", "48392017V"),
    # Puntos y espacios de cualquier manera.
    ("Usuario: Soy trabajadora social, DNI 48.392017-V. Gracias", "48.392017-V"),
    ("Usuario: Dar de alta el certificado, DNI: 48.392.017 - V para poder tramitar.", "48.392.017 - V"),
    # Enmascarado en parte: lo que se ve tambien es del DNI.
    ("Soporte: El usuario con NIF '*****201R' no tiene permisos.", "*****201R"),
    ("Soporte: Necesita una dirección postal para el ciudadano con NIF ******17V si desea", "******17V"),
])
def test_dni_en_otras_formas(tmp_path, analyzer, turno, valor):
    salida = _turno(tmp_path, analyzer, turno)
    assert valor not in salida and "[DNI]" in salida, salida


def test_el_nombre_no_se_lleva_la_palabra_dni(tmp_path, analyzer):
    salida = _turno(tmp_path, analyzer, "Usuario: mi nombre es Ana Ruiz Soler DNI 48392017V. Soy trabajadora")
    assert "[NOMBRE] DNI [DNI]" in salida, salida


@pytest.mark.parametrize("turno, valor", [
    ("Soporte: te acabo de llamar al teléfono que pusiste en el ticket (612345678), y salta", "612345678"),
    ("Usuario: Un saludo.\nAna Ruiz (612-345-678)\nAdjunto el error", "612-345-678"),
    ("Usuario: Gracias, saludos.\nContacto: Ana Ruiz (612 345 678).", "612 345 678"),
])
def test_movil_entre_parentesis(tmp_path, analyzer, turno, valor):
    salida = _turno(tmp_path, analyzer, turno)
    assert valor not in salida and "[TELÉFONO]" in salida, salida


@pytest.mark.parametrize("turno, queda", [
    # La extension interna de cinco cifras se queda.
    ("Usuario: llámame al 41234 cuando puedas", "41234"),
    # El numero de una incidencia o de una solicitud no es un telefono.
    ("Usuario: El nº de incidencia que sale es 904512987 pero debe ser la wifi", "904512987"),
    ("Usuario: CÓDIGO SOLICITUD 904512987", "904512987"),
])
def test_lo_que_no_es_un_telefono_personal(tmp_path, analyzer, turno, queda):
    assert queda in _turno(tmp_path, analyzer, turno)


# --- 2. marcadores internos --------------------------------------------------------------

def test_todos_los_tipos_tienen_marcador_legible():
    sin_marcador = [t for t in ALL_PII_TYPES if t not in MARCADORES]
    assert not sin_marcador
    # Un tipo nuevo sin marcador no saca su nombre interno.
    assert marcador("TIPO_NUEVO_INTERNO") == "[DATO]"


def test_tecnico_informatico_no_es_una_fila_de_cargos(tmp_path, analyzer):
    salida = _turno(tmp_path, analyzer,
                    "Usuario: Un saludo\nAna Ruiz Soler\nTécnico Informático\nAyuntamiento de Almansa")
    assert "Técnico Informático" in salida and "ROLE" not in salida, salida


def test_una_fila_de_cargos_con_nombre_sale_como_nombre(tmp_path, analyzer):
    salida = _salida(tmp_path, analyzer, "Promotor Juan García Pérez\nArquitecta Ana Ruiz Soler\n")
    assert "García" not in salida and "Ruiz" not in salida
    assert "ROLE" not in salida and "[NOMBRE]" in salida, salida


# --- 3. "Usuario:" es quien habla ------------------------------------------------------

@pytest.mark.parametrize("turno, queda", [
    ("Usuario: Hola.\nDesde ayer me sale acceso denegado.", "Usuario: Hola."),
    ("Usuario: Hola,\nen el segex le han dado permisos.", "Usuario: Hola,"),
    ("Usuario: Hola\nLos usuarios con permisos de lectura pueden clonar.", "Usuario: Hola\n"),
    ("Usuario: Hola;\n\nMuchas gracias por tu respuesta", "Usuario: Hola;"),
    ("Usuario: Saludos,\nquisiera saber los valores del parámetro.", "Usuario: Saludos,"),
    ("Usuario: zoom", "Usuario: zoom"),
    ("Usuario: Pasos\n1. Entrar en la sede", "Usuario: Pasos"),
    ("Usuario: Firmo documento, pincho en enviar notificación y no se envía.", "Usuario: Firmo"),
])
def test_usuario_al_empezar_un_turno_es_quien_habla(tmp_path, analyzer, turno, queda):
    salida = _turno(tmp_path, analyzer, turno)
    assert queda in salida and "[USUARIO]" not in salida, salida


@pytest.mark.parametrize("turno", [
    "Soporte: Le damos de alta:\nUsuario: jgarcia\nContraseña: Xativa_2025!",
    "Soporte: Ya tiene acceso.\n\nUsuario: jgarcia\nContraseña: Xativa_2025!",
])
def test_el_campo_usuario_de_unas_credenciales_sigue(tmp_path, analyzer, turno):
    salida = _turno(tmp_path, analyzer, turno)
    assert "jgarcia" not in salida and "Xativa_2025!" not in salida, salida


# --- 4. credenciales en la frase -------------------------------------------------------

@pytest.mark.parametrize("turno, valor", [
    ("Soporte: La Clave de entrada como 'usuario' para ordenadores nuevos es : #kQWrt58\nUna vez",
     "#kQWrt58"),
    ('Soporte: La contraseña del usuario configurado es "fresas." (sin dobles comillas)', "fresas"),
    ('Soporte: La contraseña es "Valencia2024." (sin dobles comillas y respetando)', "Valencia2024"),
    ('Soporte: La contraseña de acceso es "ABcD1ef#g" (respetando las mayúsculas)', "ABcD1ef#g"),
    ("Soporte: Por favor, llámeme.\n\nLa contraseña generada es:\nKLmQ47#tzpR", "KLmQ47#tzpR"),
    ("Soporte: Te he creado la cuenta con la contraseña\nAbCD12abcdefGHij%AB\nLa he configurado.",
     "AbCD12abcdefGHij%AB"),
    ("Soporte: La cambio por seguridad. la nueva Contraseña es .: ka@Qwe7RT", "ka@Qwe7RT"),
    ("Usuario: Los datos del TPV son:\nNumero de comercio: 12345678\n"
     "Clave de encriptación: qwERtyUio12abc345de6fg7hI8jKLM\nNumero de caja: 1",
     "qwERtyUio12abc345de6fg7hI8jKLM"),
    ("Usuario: Número de terminal\n| 001\n|\nClave de firma\n| ab3CdeFGhIjK123LMnoP4q\n|",
     "ab3CdeFGhIjK123LMnoP4q"),
    ("Usuario: Error ---> Usuario o contraseña no válidos [usrName:'45210_Ayuntamiento', "
     "usrPassword: 'QWxhZGRpbjpvcGVu4Tz9=']", "QWxhZGRpbjpvcGVu4Tz9="),
])
def test_contrasena_en_la_frase(tmp_path, analyzer, turno, valor):
    salida = _turno(tmp_path, analyzer, turno)
    assert valor not in salida, salida


@pytest.mark.parametrize("turno, valor", [
    ("Soporte: Cambiados permisos a usuario jperezg.\nPor favor, pruebe.", "jperezg"),
    ("Usuario: Datos de referencia:\nUsuario en Wgial JPEREZGIL\nGracias", "JPEREZGIL"),
    ("Soporte: Alta del acceso a Wgial 02310-JuanPe , a falta de la contraseña.", "02310-JuanPe"),
    ("Usuario: Error ---> Usuario o contraseña no válidos [usrName:'45210_Ayuntamiento', "
     "usrPassword: 'QWxhZGRpbjpvcGVu4Tz9=']", "45210_Ayuntamiento"),
    ('Soporte: El usuario del equipo es "conserjeria.almansa" (sin dobles comillas)',
     "conserjeria.almansa"),
    ("Soporte: El Ayuntamiento tiene la siguiente cuenta admin.sede asociada al correo", "admin.sede"),
])
def test_usuario_en_la_frase(tmp_path, analyzer, turno, valor):
    salida = _turno(tmp_path, analyzer, turno)
    assert valor not in salida, salida


@pytest.mark.parametrize("turno, queda", [
    ("Usuario: Es posible firmar en AUTOFIRMA con la Clave Movil?", "Clave Movil?"),
    ("Usuario: La contraseña no funciona desde ayer.", "no funciona"),
    ("Soporte: El usuario es el mismo que en el resto de aplicaciones.", "el mismo"),
])
def test_lo_que_no_es_una_credencial(tmp_path, analyzer, turno, queda):
    salida = _turno(tmp_path, analyzer, turno)
    assert queda in salida and "[CONTRASEÑA]" not in salida and "[USUARIO]" not in salida, salida


# --- 5. expedientes y registros --------------------------------------------------------

@pytest.mark.parametrize("turno, valor", [
    # Segex: siete cifras y una letra que no cuadra como DNI.
    ("Asunto: SEGEX: número 2741583K CONTRATO\nUsuario: ya está.", "2741583K"),
    ("Usuario: no se publican, os pongo un ejemplo el 2741583K - CONTRATACIÓN - MENOR", "2741583K"),
    ("Usuario: Te pongo el ejemplo del 5120934T, ¿tendrá algo que ver?", "5120934T"),
    ("Usuario: Expediente de sedipualba: 6630718B (no existe)", "6630718B"),
    ("Usuario: No envía las notificaciones de la convocatoria Segex 2741583K", "2741583K"),
    ("Usuario: indícame el código.\n\nUsuario: PRE 274158K\nPRO 663071B", "274158K"),
    ("Usuario: indícame el código.\n\nUsuario: PRE 274158K\nPRO 663071B", "663071B"),
    # numero/año, letra/numero-año, siglas y numero/año, "numero de año".
    ("Usuario: se asignó un N.º de registro 412/2025 pero no se adjuntó", "412/2025"),
    ("Usuario: nos ha entrado un registro el lunes (E/123456-2025) que no se ha incorporado",
     "E/123456-2025"),
    ("Usuario: el expediente correspondiente al RC 123/2025 - Ana Ruiz", "123/2025"),
    ("Soporte: La entrada de registro 1234 de 2025, que fue creada desde SERES", "1234 de 2025"),
    ("Usuario: No se envía el registro ( registro de entrada nº 412, dirigido a la Delegación)", "412"),
])
def test_numero_de_expediente_o_de_registro(tmp_path, analyzer, turno, valor):
    salida = _turno(tmp_path, analyzer, turno)
    assert valor not in salida, salida


@pytest.mark.parametrize("turno, queda", [
    ("Usuario: Según la Ley 39/2015, de 1 de octubre, tengo derecho.", "Ley 39/2015"),
    ("Usuario: El Real Decreto 128/2018 lo regula.", "Real Decreto 128/2018"),
    ("Usuario: Tengo 1234 de 2025 facturas pendientes", "1234 de 2025"),
])
def test_lo_que_no_es_un_expediente(tmp_path, analyzer, turno, queda):
    assert queda in _turno(tmp_path, analyzer, turno)


def test_siete_cifras_con_letra_que_cuadra_es_un_dni(analyzer):
    assert ("ES_DNI", "4839201R") in _detectado(analyzer, "Usuario: el 4839201R no puede firmar.")
    assert ("CASE_NUMBER", "2741583K") in _detectado(analyzer, "Usuario: el 2741583K no se publica.")


# --- 6. fechas y horas -----------------------------------------------------------------

@pytest.mark.parametrize("turno, valor", [
    ("Usuario: podéis contactar con el Servicio a partir del dia 12/03/26. Gracias", "12/03/26"),
    ("Usuario: Solicitamos que desde el dia 01-03-2025 estén enlazados", "01-03-2025"),
    ("Usuario: La última vez que lo solicité fue el dia 1-03-2025", "1-03-2025"),
    ("Asunto: SOLICITUD ID. PLENO DIA 12-06-2025 ORDINARIO\nUsuario: Buenos días", "12-06-2025"),
    ("Usuario: no se cargan los datos introducidos el día 14/05/2025.", "14/05/2025"),
    ("Usuario: hemos esperado al envío de septiembre del pasado día 15/9.", "15/9"),
    ("Usuario: Titular | Último inicio de sesión |\nAna Ruiz | 2025-05-12 10:22:33.123456+02 |",
     "2025-05-12 10:22:33.123456+02"),
    ('Usuario: {"nif":"48392017V","fechaNacimiento":"1980-05-12T00:00:00","nombre":"Ana"}',
     "1980-05-12T00:00:00"),
    ("Usuario: Solicito reunión zoom para el martes 3-06-2025 a las 9:30 con motivo de la Mesa.",
     "3-06-2025"),
    ("Usuario: Solicito reunión zoom para el martes 3-06-2025 a las 9:30 con motivo de la Mesa.",
     "9:30"),
    ("Usuario: La reunión es a las 9:15 h en la sala de juntas.", "9:15 h"),
])
def test_fechas_y_horas(tmp_path, analyzer, turno, valor):
    salida = _turno(tmp_path, analyzer, turno)
    assert valor not in salida and "[FECHA]" in salida, salida


@pytest.mark.parametrize("texto", [
    "La versión 1.2.3 del programa.",
    "El resultado fue 3-1 en el partido.",
    "Página 3/4 del informe.",
    "Real Decreto 203/2021, de 30 de marzo, por el que se aprueba el Reglamento.",
])
def test_lo_que_no_es_una_fecha(analyzer, texto):
    assert not _tipos(analyzer, texto, "DATE_TIME")


# --- 7. nombres que se escapaban -------------------------------------------------------

@pytest.mark.parametrize("turno, nombre", [
    ("Usuario: me pondré en contacto con vosotros. |\nUn saludo, |\nRosario |", "Rosario"),
    ("Usuario: Hola. Conforme hemos hablado.\n\nUsuario: A/A ROSARIO\nGracias", "ROSARIO"),
    ("Soporte: Después nos llamas a la ext. 41234(Rosario) o a la 41235", "Rosario"),
    ("Usuario: Titular | Representante |\nCOMERCIAL SUR S.A.U. | GARCÍA M. P. |\n", "GARCÍA"),
    ("Soporte: Buenos días JUAN M GARCÍA LÓPEZ (o Juan)\nProcedemos a cerrar la incidencia.", "GARCÍA LÓPEZ"),
    # Diminutivos que no estan en el padron.
    ("Usuario: Lo pruebo y te digo.\nUn saludo,\nPaco", "Paco"),
    ("Soporte: Hola Maite,\nya está resuelto.", "Maite"),
    ("Usuario: Ya funciona.\nGracias,\nLoli", "Loli"),
])
def test_nombres_que_se_escapaban(tmp_path, analyzer, turno, nombre):
    salida = _turno(tmp_path, analyzer, turno)
    assert nombre not in salida, salida


def test_las_iniciales_van_con_el_nombre(tmp_path, analyzer):
    salida = _turno(tmp_path, analyzer, "Usuario: El acceso es de Pedro García M. P. desde ayer.")
    assert "M. P." not in salida and "[NOMBRE] desde ayer" in salida, salida


# --- 8. lo que no es un nombre ---------------------------------------------------------

@pytest.mark.parametrize("turno", [
    "Soporte: Buenos días\nEl sistema @Firma no permite firmar ficheros de ese tamaño.",
    "Soporte: llámenos al teléfono que se indica en la firma de este correo. Cuando nos llame",
    "Usuario: antes de proceder a la firma del convenio deben remitirnos firmada la documentación",
    "Usuario: clave para firma con dni electronico",
    "Usuario: Lo ha firmado el alcalde y la UTE Saneamientos Levante, en Almansa.",
    "Usuario: buenos días,\nEn SECA dentro de las opciones de procedimiento no tenemos contrato",
    "Usuario: Estoy intentando subir un anuncio con el navegador Edge y no puedo acceder",
    "Usuario: NO ME RECONOCE CERTIFICADO DIGITAL EN EDGE",
    "Usuario: Contratación de caminos y limpieza de Calles, Parques y Red de Riego del PDLC.",
    "Soporte: Hola\nYa está resuelto.",
])
def test_lo_que_no_es_un_nombre(tmp_path, analyzer, turno):
    salida = _turno(tmp_path, analyzer, turno)
    assert "[NOMBRE]" not in salida, salida


@pytest.mark.parametrize("turno, nombre", [
    ("Usuario: Lo firma Ana Ruiz Soler mañana.", "Ruiz Soler"),
    ("Usuario: Documento firmado por Pedro Gil Marco ayer.", "Gil Marco"),
    ("Usuario: Fdo.: JUAN PÉREZ GARCÍA", "PÉREZ GARCÍA"),
])
def test_los_nombres_de_una_firma_siguen(tmp_path, analyzer, turno, nombre):
    assert nombre not in _turno(tmp_path, analyzer, turno)


# --- 9. de mas -------------------------------------------------------------------------

@pytest.mark.parametrize("turno, queda", [
    ("Usuario: la trabajadora Ana Ruiz con DNI 48392017V y correo", "con DNI [DNI]"),
    ("Soporte: Problemas con el certificado de Ana Ruiz y NIF 48392017V", "NIF [DNI]"),
])
def test_la_palabra_dni_no_es_un_pasaporte(tmp_path, analyzer, turno, queda):
    salida = _turno(tmp_path, analyzer, turno)
    assert queda in salida and "[PASAPORTE]" not in salida, salida


@pytest.mark.parametrize("texto", [
    "No s'envien les notificacions: ERROR 12345678",
    "El mensaje indica que el CPV 45233142 del lote 1 no es válido",
    "No encontramos el SEGRA 123456",
    "AL ASOCIAR EL INFORME, MUESTRA ERROR 87654321",
])
def test_un_codigo_de_error_no_es_un_pasaporte(analyzer, texto):
    assert not _tipos(analyzer, texto, "PASSPORT")


@pytest.mark.parametrize("texto", [
    "Al calcular el padrón del año 2026 nos sale un error",
    "al hacer un ingreso en 2025 del derecho reconocido",
    "las facturas de los años 2024 y 2025 que ya están pagadas",
    "Te mando decreto 2025 por e-mail",
])
def test_un_año_y_una_palabra_no_son_una_matricula(analyzer, texto):
    assert not _tipos(analyzer, texto, "LICENSE_PLATE")


@pytest.mark.parametrize("texto, valor", [
    ("El vehículo con matrícula 1234 BCD está de baja.", "1234 BCD"),
    ("Sigue generando el recibo 4521-KLM de baja.", "4521-KLM"),
])
def test_las_matriculas_siguen(analyzer, texto, valor):
    assert ("LICENSE_PLATE", valor) in _detectado(analyzer, texto)


@pytest.mark.parametrize("texto", [
    "dan error estos contratos: 2741583K, 5120934T y 6630718B.",
    "con estos dos códigos 1234567 y 7654321 y no se soluciona",
    "número de licencia x2741583c el problema es que",
])
def test_una_y_no_es_un_nie(analyzer, texto):
    assert not _tipos(analyzer, texto, "ES_NIE")


@pytest.mark.parametrize("texto", [
    "Desde hace un rato me da el error 12345678 y no me deja colgar la resolución.",
    "AL IR A FIRMAR DA ESTE ERROR Código del error: 12345678 Y NO ME DEJA TERMINAR",
])
def test_un_codigo_y_una_y_no_son_un_dni(analyzer, texto):
    assert not _tipos(analyzer, texto, "ES_DNI")


@pytest.mark.parametrize("texto", [
    "no aparece en la opción 1.2.34.5 para pagar",
    "realizar el movimiento con el codigo de operacion 1.20.200.4",
])
def test_un_codigo_de_opcion_no_es_una_ip(analyzer, texto):
    assert not _tipos(analyzer, texto, "IP_ADDRESS")


def test_las_ip_siguen(analyzer):
    assert ("IP_ADDRESS", "192.168.10.25") in _detectado(analyzer, "IP origen: 192.168.10.25")


def test_la_etiqueta_del_documento_no_descarta_el_nombre(analyzer):
    # Las siglas DNI/NIE detras del nombre no son las de una aplicacion: el
    # nombre se recorta, no se descarta (nomina escaneada, medicion c14).
    texto = "Datos de la persona trabajadora\nNombre: Pedro Gil Marco DNI/NIE: 48392017V\n"
    personas = [texto[e.start:e.end] for e in analyzer.analyze(texto, mode="strict", context_text=texto)
                if e.entity_type == "PERSON"]
    assert personas == ["Pedro Gil Marco"], personas
