"""Banco de credenciales: nombres de usuario, contraseñas, PIN y claves de acceso.

Un documento de "alta en la sede electronica" con cada caso en su linea, en
castellano y en valenciano, y dos listados de altas en tabla.  Hay casos con
etiqueta ("Usuario:", "Contrasenya:", "Clau d'accés:", "PIN:"), con el valor en
la linea siguiente, en prosa ("su usuario es...", "amb l'usuari..."), un correo
usado como usuario, y trampas que NO se tienen que tapar ("el usuario deberá
cambiar la contraseña", "Contraseña: (la que usted elija)", "Usuario
registrado", "clave catastral", "palabra clave", "Clave: 3").

Se fabrica en seis formatos: PDF digital, PDF escaneado (la pagina en imagen a
200 ppp), Word, texto, Excel y CSV (las dos tablas).  Datos inventados.

Etiquetas (etiquetas.json):
  casos     id, idioma, lineas, secretos [{texto, tipo}] y quedan (texto que
            tiene que seguir a la vista)
  tablas    id, cabecera, filas; cada celda de usuario o contraseña es un
            secreto y el nombre un dato de otro tipo (PERSON)

Uso: python -m evaluation.corpus_credenciales [DESTINO]   (por defecto evaluation/credenciales/corpus)
"""
from __future__ import annotations

import csv
import io
import json
import sys
from pathlib import Path

DESTINO = Path("evaluation/credenciales/corpus")
TITULO = "ALTA EN LA SEDE ELECTRÓNICA - comunicación de credenciales"


def _c(id_: str, idioma: str, lineas: list[str], secretos: list[tuple[str, str]] = (),
       quedan: list[str] = ()) -> dict:
    return {"id": id_, "idioma": idioma, "lineas": lineas,
            "secretos": [{"texto": t, "tipo": tipo} for t, tipo in secretos], "quedan": list(quedan)}


U, P = "USER_ID", "PASSWORD"

