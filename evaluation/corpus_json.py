"""Corpus de JSON y JSON Lines con datos inventados y sus etiquetas.

Imita lo que exporta o devuelve un programa de una administracion: la ficha de
un expediente anidada, un listado de solicitantes (lista de objetos), uno en
valenciano, la respuesta de una API en ingles y camelCase con sus datos tecnicos
(ids, totales, paginas) que no se pueden tocar, una tabla con claves que no
dicen nada ("c2" llena de DNI), telefonos y DNI guardados como numero, un mapa
cuyas claves son DNI y correos, textos libres con datos dentro, usuarios y
contraseñas, escapes (\\u00e9, comillas), "nombre" que no es de personas, un
JSON Lines con saltos de Windows y una linea vacia, uno sin datos (sale
identico), uno con una casilla desmarcada, y dos que se rechazan: uno mal
escrito y uno demasiado profundo.

Etiqueta de cada fichero (etiquetas.json):
  datos         valores que no pueden quedar en la salida
  claves        ruta ("solicitantes[].dni") -> tipo esperado; None: no puede cambiar
  legitimos     cadenas que tienen que seguir tal cual
  sin_datos     el fichero tiene que salir identico, byte a byte
  desmarcados   tipos que se desmarcan para ese fichero
  seudonimizar  se seudonimiza tambien y la vuelta tiene que ser exacta
  rechazo       codigo de error esperado (el fichero no se acepta)

Uso: python -m evaluation.corpus_json [DESTINO]   (por defecto evaluation/json/corpus)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from evaluation.corpus_excel import _personas

DESTINO = Path("evaluation/json/corpus")


def _d(texto, tipo) -> dict:
    return {"text": str(texto), "type": tipo}


def _iso(p) -> str:
    return p["nacimiento"].isoformat()


def _caso(nombre, contenido, datos, claves=None, legitimos=(), formato="json", **extra) -> dict:
    return {"nombre": nombre, "fichero": f"{nombre}.{formato}", "contenido": contenido, "datos": datos,
            "claves": claves or {}, "legitimos": list(legitimos), "sin_datos": False, "desmarcados": [],
            "seudonimizar": False, **extra}


def ficha_expediente() -> dict:
    p, q = _personas(2, 31)
    ficha = {
        "expediente": {"tipo": "Licencia de obra menor", "estado": "en tramite", "anyo": 2024},
        "solicitante": {"nombre": p["nombre"], "apellidos": p["apellidos"], "dni": p["dni"],
                        "telefono": int(p["telefono"]), "email": p["correo"], "fechaNacimiento": _iso(p),
                        "domicilio": p["direccion"]},
        "observaciones": f"Comparece {q['completo']}, con DNI {q['dni']}, en representación de la persona "
                         "solicitante para aportar la escritura del local.",
        "documentos": [{"titulo": "Plano de situación", "paginas": 2}, {"titulo": "Presupuesto", "paginas": 5}],
        "urgente": False,
    }
    datos = [_d(p["nombre"], "PERSON"), _d(p["apellidos"], "PERSON"), _d(p["dni"], "ES_DNI"),
             _d(p["telefono"], "PHONE_NUMBER"), _d(p["correo"], "EMAIL_ADDRESS"), _d(_iso(p), "DATE_OF_BIRTH"),
             _d(p["direccion"], "ADDRESS"), _d(q["completo"], "PERSON"), _d(q["dni"], "ES_DNI")]
    return _caso("ficha_expediente", json.dumps(ficha, ensure_ascii=False, indent=2), datos,
                 {"solicitante.dni": "ES_DNI", "solicitante.telefono": "PHONE_NUMBER",
                  "solicitante.email": "EMAIL_ADDRESS", "expediente.anyo": None, "documentos[].paginas": None},
                 ["Licencia de obra menor", "en tramite", "Plano de situación", "Presupuesto",
                  "para aportar la escritura del local"], seudonimizar=True)


def listado_solicitantes() -> dict:
    ps = _personas(10, 32)
    filas = [{"n": i + 1, "nombre": p["completo"], "dni": p["dni"], "telefono": int(p["telefono"]),
              "correo": p["correo"], "distrito": "Russafa" if i % 2 else "Campanar", "importe": p["importe"]}
             for i, p in enumerate(ps)]
    datos = [_d(x, t) for p in ps for x, t in ((p["completo"], "PERSON"), (p["dni"], "ES_DNI"),
                                               (p["telefono"], "PHONE_NUMBER"), (p["correo"], "EMAIL_ADDRESS"))]
    return _caso("listado_solicitantes", json.dumps({"convocatoria": "Ayudas al alquiler 2024",
                                                     "solicitantes": filas}, ensure_ascii=False, indent=2),
                 datos, {"solicitantes[].dni": "ES_DNI", "solicitantes[].telefono": "PHONE_NUMBER",
                         "solicitantes[].nombre": "PERSON", "solicitantes[].n": None,
                         "solicitantes[].distrito": None, "solicitantes[].importe": None},
                 ["Ayudas al alquiler 2024", "Russafa", "Campanar"], seudonimizar=True)


def inscritos_valenciano() -> dict:
    ps = _personas(5, 33)
    filas = [{"nom": p["nombre"], "cognoms": p["apellidos"], "telèfon": p["telefono"], "correu": p["correo"],
              "data_naixement": p["nacimiento"].strftime("%d/%m/%Y"), "adreça": p["direccion"],
              "activitat": "Escola d'estiu"} for p in ps]
    datos = [_d(x, t) for p in ps for x, t in ((p["nombre"], "PERSON"), (p["apellidos"], "PERSON"),
                                               (p["telefono"], "PHONE_NUMBER"), (p["correo"], "EMAIL_ADDRESS"),
                                               (p["nacimiento"].strftime("%d/%m/%Y"), "DATE_OF_BIRTH"),
                                               (p["direccion"], "ADDRESS"))]
    return _caso("inscritos_valenciano", json.dumps({"inscrits": filas}, ensure_ascii=False, indent=1), datos,
                 {"inscrits[].cognoms": "PERSON", "inscrits[].telèfon": "PHONE_NUMBER",
                  "inscrits[].correu": "EMAIL_ADDRESS", "inscrits[].activitat": None},
                 ["Escola d'estiu"])


def api_en_ingles() -> dict:
    ps = _personas(4, 34)
    items = [{"id": 1000 + i, "firstName": p["nombre"], "lastName": p["apellidos"], "phoneNumber": p["telefono"],
              "emailAddress": p["correo"], "birthDate": _iso(p), "homeAddress": p["direccion"],
              "status": "active", "createdBy": "system", "score": 87 + i} for i, p in enumerate(ps)]
    respuesta = {"page": 1, "pageSize": 4, "total": 4, "items": items, "next": None}
    datos = [_d(x, t) for p in ps for x, t in ((p["nombre"], "PERSON"), (p["apellidos"], "PERSON"),
                                               (p["telefono"], "PHONE_NUMBER"), (p["correo"], "EMAIL_ADDRESS"),
                                               (_iso(p), "DATE_OF_BIRTH"), (p["direccion"], "ADDRESS"))]
    return _caso("api_en_ingles", json.dumps(respuesta), datos,
                 {"items[].firstName": "PERSON", "items[].lastName": "PERSON", "items[].phoneNumber": "PHONE_NUMBER",
                  "items[].birthDate": "DATE_OF_BIRTH", "items[].id": None, "items[].status": None,
                  "items[].createdBy": None, "items[].score": None, "page": None, "pageSize": None,
                  "total": None}, ["active", "system"])


def sin_claves_claras() -> dict:
    ps = _personas(6, 35)
    filas = [{"c1": f"R-{i:03d}", "c2": p["dni"], "c3": p["telefono"], "c4": "pendiente"} for i, p in enumerate(ps)]
    datos = [_d(x, t) for p in ps for x, t in ((p["dni"], "ES_DNI"), (p["telefono"], "PHONE_NUMBER"))]
    return _caso("sin_claves_claras", json.dumps(filas, indent=2), datos,
                 {"[].c2": "ES_DNI", "[].c3": "PHONE_NUMBER", "[].c1": None, "[].c4": None},
                 ["pendiente"] + [f"R-{i:03d}" for i in range(6)])


def numeros_que_son_datos() -> dict:
    ps = _personas(3, 36)
    registros = [{"dni": p["numero"], "telefono": int(p["telefono"]), "codigo_postal": 46010 + i,
                  "expediente_anyo": 2024, "orden": i} for i, p in enumerate(ps)]
    datos = [_d(x, t) for p in ps for x, t in ((p["numero"], "ES_DNI"), (p["telefono"], "PHONE_NUMBER"))]
    return _caso("numeros_que_son_datos", json.dumps({"registros": registros}, indent=2), datos,
                 {"registros[].dni": "ES_DNI", "registros[].telefono": "PHONE_NUMBER",
                  "registros[].codigo_postal": "POSTAL_CODE", "registros[].orden": None}, [],
                 seudonimizar=True)


def claves_que_son_datos() -> dict:
    ps = _personas(4, 37)
    por_dni = {p["dni"]: {"plazas": 1 + i, "turno": "mañana"} for i, p in enumerate(ps[:3])}
    por_correo = {ps[3]["correo"]: {"avisos": True}}
    datos = [_d(p["dni"], "ES_DNI") for p in ps[:3]] + [_d(ps[3]["correo"], "EMAIL_ADDRESS")]
    return _caso("claves_que_son_datos", json.dumps({"reservas": por_dni, "suscripciones": por_correo},
                                                    ensure_ascii=False, indent=2), datos, {}, ["mañana"],
                 seudonimizar=True)


def textos_libres() -> dict:
    ps = _personas(3, 38)
    notas = [
        f"Llamó {ps[0]['completo']} desde el {ps[0]['telefono']} para pedir cita previa.",
        f"Se devuelve la fianza a la cuenta {ps[1]['iban']} a nombre de {ps[1]['completo']}.",
        f"Pendiente de que {ps[2]['completo']} (DNI {ps[2]['dni']}) firme el acta de replanteo.",
    ]
    incidencias = [{"id": 70 + i, "categoria": "atencion", "descripcion": n} for i, n in enumerate(notas)]
    datos = [_d(ps[0]["completo"], "PERSON"), _d(ps[0]["telefono"], "PHONE_NUMBER"), _d(ps[1]["iban"], "IBAN_CODE"),
             _d(ps[1]["completo"], "PERSON"), _d(ps[2]["completo"], "PERSON"), _d(ps[2]["dni"], "ES_DNI")]
    return _caso("textos_libres", json.dumps({"incidencias": incidencias}, ensure_ascii=False, indent=2), datos,
                 {"incidencias[].id": None, "incidencias[].categoria": None}, ["atencion"])


def credenciales() -> dict:
    cuentas = [{"usuario": "mgil.soler", "password": "Turia#2024", "pin": "4821", "rol": "tramitador"},
               {"usuario": "jferrer", "password": "Albufera_77", "pin": "9034", "rol": "consulta"}]
    datos = [_d(x, t) for c in cuentas for x, t in ((c["usuario"], "USER_ID"), (c["password"], "PASSWORD"),
                                                   (c["pin"], "PASSWORD"))]
    return _caso("credenciales", json.dumps({"cuentas": cuentas, "login": "admin.portal",
                                             "pwd": "Valencia2024!"}, indent=2),
                 datos + [_d("admin.portal", "USER_ID"), _d("Valencia2024!", "PASSWORD")],
                 {"cuentas[].usuario": "USER_ID", "cuentas[].password": "PASSWORD", "cuentas[].pin": "PASSWORD",
                  "cuentas[].rol": None}, ["tramitador", "consulta"])


def escapes() -> dict:
    p, q = _personas(2, 39)
    contenido = ("﻿" + json.dumps({"interesado": p["completo"], "correo": p["correo"],
                                        "cita": 'Dijo "vuelvo mañana"\ty se fue',
                                        "representante": q["completo"], "ciudad": "València"}, indent=2))
    datos = [_d(p["completo"], "PERSON"), _d(p["correo"], "EMAIL_ADDRESS"), _d(q["completo"], "PERSON")]
    return _caso("escapes", contenido, datos, {"ciudad": None, "cita": None},
                 ['Dijo "vuelvo mañana"\ty se fue', "València"], seudonimizar=True)


def nombres_que_no_son_personas() -> dict:
    p = _personas(1, 40)[0]
    contenido = {"departamento": {"nombre": "Urbanismo y Vivienda", "codigo": "URB"},
                 "tramite": {"name": "Licencia de obra menor", "plazo_dias": 30},
                 "aplicacion": {"nom": "Sede electrònica"},
                 "interesado": {"nombre": p["completo"]}}
    return _caso("nombres_que_no_son_personas", json.dumps(contenido, ensure_ascii=False, indent=2),
                 [_d(p["completo"], "PERSON")],
                 {"departamento.nombre": None, "tramite.name": None, "aplicacion.nom": None,
                  "interesado.nombre": "PERSON"},
                 ["Urbanismo y Vivienda", "Licencia de obra menor", "Sede electrònica", "URB"])


def json_lines() -> dict:
    ps = _personas(5, 41)
    lineas = [json.dumps({"fecha_registro": "2024-05-0" + str(i + 1), "nombre_completo": p["completo"],
                          "dni": p["dni"], "telefono": p["telefono"], "asunto": "Cita previa"},
                         ensure_ascii=False) for i, p in enumerate(ps)]
    contenido = "\r\n".join(lineas[:2]) + "\r\n\r\n" + "\r\n".join(lineas[2:]) + "\r\n"
    datos = [_d(x, t) for p in ps for x, t in ((p["completo"], "PERSON"), (p["dni"], "ES_DNI"),
                                               (p["telefono"], "PHONE_NUMBER"))]
    return _caso("json_lines", contenido, datos, {"[].dni": "ES_DNI", "[].telefono": "PHONE_NUMBER",
                                                  "[].asunto": None}, ["Cita previa"], formato="jsonl",
                 seudonimizar=True)


def sin_datos() -> dict:
    contenido = ('{\r\n\t"version": "3.2.1",\r\n\t"opciones": {"idioma": "es", "paginas": [1, 2, 3], '
                 '"umbral": 0.55, "activo": true, "limite": null},\r\n\t"tipos": ["PDF", "Word"]\r\n}\r\n')
    return _caso("sin_datos", contenido, [], {"version": None, "opciones.paginas[]": None},
                 ["3.2.1", "PDF", "Word"], sin_datos=True)


def desmarcado() -> dict:
    ps = _personas(3, 42)
    filas = [{"nombre": p["completo"], "telefono": p["telefono"]} for p in ps]
    return _caso("desmarcado", json.dumps(filas, ensure_ascii=False, indent=2),
                 [_d(p["completo"], "PERSON") for p in ps], {"[].telefono": None},
                 [p["telefono"] for p in ps], desmarcados=["PHONE_NUMBER"])


def roto() -> dict:
    return _caso("roto", '{\n  "nombre": "Ana",\n  "dni": "12345678Z",\n}\n', [], rechazo="json_invalid")


def muy_profundo() -> dict:
    return _caso("muy_profundo", '{"a": ' * 70 + "1" + "}" * 70, [], rechazo="json_too_deep")


def corpus() -> list[dict]:
    return [ficha_expediente(), listado_solicitantes(), inscritos_valenciano(), api_en_ingles(),
            sin_claves_claras(), numeros_que_son_datos(), claves_que_son_datos(), textos_libres(), credenciales(),
            escapes(), nombres_que_no_son_personas(), json_lines(), sin_datos(), desmarcado(), roto(),
            muy_profundo()]


def generar(destino: Path = DESTINO) -> list[dict]:
    destino.mkdir(parents=True, exist_ok=True)
    etiquetas = []
    for caso in corpus():
        (destino / caso["fichero"]).write_bytes(caso.pop("contenido").encode("utf-8"))
        etiquetas.append(caso)
    (destino / "etiquetas.json").write_text(json.dumps(etiquetas, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(etiquetas)} ficheros en {destino}")
    return etiquetas


if __name__ == "__main__":
    generar(Path(sys.argv[1]) if len(sys.argv) > 1 else DESTINO)