CASOS = [
    _c("E01", "es", ["Usuario: jgarcia"], [("jgarcia", U)], ["Usuario:"]),
    _c("E02", "es", ["Login: ana.perez"], [("ana.perez", U)], ["Login:"]),
    _c("E03", "es", ["Nombre de usuario: pmartinez22"], [("pmartinez22", U)], ["Nombre de usuario:"]),
    _c("E04", "es", ["User ID: u48213"], [("u48213", U)], ["User ID:"]),
    _c("E05", "es", ["Contraseña: Valencia2024!"], [("Valencia2024!", P)], ["Contraseña:"]),
    _c("E06", "es", ["Clave de acceso: K9x!mP2q"], [("K9x!mP2q", P)], ["Clave de acceso:"]),
    _c("E07", "es", ["Password: Sol3dad*"], [("Sol3dad*", P)], ["Password:"]),
    _c("E08", "es", ["PIN: 4821"], [("4821", P)], ["PIN:"]),
    _c("E09", "es", ["Clave provisional: Abc12345"], [("Abc12345", P)], ["Clave provisional:"]),
    _c("E10", "es", ["Nombre de usuario:", "rsanchez"], [("rsanchez", U)], ["Nombre de usuario:"]),
    _c("E11", "es", ["Contraseña:", "Burjassot.19"], [("Burjassot.19", P)], ["Contraseña:"]),
    _c("E12", "es", ["Le comunicamos que su usuario es lmorales y su contraseña provisional Paterna2025!,",
                     "que deberá cambiar."], [("lmorales", U), ("Paterna2025!", P)],
       ["Le comunicamos que su usuario es", "y su contraseña provisional"]),
    _c("E13", "es", ["La interesada accederá con el usuario cnavarro7 a la sede electrónica."],
       [("cnavarro7", U)], ["La interesada accederá con el usuario", "a la sede electrónica."]),
    _c("E14", "es", ["Usuario: laura.pons@example.com"], [("laura.pons@example.com", U)], ["Usuario:"]),
    _c("E15", "es", ["Accederá con su correo tomas.vidal@example.org como usuario."],
       [("tomas.vidal@example.org", "EMAIL_ADDRESS")], ["Accederá con su correo", "como usuario."]),
    _c("V01", "va", ["Usuari: mlopez84"], [("mlopez84", U)], ["Usuari:"]),
    _c("V02", "va", ["Contrasenya: Torrent#77"], [("Torrent#77", P)], ["Contrasenya:"]),
    _c("V03", "va", ["Nom d'usuari: vferrer"], [("vferrer", U)], ["Nom d'usuari:"]),
    _c("V04", "va", ["Clau d'accés: Q7w!rT5z"], [("Q7w!rT5z", P)], ["Clau d'accés:"]),
    _c("V05", "va", ["Contrasenya:", "Xativa_2025"], [("Xativa_2025", P)], ["Contrasenya:"]),
    _c("V06", "va", ["El seu usuari és jbosch i la contrasenya provisional Gandia#31."],
       [("jbosch", U), ("Gandia#31", P)], ["El seu usuari és", "i la contrasenya provisional"]),
    _c("V07", "va", ["Accedirà amb l'usuari aroig91 a la seu electrònica."], [("aroig91", U)],
       ["Accedirà amb l'usuari", "a la seu electrònica."]),
    _c("V08", "va", ["Codi PIN: 7395"], [("7395", P)], ["Codi PIN:"]),
    _c("T01", "es", ["El usuario deberá cambiar la contraseña en el primer acceso."],
       quedan=["El usuario deberá cambiar la contraseña en el primer acceso."]),
    _c("T02", "es", ["Contraseña: (la que usted elija)"], quedan=["Contraseña: (la que usted elija)"]),
    _c("T03", "es", ["Usuario registrado"], quedan=["Usuario registrado"]),
    _c("T04", "es", ["Consulte la clave catastral del inmueble en la Sede del Catastro."],
       quedan=["Consulte la clave catastral del inmueble en la Sede del Catastro."]),
    _c("T05", "es", ["Palabras clave: subvención, alquiler, vivienda"],
       quedan=["Palabras clave: subvención, alquiler, vivienda"]),
    _c("T06", "es", ["Código de clasificación - Clave: 3 - Serie: 112"],
       quedan=["Código de clasificación - Clave: 3 - Serie: 112"]),
    _c("T07", "va", ["L'usuari haurà de canviar la contrasenya en el primer accés."],
       quedan=["L'usuari haurà de canviar la contrasenya en el primer accés."]),
    _c("T08", "va", ["Usuari registrat"], quedan=["Usuari registrat"]),
    _c("T09", "es", ["Cambio de contraseña: obligatorio"], quedan=["Cambio de contraseña: obligatorio"]),
    _c("T10", "es", ["Su contraseña es personal e intransferible."],
       quedan=["Su contraseña es personal e intransferible."]),
]

TABLAS = [
    {"id": "TES", "cabecera": ["Nombre y apellidos", "Usuario", "Contraseña"],
     "filas": [["Marta Gil Soler", "mgil", "Ribarroja!3"],
               ["Pau Climent Vives", "pcliment", "Alzira_2024"],
               ["Rosa Font Navarro", "rfont", "Silla#808"]]},
    {"id": "TVA", "cabecera": ["Nom i cognoms", "Usuari", "Contrasenya"],
     "filas": [["Joan Puig Ferrer", "jpuig", "Cullera.55"],
               ["Neus Albert Mora", "nalbert", "Sueca%21"]]},
]


def secretos_de_tabla(tabla: dict) -> list[dict]:
    return [{"texto": v, "tipo": tipo} for f in tabla["filas"] for v, tipo in zip(f[1:], (U, P))]


def nombres_de_tabla(tabla: dict) -> list[str]:
    return [f[0] for f in tabla["filas"]]


# --- fabricar -----------------------------------------------------------------------

def pdf_digital(ruta: Path) -> None:
    import fitz

    doc = fitz.open()
    p = doc.new_page()
    y = 50
    p.insert_text((50, y), TITULO, fontsize=11)
    y += 26
    for caso in CASOS:
        if y > 760:
            p = doc.new_page()
            y = 50
        for linea in caso["lineas"]:
            p.insert_text((50, y), linea, fontsize=10)
            y += 14
        y += 8
    for tabla in TABLAS:
        if y > 640:
            p = doc.new_page()
            y = 50
        else:
            y += 10
        xs = (50, 230, 360)
        for x, c in zip(xs, tabla["cabecera"]):
            p.insert_text((x, y), c, fontsize=10)
        p.draw_line((48, y + 4), (520, y + 4))
        y += 18
        for fila in tabla["filas"]:
            for x, c in zip(xs, fila):
                p.insert_text((x, y), c, fontsize=10)
            y += 16
        y += 14
    doc.save(ruta)


def pdf_escaneado(origen: Path, ruta: Path, dpi: int = 200) -> None:
    import fitz

    src = fitz.open(origen)
    doc = fitz.open()
    for page in src:
        pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        nueva = doc.new_page(width=page.rect.width, height=page.rect.height)
        nueva.insert_image(nueva.rect, stream=pix.tobytes("png"))
    doc.save(ruta)


def word(ruta: Path) -> None:
    import docx

    d = docx.Document()
    d.add_paragraph(TITULO)
    for caso in CASOS:
        for linea in caso["lineas"]:
            d.add_paragraph(linea)
    for tabla in TABLAS:
        t = d.add_table(rows=1 + len(tabla["filas"]), cols=3)
        for fila, valores in zip(t.rows, [tabla["cabecera"]] + tabla["filas"]):
            for celda, v in zip(fila.cells, valores):
                celda.text = v
    d.save(ruta)


def texto(ruta: Path) -> None:
    partes = [TITULO, ""]
    for caso in CASOS:
        partes += caso["lineas"] + [""]
    for tabla in TABLAS:
        partes += ["\t".join(tabla["cabecera"])] + ["\t".join(f) for f in tabla["filas"]] + [""]
    ruta.write_text("\n".join(partes), encoding="utf-8")


def excel(ruta: Path) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    for i, tabla in enumerate(TABLAS):
        ws = wb.active if i == 0 else wb.create_sheet()
        ws.title = "Altas" if tabla["id"] == "TES" else "Altes"
        ws.append(tabla["cabecera"])
        for f in tabla["filas"]:
            ws.append(f)
    wb.save(ruta)


def tabla_csv(ruta: Path) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(TABLAS[0]["cabecera"])
    for tabla in TABLAS:
        for f in tabla["filas"]:
            w.writerow(f)
    ruta.write_bytes(buf.getvalue().encode("utf-8"))


FICHEROS = {"digital": "credenciales.pdf", "escaneado": "credenciales_escaneado.pdf",
            "word": "credenciales.docx", "texto": "credenciales.txt", "excel": "credenciales.xlsx",
            "csv": "credenciales.csv"}


def fabricar(destino: Path = DESTINO) -> None:
    destino.mkdir(parents=True, exist_ok=True)
    pdf_digital(destino / FICHEROS["digital"])
    pdf_escaneado(destino / FICHEROS["digital"], destino / FICHEROS["escaneado"])
    word(destino / FICHEROS["word"])
    texto(destino / FICHEROS["texto"])
    excel(destino / FICHEROS["excel"])
    tabla_csv(destino / FICHEROS["csv"])
    (destino / "etiquetas.json").write_text(
        json.dumps({"casos": CASOS, "tablas": TABLAS, "ficheros": FICHEROS}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"{len(CASOS)} casos y {len(TABLAS)} tablas en {destino}")


if __name__ == "__main__":
    fabricar(Path(sys.argv[1]) if len(sys.argv) > 1 else DESTINO)
