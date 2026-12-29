import os

from app.core.config import settings

# Presidio reads PRESIDIO_DEVICE at import time to pick the NER device.  Drive it
# from settings so the transformer NER can use the GPU when available; spaCy
# degrades to CPU automatically if GPU support (cupy) is absent.
from app.core.dispositivo import usar_gpu  # noqa: E402

os.environ.setdefault(
    "PRESIDIO_DEVICE",
    "cuda" if usar_gpu(settings.ner_use_gpu) else "cpu",
)

import functools
import logging
import re
from collections import defaultdict
from typing import Literal

# Institutional name roots used to detect document-issuing organisations that are
# context entities, not PII subjects (RGPD Art. 4).  Centralised in
# institution_filter.py and reused here for NER false-positive filtering.
from app.services.pii.institution_filter import INSTITUTION_NAME_RE as _INSTITUTION_NAME_RE
from app.services.pii.institution_filter import PUBLIC_INSTITUTION_RE as _PUBLIC_INSTITUTION_RE

from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider

from app.services.pii import conversacion, credenciales, fechas, gazetteer
from app.services.pii.models import PiiEntity
from app.services.pii import identificadores
from app.services.pii.recognizers_es import build_spanish_pattern_recognizers
from app.services.pii.validators_es import DNI_LETTERS, is_valid_dni, is_valid_spanish_iban

logger = logging.getLogger(__name__)


SUPPORTED_LANGUAGES = ["es"]
# Único modo de redacción: para anonimizar, un identificador que no supera la
# validación de checksum sigue siendo PII (un DNI con un dígito mal leído por
# OCR identifica igual).  Los validadores (mod-23, mod-97…) se conservan como
# evidencia positiva, nunca como veto.
RedactionMode = Literal["strict"]


#: Donde acaba un nombre que sigue a un rotulo ("Solicitante: Teresa Navarro Gil,
#: con DNI ..."): en una coma seguida de minuscula (", con DNI", ", mayor de
#: edad"), antes de "con DNI/NIF/NIE/domicilio", o en el punto final (no en el
#: de una abreviatura: "S.A.", "C.B.").  "Navarro Gil, Teresa" no se corta: tras
#: la coma va mayuscula.
_FIN_DE_NOMBRE = re.compile(
    r",[^\S\r\n]+(?=[a-zà-ÿ])"
    r"|[^\S\r\n]+(?:[Cc]on|[Aa]mb|[Pp]rovist[oa])[^\S\r\n]+(?:DNI|NIF|NIE|D\.N\.I\.|N\.I\.F\.|[Dd]omicili[o]?)\b"
    r"|(?<=[^\W\d_]{2})[.;][^\S\r\n]*$")

LABELED_FIELD_PATTERNS: list[tuple[str, str]] = [
    (
        "PERSON",
        r"(?im)^[^\S\r\n]*(?:solicitante|interesado|titular|ordenante|beneficiario(?:a)?|entidad(?:[^\S\r\n]+bancaria)?|banco|promotor(?:a)?|propietario(?:a)?|representante|arquitecto(?:a)?|t[eé]cnico(?:a)?|m[eé]dico[^\S\r\n]+responsable|doctor(?:a)?|nombre(?:[^\S\r\n]+completo)?|nombre(?:[^\S\r\n]+y[^\S\r\n]+apellidos)?|apellidos|persona|paciente(?:[^\S\r\n]+nombre)?|trabajador(?:a)?|empleado(?:a)?|notificado(?:a)?|destinatario(?:a)?|empadronado(?:a)?|persona[^\S\r\n]+empadronada)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n:]+?)[^\S\r\n]*$",
    ),
    (
        # Glued financial party label (bank-transfer tables read by OCR):
        # MinerU merges header+value cells without separator, e.g.
        # "ORDENANTEDE LA FUENTE SAEZ NOTARIOS C.B. BENEFICIARIOREGISTRO…".
        # Case-sensitive on purpose: only the all-caps table label fires, never
        # prose ("el beneficiario podrá…").  The value is the following
        # uppercase run, stopping before the next known financial label.
        # Always redacted (company names included) — party identity is PII here.
        # "BENEFICIARIOS" suelto (un titulo: "LISTADO DE BENEFICIARIOS - ...") no
        # es el rotulo: la S del plural no es la inicial de un nombre pegado
        # (que si lo es en "BENEFICIARIOSANCHEZ...").
        "PERSON",
        r"(?:ORDENANTE|BENEFICIARIO)(?!S(?![A-ZÁÉÍÓÚÑÜ]))[^\S\r\n]*"
        r"(?P<value>[A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ .,\-&/]{3,60}?)"
        r"[^\S\r\n]*(?=ORDENANTE|BENEFICIARIO|ENTIDAD|BANCO|IMPORTE|TIPO|MONEDA|"
        r"REFERENCIA|CONCEPTO|FECHA|CUENTA|IBAN|SWIFT|TOTAL|\r|\n|$)",
    ),
    (
        # Date-only value capture stops at the date token, not end-of-line.
        # Prevents run-on lines like "Nacimiento: 12/03/1983 Domicilio:Calle X"
        # from absorbing the address into the DOB value (IoU < 0.5 → FN).
        # Abbreviations: "F. nac.", "F. nacim.", "F. nacimiento" cover
        # form fields in notificacion_ayuntamiento, certificado_empadronamiento,
        # and contrato_laboral.  Automatic next-line variant (_COLON_NL_SUFFIX)
        # handles "F. nac.:\n31/05/1985" formats.
        "DATE_OF_BIRTH",
        r"(?im)^[^\S\r\n]*(?:fecha[^\S\r\n]+de[^\S\r\n]+nacimiento|fecha[^\S\r\n]+nacimiento|fecha[^\S\r\n]+nac(?:im?)?\.?|f\.[^\S\r\n]*nac(?:im?)?\.?|f\.[^\S\r\n]*naix\.?|f\.[^\S\r\n]+nacimiento|nacimiento)[^\S\r\n]*:[^\S\r\n]*(?P<value>(?:0?[1-9]|[12]\d|3[01])[/.\-](?:0?[1-9]|1[0-2])[/.\-](?:19|20)\d{2}(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?)",
    ),
    (
        "ES_DNI",
        r"(?im)^[^\S\r\n]*(?:dni|nif|dni/nif|nif/dni|documento[^\S\r\n]+nacional|documento[^\S\r\n]+de[^\S\r\n]+identidad)(?:[^\S\r\n]+n(?:[ºo°]\.?|\.º|[uú]m(?:ero)?\.?))?[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ES_NIE",
        r"(?im)^[^\S\r\n]*(?:nie|nif/nie|nie/nif|nie(?:[^\S\r\n]+representante)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ES_CIF",
        r"(?im)^[^\S\r\n]*(?:cif(?:[^\S\r\n]+empresa(?:[^\S\r\n]+constructora)?)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "PASSPORT",
        r"(?im)^[^\S\r\n]*(?:pasaporte)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "EMAIL_ADDRESS",
        r"(?im)^[^\S\r\n]*(?:email(?:[^\S\r\n]+personal|[^\S\r\n]+contacto)?|e-mail|correo(?:[^\S\r\n]+personal)?|correo[^\S\r\n]+electr[oó]nico)[^\S\r\n]*:[^\S\r\n]*(?P<value>[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    ),
    (
        "PHONE_NUMBER",
        r"(?im)^[^\S\r\n]*(?:tel[eé]fono(?:[^\S\r\n]+m[oó]vil|[^\S\r\n]+alternativo|[^\S\r\n]+contacto)?|telefono(?:[^\S\r\n]+movil)?|telf\.?|m[oó]vil)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n:]+?)[^\S\r\n]*$",
    ),
    (
        # Account-like labeled values require ≥8 digits (validated in
        # _detect_labeled_fields) so a prose value ("la indicada arriba")
        # after "Cuenta del beneficiario:" is not redacted.
        "IBAN_CODE",
        r"(?im)^[^\S\r\n]*(?:iban|cuenta[^\S\r\n]+bancaria|cuenta[^\S\r\n]+del?[^\S\r\n]+(?:beneficiario|ordenante)|cuenta[^\S\r\n]+(?:beneficiario|ordenante)|n[uú]mero[^\S\r\n]+de[^\S\r\n]+cuenta|n[^\S\r\n]*[º°.]?[^\S\r\n]*de[^\S\r\n]+cuenta|num\.?[^\S\r\n]+cuenta)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        # ES-specific IBAN colon: captures full IBAN including newline-split groups.
        # Flexible grouping (20 digits, any separators) covers irregular layouts.
        "IBAN_CODE",
        r"(?im)^[^\S\r\n]*(?:iban|cuenta[^\S\r\n]+bancaria|n[uú]mero[^\S\r\n]+de[^\S\r\n]+cuenta)[^\S\r\n]*:[^\S\r\n]*(?P<value>ES\d{2}(?:[ \t\n\-]?\d){20})",
    ),
    (
        "ADDRESS",
        r"(?im)^[^\S\r\n]*(?:direcci[oó]n(?:[^\S\r\n]+postal|[^\S\r\n]+de[^\S\r\n]+notificaci[oó]n|[^\S\r\n]+habitual|[^\S\r\n]+fiscal)?|domicilio(?:[^\S\r\n]+fiscal|[^\S\r\n]+habitual|[^\S\r\n]+de[^\S\r\n]+notificaci[oó]n|[^\S\r\n]+de[^\S\r\n]+empadronamiento)?|residencia|via[^\S\r\n]+notificaci[oó]n)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "POSTAL_CODE",
        r"(?im)^[^\S\r\n]*(?:c[oó]digo[^\S\r\n]+postal|cp)[^\S\r\n]*:[^\S\r\n]*(?P<value>\d{5})[^\S\r\n]*$",
    ),
    (
        "CASE_NUMBER",
        r"(?im)^[^\S\r\n]*(?:expediente(?:[^\S\r\n]+municipal)?|n[uú]mero[^\S\r\n]+de[^\S\r\n]+expediente|exp\.?(?:[^\S\r\n]+n[uú]m\.?)?|id[^\S\r\n]+caso)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "PROFESSIONAL_LICENSE",
        r"(?im)^[^\S\r\n]*(?:n[ºo][^\S\r\n]+colegiado|colegiado|n[uú]mero[^\S\r\n]+de[^\S\r\n]+colegiado)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "LICENSE_PLATE",
        r"(?im)^[^\S\r\n]*(?:matr[ií]cula(?:[^\S\r\n]+veh[ií]culo(?:[^\S\r\n]+visita(?:[^\S\r\n]+obra)?)?)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "URL",
        r"(?im)^[^\S\r\n]*(?:web|url(?:[^\S\r\n]+documentaci[oó]n)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "CADASTRAL_REFERENCE",
        r"(?im)^[^\S\r\n]*(?:referencia[^\S\r\n]+catastral|ref\.[^\S\r\n]+catastral|catastral)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "CREDIT_CARD",
        r"(?im)^[^\S\r\n]*(?:tarjeta(?:[^\S\r\n]+bancaria)?(?:[^\S\r\n]+de[^\S\r\n]+prueba)?|tarjeta[^\S\r\n]+de[^\S\r\n]+prueba)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    # USER_ID: el usuario y la contraseña van por su detector (pii/credenciales.py),
    # que exige forma de usuario al valor.
    (
        "IP_ADDRESS",
        r"(?im)^[^\S\r\n]*(?:ip(?:[^\S\r\n]+(?:de[^\S\r\n]+)?[uú]ltima[^\S\r\n]+conexi[oó]n)?|ip[^\S\r\n]+reservada(?:[^\S\r\n]+para[^\S\r\n]+documentaci[oó]n)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>\d{1,3}(?:\.\d{1,3}){3}[^\r\n]*?)[^\S\r\n]*$",
    ),
    (
        # "Acceso al expediente: IP" — notificacion_sancionador log field.
        "IP_ADDRESS",
        r"(?im)^[^\S\r\n]*acceso[^\S\r\n]+al[^\S\r\n]+expediente[^\S\r\n]*:[^\S\r\n]*(?P<value>\d{1,3}(?:\.\d{1,3}){3})[^\S\r\n]*$",
    ),
    (
        "MEDICAL_ID",
        r"(?im)^[^\S\r\n]*(?:paciente[^\S\r\n]+id|identificador[^\S\r\n]+m[eé]dico|identificador[^\S\r\n]+sanitario(?:[^\S\r\n]+ficticio)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "POLICY_NUMBER",
        r"(?im)^[^\S\r\n]*(?:p[oó]liza|seguro[^\S\r\n]+m[eé]dico)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ES_NSS",
        r"(?im)^[^\S\r\n]*(?:nass|n[uú]mero[^\S\r\n]+de[^\S\r\n]+afiliaci[oó]n|n[uú]m\.?[^\S\r\n]+afiliaci[oó]n)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
]


# -----------------------------------------------------------------------
# Valencian / Catalan labeled-field patterns (colon form)
# -----------------------------------------------------------------------
LABELED_FIELD_PATTERNS_VAL_CAT: list[tuple[str, str]] = [
    (
        "PERSON",
        # Cargos en valenciano, espejo de la lista castellana: sin ellos el nombre
        # tras «Representant:» o «Interessada:» dependía solo del NER.  El punto
        # volado de «sol·licitant» es opcional (la extracción lo conserva).
        r"(?im)^[^\S\r\n]*(?:nom(?:[^\S\r\n]+complet|[^\S\r\n]+i[^\S\r\n]+cognoms)?|cognoms|sol[·.]?licitant|titular"
        # Femenino valenciano: interessat → interessada, beneficiari → beneficiària.
        r"|interessa(?:t(?:/da)?|da)|benefici(?:ari(?:/[àa]ria)?|[àa]ria)|ordenant|promotor(?:/a|a)?"
        r"|propieta(?:ri(?:/[àa]ria)?|[àa]ria)|representant(?:[^\S\r\n]+legal)?|arquitect(?:e(?:/a)?|a)"
        r"|t[eè]cnic(?:/a|a)?|metge(?:/essa|ssa)?(?:[^\S\r\n]+responsable)?|pacient"
        r"|treballador(?:/a|a)?|persona[^\S\r\n]+treballadora|emplea(?:t(?:/da)?|da)"
        r"|notifica(?:t(?:/da)?|da)|destinata(?:ri(?:/[àa]ria)?|[àa]ria)|empadrona(?:t(?:/da)?|da)|persona[^\S\r\n]+empadronada)"
        r"[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n:]+?)[^\S\r\n]*$",
    ),
    (
        "DATE_OF_BIRTH",
        r"(?im)^[^\S\r\n]*(?:data[^\S\r\n]+de[^\S\r\n]+naixement|data[^\S\r\n]+naixement|data[^\S\r\n]+nac\.?)[^\S\r\n]*:[^\S\r\n]*(?P<value>(?:0?[1-9]|[12]\d|3[01])[/.\-](?:0?[1-9]|1[0-2])[/.\-](?:19|20)\d{2}(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?)",
    ),
    (
        "ES_DNI",
        r"(?im)^[^\S\r\n]*(?:dni|nif|n[uú]mero[^\S\r\n]+d'identificaci[oó](?:[^\S\r\n]+fiscal)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ES_NIE",
        r"(?im)^[^\S\r\n]*(?:nie)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "PASSPORT",
        r"(?im)^[^\S\r\n]*(?:passaport)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "EMAIL_ADDRESS",
        r"(?im)^[^\S\r\n]*(?:correu(?:[^\S\r\n]+electr[oò]nic)?|adre[cç]a[^\S\r\n]+electr[oò]nica)[^\S\r\n]*:[^\S\r\n]*(?P<value>[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    ),
    (
        "PHONE_NUMBER",
        r"(?im)^[^\S\r\n]*(?:tel[eè]fon(?:[^\S\r\n]+m[oò]bil)?|m[oò]bil)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n:]+?)[^\S\r\n]*$",
    ),
    (
        "IBAN_CODE",
        r"(?im)^[^\S\r\n]*(?:compte[^\S\r\n]+bancari|iban)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ADDRESS",
        r"(?im)^[^\S\r\n]*(?:adre[cç]a(?:[^\S\r\n]+postal)?|domicili(?:[^\S\r\n]+fiscal|[^\S\r\n]+habitual)?|resid[eè]ncia|via[^\S\r\n]+notificaci[oó])[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "CASE_NUMBER",
        r"(?im)^[^\S\r\n]*(?:expedient(?:[^\S\r\n]+municipal)?|n[uú]mero[^\S\r\n]+d'expedient)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "PROFESSIONAL_LICENSE",
        r"(?im)^[^\S\r\n]*(?:n[uú]mero[^\S\r\n]+de[^\S\r\n]+col[·l]egiat|num[^\S\r\n]+col[·l]egiat)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "LICENSE_PLATE",
        r"(?im)^[^\S\r\n]*(?:matr[ií]cula(?:[^\S\r\n]+del[^\S\r\n]+vehicle)?)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "POSTAL_CODE",
        r"(?im)^[^\S\r\n]*(?:codi[^\S\r\n]+postal)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "CADASTRAL_REFERENCE",
        r"(?im)^[^\S\r\n]*(?:refer[eè]ncia[^\S\r\n]+cadastral)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ES_NSS",
        r"(?im)^[^\S\r\n]*(?:nass|n[uú]mero[^\S\r\n]+d'afiliaci[oó])[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    # Party declarations in Valencian/Spanish bilateral legal contracts.
    # "D'UNA PART: NAME, role" / "D'ALTRA PART: NAME, role"
    # "DE UNA PARTE: NAME, role" / "DE OTRA PARTE: NAME, role"
    # Heuristic: captures up to the first comma so the role title is excluded.
    # Generalizable to any bilingual administrative contract using this structure.
    # LEARNABLE: if the corpus includes contracts with different party markers,
    # extend the alternation list (e.g. "DE PART VENDEDORA", "EN QUALITAT DE").
    (
        # Party declarations: accept both ASCII apostrophe (') and Unicode right
        # single quotation mark (’ — common in PDF-extracted text).
        "PERSON",
        "(?im)^[^\\S\\r\\n]*d(?:e|'|’|‘)[^\\S\\r\\n]*(?:una|altra|otra)[^\\S\\r\\n]+part(?:e)?[^\\S\\r\\n]*:[^\\S\\r\\n]*(?P<value>[^\\r\\n,]+?)[^\\S\\r\\n]*(?:,|$)",
    ),
]

# Append Valencian/Catalan patterns to the main list
LABELED_FIELD_PATTERNS = LABELED_FIELD_PATTERNS + LABELED_FIELD_PATTERNS_VAL_CAT  # type: ignore[name-defined]


# Role/office words after "Dirección" that mark an organisational unit, not a
# postal address ("Dirección Facultativa / General / Técnica / de Obra(s) /
# de Ejecución").  Used as a negative lookahead in the no-colon ADDRESS pattern.
_DIR_ROLE_LOOKAHEAD = (
    r"[^\S\r\n]+(?:general|facultativa|t[eé]cnica|"
    r"de[^\S\r\n]+obra(?:s)?|de[^\S\r\n]+ejecuci[oó]n)"
)


# ---------------------------------------------------------------------------
# Etiquetas bilingües valenciano/castellano ("NOM / NOMBRE") con el valor en la
# línea siguiente, sin dos puntos — formato habitual de formularios de la
# administración valenciana.  Dispara con la etiqueta valenciana sola o con la
# compuesta en cualquier orden; la castellana sola NO (ya la cubren los
# patrones existentes y añadirla en next-line sin colon sería arriesgado).
# CÀRREC/CARGO se excluye a propósito: el cargo es contexto, no PII (misma
# política que Antefirma / "Dirección Facultativa").
# ---------------------------------------------------------------------------

def _bi_label(val: str, cast: str) -> str:
    """Etiqueta bilingüe: valenciano solo, VAL/CAST o CAST/VAL."""
    sep = r"[^\S\r\n]*/[^\S\r\n]*"
    return rf"(?:{val}(?:{sep}{cast})?|{cast}{sep}{val})"


# El valor de la línea siguiente no puede ser a su vez otra etiqueta bilingüe
# (campo vacío seguido del siguiente campo).
_BI_VALUE_GUARD = (
    r"(?!(?:NOM|NOMBRE|COGNOMS?|APELLIDOS?|DNI|NIF|ADRE[ÇC]A|DIRECCI[OÓ]N?|"
    r"TEL[ÈE]FONO?|DATA|FECHA|MUNICIPIO?|SIGNATURA|FIRMA|C[ÀA]RREC|CARGO)\b)"
)

_BI_NL = r"[^\S\r\n]*\r?\n[^\S\r\n]*"
_BI_NAME_VALUE = (
    _BI_VALUE_GUARD + r"(?P<value>[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][^\r\n:]*?)[^\S\r\n]*$"
)

_BILINGUAL_NEXTLINE_PATTERNS: list[tuple[str, str]] = [
    ("PERSON", rf"(?im)^[^\S\r\n]*{_bi_label('nom', 'nombre')}{_BI_NL}{_BI_NAME_VALUE}"),
    ("PERSON", rf"(?im)^[^\S\r\n]*{_bi_label('cognoms?', 'apellidos?')}{_BI_NL}{_BI_NAME_VALUE}"),
    ("PERSON", rf"(?im)^[^\S\r\n]*{_bi_label('signatura', 'firma')}{_BI_NL}{_BI_NAME_VALUE}"),
    ("ES_DNI", rf"(?im)^[^\S\r\n]*{_bi_label('dni', 'nif')}{_BI_NL}(?P<value>[0-9][0-9.\- ]{{6,14}}[A-Za-z]?)[^\S\r\n]*$"),
    ("ADDRESS", rf"(?im)^[^\S\r\n]*{_bi_label('adre[çc]a', 'direcci[oó]n?')}{_BI_NL}{_BI_NAME_VALUE}"),
    ("ADDRESS", rf"(?im)^[^\S\r\n]*{_bi_label('municipi', 'municipio')}{_BI_NL}{_BI_NAME_VALUE}"),
    ("PHONE_NUMBER", rf"(?im)^[^\S\r\n]*{_bi_label('tel[èe]fon', 'tel[ée]fono')}{_BI_NL}(?P<value>[+0-9][0-9 .\-()]{{6,20}})[^\S\r\n]*$"),
    ("DATE_TIME", rf"(?im)^[^\S\r\n]*{_bi_label('data', 'fecha')}{_BI_NL}(?P<value>\d{{1,2}}[/.\-]\d{{1,2}}[/.\-]\d{{2,4}}(?:[^\S\r\n]+\d{{1,2}}:\d{{2}})?)[^\S\r\n]*$"),
]


NO_COLON_FIELD_PATTERNS: list[tuple[str, str]] = [
    (
        "PERSON",
        r"(?im)^[^\S\r\n]*(?:nombre[^\S\r\n]+completo|nombre|persona|trabajador(?:a)?|empleado(?:a)?|ordenante|beneficiario(?:a)?|titular|entidad(?:[^\S\r\n]+bancaria)?|banco)[^\S\r\n]+(?P<value>[^\r\n:]+?)[^\S\r\n]*$",
    ),
    (
        "DATE_OF_BIRTH",
        r"(?im)^[^\S\r\n]*(?:fecha[^\S\r\n]+de[^\S\r\n]+nacimiento|fecha[^\S\r\n]+nacimiento|fecha[^\S\r\n]+nac(?:im?)?\.?|f\.[^\S\r\n]*nac(?:im?)?\.?|f\.[^\S\r\n]*naix\.?|f\.[^\S\r\n]+nacimiento|nacimiento)[^\S\r\n]+(?P<value>(?:0?[1-9]|[12]\d|3[01])[/.\-](?:0?[1-9]|1[0-2])[/.\-](?:19|20)\d{2}(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?)",
    ),
    (
        "ES_DNI",
        r"(?im)^[^\S\r\n]*(?:dni/nif|dni[^\S\r\n]+nif|nif/dni|nif[^\S\r\n]+dni|documento[^\S\r\n]+nacional|dni|nif)(?:[^\S\r\n]+n(?:[ºo°]\.?|\.º|[uú]m(?:ero)?\.?))?[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "ES_NIE",
        r"(?im)^[^\S\r\n]*(?:nif/nie|nif[^\S\r\n]+nie|nie/nif|nie[^\S\r\n]+nif|nie)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "PASSPORT",
        r"(?im)^[^\S\r\n]*(?:pasaporte)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "PHONE_NUMBER",
        r"(?im)^[^\S\r\n]*(?:tel[eé]fono[^\S\r\n]+m[oó]vil|telefono[^\S\r\n]+movil|tel[eé]fono|telefono)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "EMAIL_ADDRESS",
        r"(?im)^[^\S\r\n]*(?:email[^\S\r\n]+personal|email|correo)[^\S\r\n]+(?P<value>[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    ),
    (
        # "Dirección" followed by a role/office word ("Dirección Facultativa /
        # General / Técnica / de Obra / de Ejecución") is an organisational unit,
        # not a postal address — excluded via the negative lookahead.
        "ADDRESS",
        r"(?im)^[^\S\r\n]*(?:direcci[oó]n[^\S\r\n]+postal|direccion[^\S\r\n]+postal|"
        r"direcci[oó]n(?!" + _DIR_ROLE_LOOKAHEAD + r")|"
        r"direccion(?!" + _DIR_ROLE_LOOKAHEAD + r")|residencia)"
        r"[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        # ADDRESS next-line no-colon: "Domicilio\nCalle X, N, CP Ciudad"
        # Covers formulario_medico table format where label and value are on
        # separate lines with no separator.
        "ADDRESS",
        r"(?im)^[^\S\r\n]*domicilio[^\S\r\n]*\r?\n[^\S\r\n]*(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        # No-colon IBAN: require value to start with ES IBAN format.
        # Removed the generic variant that captured arbitrary text like "pago"
        # from column headers such as "IBAN pago" in nómina documents.
        "IBAN_CODE",
        r"(?im)^[^\S\r\n]*(?:iban)[^\S\r\n]+(?P<value>ES\d{2}(?:[ \t\n\-]?\d){20})",
    ),
    (
        "CREDIT_CARD",
        r"(?im)^[^\S\r\n]*(?:tarjeta(?:[^\S\r\n]+bancaria)?(?:[^\S\r\n]+de[^\S\r\n]+prueba)?|tarjeta[^\S\r\n]+de[^\S\r\n]+prueba)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    # "Usuario <lo que siga>" sin dos puntos se comia frases enteras ("Usuario
    # registrado", "usuario deberá cambiar la contraseña..." en la segunda pasada
    # del escaneado): el usuario va por pii/credenciales.py.
    (
        "IP_ADDRESS",
        r"(?im)^[^\S\r\n]*(?:ip(?:[^\S\r\n]+(?:de[^\S\r\n]+)?[uú]ltima[^\S\r\n]+conexi[oó]n)?|ip[^\S\r\n]+reservada(?:[^\S\r\n]+para[^\S\r\n]+documentaci[oó]n)?)[^\S\r\n]+(?P<value>\d{1,3}(?:\.\d{1,3}){3})[^\S\r\n]*$",
    ),
    (
        "MEDICAL_ID",
        r"(?im)^[^\S\r\n]*(?:paciente[^\S\r\n]+id|identificador[^\S\r\n]+m[eé]dico|identificador[^\S\r\n]+sanitario)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "POLICY_NUMBER",
        r"(?im)^[^\S\r\n]*(?:p[oó]liza|seguro[^\S\r\n]+m[eé]dico)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        "LICENSE_PLATE",
        r"(?im)^[^\S\r\n]*(?:matr[ií]cula|matricula)[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$",
    ),
    (
        # License plate on the next line (table format without colon separator):
        #   "Matrícula vehículo\n7338-ZWL"
        # Matches "Matrícula" + optional extra label text + newline + plate value.
        # Value restricted to NNNN-LLL format to avoid capturing prose from next line.
        "LICENSE_PLATE",
        r"(?im)^[^\S\r\n]*(?:matr[ií]cula(?:[^\S\r\n]+veh[ií]culo)?)[^\S\r\n]*\r?\n[^\S\r\n]*(?P<value>\d{4}[- \t]?[A-Z]{3})[^\S\r\n]*$",
    ),
    (
        # NASS no-colon: restrict value to the NN/NNNNNNNNNN format so the
        # pattern does not absorb subsequent entities on the same line.
        "ES_NSS",
        r"(?im)^[^\S\r\n]*(?:nass)[^\S\r\n]+(?P<value>\d{2}/\d{10})",
    ),
]

# Los bilingües next-line pasan por el mismo detector no-colon (hereda filtros
# de FP, validación y el mínimo de dígitos de PHONE).
NO_COLON_FIELD_PATTERNS = NO_COLON_FIELD_PATTERNS + _BILINGUAL_NEXTLINE_PATTERNS


ROLE_TABLE_ROW_PATTERN = (
    r"(?im)^[^\S\r\n]*"
    r"(?:arquitecto|arquitecta|promotor|promotora|constructor|constructora|"
    r"t[eé]cnico|t[eé]cnica|propietario|propietaria|representante)"
    r"[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$"
)


CASE_TABLE_ROW_PATTERN = (
    r"(?im)^[^\S\r\n]*(?:CAS|CASE|ID)[-/_.]?\d+"
    r"[^\S\r\n]+(?P<value>[^\r\n]+?)[^\S\r\n]*$"
)


DIRECT_REGEX_PATTERNS: list[tuple[str, str, float]] = [
    (
        "EMAIL_ADDRESS",
        r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b",
        0.95,
    ),
    (
        # La letra pegada a las cifras, en mayuscula o minuscula ("48392017v");
        # separada por un espacio o un guion, solo en mayuscula: "el error 12345678
        # y no me deja" no es un DNI (tickets de soporte, 28-12-2026).
        "ES_DNI",
        r"\b\d{8}(?:[A-HJ-NP-TV-Z]|[ \t\-](?-i:[A-HJ-NP-TV-Z]))\b",
        0.95,
    ),
    (
        # DNI/NIF con separadores de miles: 47.215.601-M (también sin guión).
        "ES_DNI",
        r"\b\d{2}\.\d{3}\.\d{3}[ \t\-]?(?-i:[A-HJ-NP-TV-Z])\b",
        0.95,
    ),
    (
        # La X, Y o Z y la letra final, en mayuscula: "y 7654321 y" es una frase.
        "ES_NIE",
        r"\b(?-i:[XYZ])[ \t\-]?\d{7}[ \t\-]?(?-i:[A-HJ-NP-TV-Z])\b",
        0.95,
    ),
    (
        "ES_CIF",
        r"\b[A-HJKLMNPQRSUVW][ \t\-]?\d{7,8}[ \t\-]?[0-9A-J]\b",
        0.80,
    ),
    (
        "IBAN_CODE",
        # Allow a single \n between digit groups: PDF text extraction sometimes
        # splits the last IBAN group onto the next line (ES91 2100 0418 4502 0005\n1332).
        r"\bES\d{2}(?:[ \t\n\-]?\d{4}){5}\b",
        0.95,
    ),
    (
        "PHONE_NUMBER",
        # Spanish phones: +34 optional prefix, must start 6/7/8/9.  El prefijo
        # tambien como 0034 y (+34), para que entre en la barra con el numero.
        # Dot excluded from separators: IPs like 95.73.233.44 also start with 9x
        # and would be incorrectly matched (los puntos van en el patron siguiente).
        r"(?<!\d)(?:(?:\+|00)34[ \t\n\-]{0,3}|\(\+34\)[ \t\n\-]{0,3})?"
        r"(?:6|7|8|9)(?:[ \t\n\-]{0,3}\d){8}(?!\d)",
        0.85,
    ),
    (
        "PHONE_NUMBER",
        # Con PUNTOS, solo agrupado 3-3-3 o 3-2-2-2: un primer grupo de tres
        # cifras que empieza por 6-9 (> 255) no puede ser una IP.  Se descartan
        # los importes con separador de miles ("612.345.678,00 €") y el DNI con
        # puntos va agrupado 2-3-3.  Ver tests/test_telefono_puntos.py.
        r"(?<![\d.,(])(?:(?:\+|00)34[ \t]?|\(\+34\)[ \t]?)?[6-9]\d{2}\.(?:\d{3}\.\d{3}|\d{2}\.\d{2}\.\d{2})"
        r"(?![.,]?\d)(?![ \t]*(?:€|euros?\b|EUR\b))",
        0.85,
    ),
    (
        "PHONE_NUMBER",
        # International phones: +CC followed by 7–13 digits with separators.
        # Requires explicit + prefix to avoid matching bare local numbers.
        # Excludes +34 (covered above) to avoid duplicate detections.
        r"(?<!\d)\+(?!34\b)(?:\d{1,3})(?:[ \t\-\.\(\)]{0,3}\d{2,5}){2,4}(?!\d)",
        0.80,
    ),
    (
        "PHONE_NUMBER",
        # US/Canada style: (NXX) NXX-XXXX or NXX-NXX-XXXX.
        r"(?<!\d)(?:\(\d{3}\)[ \t\-]?\d{3}|\d{3}[ \t\-]\d{3})[ \t\-]\d{4}(?!\d)",
        0.75,
    ),
    (
        "ES_NSS",
        # Spanish Social Security affiliation number: 2-digit province code + 10 digits.
        # Format NN/NNNNNNNNNN (e.g. 46/1234567890).
        # LEARNABLE: province code validation (01–52) would cut false-positive rate further.
        r"\b\d{2}/\d{10}\b",
        0.88,
    ),
    (
        "URL",
        # Trim trailing sentence punctuation (.,;:!?) that is not part of the URL.
        r"\bhttps?://[^\s<>()]+[^\s<>().,;:!?]|\bwww\.[^\s<>()]+[^\s<>().,;:!?]",
        0.80,
    ),
    (
        "IP_ADDRESS",
        r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b",
        0.75,
    ),
    (
        "DATE_TIME",
        # DD/MM/YYYY administrative dates (Spanish/Valencian standard format).
        # Heuristic: 4-digit year in 1900–2099 keeps the false-positive rate low
        # on legal citations (e.g. "art 3.1.c ET y 1255 CC").
        # Optional time component HH:MM captures "04/05/2026 10:30" as one entity
        # so the time portion is not left visible after the date is redacted.
        r"\b(?:0?[1-9]|[12]\d|3[01])/(?:0?[1-9]|1[0-2])/(?:19|20)\d{2}(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?\b",
        0.90,
    ),
    (
        "DATE_TIME",
        # Written-out dates in Spanish and Valencian/Catalan:
        # "9 de febrero de 2021", "15 de febrer de 2020", "16 de junio de 2024".
        # Month list covers all 12 months in both languages plus common variants.
        r"(?i)\b(?:0?[1-9]|[12]\d|3[01])\s+de\s+"
        r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre"
        r"|gener|febrer|mar[çc]|maig|juny|juliol|agost|setembre|novembre|desembre)"
        r"\s+de\s+(?:19|20)\d{2}\b",
        0.88,
    ),
    (
        "DATE_OF_BIRTH",
        # Context-aware birth date: "nacido/a el DATE", "nacida el DATE", etc.
        # Also handles form-field variant "Nacido/a el:DATE" (colon separator
        # used in compressed solicitud_generica form fields).
        # Named group "value" captures only the date so the prefix is not redacted.
        # Valenciano: "Nascut/da el: 24/10/1954", "nascuda el 3 de maig de 1980".
        r"(?i)(?:nacid[ao](?:/(?:[ao]|nacid[ao]))?|nascu(?:t|da)(?:/(?:t|da))?)\s+(?:el[^\S\r\n]*:?|la[^\S\r\n]*:?)[^\S\r\n]*(?P<value>"
        r"(?:0?[1-9]|[12]\d|3[01])[/.\-][^\S\r\n]*(?:0?[1-9]|1[0-2])[/.\-][^\S\r\n]*(?:19|20)\d{2}"
        r"(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?"
        r"|(?:0?[1-9]|[12]\d|3[01])\s+de\s+"
        r"(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre"
        r"|gener|febrer|mar[çc]|maig|juny|juliol|agost|setembre|novembre|desembre)"
        r"\s+de\s+(?:19|20)\d{2})",
        0.92,
    ),
    (
        "DATE_OF_BIRTH",
        # Inline label + colon + date, non-anchored.
        # Score 0.95 > DATE_TIME 0.90 ensures DOB wins in _merge_overlaps tie.
        # Covers: "nacimiento:DATE", split-label "Fecha de\nnacimiento:DATE",
        # and run-on "...Fecha nacimiento:27/01/1954 Domicilio:...".
        # Abbreviated forms: "D.N." (Data de Naixement, Catalan),
        # "F.N." (Fecha de Nacimiento), "F. nac.", "F. nacim.", "Fecha nacim."
        # handle acuerdo_adscripcion, formulario_medico, contrato_laboral formats.
        # "naixement:" cubre "Data de naixement: X" a media línea, que el patrón
        # anclado de LABELED_FIELD_PATTERNS_VAL_CAT no ve ("… C/C: i Data de
        # naixement: 24/02/1967"), y la etiqueta partida en varias líneas.
        r"(?i)(?:nacimiento|naixement|D\.N\.|F\.N\.|F\.[^\S\r\n]*nac(?:im?)?\.?|F\.[^\S\r\n]*naix\.?|F\.[^\S\r\n]+nacimiento|fecha[^\S\r\n]+nac(?:im?)?\.?)[^\S\r\n]*:[^\S\r\n]*(?P<value>"
        r"(?:0?[1-9]|[12]\d|3[01])[/.\-](?:0?[1-9]|1[0-2])[/.\-](?:19|20)\d{2}"
        r"(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?)",
        0.95,
    ),
    (
        "DATE_OF_BIRTH",
        # No-colon next-line: "Fecha de nacimiento\nDD/MM/YYYY", "Nacimiento\nDD/MM/YYYY",
        # "Data de naixement\nDD/MM/YYYY".
        # Requires DATE_OF_BIRTH in the newline-allowed set of _detect_direct_regex.
        r"(?i)(?:fecha[^\S\r\n]+de[^\S\r\n]+nacimiento|fecha[^\S\r\n]+nacimiento|nacimiento|data[^\S\r\n]+de[^\S\r\n]+naixement|data[^\S\r\n]+nac\.?)[^\S\r\n]*\r?\n[^\S\r\n]*(?P<value>"
        r"(?:0?[1-9]|[12]\d|3[01])[/.\-](?:0?[1-9]|1[0-2])[/.\-](?:19|20)\d{2}"
        r"(?:[^\S\r\n]+(?:[01]?\d|2[0-3]):[0-5]\d)?)",
        0.95,
    ),
    (
        # ADDRESS run-on (Format A): "...Domicilio:Calle X, N, CP Ciudad Teléfono:..."
        # Extended to also cover "Residencia:Pza. X" and "Dirección:C/ X" inline
        # form fields (contrato_laboral, solicitud_generica compressed forms).
        # Negative lookahead on "dirección" prevents matching "Dirección General:".
        # Non-anchored; fires when label appears mid-line (^ anchor fails).
        # Stops before the next "Word:" token via lookahead.
        "ADDRESS",
        r"(?i)(?:domicilio(?:[^\S\r\n]+(?:fiscal|social|habitual))?|residencia|dom\.|direcci[oó]n(?![^\S\r\n]+general))[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n:]+?)[^\S\r\n]*(?=\r?\n|$|[^\S\r\n]*[A-Za-záéíóúÁÉÍÓÚüÜñÑ./°ºª]+[^\S\r\n]*:)",
        0.88,
    ),
    (
        # ADDRESS prose (Format C): "con domicilio a efectos de notificaciones en
        # Calle X, N, CP Ciudad", "domicilio en", and "domiciliado/a en".
        # Fix: "domiciliado/a" uses "/a" gender suffix — handle with (?:/[ao])?.
        # "en" connector after "domiciliado/a" consumed by optional group.
        # Requires an embedded 5-digit postal code to anchor the end of the value.
        "ADDRESS",
        (
            r"(?i)domicili(?:"
            r"o(?:[^\S\r\n]+(?:fiscal|social|habitual))?[^\S\r\n]+(?:a[^\S\r\n]+efectos[^\S\r\n]+de[^\S\r\n]+notificaciones[^\S\r\n]+en|en|a)"
            r"|ado?(?:/[ao])?(?:[^\S\r\n]+en)?"
            r"|ada(?:[^\S\r\n]+en)?"
            r"|at(?:/da)?(?:[^\S\r\n]+a)?"
            r"|[^\S\r\n]+a(?=[^\S\r\n])"
            r")[^\S\r\n]*\r?\n?[^\S\r\n]*(?P<value>[^\r\n:]+?\d{5}(?:[^\S\r\n]*\r?\n?[^\S\r\n]*[^\r\n,;:.\d]{1,30}?)?)[^\S\r\n]*(?=\r?\n|$|[^\S\r\n]*[A-Za-záéíóúÁÉÍÓÚüÜñÑ./°ºª]+[^\S\r\n]*:|,|\.)"
        ),
        0.88,
    ),
    # POSTAL_CODE standalone regex removed: it fired on institutional/signing
    # location postal codes (e.g. "46022 València" in document footers) that
    # GT does not annotate as personal PII, generating 600+ FPs.
    # Postal codes are now extracted only from:
    #   (a) labeled fields ("Código postal: XXXXX") via LABELED_FIELD_PATTERNS, and
    #   (b) detected ADDRESS spans via _extract_postal_codes_from_addresses.

    (
        "LICENSE_PLATE",
        # Tres consonantes en mayuscula: "el año 2026 nos sale" no es una matricula.
        r"\b\d{4}[- \t]?(?-i:[B-DF-HJ-NP-TV-Z]{3})\b",
        0.75,
    ),
    (
        "CADASTRAL_REFERENCE",
        r"\b\d{7}[A-Z]{2}\d{4}[A-Z]\d{4}[A-Z]{2}\b",
        0.90,
    ),
    (
        # Standalone IPv4 (octet-range validated) for access-log lines that carry
        # no "IP:" label, e.g. "10.41.64.148" in resolución/notificación bodies.
        # Moderate score so the labeled IP pattern (0.97) wins on overlap.
        "IP_ADDRESS",
        r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b",
        0.60,
    ),
    (
        "CASE_NUMBER",
        r"\b(?:EXP|REF|EXPDTE|EXPTE)[-/_.]?[A-Z0-9]{2,}(?:[-/_.][A-Z0-9]{2,})+\b",
        0.80,
    ),
    (
        "CASE_NUMBER",
        # Administrative case references of the form PREFIX/YYYY/NNNN(/NN):
        # AMO/2019/0892/00, AMO-2018-0011, EXP/2023/001, etc.
        # Requires a 4-digit year component to reduce FPs on other alphanumeric codes.
        r"\b[A-Z]{2,5}[-/]\d{4}[-/]\d{2,6}(?:[-/]\d{2})?\b",
        0.80,
    ),
    (
        # CCC — pre-SEPA Spanish bank account: Entidad(4) Oficina(4) DC(2)
        # Cuenta(10), visually grouped ("0049 5114 91 2116158451").  Financial
        # PII, so reported/redacted as IBAN_CODE (no separate type needed).
        # Requires separators between all four groups, which makes the 4-4-2-10
        # shape specific enough to avoid colliding with other numbers.
        "IBAN_CODE",
        r"\b\d{4}[ \-]\d{4}[ \-]\d{2}[ \-]\d{10}\b",
        0.85,
    ),
    (
        # Trozo de una cuenta: lo que queda a la vista cuando algo tapa su
        # principio (una foto con un objeto encima: "18 4502 0005 1332", sin la
        # etiqueta ni el "ES").  Tres o mas grupos de exactamente cuatro cifras
        # seguidos, con un grupo corto delante o sin el; un telefono va en grupos
        # de tres y una tarjeta tiene su propio reconocedor, de mas puntuacion.
        "IBAN_CODE",
        r"(?<![\d.,/])\b(?:\d{1,2}[ \-])?\d{4}(?:[ \-]\d{4}){2,}\b(?![.,/]\d)",
        0.70,
    ),
    (
        # REGISTRY_NUMBER — output/input register ("N. Eixida / N. Salida":
        # 00128-2022-093281).  Identifies the specific communication addressed to
        # a citizen, so it is always redacted.  Distinct from CASE_NUMBER (which
        # requires a 2–5 letter prefix); here the leading group is purely numeric
        # and the middle group is a 4-digit year.  Not after "letter-": that is
        # the municipal case-file number (E-03001-2022-000074-00), a CASE_NUMBER.
        "REGISTRY_NUMBER",
        r"(?<![A-Za-z]-)\b\d{4,6}-(?:19|20)\d{2}-\d{5,8}\b",
        0.85,
    ),
    (
        # CERT_SERIAL — digital-certificate serial number bound to an electronic
        # signature (e.g. 10657193681292795182).  Standalone 18–22 digit run;
        # other Spanish identifiers in this length range (IBAN, NSS, phone) carry
        # letters or are shorter, so this does not collide with them.
        "CERT_SERIAL",
        r"\b\d{18,22}\b",
        0.80,
    ),
    (
        # CERT_SERIAL — context-anchored form ("Núm. sèrie cert: <hex/dec>")
        # for serials shorter than 18 digits or written in hexadecimal.
        "CERT_SERIAL",
        r"(?i)(?:n[uú]m\.?[^\S\r\n]*s[eè]rie|n[uú]mero[^\S\r\n]+de[^\S\r\n]+serie|s[eè]rie[^\S\r\n]+(?:del[^\S\r\n]+)?cert\w*)[^\n:]{0,20}[:\s][^\S\r\n]*(?P<value>[0-9A-Fa-f]{8,40})\b",
        0.85,
    ),
    (
        "PROFESSIONAL_LICENSE",
        r"\b(?:COACV[-/_.]?\d{3,}|COA[-/_.]?[A-Z0-9]{3,}|COL[-/_.][A-Z0-9]{3,}|COLEG[-/_.][A-Z0-9]{3,})\b",
        0.80,
    ),
    (
        "PASSPORT",
        # Real passport numbers: 2–5 letters + optional single letter + 6–9 digits,
        # no dash separator (e.g. PZ3849201, ABC 123456).
        # Dashes are NOT used in real passports; allowing them causes FPs on document
        # references like "INV-2027" or "QR-000723".
        # FAKE branch keeps the synthetic test format FAKE-P-NNNNNN intact.
        r"\b(?:[A-Z]{2,5}[ \t]?[A-Z]?[ \t]?\d{6,9}|FAKE[- \t]?[A-Z]?[- \t]?\d{4,})\b",
        0.80,
    ),
    (
        "PASSPORT",
        # Non-anchored context match for run-on lines like
        # "Teléfono:947... Pasaporte:PZ2166554".  Score 0.95 prevents absorption
        # by PHONE_NUMBER labeled_field.  Named group so prefix is not redacted.
        r"(?i)pasaporte[^\S\r\n]*:[^\S\r\n]*(?P<value>[A-Z]{2,5}\d{6,9})",
        0.95,
    ),
    (
        "PASSPORT",
        # Etiqueta pegada al numero o sin dos puntos, en castellano y en
        # valenciano: "PassaportPZ6203136", "PasaportePZ7025106" (asi sale el
        # texto extraido de muchas tablas).  El numero tiene que ir en
        # mayusculas (guardia de _detect_direct_regex).
        r"(?i)pas+aport(?:e)?[^\S\r\n]*:?[^\S\r\n]*(?P<value>[A-Z]{2,3}\d{6,9})(?!\d)",
        0.95,
    ),
    # CREDIT_CARD removed from DIRECT_REGEX_PATTERNS: the (\d{4}[ \t-]){3}\d{4}
    # pattern matches IBAN fragments (e.g. "0128 4441 8867 9113" from ES92 0128…).
    # When IBAN is not detected in a zone, the CC regex leaks through, causing FPs.
    # Detection is kept via NO_COLON_FIELD_PATTERNS (tarjeta: <value>) which
    # requires an explicit label and avoids IBAN fragment confusion.
    (
        "USER_ID",
        r"\busr-[a-z0-9][a-z0-9\-_.]{3,}\b",
        0.75,
    ),
    (
        "MEDICAL_ID",
        r"\bPAC-[A-Z0-9][A-Z0-9\-_.]{3,}\b",
        0.80,
    ),
    (
        "POLICY_NUMBER",
        r"\bPOLIZA-[A-Z0-9][A-Z0-9\-_.]{3,}\b",
        0.80,
    ),
    (
        # ADDRESS work-location: "centro/centre habitual de trabajo/treball <Org>,
        # <Dirección CP Ciudad>".  The org name may wrap a line so [\s\S]{0,140}?
        # bounds the skip; full match contains \n → needs "ADDRESS" in newline-allowed set.
        "ADDRESS",
        (
            r"(?i)(?:centro|centre)[^\S\r\n]+habitual[^\S\r\n]+de[^\S\r\n]+(?:trabajo|treball)[\s\S]{0,140}?,\s*"
            r"(?P<value>(?:Calle|C/|Avd?a?\.?|Avinguda|Avenida|Plaza|Pla[çc]a|Pza\.?|Paseo|Passeig|Ronda|Carrer|Trav(?:essia|\.)?|Cam[ií](?:no)?|Carretera|Ctra\.?|Cno\.?)"
            r"[^\r\n]*?\d{5}[^\S\r\n]*\r?\n?[^\S\r\n]*[^\r\n,.;:\d]+)"
        ),
        0.85,
    ),
    (
        # PERSON run-on labeled: "Nombre y apellidos: Pedro Ramos Ruiz  DNI:..."
        # Non-anchored; fires when label appears mid-line (^ anchor fails).
        # Stops before the next "Word:" token via lookahead (extended char class
        # to handle abbreviated labels: Tfno.: N.º: DNI/NIE:).
        "PERSON",
        r"(?i)(?:nombre[^\S\r\n]+y[^\S\r\n]+apellidos|nom[^\S\r\n]+i[^\S\r\n]+cognoms|apellidos[^\S\r\n]+y[^\S\r\n]+nombre|apellidos|representante[^\S\r\n]+legal|representant[^\S\r\n]+legal)[^\S\r\n]*:[^\S\r\n]*(?P<value>[^\r\n:]+?)[^\S\r\n]*(?=\r?\n|$|[^\S\r\n]*[A-Za-záéíóúÁÉÍÓÚüÜñÑ./°ºª]+[^\S\r\n]*:)",
        0.88,
    ),
    (
        # PERSON party-intro prose: "El/La trabajador/a, Pedro Ruiz," or
        # "La persona contratada, Ana López,".  Fires in employment contracts.
        "PERSON",
        r"(?i)(?:el/la[^\S\r\n]+(?:trabajador|treballador)/a|la[^\S\r\n]+persona[^\S\r\n]+(?:contratada|empleada|trabajadora|contractada|treballadora))[^\S\r\n]*,?[^\S\r\n]+(?P<value>[A-ZÁÉÍÓÚÑÜ][\wÀ-ÿ''\-]+(?:[^\S\r\n]+[A-ZÁÉÍÓÚÑÜ][\wÀ-ÿ''\-]+){1,3})[^\S\r\n]*,",
        0.85,
    ),
    (
        # PERSON signature-block standalone name: a 2–4 capitalised-word name on
        # its own line immediately followed by "Signatura" / "Firma" on the next
        # line, or the same line suffixed by " | " (table-style signature blocks).
        # Full match contains \n → needs "PERSON" in newline-allowed set.
        "PERSON",
        r"(?im)^[^\S\r\n]*(?P<value>[A-ZÁÉÍÓÚÑÜ][\wÀ-ÿ''\-]+(?:[^\S\r\n]+[A-ZÁÉÍÓÚÑÜ][\wÀ-ÿ''\-]+){1,3})[^\S\r\n]*(?:\r?\n[^\S\r\n]*(?:Signatura|Firma)|[^\S\r\n]*\|)",
        0.88,
    ),
]


NER_ALLOWED_TYPES = {
    "PERSON",
    "LOCATION",
    "ORGANIZATION",
}


FIELD_LABEL_FALSE_POSITIVES = {
    "CAMPO",
    "VALOR",
    "VALOR FICTICIO",
    "CAMPO VALOR",
    "CAMPO VALOR FICTICIO",
    "TIPO",
    "EJEMPLO",
    "EJEMPLO FICTICIO",
    "TIPO EJEMPLO",
    "TIPO EJEMPLO FICTICIO",
    "ID CASO",
    "PERSONA",
    "CONTACTO",
    "DATOS A ANONIMIZAR",
    "ROL",
    "NOMBRE",
    "NOMBRE COMPLETO",
    "FECHA",
    "FECHA DE NACIMIENTO",
    "FECHA NACIMIENTO",
    "DNI/NIF",
    "DNI NIF",
    "NIF/DNI",
    "NIF DNI",
    "NIF/NIE",
    "NIF NIE",
    "NIE/NIF",
    "NIE NIF",
    "DNI",
    "NIF",
    "NIE",
    "DOCUMENTO NACIONAL",
    "PASAPORTE",
    "TELEFONO",
    "TELÉFONO",
    "TELEFONO MOVIL",
    "TELÉFONO MÓVIL",
    "EMAIL",
    "EMAIL PERSONAL",
    "CORREO",
    "CORREO PERSONAL",
    "DIRECCION",
    "DIRECCIÓN",
    "DIRECCION POSTAL",
    "DIRECCIÓN POSTAL",
    "IBAN",
    "TARJETA",
    "TARJETA DE PRUEBA",
    "TARJETA BANCARIA",
    "TARJETA BANCARIA DE PRUEBA",
    "USUARIO",
    "USUARIO INTERNO",
    "IP",
    "IP DE ULTIMA CONEXION",
    "IP DE ÚLTIMA CONEXIÓN",
    "IP ULTIMA CONEXION",
    "IP ÚLTIMA CONEXIÓN",
    "IP RESERVADA",
    "IP RESERVADA PARA DOCUMENTACION",
    "IP RESERVADA PARA DOCUMENTACIÓN",
    "IDENTIFICADOR MEDICO",
    "IDENTIFICADOR MÉDICO",
    "IDENTIFICADOR SANITARIO",
    "PACIENTE ID",
    "POLIZA",
    "PÓLIZA",
    "SEGURO MEDICO",
    "SEGURO MÉDICO",
    "MATRICULA",
    "MATRÍCULA",
    "ULTIMA CONEXION",
    "ÚLTIMA CONEXIÓN",
    "ASUNTO",
    "DE",
    "PARA",
    "CC",
    "CCO",
    "NIE REPRESENTANTE",
    "CIF EMPRESA CONSTRUCTORA",
    "CIF EMPRESA",
    "TELEFONO ALTERNATIVO",
    "TELÉFONO ALTERNATIVO",
    "NUMERO DE COLEGIADO",
    "NÚMERO DE COLEGIADO",
    "MATRICULA VEHICULO VISITA OBRA",
    "MATRÍCULA VEHÍCULO VISITA OBRA",
    "MATRICULA VEHICULO",
    "MATRÍCULA VEHÍCULO",
    "COLEGIADO",
    "COLEGIADA",
    "COLEGIADO NUM",
    "COLEGIADA NUM",
}


LABEL_SUFFIX_FALSE_VALUES = {
    "COMPLETO",
    "PERSONAL",
    "POSTAL",
    "MOVIL",
    "MÓVIL",
    "DE NACIMIENTO",
    "NACIMIENTO",
    "DE PRUEBA",
    "BANCARIA",
    "BANCARIA DE PRUEBA",
    "INTERNO",
    "DE ULTIMA CONEXION",
    "DE ÚLTIMA CONEXIÓN",
    "ULTIMA CONEXION",
    "ÚLTIMA CONEXIÓN",
    "CONEXION",
    "CONEXIÓN",
    "RESERVADA",
    "RESERVADA PARA DOCUMENTACION",
    "RESERVADA PARA DOCUMENTACIÓN",
    "MEDICO",
    "MÉDICO",
    "SANITARIO",
    "NACIONAL",
    "FICTICIO",
    "FICTICIA",
    "VALOR FICTICIO",
    "CAMPO VALOR FICTICIO",
    "CAMPO",
    "VALOR",
    "FECHA",
    "TELEFONO",
    "TELÉFONO",
    "DIRECCIÓN",
    "DIRECCION",
    "NIF",
    "NIE",
    "DNI",
    "IBAN",
    "ASUNTO",
    "REPRESENTANTE",
    "ALTERNATIVO",
    "EMPRESA",
    "CONSTRUCTORA",
    "EMPRESA CONSTRUCTORA",
    "COLEGIADO",
    "DE COLEGIADO",
    "VEHICULO",
    "VEHÍCULO",
    "VEHICULO VISITA OBRA",
    "VEHÍCULO VISITA OBRA",
    "VISITA OBRA",
}


GENERIC_FALSE_POSITIVES = {
    "PRUEBA",
    "INFORME",
    "DOCUMENTO",
    "ANEXO",
    "COPIA",
    "BORRADOR",
    "EMAIL",
    "TELÉFONO",
    "TELEFONO",
    "IBAN",
    "DNI",
    "NIE",
    "NIF",
    "CIF",
    "DIRECCIÓN",
    "DIRECCION",
    "EXPEDIENTE",
    "REFERENCIA",
    "CATASTRAL",
    "URL",
    "WEB",
    "CONTACTO",
    "DOCUMENTACIÓN",
    "DOCUMENTACION",
    "CAMPO",
    "VALOR",
    "VALOR FICTICIO",
    "TIPO",
    "EJEMPLO",
    "EJEMPLO FICTICIO",
    # Role/job labels detected by NER as PERSON
    "INVESTIGADOR",
    "INVESTIGADORA",
    "TESTIGO",
    "FIRMA",
    "REPRESENTANT",
    "COLEGIADO",
    "COLEGIADA",
}



# ---------------------------------------------------------------------------
# MONEY — importes economicos ligados a una persona o a una cuenta
# ---------------------------------------------------------------------------
# Un importe solo es dato personal segun de que hable el documento: la nomina o
# la transferencia de un ciudadano lo son; las columnas de precio de un
# presupuesto de obra o una tabla de mediciones, no.  El detector localiza el
# importe y despues lo decide un gate de tres senales:
#
#   (a) etiqueta proxima  -> "Importe: 1.234,56", "TOTAL A PERCIBIR ..."
#   (b) zona financiera   -> la zona ya contiene IBAN / ordenante / nomina;
#                            necesaria cuando la etiqueta es cabecera de columna
#                            y queda lejos del valor
#   (c) veto de obra      -> presupuesto / mediciones; GANA sobre (a) y (b)
#
# El veto se evalua por linea y por zona: una tabla de partidas puede quedar en
# una zona propia, sin el titulo del documento que la delataria.

_MONEY_RE = re.compile(
    r"(?<![\d.,])"
    r"(?P<value>"
    r"\d{1,3}(?:\.\d{3})*,\d{2}"                     # 1.234,56 / 234,56
    r"|\d{1,3}(?:\.\d{3})+"                          # 2.500
    r"|\d+(?=[^\S\r\n]*(?:€|EUR\b|euros?\b))"        # 300 €
    # 212.07 €: punto decimal, solo con el euro detras (sin el, el punto puede
    # ser un separador de miles o cualquier otra cosa).
    r"|\d{1,3}(?:,\d{3})*\.\d{2}(?=[^\S\r\n]*(?:€|EUR\b|euros?\b))"
    r")"
    # Ni cifra ni coma detrás, ni otro grupo con punto: sin esto "10.217.195"
    # casaba dentro de la IP "10.217.195.85".
    r"(?![\d,]|\.\d)"
)

# (a) Etiquetas que ligan el importe a una persona o a una cuenta.  Incluyen los
# conceptos de nomina, cuyas filas el segmentador deja como zonas sueltas
# ("Complemento de antiguedad 145,14").
_MONEY_LABEL_RE = re.compile(
    r"(?i)\b(?:importe(?:[^\S\r\n]+ordenado)?|import|ordenante|beneficiario|"
    r"cuenta|n[oó]mina|liquidaci[oó]n|abono|"
    r"l[ií]quido[^\S\r\n]+a[^\S\r\n]+percibir|"
    r"total[^\S\r\n]+a[^\S\r\n]+(?:percibir|ingresar|pagar)|"
    r"retribuci[oó]n|deveng(?:o|os|ado|ada)|deducciones|salario|haber(?:es)?|"
    r"cuota|recargo|sanci[oó]n|multa|tasa|ayuda|subvenci[oó]n|transferencia|"
    r"base[^\S\r\n]+(?:imponible|cotizaci[oó]n|irpf)|"
    r"complemento|plus|horas[^\S\r\n]+extraordinarias|antig[uü]edad|"
    r"irpf|retenci[oó]n|anticipo|neto|bruto|paga|pensiones|sindical|"
    r"productividad|nocturnidad|penosidad|disponibilidad|guardia|"
    # Datos de pago de un formulario ("DADES PAGAMENT / DATOS PAGO", recibo).
    r"pago|pagament|pagat|pagado|ingreso|ingr[eé]s|recibo|rebut)\b"
)

# (b) Marcadores de zona financiera.
_FINANCIAL_ZONE_RE = re.compile(
    r"(?i)(?:\bES\d{2}[\s\-]?\d{4}|\bordenante\b|\bbeneficiario\b|"
    r"\bn[oó]mina\b|\bdevengos\b|\bdeducciones\b|"
    r"\bl[ií]quido[^\S\r\n]+a[^\S\r\n]+percibir\b|\bautoliquidaci[oó]n\b|"
    r"\bsujeto[^\S\r\n]+pasivo\b|\btransferencia\b)"
)

# (c) Veto: marcadores inequivocos de presupuesto de obra o mediciones.  Se
# exigen formas de varias palabras para no vetar por un "presupuestos
# municipales" suelto, que aparece en notificaciones de ayuda cuyo importe SI
# es personal.
_BUDGET_VETO_RE = re.compile(
    r"(?i)(?:ejecuci[oó]n[^\S\r\n]+material|p\.\s?e\.\s?m\.|"
    r"medicion(?:es)?|precio[^\S\r\n]+unitario|beneficio[^\S\r\n]+industrial|"
    r"gastos[^\S\r\n]+generales|presupuesto[^\S\r\n]+de[^\S\r\n]+contrata|"
    r"cuadro[^\S\r\n]+de[^\S\r\n]+precios|cap[ií]tulo)"
)

# Linea de partida de obra: abre con codigo de partida y/o unidad de medida.
_BUDGET_LINE_RE = re.compile(
    r"(?i)^[^\S\r\n]*(?:\d{2}\.\d{2}[^\S\r\n]+)?"
    r"(?:ud|uds|unid|ml|m2|m3|m²|m³|kg|tn|km|ha|lts)\b"
)

# El numero de colegiado tiene forma de importe con separador de miles
# ("14.226") y, por requisito del ayuntamiento, NO se anonimiza.
_COLEGIADO_NEAR_RE = re.compile(r"(?i)coleg(?:iad[oa]|iat)")

# Ventana hacia atras (caracteres) en la que se busca la etiqueta de (a).
_MONEY_LABEL_WINDOW = 140

# Cuatro grupos 0-255 separados por punto: direccion IPv4, no importe.
_IPV4_LIKE_RE = re.compile(r"(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)")



# Contexto que introduce explicitamente una razon social privada ("la mercantil
# X", "la empresa X").  Es la UNICA via, junto a la forma societaria, por la que
# se retipa una entidad del NER a ORGANIZATION.
#
# Se probo tambien un heuristico de nucleo ("Servicios ...", "Grupo ...",
# "Sistemas ...") y hubo que retirarlo: en documentacion administrativa esos
# nucleos nombran unidades del propio organismo publico — "Servicio de Recursos
# Humanos", "Grupo de Investigacion", "Departamento de Ciencias" — y producia
# 741 falsos positivos sobre el corpus, hundiendo la precision a 0.012.
_COMPANY_CONTEXT_RE = re.compile(
    r"(?i)\b(?:la\s+|una\s+)?(?:mercantil|empresa(?:\s+\w+)?|sociedad\s+mercantil|"
    r"firma|compa[ñn][ií]a|adjudicatari[ao]|contratista|societat|"
    # Admite el cierre de etiqueta ("Empresa adjudicataria: X", "Empresa
    # consultora: X"), no solo el sintagma suelto ("la mercantil X").
    r"entidad\s+privada)[\s:.\-]*$"
)

# Unidades internas de un organismo publico: nunca son razon social privada.
_PUBLIC_UNIT_RE = re.compile(
    r"(?i)^(?:servicio|servei|departamento|departament|unidad|unitat|secci[oó]n|"
    r"secci[oó]|negociado|[àa]rea|area|oficina|grupo\s+de|grup\s+de|"
    r"laboratorio|laboratori|instituto|institut|c[aá]tedra|escuela|escola|"
    r"facultad|facultat|convenio|conveni|junta|comisi[oó]n|comissi[oó]|"
    r"consejo|consell|direcci[oó]n|direcci[oó])\b"
)

SOURCE_PRIORITY = {
    "labeled_field": 5,
    # Usuario y contraseña tras su etiqueta (pii/credenciales.py).
    "credencial": 5,
    "no_colon_labeled_field": 4,
    # Valor tras su etiqueta de formulario (registro, recibo, lugar de nacimiento).
    "form_label": 4,
    "case_table_row": 4,
    "role_table_row": 3,
    # Detectores deterministas propios: ganan al NER, que suele devolver un
    # span parcial o un tipo equivocado para razones sociales.
    "company_suffix": 3,
    "deterministic_regex": 2,
    "money_context": 2,
    # Nombre avalado por el INE: span completo con partículas; debe ganar al
    # span parcial que a veces devuelve el NER ("Luis Prados" vs
    # "Luis Prados de la Guardia").
    "gazetteer_person": 2,
    # Nombre de pila tras un saludo o una despedida (pii/conversacion.py): gana al
    # span del padron o del NER que se lleva el saludo ("Hola Nuria").
    "conversacion": 3,
    "presidio": 1,
}

# Used by _detect_labeled_fields to re-type PERSON entities whose value is
# actually a document number (e.g. "representante:05078944S").
_DNI_FULL_RE = re.compile(
    r"^(?:\d{8}|\d{2}\.\d{3}\.\d{3})[\-]?[A-HJ-NP-TV-Z]$", re.IGNORECASE
)
_NIE_FULL_RE = re.compile(r"^[XYZ]\d{7}[A-HJ-NP-TV-Z]$", re.IGNORECASE)

# Compact identifiers whose value never contains a comma/semicolon.  A labeled
# value that swallowed following prose (e.g. after reflow merged a wrapped line:
# "DNI: 12345678Z, domiciliada en …") is trimmed at the first such separator.
_COMPACT_ID_TYPES = {
    "ES_DNI",
    "ES_NIE",
    "ES_CIF",
    "ES_NSS",
    "POSTAL_CODE",
    "IBAN_CODE",
    "LICENSE_PLATE",
}


# Spanish/Catalan street-type lexicon for the compositional ADDRESS extractor.
_VIA_TYPES = (
    r"(?:Calle|C/|Avenida|Avd?a?\.?|Av\.|Avinguda|Carrer|Plaza|Pla[çc]a|Pza\.?|"
    r"Pl\.|Paseo|Passeig|Pg\.?|Ronda|Rda\.?|Camino|Cam[ií]|Cno\.?|Carretera|"
    r"Ctra\.?|Traves[íi]a|Travessia|Trav\.?|Glorieta|Gran[ \t]+V[ií]a|V[ií]a|"
    r"Pol[ií]gono|Pol\.|Urbanitzaci[oó]|Urbanizaci[oó]n|Urb\.|Barrio|Barri|"
    # Partida (via rural valenciana).  "Partida presupuestaria" no cuela: tras
    # la via los patrones exigen un nombre de calle con mayuscula.
    r"Partida|Ptda\.?)"
)

# A street type, then up to ~80 chars of street name + number/floor (no sentence
# break), then a province-valid 5-digit postal code, then an optional capitalised
# municipality token.  Anchored on a capitalised street name to avoid prose.
_ADDRESS_GAZETTEER_RE = re.compile(
    r"(?P<addr>\b(?i:" + _VIA_TYPES + r")\.?[ \t]*"
    # "de l'" antes que "de": "Pg. de l'Albereda", "Passeig de l'Albereda".
    r"(?i:de[ \t]+l'|de[ \t]+|del[ \t]+|de[ \t]+la[ \t]+|de[ \t]+les[ \t]+|d'|dels[ \t]+)?"
    r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][^\n:;]{0,80}?"
    # Un salto de linea dentro de la direccion: antes del codigo postal ("Calle
    # X, 12, 2º / 46005 Valencia") o a mitad ("Ctra. de España, 60, / Entresuelo
    # Centro, 08002 Barcelona").  Se escapaban enteras.  Sigue exigiendo un codigo
    # postal valido al final.
    r"(?:\n[ \t]*[^\n:;]{0,40}?)?"
    r"\b(?P<cp>(?:0[1-9]|[1-4]\d|5[0-2])\d{3})\b"
    r"(?:[ \t]+(?P<muni>[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][^\n,;:0-9]{1,38}))?"
    r")"
)

# Direccion en PROSA, sin codigo postal: "reside en la calle Ruzafa número 12,
# piso tercero".  Tipo de via (tambien en minuscula), nombre de calle con
# mayuscula y la palabra "número" (o "núm.", "nº") con cifras; luego, si los hay,
# piso, puerta o escalera.  Sin la palabra "número" no salta: separa la
# direccion de "la calle estaba cortada" o de un año ("el Paseo de Gracia, 2023").
_NOMBRE_CALLE = r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'·\-]*"
_DIRECCION_PROSA_RE = re.compile(
    r"\b(?P<addr>(?i:" + _VIA_TYPES + r")\.?[ \t]+"
    r"(?:(?i:de[ \t]+la|de[ \t]+les|de[ \t]+l'|del|dels|de|d')[ \t]*)?"
    + _NOMBRE_CALLE +
    r"(?:[ \t]+(?:(?i:de|del|la|les|el|i|y|d')[ \t]+)?" + _NOMBRE_CALLE + r"){0,4}"
    r",?[ \t]+(?i:n[úu]mero|n[úu]m\.?|n\.?[ºo°])[ \t]*\d{1,3}[A-Za-z]?\b"
    r"(?:,?[ \t]+(?:(?i:piso|planta|puerta|porta|pta\.?|escalera|escala|esc\.?)[ \t]+[\wºª]+"
    r"|\d{1,2}[ºª](?:[ \t]?[A-Z]\b)?))*"
    r")"
)

# Domicilio en prosa tras un verbo de residencia, sin codigo postal ni "número":
# "reside en C/ dels Tarongers, 3, bajo", "amb domicili al carrer de la Séquia,
# 21".  El verbo dice que lo que sigue es un domicilio, asi que basta el tipo de
# via, el nombre con mayuscula y el portal tras una coma; luego, si los hay,
# piso, puerta o "bajo".  Sin el verbo sigue haciendo falta "número" (arriba).
_TRAS_RESIDENCIA = (
    r"(?i:resid(?:e|en|ente|entes|[ií]a)|domiciliad[oa]s?|domiciliat|domiciliada|"
    r"con[ \t]+domicilio|amb[ \t]+domicili|domicili|con[ \t]+residencia|amb[ \t]+resid[eè]ncia|"
    r"viv(?:e|en|[ií]a)|viu(?:en)?|empadronad[oa]s?|empadronat|empadronada)"
    r"[ \t]+(?i:en[ \t]+(?:la|el|l')?|a[ \t]+(?:la|l')?|al|als)[ \t]*"
)
_DIRECCION_TRAS_DOMICILIO_RE = re.compile(
    r"(?<![\wÀ-ÿ])" + _TRAS_RESIDENCIA +
    r"(?P<addr>(?i:" + _VIA_TYPES + r")\.?[ \t]+"
    r"(?:(?i:de[ \t]+la|de[ \t]+les|de[ \t]+l'|del|dels|de|d')[ \t]*)?"
    + _NOMBRE_CALLE +
    r"(?:[ \t]+(?:(?i:de|del|dels|la|les|el|i|y|d')[ \t]+)?" + _NOMBRE_CALLE + r"){0,4}"
    r",[ \t]*(?:(?i:n[úu]mero|n[úu]m\.?|n\.?[ºo°])[ \t]*)?\d{1,3}[A-Za-z]?\b"
    r"(?:,?[ \t]+(?:(?i:piso|planta|puerta|porta|pta\.?|escalera|escala|esc\.?)[ \t]*[\wºª]+"
    r"|(?i:bajo|bajos|baix|baixos|entresuelo|entlo\.?|[áa]tico|[àa]tic)\b"
    r"|\d{1,2}(?:[ºª]|[ao]\b)(?:[ \t]?[A-Z]\b)?))*"
    r")"
)

# Tokenises the trailing municipality candidate.
_MUNI_TOKEN_RE = re.compile(r"\S+")

# CSV (Código Seguro de Verificación): a label that may sit on a different line
# from its value (vertical footer layout), so detection is value-shape + nearby
# label rather than a single contiguous regex.
# Label appears as the dotted abbreviation "C.S.V." / "C.S.V" / "CSV", or the
# full phrase.  (The full phrase also occurs as an explanatory note with no
# value following — the value-shape requirement below prevents a false match.)
_CSV_LABEL_RE = re.compile(
    r"(?i)(?:\bC\.?[^\S\r\n]?S\.?[^\S\r\n]?V\.?|"
    r"c[oó]digo[^\S\r\n]+seguro[^\S\r\n]+de[^\S\r\n]+verificaci[oó]n?|"
    r"codi[^\S\r\n]+segur[^\S\r\n]+de[^\S\r\n]+verificaci[oó]|"
    # "Cód. Verificación" / "Cod. Verificació" / "Código de verificación"
    # (formulario de una universidad; en el pie, "Cód." y "Verificación" en
    # lineas distintas).
    r"\bc[oó]d(?:igo|i)?\.?\s+(?:de\s+)?verificaci[oó]n?\b)"
)
# A CSV is a long alphanumeric run with at least two digits (rules out plain
# words).  No se exigen mas cifras: un CSV puede ser casi todo letras.  Lo que
# descarta el falso positivo es la etiqueta a menos de _CSV_WINDOW caracteres.
_CSV_VALUE_RE = re.compile(r"\b(?=[A-Z0-9]*\d[A-Z0-9]*\d)[A-Z0-9]{14,44}\b")
_CSV_WINDOW = 80   # max chars between a CSV label end and its value start

# NUMERO DE REGISTRO / DE RECIBO de un formulario ("Núm. registre / Nº
# registro", "Núm. rebut / Nº recibo"): el valor va detras, en la misma linea o
# en las siguientes, y puede partirse en un guion de fin de linea
# ("UV-" / "SEU-0000000446721").  Exige "Nº"/"Núm."/"Número": la palabra
# "registro" suelta es prosa ("el Registro Electrónico").
_REGISTRO_LABEL_RE = re.compile(
    r"(?i)\bn(?:[uú]m(?:ero)?\.?|[º°]\.?|o\.)[^\S\r\n]*(?:de[^\S\r\n]+)?"
    r"(?:registre|registro|rebut|recibo)\b"
    # Sin "Nº" delante, con dos puntos, como en una cabecera o un sello:
    # "Registre d'entrada:", "Registro General de Salida:", "Reg. entrada:".
    r"|\b(?:registr[eo]|reg\.)(?:[^\S\r\n]+general)?[^\S\r\n]+(?:(?:de|d)[^\S\r\n]*['’]?[^\S\r\n]*)?"
    r"(?:entrada|salida|eixida|sortida)[^\S\r\n]*(?=:)"
)
# Valor: letras mayusculas y cifras, con guiones (tambien de fin de linea),
# barras o puntos; al menos tres cifras.
_REGISTRO_VALUE_RE = re.compile(
    r"(?<![\w-])[A-Z0-9]+(?:-[\r\n]*[A-Z0-9]+|[/.][A-Z0-9]+)*(?![\w-])"
)
_REGISTRO_LINEAS = 3     # lineas de etiqueta que se saltan hasta el valor
# Una fecha ("11/2007", "12/03/2024") no es un numero de registro.
_FECHA_RE = re.compile(r"^\d{1,2}/(?:\d{1,2}/)?\d{2,4}$")

# Rotulos de formulario que no son valor de nada: en el texto del OCR las
# etiquetas pueden ir seguidas y los valores despues, y la linea que sigue a
# una etiqueta es entonces otra etiqueta.
_ROTULO_RE = re.compile(
    r"(?i)\b(?:observaci|descripci|titulaci|curs[oa]?\b|tasa\b|taxa\b|import|"
    r"fecha\b|data\b|dades\b|datos\b|referenc|destin|ep[ií]graf|nombre\b|nom\b|"
    r"cognoms|apellidos|nif\b|nie\b|dni\b)"
)


def _parece_etiqueta(linea: str) -> bool:
    """La linea es un rotulo de formulario, no un valor."""
    from app.services.pii.label_types import label_entity_type

    limpia = linea.strip()
    # Un rotulo no lleva cifras ni arroba.  Sin esto, un correo o una
    # direccion pegada a su etiqueta ("postal:Ronda...") pasarian por rotulo y
    # el dato se perderia.
    if "@" in limpia or any(c.isdigit() for c in limpia):
        return False
    return (
        limpia.endswith(":")
        or bool(_LUGAR_NACIMIENTO_LABEL_RE.search(limpia))
        or bool(_REGISTRO_LABEL_RE.search(limpia))
        or bool(_ROTULO_RE.search(limpia))
        or label_entity_type(limpia) is not None
    )

# TELEFONO PARTIDO entre dos lineas tras su etiqueta ("Nº teléfono:60" /
# "885 718 1", tambien tras "Móvil/Tel.:"): cada linea cae en una zona y ninguna
# ve el numero entero.  Solo
# con etiqueta y solo si el valor cruza un salto de linea; el resto lo cubre el
# patron general.
_TELEFONO_PARTIDO_RE = re.compile(
    r"(?i)\b(?:tel[eéè]fono?|m[oóò]vil|m[oò]bil|telf\.?|tfno\.?)[^\r\n:]{0,8}:[^\S\r\n]*"
    r"(?P<value>(?:\+|00)?\d[\d \-]*\r?\n[^\S\r\n]*\d[\d \-]*\d)"
)

# LUGAR DE NACIMIENTO: solo con su etiqueta.  Fuera de ella un lugar no se tacha.
_LUGAR_NACIMIENTO_LABEL_RE = re.compile(
    r"(?i)\b(?:lugar|lloc|provincia|prov[ií]ncia|municipio|municipi|localidad|"
    r"localitat|poblaci[oó]n?|ciudad|ciutat|pa[ií]s)[^\S\r\n]+(?:de[^\S\r\n]+)?"
    r"(?:nacimiento|naixement)\b"
)

# Etiquetas de numeros de expediente o registro: lo que va detras, en la misma
# linea y sin una etiqueta de telefono en medio, no es un telefono.
_ETIQUETA_EXPEDIENTE_RE = re.compile(
    r"(?i)\b(?:expedient(?:e)?|exp\.|registr(?:o|e)|reg\.|referencia|ref\.)"
)
_PALABRAS_DE_EXPEDIENTE = {"entrada", "salida", "eixida", "registro", "registre", "número",
                           "numero", "núm", "num", "general", "del", "año", "any"}
_EXPEDIENTE_VENTANA = 40
_NUMERO_DE_GESTION_RE = re.compile(
    r"(?i)\b(?:incidencia|solicitud|ticket|petici[oó]n|pedido|operaci[oó]n|c[oó]digo|caso|factura"
    r"|tr[aá]mite|localizador)\b[^\n,.;()]{0,25}$")


def _numero_de_expediente(text: str, inicio: int) -> bool:
    """Si el numero que empieza en `inicio` es de expediente/registro, no un telefono."""
    # Pegado a un codigo: "2023/612345678", "EXP-612345678".
    if inicio > 0 and text[inicio - 1] in "/-" and inicio > 1 and text[inicio - 2].isalnum():
        return True
    linea = text[max(0, inicio - _EXPEDIENTE_VENTANA):inicio].rsplit("\n", 1)[-1]
    # El numero de una incidencia, una solicitud o un ticket, en la misma frase:
    # "El nº de incidencia que sale es 904512987", "CÓDIGO SOLICITUD 904512987".
    if _NUMERO_DE_GESTION_RE.search(linea):
        return True
    etiquetas = list(_ETIQUETA_EXPEDIENTE_RE.finditer(linea))
    if not etiquetas:
        return False
    entre = linea[etiquetas[-1].end():]
    # Entre la etiqueta y el numero solo puede ir lo que acompaña a un numero de
    # expediente ("nº", "núm.", "de entrada", "2023/"), nunca prosa: en "sobre
    # el expediente, puede llamar al 612…" el telefono es de verdad.
    palabras = re.findall(r"[^\W\d_]{3,}", entre)
    return all(p.lower() in _PALABRAS_DE_EXPEDIENTE for p in palabras)


# DNI/NIE con la letra de control leida como cifra por el OCR (_detect_dni_letra_ocr).
_DNI_LABEL_OCR_RE = re.compile(
    r"(?i)\b(?:D\.?\s?N\.?\s?I|N\.?\s?I\.?\s?[FE]|DNI|NIF|NIE"
    r"|doc(?:ument[oa]?)?\.?\s+(?:de\s+|d')?identi(?:dad|tat))\b\.?"
)
# Ocho cifras (o X/Y/Z y siete) y una NOVENA cifra donde iba la letra.
_DNI_CIFRA_FINAL_RE = re.compile(r"(?<![0-9A-Za-z])(?:\d{8}|[XYZ]\d{7})\d(?![0-9A-Za-z])")
_DNI_LABEL_WINDOW = 40   # caracteres entre el final de la etiqueta y el valor
# Cifra leida -> letras de control a las que se parece.  Conservador: solo las
# confusiones habituales del OCR.
_CIFRA_PARECIDA_A = {"0": "DQ", "1": "TLJ", "2": "Z", "4": "A", "5": "S",
                     "6": "G", "7": "T", "8": "B"}

# Measurement-unit tokens that open a budget line item ("Ud Par de…", "Ml Tubo
# de…").  A PERSON span starting with one is a line item, not a person name.
_MEASURE_UNITS = {
    "UD", "UDS", "UNID", "UNIDAD", "UNIDADES",
    "ML", "M2", "M3", "M²", "M³", "KG", "TN", "KM", "LTS", "L", "H", "HA",
}

# OCR-tolerant Spanish IBAN.  No leading word boundary so it also catches an
# IBAN glued to a label ("…BENEFICIARIOES13…"), and the country letter S may be
# misread as 5 ("E5…").  22 digit-likes follow; OCR letter→digit confusions
# (O→0, I/L→1, S→5, B→8) are normalised before the mod-97 check, which rejects
# anything that is not a genuine IBAN.
_ROBUST_IBAN_RE = re.compile(r"(?i)E[S5][ \t\-]?(?:[0-9OILSB][ \t\-]?){22}")
_IBAN_OCR_TRANS = str.maketrans("OILSBoilsb", "0115801158")
# Un IBAN que no cuadra el mod-97 se acepta por su forma si al menos estas de
# sus 22 posiciones son cifras de verdad.
_IBAN_FORMA_CIFRAS_MIN = 18

# Correo al que el OCR le corto la terminacion ("pilarmoreno@orange") o con
# tilde en el dominio ("contacto@formació.com"): para tachar basta la forma.
# Usuario de 3 caracteres o mas: "pr@sent" es "present" con la e leida como @.
_CORREO_ESTROPEADO_RE = re.compile(
    r"(?<![\w.+-])[\w.+-]{3,}@[0-9A-Za-zÀ-ÿ-]{3,}(?:\.[0-9A-Za-zÀ-ÿ-]+)*"
)

# Textual signature attribution: "Fdo.: NAME", "Signat (electrònicament) per
# NAME", "Firmado (electrónicamente) por NAME".  The captured name is validated
# against the INE gazetteer to drop role titles ("Fdo.: El Secretario") and
# institutions ("Firmado por la Universitat …").
# Una palabra-etiqueta de firma nunca forma parte del nombre: sin esta guarda,
# con varios "Fdo.: NOMBRE" en la misma línea (bloques de firma en columnas) el
# valor del primero absorbía el "Fdo" siguiente y el nombre contiguo se quedaba
# sin etiqueta y sin redactar.
_SIG_WORD_GUARD = r"(?!(?:fdo|firma(?:do|t)?|signat(?:ura)?)\b)"

# Solo en evaluacion: lo que la regla del padron descarta en los nombres sin dos
# puntos, para medir si se pierde algun nombre real (ver pipeline.process).
DESCARTES_PADRON: list[str] | None = None

# Palabra capitalizada de un nombre (para alargar o recortar el de una firma).
_PALABRA_DE_NOMBRE_RE = re.compile(r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+")
# Cargos que cierran el nombre de una firma ("Fdo.: Juan Pérez García Alcalde
# del ...").  Varios figuran en el padron como apellido.
_CARGOS_DE_FIRMA = {
    "ALCALDE", "ALCALDESA", "SECRETARIO", "SECRETARIA", "SECRETARI", "PRESIDENTE",
    "PRESIDENTA", "CONCEJAL", "CONCEJALA", "REGIDOR", "REGIDORA", "VOCAL", "DIRECTOR",
    "DIRECTORA", "JEFE", "JEFA", "CAP", "INTERVENTOR", "INTERVENTORA", "TESORERO",
    "TESORERA", "TECNICO", "TECNICA", "TECNIC",
}

_SIGNATURE_NAME_RE = re.compile(
    # (?<![\wÀ-ÿ]): la etiqueta no puede empezar a mitad de palabra
    # ("ASSIGNATURES" contiene "signat" y disparaba un falso positivo).
    # Solo la etiqueta sin distinguir mayusculas: el nombre empieza por mayuscula
    # ("en la firma de este correo", "firmado el alcalde" no son nombres; tickets
    # de soporte, 28-12-2026).
    r"(?<![\wÀ-ÿ])(?i:fdo\.?|signat(?:[^\S\r\n]+(?:electr[oò]nicament[^\S\r\n]+)?per)?|"
    r"firmat(?:[^\S\r\n]+per)?|firmado(?:[^\S\r\n]+(?:electr[oó]nicamente[^\S\r\n]+)?por)?|"
    # (?![\wÀ-ÿ]): el label debe terminar en límite de palabra — "signatura"
    # no es "signat" + valor "ura…".
    r"firma)(?![\wÀ-ÿ])[^\S\r\n]*:?[^\S\r\n]*"
    r"(?P<value>(?i:" + _SIG_WORD_GUARD + r")[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+"
    r"(?:[^\S\r\n]+(?:de|del|la|les|dels|i|y)?[^\S\r\n]*"
    r"(?i:" + _SIG_WORD_GUARD + r")[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+){1,4})"
)

# Administrative case-file number after an "Expedient/Expediente" label
# (e.g. E-03001-2022-000074-00).  Whether it is redacted is the CASE_NUMBER
# checkbox (disabled_types), like any other type.
_CASE_FILE_NUMBER_RE = re.compile(
    r"(?i)expedient(?:e)?[^\n:]{0,12}:[^\S\r\n]*"
    r"(?P<value>[A-Z]-\d{4,6}-\d{4}-\d{4,8}(?:-\d{2})?)"
)

# Un codigo tras la palabra "expediente" en una frase ("en el expediente
# 1586285Z", "exp. 58213-B"): el numero de expediente, aunque tenga forma de DNI
# sin serlo.  Con cuatro cifras como poco: "el expediente 2023" no es un codigo.
_EXPEDIENTE_EN_PROSA_RE = re.compile(
    r"(?i)(?<![\w])(?:expediente|expedient|exp\.|expte\.?|expdte\.?)(?![\w])"
    r"(?:[^\S\r\n]+(?:n\.?[ºo°]\.?|n[úu]m\.?|n[úu]mero))?[^\S\r\n]+"
    r"(?P<value>[A-Z0-9][A-Z0-9/\-_.]*[A-Z0-9])(?![\w/])"
)
# Un codigo de documento entre corchetes ("[GESDOC 4417203]") o una palabra de
# seis letras delante de las cifras no son un pasaporte: la serie de un
# pasaporte tiene dos o tres letras.
_PASAPORTE_EN_CORCHETES_RE = re.compile(r"\[[^\S\r\n]*$")
# Lo que va delante de un codigo de menu con puntos, que no es una IP.
_CODIGO_DE_OPCION_RE = re.compile(
    r"(?i)(?:opci[oó]n|operaci[oó]n|versi[oó]n|apartado|ep[ií]grafe|men[uú]|partida)[^\S\r\n]*:?[^\S\r\n]*$")
# Siglas que van delante de un numero sin ser la serie de un pasaporte.
_NO_SON_SERIE_DE_PASAPORTE = frozenset({
    "DNI", "NIF", "NIE", "CIF", "CPV", "IVA", "CNAE", "REF", "COD", "NUM", "EXP", "RGE", "RGS", "CSV",
    "ID", "NRE", "CCC", "IBAN", "PIN", "IP", "OK", "KO", "RCF", "PRE", "PRO", "DIR",
})

# Residential dwelling marker (floor + door): the strongest "personal address"
# signal; an institution does not give a floor and door.  When present, the
# institutional-context guards below never fire.
_FLOOR_DOOR_RE = re.compile(
    r"(?i)(?:\d{1,3}\s*[ºªo]\s*[A-D]\b|\bbaix(?:os)?\b|\bbajo\b|[àa]tico|[àa]tic|"
    r"entresuelo|entresòl|\besc\.|\bpiso\b|\bpta\.|\bpuerta\b|\bporta\b|"
    r"\bdcha\b|\bdcho\b|\bizq\b|\bizda\b|\besquerra\b)"
)

# "s/n" (sin número): used by institutional premises, never by a dwelling.
_SN_RE = re.compile(r"(?i)\bs/n\b")

# Signing-location tail: an address immediately followed by the signing date
# ("…València, a 1 de junio de 2024") is where the document was signed — an
# institutional location, not a data subject's home (272 FPs, 0 TPs).
_SIGN_DATE_TAIL_RE = re.compile(
    r"(?i)^[ \t]*[.,;]?[ \t]*\(?[^\n)]{0,18}\)?[ \t]*[.,;]?[ \t]*"
    r"al?[ \t]+\d{1,2}[ \t]+d[e']"
)

# Institutional/issuer prefix immediately before the street type: signing
# clauses ("…document/certificado en"), campus locators and issuer letterhead
# lines ("Ajuntament de … · <address>").
_ISSUER_PREFIX_RE = re.compile(
    r"(?i)(?:"
    r"document(?:o|os)?[ \t]+en|certificat[ \t]+en|certificado[ \t]+en|"
    r"expedi[dt]o?[ \t]+en|emès?[ \t]+en|emitido[ \t]+en|"
    r"signat[ \t]+(?:\w+[ \t]+){0,3}en|signen[ \t]+(?:\w+[ \t]+){0,4}en|"
    r"f(?:i|e)rma[dt]o?[ \t]+en|firman[ \t]+(?:\w+[ \t]+){0,4}en|"
    r"campus[ \t]+\w+|[·•]"
    r")[ \t,]*$"
)

# Alphabetic word tokens (incl. accented) used for PERSON gazetteer matching.
_NAME_TOKEN_RE = re.compile(r"[A-Za-zÁÉÍÓÚÑÜáéíóúñüÀÈÒÏÇàèòïç]{2,}")


# Saludo de carta seguido de un nombre ("Benvolguda Aina,", "Estimada Laura:",
# "Distinguida Sra. Climent:").  El saludo, en castellano o valenciano y con
# tratamiento o sin el; despues, hasta cuatro palabras con mayuscula.
_SALUDO_NOMBRE_RE = re.compile(
    r"(?<![\wÀ-ÿ])(?i:benvolgud[ae]s?|benvolguts?|estimad[oa]s?|estimats?|querid[oa]s?|"
    r"distinguid[oa]s?|apreciad[oa]s?|respectad[oa]s?|benvolgut)"
    r"(?:[^\S\r\n]+(?i:sr|sra|srta|senyor|senyora|señor|señora|don|doña|dª|d)\.?)?"
    r"[^\S\r\n]+(?P<value>[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+"
    r"(?:[^\S\r\n]+(?:(?:de|del|i|y)[^\S\r\n]+)?[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+){0,3})"
    r"|(?<![\wÀ-ÿ])(?i:sr|sra|srta)\.[^\S\r\n]+(?P<value2>[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+"
    r"(?:[^\S\r\n]+(?:(?:de|del|i|y)[^\S\r\n]+)?[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+){0,3})"
)


_TROZO_DE_CUENTA_RE = re.compile(r"(?:\d{1,2}[ \-])?\d{4}(?:[ \-]\d{4}){2,}")


def _sigue_a_otra_cuenta(e: PiiEntity, entities: list[PiiEntity], text: str,
                        context_text: str | None = None) -> bool:
    """Un trozo de cuenta (sin "ES") que empieza dentro de otra cuenta detectada
    o a menos de 60 caracteres despues de su principio.  Tambien en el texto de
    la pagina (`context_text`): la via digital analiza a veces una linea suelta,
    y la segunda linea de una cuenta partida no lleva el "ES" de la primera."""
    trozo = text[e.start:e.end]
    if e.entity_type != "IBAN_CODE" or not _TROZO_DE_CUENTA_RE.fullmatch(trozo):
        return False
    if any(o is not e and o.entity_type == "IBAN_CODE" and o.start < e.start <= o.start + 60
           and not _TROZO_DE_CUENTA_RE.fullmatch(text[o.start:o.end]) for o in entities):
        return True
    if context_text:
        for m in re.finditer(re.escape(trozo), context_text):
            if re.search(r"(?i)E[S5][ \t]?\d{2}", context_text[max(0, m.start() - 60):m.start()]):
                return True
    return False


def _name_tokens(value: str) -> list[str]:
    """Normalised alphabetic tokens of *value* for gazetteer name lookups."""
    return [gazetteer.normalize(m.group()) for m in _NAME_TOKEN_RE.finditer(value)]


# Palabras comunes que el padron del INE tambien lista como nombre o apellido
# y que no estan entre las palabras vacias de spaCy: numeros, unidades de
# tiempo y vocabulario de tablas y formularios.  Sin meses ni nombres de
# verdad (Amparo, Montserrat, Mayo, Julio, Sol...).
_PALABRAS_COMUNES_EXTRA = frozenset({
    "DIA", "DIAS", "HORA", "HORAS", "LLOC", "ARA", "FINS", "TRES", "CUATRO", "CINCO",
    "SEIS", "SIETE", "OCHO", "NUEVE", "DIEZ", "QUINCE", "PERSONA", "TRABAJO", "PAGO",
    "CASO", "DATO", "FILA", "COLUMNA", "CAMPO", "CAMPOS", "TABLA", "TABLAS", "CELDA",
    "LISTA", "ORDEN", "MODELO", "OBRA", "CITA", "LIBRE", "LEGAL", "FISCAL", "SEGURO",
    "DERECHO", "TIEMPO", "AYUDA", "SALA", "PARTE", "USO", "INTERNO", "SIRVE",
})


@functools.lru_cache(maxsize=1)
def _palabras_comunes() -> frozenset[str]:
    """Palabras comunes del castellano y del valenciano, normalizadas como el
    padron: las palabras vacias de spaCy (preposiciones, articulos,
    conjunciones, pronombres...; el catalan vale para el valenciano), el
    vocabulario administrativo de `_COMMON_WORD_NAMES` y unas cuantas mas."""
    from spacy.lang.ca.stop_words import STOP_WORDS as CA
    from spacy.lang.es.stop_words import STOP_WORDS as ES

    vacias = {gazetteer.normalize(w) for w in ES | CA}
    return frozenset(v for v in vacias if v and " " not in v) | PiiAnalyzer._COMMON_WORD_NAMES \
        | _PALABRAS_COMUNES_EXTRA


def es_palabra_comun(palabra: str) -> bool:
    """Si una palabra suelta es una palabra comun ("para", "Sola", "Días")."""
    n = gazetteer.normalize(palabra)
    return bool(n) and " " not in n and n in _palabras_comunes()


# La etiqueta de un documento, sola: nunca un dato ni parte de un nombre.
_ETIQUETA_DE_DOCUMENTO_RE = re.compile(
    r"(?i)(?:con[^\S\r\n]+)?(?:dni|nif|nie|cif|d\.n\.i\.?|n\.i\.f\.?|n\.i\.e\.?)(?:[^\S\r\n]*[/-][^\S\r\n]*(?:dni|nif|nie|cif))?")


def _sin_etiqueta_de_documento(e: PiiEntity, text: str) -> PiiEntity | None:
    """Un nombre no se lleva la etiqueta del documento que le sigue ("Ana Ruiz
    DNI 48392017V": el nombre es "Ana Ruiz").  Si no queda nada, fuera."""
    if e.entity_type != "PERSON":
        return e
    valor = text[e.start:e.end]
    m = re.search(r"(?:[^\S\r\n]+(?:dni|nif|nie|cif|d\.n\.i\.?|n\.i\.f\.?)[:.]?)+[^\S\r\n]*$", valor, re.IGNORECASE)
    if not m:
        return e
    fin = e.start + m.start()
    if fin <= e.start:
        return None
    return PiiEntity(e.entity_type, e.start, fin, e.score, source=e.source, text=text[e.start:fin])


# Dos documentos seguidos con dos puntos en medio ("DNI 48392017v : 4839201R"):
# al quitar la etiqueta, el primero se tomaria por ella y saldria a la vista.
_DOS_DOCUMENTOS_RE = re.compile(r"(\d{7,8}[A-Za-z])([^\S\r\n]*:[^\S\r\n]*)(\S.*)")


def _dos_documentos(e: PiiEntity, text: str) -> list[PiiEntity]:
    if e.entity_type not in ("ES_DNI", "ES_NIE"):
        return [e]
    m = _DOS_DOCUMENTOS_RE.fullmatch(text, e.start, e.end)
    if not m:
        return [e]
    return [PiiEntity(e.entity_type, m.start(1), m.end(1), e.score, source=e.source, text=m.group(1)),
            PiiEntity(e.entity_type, m.start(3), m.end(3), e.score, source=e.source, text=m.group(3))]


# Iniciales detras de un nombre ("Pedro García M. P.", "GARCÍA M. P."), separadas
# por un espacio; "S. L." o "C. B." son de una sociedad.
_INICIALES_DETRAS_RE = re.compile(r"(?:[^\S\r\n]+[A-ZÁÉÍÓÚÑ]\.){1,3}(?![\w])")
_NO_SON_INICIALES = frozenset({"S. L.", "S. A.", "C. B.", "S. C.", "S. L. U.", "S. A. U.", "S. COOP."})


def _con_iniciales(e: PiiEntity, text: str) -> PiiEntity:
    if e.entity_type != "PERSON":
        return e
    m = _INICIALES_DETRAS_RE.match(text, e.end)
    if not m or " ".join(m.group().split()) in _NO_SON_INICIALES:
        return e
    return PiiEntity(e.entity_type, e.start, m.end(), e.score, source=e.source, text=text[e.start:m.end()])


def _con_documentos_validos(merged: list[PiiEntity], candidatos: list[PiiEntity],
                            text: str) -> list[PiiEntity]:
    """Un DNI o NIE con letra de control valida no se pierde al resolver solapes.

    Los solapes se resuelven en cadena, cada entidad contra la ultima que se
    quedo: en "Ionela Popescu Y2654193F ES08 2038..." una persona demasiado
    larga se comia el NIE y despues la cuenta se comia a la persona, y el NIE
    salia a la vista.  Si un documento valido no queda dentro de otra entidad,
    vuelve, y lo que lo pisa se recorta a su alrededor."""
    from dataclasses import replace

    from app.services.pii.validators_es import is_valid_dni, is_valid_nie

    for d in candidatos:
        if d.entity_type not in ("ES_DNI", "ES_NIE"):
            continue
        valor = text[d.start:d.end]
        if not (is_valid_dni(valor) if d.entity_type == "ES_DNI" else is_valid_nie(valor)):
            continue
        if any(m.start <= d.start and d.end <= m.end for m in merged):
            continue
        nuevo = []
        for m in merged:
            if m.end <= d.start or m.start >= d.end:
                nuevo.append(m)
                continue
            for a, b in ((m.start, d.start), (d.end, m.end)):
                trozo = text[a:b] if b > a else ""
                # Lo que queda de un codigo sin cifras ("DNI" de "DNI 48392017"
                # tomado por pasaporte) o la palabra DNI suelta no se tapa.
                if _ETIQUETA_DE_DOCUMENTO_RE.fullmatch(trozo.strip(" \t:.,;'\"")) or (
                        m.entity_type not in ("PERSON", "ADDRESS", "ORGANIZATION")
                        and not re.search(r"\d", trozo)):
                    continue
                if re.search(r"[^\W_]{2}", trozo):
                    a += len(trozo) - len(trozo.lstrip())
                    b -= len(trozo) - len(trozo.rstrip())
                    nuevo.append(replace(m, start=a, end=b, text=text[a:b] if m.text else m.text))
        merged = sorted(nuevo + [d], key=lambda e: (e.start, e.end))
    return merged


# Abreviatura de un nombre de pila justo delante de un nombre ("Mª Desamparados",
# "M.ª José", "Fco. Javier"): no esta en el padron y se quedaba a la vista.
_ABREVIATURA_DE_PILA_RE = re.compile(r"(?<![\wÀ-ÿ])(?:M\.?[ªº]\.?|Fco\.)[^\S\r\n]*$")


# Tratamiento justo delante de un nombre: "Sr. ", "Dña. ", "Sr. D. ", "D.ª ",
# "Don ", "Senyora ".  Con el, un apellido que es palabra comun ("Sr. Mas")
# sigue siendo un nombre.
_TRATAMIENTO_DELANTE_RE = re.compile(
    r"(?<![\wÀ-ÿ])(?:(?i:sr|sra|srta|sres|sras|dña|dª|excmo|excma|ilmo|ilma)\.|D\.ª?|Dª"
    r"|(?i:don|doña|señor|señora|senyor|senyora))[^\S\r\n]*$")


def presentado_como_persona(texto: str, inicio: int) -> bool:
    """Si lo que empieza en `inicio` va tras un tratamiento ("Sr. Mas") o tras
    un rotulo en la misma linea ("Nombre: Sola", "Solicitante:⇥Mas Sola")."""
    linea = texto[:inicio].rsplit("\n", 1)[-1]
    return bool(_TRATAMIENTO_DELANTE_RE.search(linea) or re.search(r":[^\S\r\n]*$", linea)
                or conversacion.presentado(texto, inicio))


# Un identificador con guiones bajos (NER_USE_GPU, HOST_PORT): nunca una persona.
_IDENTIFICADOR_RE = re.compile(r"[^\W_]_[^\W_]")
# Un nombre de fichero con extension (referencia_tecnica.md): nunca un expediente.
_FICHERO_CON_EXTENSION_RE = re.compile(
    r"\.(?:md|markdown|txt|pdf|docx?|dotx|xlsx?|xlsm|csv|odt|ods|odp|rtf|pptx?|jpe?g|png|gif|"
    r"tiff?|bmp|html?|xml|json|zip|7z|rar)$", re.IGNORECASE)
# Detectores que ya leen el rotulo de la persona: lo suyo no se descarta por ser
# una palabra comun ("Nombre: Sola").
_FUENTES_CON_ROTULO = {"labeled_field", "no_colon_labeled_field", "form_label", "role_table_row",
                       "case_table_row", "conversacion"}


# Lo que el modelo de lenguaje o el padron toman a veces por una persona en un
# ticket o un correo (pii/conversacion.py y tests/test_tickets_soporte.py):
#  - un trozo de codigo: "System.Web.Services", "SoapHttpClientProtocol",
#    "ReadResponse(SoapClientMessage";
_CODIGO_RE = re.compile(r"[A-Za-z]{2,}(?:\.[A-Za-z]{2,}){2,}|[a-z][A-Z][a-z]+[A-Z]|\w\(")
#  - las siglas de un servicio o un organismo en mayusculas ("CAU", "CAU de la
#    Diputación de Albacete") y "Red SARA" (SARA, sola, si es un nombre);
_SIGLAS_DE_SERVICIO = frozenset({
    "CAU", "CPD", "VPN", "TIC", "OAC", "SAC", "AEAT", "FNMT", "TGSS", "INSS", "SEPE", "DGT", "ORVE",
    "GEISER", "SICRES", "SII", "ERP", "CRM", "LDAP", "SMTP", "IMAP", "SFTP", "SSL", "TLS", "DNIE", "SAP",
})
_RED_SARA_RE = re.compile(r"(?i)\bred[^\S\r\n]+sara\b")
#  - una frase hecha de palabras de frase sin ningun nombre de pila: saludos y
#    despedidas ("Buenos días", "Best regards"), "Dada de alta", "de este correo".
_PALABRAS_DE_TRAMITE = frozenset({"DADA", "DADO", "DADAS", "DADOS", "ALTA", "BAJA", "CORREO", "MENSAJE"})


@functools.lru_cache(maxsize=1)
def _palabras_de_frase() -> frozenset[str]:
    from spacy.lang.ca.stop_words import STOP_WORDS as CA
    from spacy.lang.es.stop_words import STOP_WORDS as ES

    return (frozenset(gazetteer.normalize(w) for w in ES | CA) | credenciales.CORTESIA
            | _PALABRAS_DE_TRAMITE)


#  - las aplicaciones y los programas ("SECA", "SEGEX", "Edge"): en un ticket se
#    nombran todo el rato, y varios son tambien apellidos;
_APLICACIONES = frozenset({
    "SECA", "SEGEX", "SEFYCU", "SERES", "SEGRA", "SICAL", "SICALWIN", "SEFACE", "SEPADRON", "SEDIPUALBA",
    "WGIAL", "PLACE", "FACE", "EDGE", "CHROME", "FIREFOX", "ZOOM", "TEAMS", "INSIDE", "AUTOFIRMA",
    "SPAI", "GESTALBA", "AYTOS", "CISCO", "THUNDERBIRD", "OUTLOOK", "WINDOWS", "EXCEL", "WORD",
    "WEBEX", "MOODLE", "SEDIPUALB@", "FIRMA@", "ACCEDA", "GEISER", "NOTIFICA", "CLAVE",
})


def _no_es_una_persona_de_ticket(valor: str) -> bool:
    if _CODIGO_RE.search(valor) or _RED_SARA_RE.search(valor):
        return True
    palabras = re.findall(r"[^\W\d_]+", valor)
    if any(p.isupper() and gazetteer.normalize(p) in _SIGLAS_DE_SERVICIO for p in palabras):
        return True
    if any(gazetteer.normalize(p) in _APLICACIONES for p in palabras):
        return True
    # Empieza por una palabra de la frase que no es parte de un nombre: "En SECA",
    # "Según la Ley", "Del convenio".
    if (palabras and palabras[0].lower() not in PiiAnalyzer._NAME_PARTICLES
            and gazetteer.normalize(palabras[0]) in _palabras_de_frase()
            and gazetteer.normalize(palabras[0]) not in gazetteer.given_names()):
        return True
    # Unas siglas que no son nombre ni apellido entre palabras en minuscula: "Red
    # de Riego del PDLC", "la UTE Saneamientos".
    # Las siglas de un documento ("David Ortiz DNI/NIE") no cuentan: el nombre se
    # recorta despues (_sin_etiqueta_de_documento), no se descarta.
    if not valor.isupper() and any(
            len(p) >= 3 and p.isupper() and p not in ("DNI", "NIF", "NIE", "CIF")
            and not gazetteer.is_person_token(gazetteer.normalize(p))
            for p in palabras):
        return True
    normal = [gazetteer.normalize(p) for p in palabras if p.lower() not in PiiAnalyzer._NAME_PARTICLES]
    if not normal:
        return False
    if all(n in credenciales.CORTESIA for n in normal):
        return True
    return (all(n in _palabras_de_frase() for n in normal)
            and not any(n in gazetteer.given_names() for n in normal))


def _no_es_lo_que_parece(e: PiiEntity, text: str) -> bool:
    """Detecciones que nunca son lo que dicen, sea cual sea el detector:
    una persona que es un identificador con guiones bajos o una sola palabra
    comun sin tratamiento ni rotulo delante, y un expediente que es un nombre
    de fichero."""
    valor = text[e.start:e.end].strip()
    if e.entity_type == "PERSON":
        if e.source != "person_filename" and _IDENTIFICADOR_RE.search(valor):
            return True
        # Una etiqueta de credenciales no es una persona: "Clau d'accés",
        # "Usuari Contrasenya" en la cabecera de una tabla.
        if any(gazetteer.normalize(p) in credenciales.PALABRAS_DE_ETIQUETA
               for p in re.split(r"[\s'’]+", valor)):
            return True
        # Con un tratamiento delante ("Sra. Dña. Mas Sola") es una persona aunque sus
        # apellidos sean palabras de frase; un rotulo no basta ("Usuario: Buenos días").
        if (e.source in ("presidio", "gazetteer_person", "deterministic_regex")
                and _no_es_una_persona_de_ticket(valor)
                and not _TRATAMIENTO_DELANTE_RE.search(text[:e.start].rsplit("\n", 1)[-1])):
            return True
        return (len(valor.split()) == 1 and es_palabra_comun(valor)
                and e.source not in _FUENTES_CON_ROTULO and not presentado_como_persona(text, e.start))
    if e.entity_type == "CASE_NUMBER":
        return bool(_FICHERO_CON_EXTENSION_RE.search(valor))
    return False


class PiiAnalyzer:
    # Label → Presidio entity mapping shared by both NER backends.  Covers spaCy
    # labels (PER/LOC/GPE/ORG) and CAPITEL transformer labels (PER/LOC/ORG/OTH).
    _NER_ENTITY_MAPPING = {
        "PER": "PERSON",
        "PERSON": "PERSON",
        "LOC": "LOCATION",
        "GPE": "LOCATION",
        "LOCATION": "LOCATION",
        "ORG": "ORGANIZATION",
        "ORGANIZATION": "ORGANIZATION",
    }

    _NER_LABELS_TO_IGNORE = [
        "CARDINAL", "DATE", "EVENT", "LANGUAGE", "LAW", "MISC", "MONEY",
        "ORDINAL", "OTH", "O", "PERCENT", "PRODUCT", "QUANTITY", "TIME",
        "WORK_OF_ART",
    ]

    def __init__(self, disabled_types: frozenset[str] | None = None) -> None:
        # Engine is built lazily on the first NER call so importing/constructing
        # the analyzer never triggers a model download or load.
        self._engine: AnalyzerEngine | None = None
        self._ner_backend: str | None = None  # actual backend used after fallback
        # Tipos que esta peticion NO quiere anonimizar (bloque C).  Se filtran en
        # la salida de analyze(), de modo que TODOS los caminos que consumen el
        # analizador — redactor digital, escaneado, cajetin de planos y la
        # verificacion posterior — respetan la eleccion sin tocar sus firmas.
        self.disabled_types: frozenset[str] = disabled_types or frozenset()

    def _en_diccionario(self, palabra: str) -> bool:
        """Si una palabra suelta es del diccionario (tiene vector en el modelo de
        spaCy): "registrado" o "administrador" lo son; "jgarcia" no."""
        try:
            self._ensure_engine()
            nlp = self._engine.nlp_engine.nlp["es"]
            return bool(nlp.vocab.has_vector(palabra.lower()))
        except Exception:                       # otro motor NER: sin diccionario
            return False

    def with_disabled_types(self, disabled_types) -> "PiiAnalyzer":
        """Clon ligero para una peticion: comparte el motor NER ya cargado."""
        import copy as _copy
        clone = _copy.copy(self)
        clone.disabled_types = frozenset(disabled_types or ())
        return clone

    # ------------------------------------------------------------------
    # Lazy engine construction
    # ------------------------------------------------------------------

    def _ensure_engine(self) -> None:
        if self._engine is not None:
            return

        nlp_engine, backend = self._build_nlp_engine()

        registry = RecognizerRegistry(supported_languages=SUPPORTED_LANGUAGES)
        registry.add_nlp_recognizer(nlp_engine=nlp_engine)

        for recognizer in build_spanish_pattern_recognizers():
            registry.add_recognizer(recognizer)

        self._engine = AnalyzerEngine(
            nlp_engine=nlp_engine,
            registry=registry,
            supported_languages=SUPPORTED_LANGUAGES,
        )
        self._ner_backend = backend
        logger.info("PiiAnalyzer NER backend: %s", backend)

    def _build_nlp_engine(self):
        """Build the NLP engine, falling back to spaCy if transformers fail."""
        if settings.ner_engine == "transformers":
            try:
                return self._build_transformers_engine(), "transformers"
            except Exception as exc:  # ImportError, model download/load, etc.
                logger.warning(
                    "Transformer NER unavailable (%s); falling back to spaCy.",
                    exc,
                )
        return self._build_spacy_engine(), "spacy"

    def _build_spacy_engine(self):
        nlp_config = {
            "nlp_engine_name": "spacy",
            "models": [
                {"lang_code": "es", "model_name": settings.ner_spacy_model},
            ],
            "ner_model_configuration": {
                "model_to_presidio_entity_mapping": dict(self._NER_ENTITY_MAPPING),
                "low_confidence_score_multiplier": 0.4,
                "labels_to_ignore": list(self._NER_LABELS_TO_IGNORE),
            },
        }
        return NlpEngineProvider(nlp_configuration=nlp_config).create_engine()

    def _build_transformers_engine(self):
        from presidio_analyzer.nlp_engine import TransformersNlpEngine

        if not TransformersNlpEngine.is_available:
            raise RuntimeError(
                "spacy-huggingface-pipelines not installed "
                "(pip install '.[transformers-ner]')."
            )

        nlp_config = {
            "nlp_engine_name": "transformers",
            "models": [
                {
                    "lang_code": "es",
                    "model_name": {
                        "spacy": settings.ner_spacy_model,
                        "transformers": settings.ner_transformers_model,
                    },
                },
            ],
            "ner_model_configuration": {
                "model_to_presidio_entity_mapping": dict(self._NER_ENTITY_MAPPING),
                "low_confidence_score_multiplier": 0.4,
                "labels_to_ignore": list(self._NER_LABELS_TO_IGNORE),
                "aggregation_strategy": "max",
                "alignment_mode": "expand",
            },
        }
        return NlpEngineProvider(nlp_configuration=nlp_config).create_engine()

    def analyze(
        self,
        text: str,
        mode: RedactionMode = "strict",
        zone_type: str | None = None,
        context_text: str | None = None,
    ) -> list[PiiEntity]:
        """Detect PII in *text*.

        Args:
            text:      The text to analyse.
            mode:      Always "strict" (kept in the signature for API shape).
            context_text: Texto de la PAGINA completa, si se conoce.  Lo usan
                       el gate de importes (el segmentador deja cada fila de
                       tabla en su propia zona, "Salario base 2.309,00", donde
                       no cabe decidir si es una nomina o un presupuesto de
                       obra) y los detectores que dependen de una etiqueta
                       (CSV, registro, lugar de nacimiento): en una cabecera
                       cada linea es una zona, y la etiqueta y su valor caen
                       en zonas distintas.
            zone_type: Layout zone this text comes from ("body", "header",
                       "footer", "form", "table", …).  When provided, enables
                       zone-aware NER filtering to reduce false positives in
                       dense legal prose.  None → no zone-specific adjustment.
        """
        if not text.strip():
            return []

        entities: list[PiiEntity] = []

        entities.extend(self._detect_labeled_fields(text, mode=mode))
        entities.extend(self._detect_no_colon_labeled_fields(text, mode=mode))
        # Usuario y contraseña: por su etiqueta, en prosa y bajo su columna.
        entities.extend(credenciales.detectar_en(text, context_text, self._en_diccionario))
        entities.extend(credenciales.enlaces_de_reunion(text))
        entities.extend(credenciales.celdas_de_credenciales(text, context_text))
        entities.extend(self._detect_case_table_rows(text))
        entities.extend(self._detect_role_table_rows(text))
        entities.extend(self._detect_address_gazetteer(text))
        entities.extend(self._detect_direccion_en_prosa(text))
        entities.extend(self._detect_signature_block_names(text))
        entities.extend(self._detect_greeting_names(text))
        # Saludos, despedidas y firmas de una conversacion (pii/conversacion.py).
        entities.extend(conversacion.detectar(text))
        entities.extend(self._detect_person_filenames(text))
        if settings.gazetteer_person:
            entities.extend(self._detect_gazetteer_person_names(text))

        entities.extend(self._detect_direct_regex(text, mode=mode))
        # Fechas en otras formas: sin año, mes abreviado, dia de la semana (pii/fechas.py).
        entities.extend(fechas.detectar(text))
        # DNI y expedientes o registros en otras formas (pii/identificadores.py).
        entities.extend(identificadores.detectar(text))
        entities.extend(self._detect_ocr_iban(text))
        entities.extend(self._detect_dni_letra_ocr(text))
        entities.extend(self._detect_correo_estropeado(text))
        entities.extend(self._con_etiqueta_en_la_pagina(text, context_text))
        entities.extend(self._detect_money(text, context_text))
        entities.extend(self._detect_private_companies(text))
        entities.extend(self._detect_ner_entities(text, zone_type=zone_type))

        # Un trozo de cuenta que sigue a otra cuenta ya detectada es esa misma
        # cuenta partida por un salto de linea ("ES09 0049 6738 1151\n6734 9902"):
        # ya se tapa, y contarlo aparte seria una deteccion de mas.
        entities = [e for e in entities if not _sigue_a_otra_cuenta(e, entities, text, context_text)]

        # Nueve cifras tras "Expediente" o "Registro" son ese numero, no un
        # telefono (banco de pruebas: los dos se tachaban como telefono).  Despues
        # de TODOS los detectores, porque el reconocedor de Presidio tambien los
        # emite.  Ver tests/test_telefono_puntos.py.
        entities = [
            e for e in entities
            if not (e.entity_type == "PHONE_NUMBER" and _numero_de_expediente(text, e.start))
        ]
        # Ni un identificador con guiones bajos ni una palabra comun suelta son
        # personas, ni un nombre de fichero es un expediente (el README del
        # proyecto: "NER_USE_GPU", "Para", "referencia_tecnica.md").  Ver
        # tests/test_palabras_comunes.py.
        entities = [e for e in entities if not _no_es_lo_que_parece(e, text)]
        entities = [self._con_apellido_en_minuscula(e, text) for e in entities]
        entities = [r for r in (_sin_etiqueta_de_documento(e, text) for e in entities) if r]
        entities = [_con_iniciales(e, text) for e in entities]
        entities = [p for e in entities for p in _dos_documentos(e, text)]

        # Los tipos desactivados se quitan ANTES de resolver solapes.  La fusión
        # se queda con un único span por solape y descarta el resto; si un tipo
        # desactivado ganara (una fila de tabla que absorbe un nombre y un
        # correo) y se filtrara después, lo que contiene quedaría sin tapar.
        # Filtrando primero, lo absorbido compite por su cuenta.
        disabled = self.disabled_types
        candidates = (
            [e for e in entities if e.entity_type not in disabled] if disabled else entities
        )
        merged = self._merge_overlaps(candidates)
        merged = _con_documentos_validos(merged, candidates, text)

        # El código postal se deriva de las direcciones detectadas, estén o no
        # activas: el CP es un tipo propio y no puede perderse porque se haya
        # desactivado ADDRESS.  Sin tipos desactivados es la misma lista.
        addresses = (
            self._merge_overlaps(entities) if "ADDRESS" in disabled else merged
        )
        known_cp = {(e.start, e.end) for e in merged if e.entity_type == "POSTAL_CODE"}
        merged.extend(
            cp for cp in self._extract_postal_codes_from_addresses(text, addresses)
            if (cp.start, cp.end) not in known_cp
        )

        if self.disabled_types:
            merged = [e for e in merged if e.entity_type not in self.disabled_types]
        return merged

    @staticmethod
    def count_by_page(
        marcas: list[tuple[int, int]], entities: list[PiiEntity],
    ) -> dict[int, dict[str, int]]:
        """Recuento por pagina a partir de las marcas (indice de pagina, posicion
        en `entities` al empezar esa pagina).  Paginas desde 1, solo con datos."""
        recuento: dict[int, dict[str, int]] = {}
        for i, (pagina, inicio) in enumerate(marcas):
            fin = marcas[i + 1][1] if i + 1 < len(marcas) else len(entities)
            if fin > inicio:
                tipos = PiiAnalyzer.count_by_type(entities[inicio:fin])
                previo = recuento.setdefault(pagina + 1, {})
                for tipo, n in tipos.items():
                    previo[tipo] = previo.get(tipo, 0) + n
        return recuento

    @staticmethod
    def count_by_type(entities: list[PiiEntity]) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)

        for entity in entities:
            counts[entity.entity_type] += 1

        return dict(counts)

    def _con_apellido_en_minuscula(self, e: PiiEntity, text: str) -> PiiEntity:
        """El apellido escrito en minuscula tras un nombre ("Antonio Ferrer
        gisbert"): hasta dos palabras del padron que no sean palabras comunes ni
        del diccionario ("Antonio Ferrer llama" no; "lopez" o "navarro", que
        estan en el diccionario, tampoco).  Ver tests/test_tickets_soporte.py."""
        if e.entity_type != "PERSON" or len(text[e.start:e.end].split()) < 2:
            return e
        fin = e.end
        for _ in range(2):
            m = re.match(r"[^\S\r\n]+([a-záéíóúñüàèòïç]{3,})(?![\w])", text[fin:])
            if not m:
                break
            n = gazetteer.normalize(m.group(1))
            if (n not in gazetteer.surnames() or n in _palabras_comunes()
                    or self._en_diccionario(m.group(1))):
                break
            fin += m.end()
        if fin == e.end:
            return e
        return PiiEntity(e.entity_type, e.start, fin, e.score, source=e.source, text=text[e.start:fin])

    def _detect_ner_entities(
        self,
        text: str,
        zone_type: str | None = None,
    ) -> list[PiiEntity]:
        # Zone-aware NER behaviour.
        # For FORM zones (structured label:value rows), NER adds false positives
        # with no benefit: labeled_field + direct regex cover all relevant entity
        # types with better precision. NER is skipped entirely.
        # LEARNABLE: a domain-adapted NER model could re-enable NER for forms once
        # precision on form text is measured on a labelled corpus.
        if zone_type == "form":
            return []

        # Build the NER engine on first use (lazy: no model load at import time).
        self._ensure_engine()

        # Heuristic: spaCy es_core_news_md was trained on news text and produces
        # many false positives on dense legal prose, especially in Valencian.
        # Raising the score threshold in BODY zones reduces FP rate.
        # LEARNABLE: optimal per-zone threshold should be calibrated on a labelled
        # corpus; a domain-adapted NER model would make this unnecessary.
        is_dense_body = zone_type == "body"
        base_threshold = settings.presidio_score_threshold
        # In dense body the effective PERSON/LOC/ORG threshold is 0.75 to cut FPs.
        # When the person gazetteer is on we lower the engine threshold to base so
        # low-confidence PERSON candidates surface; they are kept below 0.75 only
        # when backed by an INE name/surname match (the 0.75 gate still applies to
        # non-PERSON types and to PERSON spans with no gazetteer evidence).
        if is_dense_body:
            ner_threshold = (
                base_threshold if settings.gazetteer_person
                else max(base_threshold, 0.75)
            )
        else:
            ner_threshold = base_threshold

        results = self._engine.analyze(
            text=text,
            language="es",
            score_threshold=ner_threshold,
        )

        entities: list[PiiEntity] = []

        for result in results:
            if result.entity_type not in NER_ALLOWED_TYPES:
                continue

            span_parts = self._split_span_by_lines(
                text=text,
                start=result.start,
                end=result.end,
            )

            for part_start, part_end in span_parts:
                start, end = self._trim_greeting_prefix(
                    text=text,
                    start=part_start,
                    end=part_end,
                )

                if start >= end:
                    continue

                value = text[start:end]
                full_line = self._line_for_span(text, start, end)

                if self._starts_with_email_header_label(value):
                    continue

                if self._starts_with_email_header_label(full_line):
                    continue

                if self._is_field_label_only(value):
                    continue

                if self._is_field_label_only(full_line):
                    continue

                if self._starts_with_known_field_label(value):
                    continue

                if self._starts_with_known_field_label(full_line):
                    continue

                if self._looks_like_false_positive(result.entity_type, value):
                    continue

                # ── Zone-aware content filters ──────────────────────────────

                # All-caps short spans are section headings, not PII.
                # Heuristic: REUNITS, EXPOSEN, CLÀUSULES, SIGN, DOGV, etc.
                # Generalizable: documents across all domains use all-caps headers.
                # PERSON is exempted: "MARTA SOLER VIDAL" is a valid all-caps
                # person name in bilingual legal contracts (party declarations).
                # LEARNABLE: max word count (4) could be tuned per document type.
                if result.entity_type != "PERSON" and self._is_section_header(value):
                    continue

                # PERSON and LOCATION spans that start with a lowercase letter are
                # NER false positives (role titles, preposition phrases, common
                # nouns like "d'enginyeria", "lloc d'adscripció").
                # Proper names and place names always start uppercase.
                if result.entity_type in {"PERSON", "LOCATION"} and value and value[0].islower():
                    continue

                # A PERSON containing a digit is never a real name — it is a code
                # ("EN.407", "PAC-12") that NER mislabels.  And a span beginning
                # with a measurement-unit token ("Ud Par", "Ml Tubo") is a budget
                # line item, not a person.  Both are common NER false positives.
                # Una organizacion se anonimiza cuando hay EVIDENCIA de que es
                # una empresa privada, con independencia de como la etiquete el
                # NER (acierta con unas y falla con otras).  La evidencia es el
                # contexto explicito que la introduce ("la mercantil X",
                # "Empresa adjudicataria: X").  Sin ella, un ORGANIZATION del
                # NER nombra casi siempre una unidad del propio organismo
                # publico — 741 FP frente a 9 TP sobre el corpus.
                emit_type = result.entity_type
                company_ctx = bool(
                    _COMPANY_CONTEXT_RE.search(text[max(0, start - 40):start].rstrip())
                )
                if company_ctx and emit_type in ("PERSON", "LOCATION", "ORGANIZATION"):
                    emit_type = "ORGANIZATION"

                if emit_type == "ORGANIZATION":
                    if not company_ctx:
                        continue
                    if (
                        _PUBLIC_INSTITUTION_RE.search(value)
                        or _PUBLIC_UNIT_RE.match(value)
                    ):
                        continue
                elif _INSTITUTION_NAME_RE.search(value):
                    continue

                if emit_type == "PERSON":
                    if any(ch.isdigit() for ch in value):
                        continue
                    first = value.split()
                    if first and first[0].upper().strip(".,") in _MEASURE_UNITS:
                        continue
                    # Minimal INE gate: a PERSON whose tokens are ALL absent from
                    # the INE name/surname gazetteer is almost always an NER false
                    # positive on capitalised non-name phrases ("Hormigón
                    # Señalización", "Maderas Señalización", "Plan de Gestión de
                    # Residuos").  Real Spanish names carry at least one known
                    # given name or surname.  (Full gazetteer-gating, pending a
                    # corpus re-evaluation, would also tune low-confidence rescue.)
                    if settings.gazetteer_person and not any(
                        gazetteer.is_person_token(t) for t in _name_tokens(value)
                    ):
                        continue

                # In BODY zones with dense legal prose, low-confidence and
                # single-word NER detections are rarely genuine names.  Non-PERSON
                # types keep the 0.75 threshold + the ≥2-word rule.  PERSON spans
                # are reinforced with the INE gazetteer: a span below 0.75 or with
                # a single token is kept only when matched against known Spanish
                # given names / surnames (recovers low-confidence true positives
                # without lowering the bar for unmatched spans).
                if is_dense_body and emit_type in NER_ALLOWED_TYPES:
                    if emit_type == "PERSON" and settings.gazetteer_person:
                        tokens = _name_tokens(value)
                        name_hits = sum(
                            1 for t in tokens if gazetteer.is_person_token(t)
                        )
                        gaz_ok = name_hits >= (2 if len(tokens) >= 2 else 1)
                        confident = result.score >= 0.75 and len(value.split()) >= 2
                        if not (confident or gaz_ok):
                            continue
                    else:
                        if result.score < 0.75 or len(value.split()) < 2:
                            continue

                # PERSON spans that are actually a municipality/province name
                # (INE) are toponym false positives — drop them, unless a token is
                # a known given name (a person genuinely named like a place).
                if (
                    settings.gazetteer_person
                    and emit_type == "PERSON"
                    and PiiAnalyzer._looks_like_toponym(value)
                ):
                    continue

                # Institutional names are context entities (employers, issuers),
                # not personal data under RGPD Art. 4.  Detected when NER
                # misclassifies an organisation as PERSON or LOCATION.
                # Heuristic: roots like "universitat", "ajuntament", "institut".
                # LEARNABLE: replace with a named-entity disambiguation model
                # that distinguishes "person mentions" from "org mentions".
                # (Para ORGANIZATION el veto ya se aplico arriba, con el criterio
                # estricto de institucion publica.)
                if emit_type != "ORGANIZATION" and _INSTITUTION_NAME_RE.search(value):
                    continue

                entities.append(
                    PiiEntity(
                        entity_type=emit_type,
                        start=start,
                        end=end,
                        score=float(result.score),
                        source="presidio",
                    )
                )

        return entities

    # Colon suffix shared by all labeled-field patterns; used to generate the
    # "next-line value" variant automatically without duplicating every regex.
    _COLON_SUFFIX = r":[^\S\r\n]*(?P<value>"

    # Same suffix with an optional newline: covers "Label:\nValue" formats
    # common in administrative certificates (e.g. "Domicilio de empadronamiento:\n
    # Carrer dels Àngels, 25, ...").
    _COLON_NL_SUFFIX = r":[^\S\r\n]*(?:\r?\n[^\S\r\n]*)?(?P<value>"

    @staticmethod
    def _detect_labeled_fields(text: str, mode: RedactionMode) -> list[PiiEntity]:
        entities: list[PiiEntity] = []
        seen_spans: set[tuple[int, int]] = set()

        for entity_type, pattern in LABELED_FIELD_PATTERNS:
            # Run both inline ("Label: Value") and next-line ("Label:\nValue").
            patterns_to_try: list[str] = [pattern]
            if PiiAnalyzer._COLON_SUFFIX in pattern:
                patterns_to_try.append(
                    pattern.replace(PiiAnalyzer._COLON_SUFFIX, PiiAnalyzer._COLON_NL_SUFFIX, 1)
                )

            for p_idx, p in enumerate(patterns_to_try):
                is_next_line = p_idx > 0
                for match in re.finditer(p, text):
                    value = match.group("value")

                    if not value.strip():
                        continue

                    span = (match.start("value"), match.end("value"))
                    if span in seen_spans:
                        continue

                    # Next-line variants can incorrectly capture the label of the
                    # following field when the current field's value is empty or
                    # has been redacted (e.g. "Nombre:\nDNI: 12345678Z").
                    if is_next_line and (
                        PiiAnalyzer._starts_with_known_field_label(value)
                        or PiiAnalyzer._is_field_label_only(value)
                    ):
                        continue

                    # Un numero de expediente o de registro lleva cifras.  Con la
                    # etiqueta vacia (el valor ya tachado), la linea siguiente es
                    # otra cosa: una frase, no un numero.
                    if entity_type in ("CASE_NUMBER", "REGISTRY_NUMBER") and not any(
                            c.isdigit() for c in value):
                        continue

                    # Re-type PERSON labeled_field values that are actually
                    # document numbers (e.g. "representante:05078944S").
                    # Without this, PERSON (priority 5) would suppress ES_DNI
                    # (priority 2) in _merge_overlaps.
                    emit_type = entity_type
                    if entity_type == "PERSON":
                        v = value.strip()
                        if _DNI_FULL_RE.fullmatch(v):
                            emit_type = "ES_DNI"
                        elif _NIE_FULL_RE.fullmatch(v):
                            emit_type = "ES_NIE"

                    if emit_type == "PERSON":
                        corte = _FIN_DE_NOMBRE.search(value)
                        if corte:
                            trimmed = value[:corte.start()].rstrip()
                            if not trimmed:
                                continue
                            value = trimmed
                            span = (span[0], span[0] + len(trimmed))

                    # Trim compact identifiers at the first comma/semicolon: their
                    # formats never contain one, so anything after it is run-on
                    # prose absorbed when reflow merged a wrapped line.
                    if emit_type in _COMPACT_ID_TYPES:
                        cut = len(value)
                        for sep in (",", ";"):
                            i = value.find(sep)
                            if i != -1:
                                cut = min(cut, i)
                        trimmed = value[:cut].rstrip()
                        if cut < len(value):
                            if not trimmed:
                                continue
                            value = trimmed
                            span = (span[0], span[0] + len(trimmed))

                    # PHONE values must contain at least 7 digits — prevents
                    # capturing label suffixes like "de contacto:" when the
                    # no-colon PHONE pattern fires on "Teléfono de contacto:\n".
                    if emit_type == "PHONE_NUMBER" and sum(c.isdigit() for c in value) < 7:
                        continue

                    # Account-like labeled values ("Cuenta del beneficiario:")
                    # must carry ≥8 digits — keeps prose values out.
                    if emit_type == "IBAN_CODE" and sum(c.isdigit() for c in value) < 8:
                        continue

                    seen_spans.add(span)
                    entities.append(
                        PiiEntity(
                            entity_type=emit_type,
                            start=span[0],
                            end=span[1],
                            score=0.97,
                            source="labeled_field",
                        )
                    )

        return entities

    @staticmethod
    def _detect_no_colon_labeled_fields(text: str, mode: RedactionMode) -> list[PiiEntity]:
        entities: list[PiiEntity] = []

        for entity_type, pattern in NO_COLON_FIELD_PATTERNS:
            for match in re.finditer(pattern, text):
                value = match.group("value")
                full_line = match.group(0)

                if PiiAnalyzer._is_field_label_only(full_line):
                    continue

                if not value.strip():
                    continue

                if PiiAnalyzer._looks_like_false_positive(entity_type, value):
                    continue

                # En el texto del OCR las etiquetas pueden ir seguidas y los
                # valores despues: la linea que sigue a "COGNOMS / APELLIDOS" es
                # entonces otra etiqueta ("D. NAIXEMENT / F. NACIMIENTO"), no un
                # nombre.  Formulario real: se tachaban lineas de etiqueta enteras.
                if _parece_etiqueta(value):
                    continue

                # Un nombre lleva al menos un nombre o un apellido del padron.  Sin
                # esto, el epigrafe "Persona" de un formulario pasaria por
                # etiqueta y lo que le sigue por un nombre.
                if entity_type == "PERSON" and not any(
                    gazetteer.is_person_token(gazetteer.normalize(t)) for t in _name_tokens(value)
                ):
                    if DESCARTES_PADRON is not None:
                        DESCARTES_PADRON.append(value.strip())
                    continue

                if entity_type == "PHONE_NUMBER" and sum(c.isdigit() for c in value) < 7:
                    continue

                # Un DNI/NIE sin apenas dígitos es la cola de otra etiqueta
                # ("NIF DEL TUTOR" → valor "DEL TUTOR"), no un documento.
                if entity_type in ("ES_DNI", "ES_NIE") and sum(c.isdigit() for c in value) < 7:
                    continue

                entities.append(
                    PiiEntity(
                        entity_type=entity_type,
                        start=match.start("value"),
                        end=match.end("value"),
                        score=0.94,
                        source="no_colon_labeled_field",
                    )
                )

        return entities

    # Palabra capitalizada candidata a formar parte de un nombre propio.
    _CAP_WORD_RE = re.compile(r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’\-]+")
    # Partículas (minúscula) admitidas dentro de un nombre compuesto.
    _NAME_PARTICLES = {"de", "del", "la", "las", "los", "y", "i"}
    # Palabras que nunca inician un nombre: tipos de vía y ruido frecuente de
    # documentos administrativos (evita "Plaza de la Paz" → PERSON).
    # En MAYÚSCULAS: se compara contra gazetteer.normalize(), que normaliza así.
    _NAME_START_BLOCKLIST = {
        "CALLE", "PLAZA", "PZA", "AVENIDA", "AVDA", "PASEO", "CAMINO", "RONDA",
        "TRAVESIA", "TRAVESSERA", "CARRER", "AVINGUDA", "PLACA", "CTRA",
        "CARRETERA", "VIA", "URBANIZACION", "POLIGONO", "PARTIDA",
        # Hagiotopónimos: "San Juan de Alicante" no es una persona.
        "SAN", "SANTA", "SANT", "SANTO",
    }

    # Etiquetas de firma: nunca pertenecen a un nombre y cortan la secuencia
    # (misma protección que _SIG_WORD_GUARD, para bloques "Fdo.: X  Fdo.: Y").
    _NAME_TOKEN_STOP = {"FDO", "FIRMA", "FIRMADO", "FIRMAT", "SIGNAT", "SIGNATURA",
                        # Rotulos de la casilla del nombre: en el texto del OCR llegan
                        # pegados al valor ("NOM / NOMBRE PEDRO") y la barra se los
                        # llevaba.  Cortan la secuencia; el nombre empieza detras.
                        "NOMBRE", "NOM", "APELLIDOS", "COGNOMS"}

    # Artículo/preposición inmediatamente antes del candidato → sintagma
    # organizativo o de lugar ("al Campus Nord", "el Área de Personal", "en
    # Cartagena Sur"), no una mención de persona (esas siguen a "y", "por",
    # "comparece", "D." o puntuación).
    _NP_ARTICLE_BEFORE = {
        "el", "la", "los", "las", "al", "del", "en", "als", "dels", "pel",
        "un", "una", "lo",
    }

    # Apellidos/nombres INE que además son sustantivos comunes del castellano
    # ("Campo Valor" en una cabecera de tabla no es una persona).  Cuentan como
    # aval débil: un candidato necesita al menos un token INE fuera de esta
    # lista ("Clara Blanco López" pasa por López; "Campo Valor" no pasa).
    _COMMON_WORD_NAMES = {
        "CAMPO", "VALOR", "PAZ", "PLAZA", "CALLE", "MAR", "SOL", "LUNA",
        "FLOR", "ROSA", "CLARA", "BLANCO", "MORENO", "RUBIO", "PRADO", "VEGA",
        "RIO", "RIOS", "CRUZ", "IGLESIA", "TORRE", "CASTILLO", "MONTE",
        "PUENTE", "CAMINO", "FUENTE", "CUESTA", "FRANCO", "BRAVO", "PARDO",
        "REAL", "JUSTO", "DOMINGO", "REYES", "SANTOS", "MARCO", "VICTORIA",
        "COSTA", "SERRA", "MOTA", "SALAS", "MERCADO", "CONSEJO", "CORTES",
        # Vocabulario administrativo/organizativo que el INE lista como nombre
        # o apellido ("Campus", "Parte", "Área", "Centro", "Alcalde"…).
        "CAMPUS", "NORD", "SUR", "ESTE", "OESTE", "UNA", "UNO", "PARTE",
        "AREA", "PERSONAL", "VALLE", "VERDE", "SALUD", "CENTRO", "CENTRE",
        "ALCALDE", "ALCALDESA", "TEMPORAL", "COMPTE", "CONCEPTO", "CUENTA",
        "MAGNIFICO", "BENESTAR", "SOCIAL", "FAMILIA", "GOBIERNO", "GOVERN",
        "AJUNTAMENT", "AYUNTAMIENTO", "UNIVERSIDAD", "UNIVERSITAT",
        "GENERALITAT", "CATALA", "LABORAL", "EN", "GRAN", "NOU", "SEU",
        "CARTAGENA", "VALENCIA", "MADRID", "BARCELONA",
        # Cargos: "Primer Teniente de Alcalde" no es una persona.
        "TENIENTE", "TINENT", "CONCEJAL", "CONCEJALA", "REGIDOR", "REGIDORA",
        "SECRETARIO", "SECRETARIA", "SECRETARI", "INTERVENTOR", "INTERVENTORA",
        "TESORERO", "TESORERA", "PRESIDENTE", "PRESIDENTA", "VICEPRESIDENTE",
        "VICEPRESIDENTA", "ALCALDIA", "GENERAL", "ACCIDENTAL", "PRIMER", "PRIMERO",
        "SEGUNDO", "SEGON", "TERCER", "TERCERO", "DIPUTADO", "DIPUTADA", "CONSELLER",
        "CONSELLERA", "DIRECTOR", "DIRECTORA", "JEFE", "JEFA", "CAP",
    }

    # Organismos: cortan un nombre y no lo empiezan, y la palabra que les sigue
    # ("Ayuntamiento de Albaida", "Ajunt. d'Alzira") es el municipio, no un
    # apellido.  En el pie de un PDF la zona llega en una sola linea:
    # "…Marta Gisbert Ferrando Ayuntamiento de Albaida Ayuntamiento de Albaida".
    _ORGANISMOS = frozenset({
        "AYUNTAMIENTO", "AJUNTAMENT", "AYTO", "AJUNT", "DIPUTACION", "DIPUTACIO",
        "CONSELLERIA", "CONSEJERIA", "GENERALITAT", "MINISTERIO", "UNIVERSIDAD",
        "UNIVERSITAT", "JUZGADO", "JUTJAT", "MANCOMUNIDAD", "MANCOMUNITAT",
        "CABILDO", "DELEGACION", "SUBDELEGACION",
    })
    # Cargos: igual que un organismo, cortan el nombre y no lo empiezan
    # ("Fdo.: Juan Pérez García Alcalde del Ajuntament de Sueca").
    _CARGOS = frozenset({
        "ALCALDE", "ALCALDESA", "TENIENTE", "TINENT", "CONCEJAL", "CONCEJALA",
        "REGIDOR", "REGIDORA", "SECRETARIO", "SECRETARIA", "SECRETARI",
        "INTERVENTOR", "INTERVENTORA", "TESORERO", "TESORERA", "PRESIDENTE",
        "PRESIDENTA", "VICEPRESIDENTE", "VICEPRESIDENTA", "DIPUTADO", "DIPUTADA",
        "CONSELLER", "CONSELLERA", "DIRECTOR", "DIRECTORA", "JEFE", "JEFA",
    })
    _TRAS_ORGANISMO_RE = re.compile(
        r"(?:\.?[^\S\r\n]*(?:de|del|dels|d['’])(?:[^\S\r\n]+(?:la|las|los|les|el)\b)?|\.)[^\S\r\n]*",
        re.IGNORECASE)

    @staticmethod
    def _detect_gazetteer_person_names(text: str) -> list[PiiEntity]:
        """Nombres propios en texto corrido avalados por el gazetteer INE.

        Generador de candidatos independiente del NER (el NER pierde muchos
        nombres en prosa administrativa): secuencias de 2–4 palabras
        capitalizadas — con partículas de/del/la/… intercaladas — donde ≥2
        tokens están en el INE y al menos uno es apellido, y el conjunto no es
        un topónimo.  Los extremos se recortan hasta tokens con aval INE para
        no absorber palabras de contexto ("Madrid Juan Pérez…").
        """
        from app.services.pii import gazetteer

        entities: list[PiiEntity] = []
        # Las particulas en mayusculas ("MARÍA DE LOS ÁNGELES") son particulas, no
        # palabras del nombre: contadas como palabras, el nombre pasaba de cuatro.
        matches = [m for m in PiiAnalyzer._CAP_WORD_RE.finditer(text)
                   if m.group().lower() not in PiiAnalyzer._NAME_PARTICLES]
        i = 0
        tras_rotulo = False
        while i < len(matches):
            # Una palabra de corte tampoco empieza un nombre ("NOMBRE PEDRO").
            # Si es el rotulo del nombre, lo que sigue puede ser un nombre de
            # pila solo, de una palabra.
            if gazetteer.normalize(matches[i].group()) in PiiAnalyzer._NAME_TOKEN_STOP:
                tras_rotulo = gazetteer.normalize(matches[i].group()) in ("NOMBRE", "NOM")
                i += 1
                continue
            # Un saludo tampoco ("Hola Nuria", "Hola CAU"): HOLA esta en el padron.
            if gazetteer.normalize(matches[i].group()) in credenciales.CORTESIA:
                i += 1
                continue
            # Ni un organismo o un cargo, ni el municipio que sigue al organismo.
            if gazetteer.normalize(matches[i].group()) in PiiAnalyzer._ORGANISMOS | PiiAnalyzer._CARGOS:
                i += 1
                continue
            if i and gazetteer.normalize(matches[i - 1].group()) in PiiAnalyzer._ORGANISMOS \
                    and PiiAnalyzer._TRAS_ORGANISMO_RE.fullmatch(text[matches[i - 1].end():matches[i].start()]):
                i += 1
                continue
            # Una palabra con cifras ("Y2654193F", "ES08") no es de un nombre:
            # en una fila de tabla sigue al nombre el NIE y la cuenta.
            if any(c.isdigit() for c in matches[i].group()):
                i += 1
                continue
            # Construir la secuencia contigua de palabras capitalizadas.
            run = [matches[i]]
            j = i + 1
            while j < len(matches) and len(run) < 12:
                if gazetteer.normalize(matches[j].group()) in PiiAnalyzer._NAME_TOKEN_STOP:
                    break
                if gazetteer.normalize(matches[j].group()) in credenciales.CORTESIA:
                    break
                if gazetteer.normalize(matches[j].group()) in PiiAnalyzer._ORGANISMOS | PiiAnalyzer._CARGOS:
                    break
                if any(c.isdigit() for c in matches[j].group()):
                    break
                between = text[run[-1].end():matches[j].start()]
                stripped = between.strip()
                joined = stripped.split()
                # Un tabulador separa celdas de una tabla: "Qué⇥Para qué" son
                # dos celdas, no un nombre.
                if "\n" in between or "\r" in between or "\t" in between:
                    break
                if joined and not all(
                    w.lower() in PiiAnalyzer._NAME_PARTICLES for w in joined
                ):
                    break
                if not joined and between != " " and between != "":
                    if len(between) > 3:
                        break
                run.append(matches[j])
                j += 1
            # Una secuencia larga solo vale entera si, sin la cabecera que no es
            # del padron, se queda en un nombre ("ALTA USUARIO FERNANDO SAN
            # ESTEBAN REMON"): antes se cortaba a las seis palabras y el ultimo
            # apellido quedaba fuera.  Si no, como siempre: las seis primeras.
            if len(run) > 6:
                cabeza = next((k for k, m in enumerate(run)
                               if gazetteer.is_person_token(gazetteer.normalize(m.group()))), len(run))
                if len(run) - cabeza > 4:
                    run = run[:6]
                    j = i + 6

            if len(run) == 1 and tras_rotulo:
                # "NOM / NOMBRE PEDRO": un nombre de pila del padron, en la
                # misma linea que su rotulo.
                unica = gazetteer.normalize(run[0].group())
                linea_del_rotulo = "\n" not in text[matches[i - 1].end():run[0].start()]
                if linea_del_rotulo and gazetteer.is_person_token(unica):
                    entities.append(PiiEntity(
                        entity_type="PERSON", start=run[0].start(), end=run[0].end(),
                        score=0.85, source="gazetteer_person",
                    ))
            tras_rotulo = False

            if len(run) >= 2:
                norm = [gazetteer.normalize(m.group()) for m in run]
                # Recortar solo la CABECERA sin aval INE ("Madrid Juan Pérez"):
                # los tokens capitalizados que siguen a un nombre son más
                # apellidos (incluidos los raros que faltan en el INE, como en
                # "Lucia Martin Pruebas") y recortarlos dejaría PII visible.
                lo, hi = 0, len(run)
                while lo < hi and not gazetteer.is_person_token(norm[lo]):
                    lo += 1
                sub, subn = run[lo:hi], norm[lo:hi]
                if 2 <= len(sub) <= 4:
                    ine_hits = sum(1 for t in subn if gazetteer.is_person_token(t))
                    has_surname = any(t in gazetteer.surnames() for t in subn)
                    # Hace falta una palabra del padron que no sea comun: "Qué
                    # Para", "Ante Todo" o "Fins Ara" son todas del padron y
                    # todas comunes.  Con un tratamiento delante ("Sr. D. Mas
                    # Ferrer", "Dña. Mas Sola") basta, como antes, con una que
                    # no sea vocabulario administrativo: en Valencia Mas, Sola
                    # o Ferrer son apellidos corrientes.
                    tras_tratamiento = bool(_TRATAMIENTO_DELANTE_RE.search(text[:sub[0].start()]))
                    strong_hit = any(
                        gazetteer.is_person_token(t)
                        and t not in PiiAnalyzer._COMMON_WORD_NAMES
                        and (tras_tratamiento or t not in _palabras_comunes())
                        for t in subn
                    )
                    span_text = text[sub[0].start():sub[-1].end()]
                    # Palabra minúscula inmediatamente anterior al candidato.
                    prefix = text[:sub[0].start()].rstrip()
                    prev_word = prefix.rsplit(None, 1)[-1].lower() if prefix else ""
                    fin = sub[-1].end()
                    if span_text.upper() == span_text:
                        # En mayusculas no hay inicial que delate un nombre:
                        # "AYUDA AL ALQUILER" tiene un apellido (AYUDA) y un
                        # nombre (AL).  Hace falta un nombre de pila de 3 letras
                        # o mas, o el nombre tras una coma ("NAVARRO GIL, TERESA").
                        # El nombre tras la coma va con los apellidos aunque uno
                        # de ellos sea tambien nombre de pila ("LEÓN MANZANO,
                        # PABLO", "GÓMEZ ARNAU, LUIS").
                        pila = any(len(t) >= 3 and t in gazetteer.given_names()
                                   and t not in PiiAnalyzer._COMMON_WORD_NAMES for t in subn)
                        detras = re.match(r",[^\S\r\n]*([A-ZÁÉÍÓÚÑÜÀÈÒÏÇ]{3,})\b", text[fin:])
                        if detras and gazetteer.normalize(detras.group(1)) in gazetteer.given_names():
                            fin += detras.end()
                        elif not pila:
                            strong_hit = False
                    if (
                        ine_hits >= 2
                        and has_surname
                        and strong_hit
                        and prev_word not in PiiAnalyzer._NP_ARTICLE_BEFORE
                        and subn[0] not in PiiAnalyzer._NAME_START_BLOCKLIST
                        # Una línea de presupuesto ("Ud Par de manguitos…")
                        # empieza por unidad de medida, no por un nombre.
                        and not any(t in _MEASURE_UNITS for t in subn)
                        and not gazetteer.is_toponym(span_text)
                    ):
                        # "Mª Desamparados": la abreviatura no esta en el padron.
                        inicio = sub[0].start()
                        abreviatura = _ABREVIATURA_DE_PILA_RE.search(text[:inicio])
                        if abreviatura:
                            inicio = abreviatura.start()
                        entities.append(PiiEntity(
                            entity_type="PERSON",
                            start=inicio,
                            end=fin,
                            score=0.85,
                            source="gazetteer_person",
                        ))
            i = j

        return entities

    _FILENAME_RE = re.compile(
        r"\b[\w][\w\-]{2,60}\.(?:pdf|docx?|odt|rtf|xlsx?|jpe?g|png|tiff?)\b",
        re.IGNORECASE,
    )

    @staticmethod
    def _detect_person_filenames(text: str) -> list[PiiEntity]:
        """Nombres de fichero adjunto que contienen el nombre del interesado
        ("TFM_Nombre_Apellido.pdf"): fuga habitual en formularios con anexos.

        Precisión: exige a la vez un nombre de pila y un apellido del INE entre
        las partes del fichero — "Informe_2024.pdf" o "Memoria_Valencia.pdf"
        no disparan.
        """
        from app.services.pii import gazetteer

        entities: list[PiiEntity] = []
        for match in PiiAnalyzer._FILENAME_RE.finditer(text):
            stem = match.group().rsplit(".", 1)[0]
            parts = [gazetteer.normalize(p) for p in re.split(r"[_\-]+", stem) if p]
            has_given = any(p in gazetteer.given_names() for p in parts)
            has_surname = any(p in gazetteer.surnames() for p in parts)
            if has_given and has_surname:
                entities.append(PiiEntity(
                    entity_type="PERSON",
                    start=match.start(),
                    end=match.end(),
                    score=0.9,
                    source="person_filename",
                ))
        return entities

    @staticmethod
    def _detect_role_table_rows(text: str) -> list[PiiEntity]:
        entities: list[PiiEntity] = []

        for match in re.finditer(ROLE_TABLE_ROW_PATTERN, text):
            value = match.group("value")

            if not value.strip():
                continue
            # Tras el cargo tiene que ir un nombre: "Técnico Informático" en una
            # firma es el cargo entero, no una fila de una tabla de cargos.
            tokens = [gazetteer.normalize(p) for p in _PALABRA_DE_NOMBRE_RE.findall(value)]
            if not (any(t in gazetteer.given_names() for t in tokens)
                    or sum(1 for t in tokens if gazetteer.is_person_token(t)) >= 2):
                continue

            entities.append(
                PiiEntity(
                    entity_type="ROLE_TABLE_ROW",
                    start=match.start("value"),
                    end=match.end("value"),
                    score=0.92,
                    source="role_table_row",
                )
            )

        return entities

    @staticmethod
    def _detect_case_table_rows(text: str) -> list[PiiEntity]:
        entities: list[PiiEntity] = []

        for match in re.finditer(CASE_TABLE_ROW_PATTERN, text):
            value = match.group("value")

            if not value.strip():
                continue

            entities.append(
                PiiEntity(
                    entity_type="CASE_TABLE_ROW",
                    start=match.start("value"),
                    end=match.end("value"),
                    score=0.93,
                    source="case_table_row",
                )
            )

        return entities

    @staticmethod
    def _detect_direct_regex(text: str, mode: RedactionMode) -> list[PiiEntity]:
        entities: list[PiiEntity] = []

        for entity_type, pattern, score in DIRECT_REGEX_PATTERNS:
            for match in re.finditer(pattern, text, flags=re.IGNORECASE):
                full_match = match.group(0)

                # Named group "value" allows context-aware patterns to include a
                # non-PII prefix (e.g. "nacido el") while only capturing the PII
                # portion as the entity span.
                try:
                    value = match.group("value")
                    start = match.start("value")
                    end = match.end("value")
                except IndexError:
                    value = full_match
                    start = match.start()
                    end = match.end()

                # Allow phone, IBAN, DOB, address, and person to span OCR line breaks.
                if ("\n" in full_match or "\r" in full_match) and entity_type not in {
                    "PHONE_NUMBER",
                    "IBAN_CODE",
                    "DATE_OF_BIRTH",
                    "ADDRESS",
                    "PERSON",
                }:
                    continue

                # PASSPORT patterns use re.IGNORECASE so that letter separators
                # match both cases — but this causes legal citations such as
                # "art 3.1.c ET y 1255 CC" to false-match (IGNORECASE makes "i"
                # satisfy the [A-Z]? letter slot + space satisfies [- \t]?).
                # Guard: a real passport/document number has no lowercase letters.
                if entity_type == "PASSPORT" and value != value.upper():
                    continue
                # "DNI 48392017", "ERROR 12345678", "CPV 45233142", "SEGRA 123456": una
                # palabra o unas siglas y un numero, no la serie de un pasaporte
                # (dos o tres letras).
                delante = re.match(r"([A-Z]+)[ \t]", value)
                if entity_type == "PASSPORT" and delante and (
                        len(delante.group(1)) >= 4 or delante.group(1) in _NO_SON_SERIE_DE_PASAPORTE):
                    continue
                # La letra del DNI separada de las cifras ("12345678 Y"): solo si cuadra.
                if (entity_type == "ES_DNI" and re.search(r"\d[ \t\-][A-Z]$", value)
                        and not is_valid_dni(value)):
                    continue
                if entity_type == "PASSPORT" and (
                        sum(c.isalpha() for c in value) >= 6
                        or (_PASAPORTE_EN_CORCHETES_RE.search(text[max(0, start - 3):start])
                            and text[end:end + 1] == "]")):
                    continue

                if PiiAnalyzer._looks_like_false_positive(entity_type, value):
                    continue
                # "la opción 1.2.34.5", "el código de operación 1.20.200.4": un
                # codigo de menu, no una IP (tickets de soporte, 28-12-2026).
                if entity_type == "IP_ADDRESS" and _CODIGO_DE_OPCION_RE.search(
                        text[max(0, start - 30):start]):
                    continue

                entities.append(
                    PiiEntity(
                        entity_type=entity_type,
                        start=start,
                        end=end,
                        score=score,
                        source="deterministic_regex",
                    )
                )

        # Administrative case-file number ("Expedient/Expediente: E-03001-2022-
        # 000074-00").  The leading single letter means the general CASE_NUMBER
        # patterns never match it.
        for match in re.finditer(_CASE_FILE_NUMBER_RE, text):
            entities.append(
                PiiEntity(
                    entity_type="CASE_NUMBER",
                    start=match.start("value"),
                    end=match.end("value"),
                    score=0.85,
                    source="deterministic_regex",
                )
            )
        for match in _EXPEDIENTE_EN_PROSA_RE.finditer(text):
            valor = match.group("value")
            if len(valor) >= 5 and sum(c.isdigit() for c in valor) >= 4:
                entities.append(PiiEntity("CASE_NUMBER", match.start("value"), match.end("value"), 0.85,
                                          source="deterministic_regex"))

        return entities

    @staticmethod
    def _looks_like_false_positive(entity_type: str, value: str) -> bool:
        normalized = PiiAnalyzer._normalize_false_positive_text(value)

        if normalized in PiiAnalyzer._false_positive_catalog():
            return True

        if entity_type in {"PERSON", "LOCATION", "ORGANIZATION"}:
            if len(normalized) <= 3:
                return True

            if normalized in PiiAnalyzer._false_positive_catalog():
                return True

            if normalized.isdigit():
                return True

            label_fragments = {
                "COMPLETO",
                "NACIMIENTO",
                "PASAPORTE",
                "MOVIL",
                "PERSONAL",
                "POSTAL",
                "TARJETA",
                "PRUEBA",
                "INTERNO",
                "CONEXION",
                "FICTICIO",
                "DNI NIF",
                "DIRECCION POSTAL",
                "ASUNTO",
            }

            if normalized in label_fragments:
                return True

        return False

    @staticmethod
    def _is_section_header(value: str) -> bool:
        """True when *value* looks like an all-caps structural section heading.

        Heuristic: short spans that are fully uppercase (REUNITS, EXPOSEN,
        CLÀUSULES, DOGV, SIGN …) are document headings, never PII.
        Generalizable across all document types that use all-caps headings.
        LEARNABLE: max_words threshold (currently 4) could be calibrated per
        document type once a labelled corpus is available.
        """
        stripped = value.strip()
        if not stripped:
            return False
        words = stripped.split()
        if len(words) > 4:
            return False
        return stripped == stripped.upper() and any(c.isalpha() for c in stripped)

    @staticmethod
    def _merge_overlaps(entities: list[PiiEntity]) -> list[PiiEntity]:
        if not entities:
            return []

        ordered = sorted(
            entities,
            key=lambda e: (e.start, e.end),
        )

        merged: list[PiiEntity] = []

        for entity in ordered:
            if not merged:
                merged.append(entity)
                continue

            previous = merged[-1]
            overlaps = entity.start < previous.end

            if not overlaps:
                merged.append(entity)
                continue

            previous_priority = SOURCE_PRIORITY.get(previous.source, 0)
            current_priority = SOURCE_PRIORITY.get(entity.source, 0)

            previous_len = previous.end - previous.start
            current_len = entity.end - entity.start

            should_replace = (
                current_priority > previous_priority
                or (
                    current_priority == previous_priority
                    and current_len > previous_len
                )
                or (
                    current_priority == previous_priority
                    and current_len == previous_len
                    and entity.score > previous.score
                )
            )

            if should_replace:
                merged[-1] = entity

        return merged

    @staticmethod
    def _line_for_span(text: str, start: int, end: int) -> str:
        line_start = text.rfind("\n", 0, start)

        if line_start == -1:
            line_start = 0
        else:
            line_start += 1

        line_end = text.find("\n", end)

        if line_end == -1:
            line_end = len(text)

        return text[line_start:line_end]

    @staticmethod
    def _normalize_false_positive_text(value: str) -> str:
        replacements = {
            "Á": "A",
            "É": "E",
            "Í": "I",
            "Ó": "O",
            "Ú": "U",
            "Ü": "U",
            "Ñ": "N",
        }

        normalized = value.strip().upper().strip(":. ")

        for source, target in replacements.items():
            normalized = normalized.replace(source, target)

        normalized = normalized.replace("/", " ")
        normalized = normalized.replace("-", " ")
        normalized = normalized.replace("_", " ")
        normalized = " ".join(normalized.split())

        return normalized

    @staticmethod
    @functools.cache
    def _false_positive_catalog() -> frozenset[str]:
        # Los catalogos son constantes: se normalizan una vez (se consultaba
        # normalizandolos enteros en cada candidato).
        values = (
            FIELD_LABEL_FALSE_POSITIVES
            | LABEL_SUFFIX_FALSE_VALUES
            | GENERIC_FALSE_POSITIVES
        )

        return frozenset(
            PiiAnalyzer._normalize_false_positive_text(item)
            for item in values
        )

    @staticmethod
    @functools.cache
    def _field_label_catalog() -> frozenset[str]:
        return frozenset(
            PiiAnalyzer._normalize_false_positive_text(item)
            for item in FIELD_LABEL_FALSE_POSITIVES
        )

    @staticmethod
    def _is_field_label_only(value: str) -> bool:
        lines = [
            line.strip()
            for line in value.splitlines()
            if line.strip()
        ]

        if not lines:
            return False

        catalog = PiiAnalyzer._false_positive_catalog()

        normalized_lines = [
            PiiAnalyzer._normalize_false_positive_text(line)
            for line in lines
        ]

        return all(line in catalog for line in normalized_lines)

    @staticmethod
    def _starts_with_known_field_label(value: str) -> bool:
        normalized = PiiAnalyzer._normalize_false_positive_text(value)

        if not normalized:
            return False

        labels = sorted(
            PiiAnalyzer._field_label_catalog(),
            key=len,
            reverse=True,
        )

        small_header_labels = {"DE", "PARA", "CC", "CCO"}

        for label in labels:
            if normalized == label:
                return True

            if label in small_header_labels:
                continue

            if normalized.startswith(label + " "):
                return True

        return False

    @staticmethod
    def _starts_with_email_header_label(value: str) -> bool:
        return bool(
            re.match(
                r"(?i)^\s*(de|para|cc|cco|asunto)\s*:",
                value.strip(),
            )
        )

    @staticmethod
    def _trim_greeting_prefix(
        text: str,
        start: int,
        end: int,
    ) -> tuple[int, int]:
        value = text[start:end]

        match = re.match(
            r"(?i)^\s*(hola|estimado|estimada|estimados|estimadas|buenos\s+d[ií]as|buenas\s+tardes|buenas\s+noches)[,\s]+",
            value,
        )

        if not match:
            return start, end

        return start + match.end(), end
    
    @staticmethod
    def _split_span_by_lines(
        text: str,
        start: int,
        end: int,
    ) -> list[tuple[int, int]]:
        value = text[start:end]

        parts: list[tuple[int, int]] = []
        cursor = start

        for raw_line in value.splitlines(keepends=True):
            line_start = cursor
            line_end = cursor + len(raw_line)
            cursor = line_end

            clean_line = raw_line.rstrip("\r\n")

            leading_spaces = len(clean_line) - len(clean_line.lstrip(" \t,;:"))
            trailing_end = len(clean_line.rstrip(" \t,;:."))

            part_start = line_start + leading_spaces
            part_end = line_start + trailing_end

            if part_start < part_end:
                parts.append((part_start, part_end))

        return parts

    # Spanish postal-code pattern (01000–52999) used to extract CP entities
    @staticmethod
    def _confirm_municipality(muni_text: str, province: str) -> int | None:
        """End offset (within *muni_text*) of the longest leading municipality
        whose INE province code equals *province*; None if none matches.
        """
        toks = list(_MUNI_TOKEN_RE.finditer(muni_text))
        for k in range(min(len(toks), 5), 0, -1):
            phrase = muni_text[toks[0].start():toks[k - 1].end()]
            codes = gazetteer.municipality_province_codes(gazetteer.normalize(phrase))
            if province in codes:
                return toks[k - 1].end()
        return None

    # Formas societarias espanolas.  La forma puede ir detras de la razon social
    # ("TODINA INVESTMENTS, S.L.") o delante ("U.T.E. Ronda Norte Fase II").
    _LEGAL_FORM_RE = re.compile(
        r"(?i)(?<![\w.])(?:"
        r"S\.\s?L\.\s?U\.|S\.\s?L\.\s?L\.|S\.\s?A\.\s?U\.|S\.\s?Coop\.|"
        r"S\.\s?L\.|S\.\s?A\.|C\.\s?B\.|U\.\s?T\.\s?E\.|A\.\s?I\.\s?E\.|"
        r"S\.\s?C\.|SLNE"
        r")(?![\w])"
    )
    # Token que puede formar parte de una razon social.
    _ORG_WORD_RE = re.compile(r"[A-ZÁÉÍÓÚÑÜÀÈÒÏÇ][\wÀ-ÿ'’&\-]*")
    _ORG_PARTICLES = {"de", "del", "la", "las", "los", "y", "i", "d'", "the", "en"}

    @staticmethod
    def _detect_private_companies(text: str) -> list[PiiEntity]:
        """Razon social de empresa privada por forma societaria (determinista).

        Detecta el sintagma unido a S.L./S.A./C.B./U.T.E./… y lo emite como
        ORGANIZATION, salvo que nombre a una institucion publica (que por
        requisito nunca se anonimiza).
        """
        entities: list[PiiEntity] = []

        for form in PiiAnalyzer._LEGAL_FORM_RE.finditer(text):
            f_start, f_end = form.start(), form.end()
            line_start = text.rfind("\n", 0, f_start) + 1
            line_end = text.find("\n", f_end)
            line_end = len(text) if line_end == -1 else line_end

            # Palabras capitalizadas contiguas ANTES de la forma societaria.
            before = text[line_start:f_start]
            words = list(PiiAnalyzer._ORG_WORD_RE.finditer(before))
            start = f_start
            kept = 0
            # `last_rel` marca donde empieza lo ya aceptado: el hueco relevante
            # es el que separa cada palabra de la anterior aceptada, no el que
            # llega hasta el final del fragmento.
            last_rel = len(before)
            for w in reversed(words):
                gap = before[w.end():last_rel].strip(" ,\t")
                if gap and not all(
                    g.lower() in PiiAnalyzer._ORG_PARTICLES for g in gap.split()
                ):
                    break
                last_rel = w.start()
                start = line_start + w.start()
                kept += 1
                if kept >= 6:
                    break

            end = f_end
            if kept == 0:
                # Forma societaria al principio ("U.T.E. Ronda Norte Fase II"):
                # se extiende hacia la derecha.
                after = text[f_end:line_end]
                taken = 0
                for w in PiiAnalyzer._ORG_WORD_RE.finditer(after):
                    gap = after[end - f_end:w.start()].strip(" ,\t")
                    if gap and not all(
                        g.lower() in PiiAnalyzer._ORG_PARTICLES for g in gap.split()
                    ):
                        break
                    end = f_end + w.end()
                    taken += 1
                    if taken >= 6:
                        break
                if taken == 0:
                    continue

            value = text[start:end].strip(" ,\t")
            if len(value) < 5:
                continue
            if _PUBLIC_INSTITUTION_RE.search(value) or _PUBLIC_UNIT_RE.match(value):
                continue

            entities.append(PiiEntity(
                entity_type="ORGANIZATION",
                start=start,
                end=start + len(value),
                score=0.92,
                source="company_suffix",
                text=value,
            ))

        return entities

    @staticmethod
    def _detect_money(text: str, context_text: str | None = None) -> list[PiiEntity]:
        """Importes economicos que son dato personal (ver gate arriba).

        Devuelve dos tipos: MONEY para los importes ligados a una persona o a
        una cuenta, y BUDGET_AMOUNT para los de un presupuesto de obra o una
        tabla de mediciones, con tipo propio para que se puedan desmarcar por
        separado.
        """
        entities: list[PiiEntity] = []

        # Las senales de contexto se evaluan sobre la pagina cuando se conoce:
        # una fila suelta no dice si pertenece a una nomina o a un presupuesto.
        scope = context_text if context_text is not None else text
        # (c) Veto: el documento habla de obra.
        zone_vetoed = bool(_BUDGET_VETO_RE.search(scope))
        # (b) Senal financiera.
        zone_financial = bool(_FINANCIAL_ZONE_RE.search(scope))

        # Offsets de inicio de cada linea, para acotar ventanas sin re-escanear.
        line_starts: list[int] = [0]
        for idx, ch in enumerate(text):
            if ch == "\n":
                line_starts.append(idx + 1)

        def _line_bounds(pos: int) -> tuple[int, int]:
            start = text.rfind("\n", 0, pos) + 1
            end = text.find("\n", pos)
            return start, (len(text) if end == -1 else end)

        for match in _MONEY_RE.finditer(text):
            value = match.group("value")
            start, end = match.start("value"), match.end("value")
            line_start, line_end = _line_bounds(start)
            line = text[line_start:line_end]

            # (c) Obra: NO es un importe personal, pero tampoco se tira.  Sale
            # como BUDGET_AMOUNT, su propio tipo, para que quien quiera
            # conservar los presupuestos lo desmarque en la interfaz.
            if zone_vetoed or _BUDGET_VETO_RE.search(line) or _BUDGET_LINE_RE.match(line):
                if _IPV4_LIKE_RE.fullmatch(value):
                    continue
                if text[end:end + 2].lstrip().startswith("%"):
                    continue
                if _COLEGIADO_NEAR_RE.search(text[max(0, start - 40):end]):
                    continue
                entities.append(PiiEntity(
                    entity_type="BUDGET_AMOUNT",
                    start=start,
                    end=end,
                    score=0.85,
                    source="money_budget",
                    text=value,
                ))
                continue

            # Una IPv4 tiene forma de miles con puntos ("90.241.195.223").  En
            # una pagina con senales financieras el gate la dejaba pasar.
            if _IPV4_LIKE_RE.fullmatch(value):
                continue

            # Un porcentaje no es un importe ("Cuota SS (6,35%)", "IRPF (15%)").
            if text[end:end + 2].lstrip().startswith("%"):
                continue

            # Numero de colegiado: tiene forma de importe y no se anonimiza.
            if _COLEGIADO_NEAR_RE.search(text[max(0, start - 40):end]):
                continue

            # (a) Etiqueta proxima: misma linea (antes o despues del valor) o
            # una ventana hacia atras que alcanza la linea anterior.
            window = text[max(0, start - _MONEY_LABEL_WINDOW):end]
            has_label = bool(
                _MONEY_LABEL_RE.search(line) or _MONEY_LABEL_RE.search(window)
            )

            if not has_label and not zone_financial:
                continue

            entities.append(PiiEntity(
                entity_type="MONEY",
                start=start,
                end=end,
                score=0.9,
                source="money_context",
                text=value,
            ))

        return entities

    @staticmethod
    def _detect_csv(text: str) -> list[PiiEntity]:
        """CSV (Código Seguro de Verificación): label + nearby value.

        Handles the value sitting on the same line ("C.S.V.: 1280…"), a line
        below the label (vertical footer layout), or — after OCR token
        reordering — a line *above* it.  Matching is bidirectional: a value is a
        long digit-rich alphanumeric run within ``_CSV_WINDOW`` characters of a
        CSV label, before or after it.
        """
        label_spans = [(m.start(), m.end()) for m in _CSV_LABEL_RE.finditer(text)]
        if not label_spans:
            return []
        entities: list[PiiEntity] = []
        seen: set[tuple[int, int]] = set()
        for vm in _CSV_VALUE_RE.finditer(text):
            vs, ve = vm.start(), vm.end()
            near = any(
                max(ls - ve, vs - le, 0) <= _CSV_WINDOW
                for ls, le in label_spans
            )
            if near:
                span = (vs, ve)
                if span not in seen:
                    seen.add(span)
                    entities.append(
                        PiiEntity("CSV", span[0], span[1], 0.9, source="deterministic_regex")
                    )
        return entities

    @classmethod
    def _con_etiqueta_en_la_pagina(cls, text: str, context_text: str | None) -> list[PiiEntity]:
        """CSV, numero de registro y lugar de nacimiento: dependen de una etiqueta
        que puede estar en otra zona (formulario real: en la cabecera cada linea
        es una zona).  Se buscan en la pagina y se devuelven los que caen dentro
        de `text`, en sus posiciones; si `text` aparece varias veces en la
        pagina, en cada una."""
        def detectar(t: str) -> list[PiiEntity]:
            return (cls._detect_csv(t) + cls._detect_numero_de_registro(t)
                    + cls._detect_lugar_de_nacimiento(t) + cls._detect_telefono_partido(t))

        if not context_text or context_text == text or text not in context_text:
            return detectar(text)
        en_pagina = detectar(context_text)
        if not en_pagina:
            return []
        salida: list[PiiEntity] = []
        desde = context_text.find(text)
        while desde != -1:
            hasta = desde + len(text)
            for e in en_pagina:
                ini, fin = max(e.start, desde), min(e.end, hasta)
                if fin > ini:              # el valor partido entre dos zonas: su trozo
                    salida.append(PiiEntity(e.entity_type, ini - desde, fin - desde, e.score,
                                            source=e.source, text=text[ini - desde:fin - desde]))
            desde = context_text.find(text, desde + 1)
        return salida

    @staticmethod
    def _detect_numero_de_registro(text: str) -> list[PiiEntity]:
        """Numero de registro o de recibo tras su etiqueta (ver _REGISTRO_LABEL_RE)."""
        entities: list[PiiEntity] = []
        seen: set[tuple[int, int]] = set()
        def valor_en(ini: int, fin: int):
            for vm in _REGISTRO_VALUE_RE.finditer(text, ini, fin):
                if sum(c.isdigit() for c in vm.group()) < 3:
                    continue           # "UV" suelto, "RECIBO", la otra etiqueta
                if _FECHA_RE.match(vm.group()):
                    continue
                if vm.group().isdigit() and len(vm.group()) < 8:
                    continue           # "02262 - Máster…": un codigo suelto, no el numero
                return vm
            return None

        for lm in _REGISTRO_LABEL_RE.finditer(text):
            # En la linea de la etiqueta, detras de ella; si no, en la primera
            # linea que no sea otra etiqueta ("Núm. registre:" / "Nº registro:"
            # / valor).  Un guion de fin de linea une el valor con la siguiente.
            fin_linea = text.find("\n", lm.end())
            fin_linea = len(text) if fin_linea == -1 else fin_linea
            if text[lm.end():fin_linea].rstrip().endswith("-"):
                # Valor partido en el guion ("UV-" / "SEU-0000000446721").
                siguiente = text.find("\n", fin_linea + 1)
                fin_linea = len(text) if siguiente == -1 else siguiente
            vm = valor_en(lm.end(), fin_linea)
            ini = fin_linea + 1
            for _ in range(_REGISTRO_LINEAS):
                if vm is not None or ini >= len(text):
                    break
                fin = text.find("\n", ini)
                fin = len(text) if fin == -1 else fin
                vm = valor_en(ini, fin)
                if vm is None and not _parece_etiqueta(text[ini:fin]):
                    break              # una linea que no es etiqueta y no trae el valor
                ini = fin + 1
            if vm is None:
                continue
            span = (vm.start(), vm.end())
            if span not in seen:
                seen.add(span)
                entities.append(PiiEntity("REGISTRY_NUMBER", *span, 0.9,
                                          source="form_label", text=vm.group()))
        return entities

    @staticmethod
    def _detect_telefono_partido(text: str) -> list[PiiEntity]:
        """Telefono tras su etiqueta, partido en dos lineas (ver _TELEFONO_PARTIDO_RE)."""
        out = []
        for m in _TELEFONO_PARTIDO_RE.finditer(text):
            cifras = sum(c.isdigit() for c in m.group("value"))
            if 9 <= cifras <= 13:
                out.append(PiiEntity("PHONE_NUMBER", m.start("value"), m.end("value"), 0.9,
                                     source="form_label", text=m.group("value")))
        return out

    @staticmethod
    def _detect_lugar_de_nacimiento(text: str) -> list[PiiEntity]:
        """Lugar, provincia o municipio de nacimiento tras su etiqueta.

        El valor va en la misma linea, tras la etiqueta ("Lugar de nacimiento:
        Cuenca"), o en la linea siguiente cuando la de la etiqueta no tiene mas
        que etiquetas ("PROVINCIA NAIXEMENT / PROVINCIA NACIMIENTO" / valor).
        """
        entities: list[PiiEntity] = []
        seen: set[int] = set()
        for lm in _LUGAR_NACIMIENTO_LABEL_RE.finditer(text):
            ini_linea = text.rfind("\n", 0, lm.start()) + 1
            if ini_linea in seen:
                continue           # etiqueta bilingue: una sola vez por linea
            seen.add(ini_linea)
            fin_linea = text.find("\n", lm.end())
            fin_linea = len(text) if fin_linea == -1 else fin_linea
            linea = text[ini_linea:fin_linea]
            # Lo que queda de la linea sin las etiquetas ni los separadores.
            ultima = max(m.end() for m in _LUGAR_NACIMIENTO_LABEL_RE.finditer(linea))
            resto = linea[ultima:]
            hueco = len(resto) - len(resto.lstrip(" \t:/-"))
            if resto.strip(" \t:/-"):
                ini = ini_linea + ultima + hueco
                fin = ini_linea + len(linea.rstrip())
            else:
                ini = fin_linea + 1
                if ini >= len(text):
                    continue
                sig = text.find("\n", ini)
                sig = len(text) if sig == -1 else sig
                valor = text[ini:sig]
                if (not valor.strip() or ":" in valor or len(valor.strip()) > 60
                        or _parece_etiqueta(valor)
                        or sum(c.isdigit() for c in valor) >= 3):
                    continue           # otra etiqueta, o una fecha: no es el lugar
                ini += len(valor) - len(valor.lstrip())
                fin = ini + len(valor.strip())
            if fin > ini:
                entities.append(PiiEntity("PLACE_OF_BIRTH", ini, fin, 0.9,
                                          source="form_label", text=text[ini:fin]))
        return entities

    @staticmethod
    def _detect_direccion_en_prosa(text: str) -> list[PiiEntity]:
        """Direccion dentro de una frase, sin codigo postal.  Ver _DIRECCION_PROSA_RE."""
        if not settings.gazetteer_address:
            return []
        return [
            PiiEntity("ADDRESS", m.start("addr"), m.end("addr"), 0.75, source="deterministic_regex")
            for rx in (_DIRECCION_PROSA_RE, _DIRECCION_TRAS_DOMICILIO_RE)
            for m in rx.finditer(text)
        ]

    @staticmethod
    def _detect_correo_estropeado(text: str) -> list[PiiEntity]:
        """Correo con la forma usuario@dominio aunque falte la terminacion.

        El reconocedor estricto exige un dominio completo y ASCII; un correo al
        que el OCR corto el ".es", o con tilde en el dominio, se entregaba a la
        vista.  Donde el estricto tambien lo ve, la fusion de solapes se queda
        con uno.  Ver tests/test_forma_estropeada.py.
        """
        return [
            PiiEntity("EMAIL_ADDRESS", m.start(), m.end(), 0.8, source="deterministic_regex")
            for m in _CORREO_ESTROPEADO_RE.finditer(text)
        ]

    @staticmethod
    def _detect_dni_letra_ocr(text: str) -> list[PiiEntity]:
        """DNI/NIE cuya letra de control el OCR leyo como cifra ("496747448").

        Solo tras una etiqueta de DNI o NIE, y solo si la cifra final se parece
        a la letra que exige el digito de control (8->B, 6->G, 5->S...).  Ver
        tests/test_dni_letra_ocr.py.
        """
        entities: list[PiiEntity] = []
        etiquetas = [m.end() for m in _DNI_LABEL_OCR_RE.finditer(text)]
        if not etiquetas:
            return entities
        for m in _DNI_CIFRA_FINAL_RE.finditer(text):
            # La etiqueta tiene que ser de ESTE valor: entre ella y el valor no
            # puede haber otro valor con cifras ("DNI/NIE: X1156016J Tfno.:
            # 678939806" -> el telefono no es el DNI).
            if not any(0 <= m.start() - fin <= _DNI_LABEL_WINDOW
                       and not any(c.isdigit() for c in text[fin:m.start()])
                       for fin in etiquetas):
                continue
            valor = m.group()
            cuerpo = valor[:-1]
            if cuerpo[0] in "XYZ":
                cuerpo = str("XYZ".index(cuerpo[0])) + cuerpo[1:]
            letra = DNI_LETTERS[int(cuerpo) % 23]
            if letra in _CIFRA_PARECIDA_A.get(valor[-1], ""):
                tipo = "ES_NIE" if valor[0] in "XYZ" else "ES_DNI"
                entities.append(PiiEntity(tipo, m.start(), m.end(), 0.9,
                                          source="deterministic_regex"))
        return entities

    @staticmethod
    def _detect_ocr_iban(text: str) -> list[PiiEntity]:
        """Recover OCR-mangled / glued Spanish IBANs, validated by mod-97.

        Catches IBANs the strict recognizer misses: glued to a preceding word
        (no word boundary) and with OCR letter confusions (S→5 in "ES", and
        O/I/L/S/B inside the digits).  mod-97 keeps precision high.
        """
        entities: list[PiiEntity] = []
        seen: set[tuple[int, int]] = set()
        for m in _ROBUST_IBAN_RE.finditer(text):
            compact = re.sub(r"[ \t\-]", "", m.group())
            if len(compact) < 24:
                continue
            body = compact[2:24].upper().translate(_IBAN_OCR_TRANS)
            if not body.isdigit():
                continue
            # Para tachar basta la FORMA: un IBAN con una errata del OCR falla el
            # mod-97 y no por eso debe quedar a la vista.  Con mod-97 se acepta como
            # siempre; sin el, si la mayoria son cifras de verdad (no letras que
            # el OCR podria haber confundido).  Ver tests/test_forma_estropeada.py.
            valido = is_valid_spanish_iban("ES" + body)
            if valido or sum(c.isdigit() for c in compact[2:24]) >= _IBAN_FORMA_CIFRAS_MIN:
                trimmed = len(m.group()) - len(m.group().rstrip(" \t-"))
                span = (m.start(), m.end() - trimmed)
                if span not in seen:
                    seen.add(span)
                    entities.append(
                        PiiEntity(
                            entity_type="IBAN_CODE",
                            start=span[0],
                            end=span[1],
                            score=0.92 if valido else 0.8,
                            source="deterministic_regex",
                        )
                    )
        return entities

    @staticmethod
    def _detect_greeting_names(text: str) -> list[PiiEntity]:
        """PERSON tras el saludo de una carta ("Benvolguda Aina,"): un nombre de
        pila suelto no lo reconoce el NER.  Las palabras se recortan por el final
        mientras no sean nombre o apellido del padron, y un cargo corta el nombre
        ("Sr. Director", "Estimada Comisión" no son nadie)."""
        entities: list[PiiEntity] = []
        for m in _SALUDO_NOMBRE_RE.finditer(text):
            grupo = "value" if m.group("value") else "value2"
            palabras = list(_PALABRA_DE_NOMBRE_RE.finditer(text, m.start(grupo), m.end(grupo)))

            def es_nombre(p):
                n = gazetteer.normalize(p.group())
                return n not in _CARGOS_DE_FIRMA and gazetteer.is_person_token(n)

            corte = next((k for k, p in enumerate(palabras) if not es_nombre(p)), len(palabras))
            palabras = palabras[:corte]
            if not palabras:
                continue
            start, end = palabras[0].start(), palabras[-1].end()
            if _INSTITUTION_NAME_RE.search(text[start:end]):
                continue
            entities.append(PiiEntity(entity_type="PERSON", start=start, end=end, score=0.85,
                                      source="labeled_field"))
        return entities

    @staticmethod
    def _detect_signature_block_names(text: str) -> list[PiiEntity]:
        """PERSON names in textual signature attributions ("Fdo.: NAME").

        Gated by the INE gazetteer for precision: the captured value must contain
        a known Spanish given name or surname and must not be an institution
        name — this drops role titles and "Firmado por la <organismo>".
        """
        entities: list[PiiEntity] = []
        for m in _SIGNATURE_NAME_RE.finditer(text):
            start, end = m.start("value"), m.end("value")
            palabras = list(_PALABRA_DE_NOMBRE_RE.finditer(text, start, end))
            # Por el final, fuera lo que no es nombre ("Juan Pérez García
            # Alcalde ..."): el cargo no es parte del nombre.
            def es_nombre(p):
                n = gazetteer.normalize(p.group())
                return n not in _CARGOS_DE_FIRMA and gazetteer.is_person_token(n)

            corte = next((k for k, p in enumerate(palabras)
                          if gazetteer.normalize(p.group()) in _CARGOS_DE_FIRMA), None)
            if corte:
                palabras = palabras[:corte]
            while len(palabras) > 1 and not es_nombre(palabras[-1]):
                palabras.pop()
            end = palabras[-1].end() if palabras else end
            # Y por delante, mientras sigan nombres o apellidos del padron en la
            # misma linea: "Fdo.: Ana López Ferrer   Pedro Gil Marco   Carmen
            # Soler Pons" (bloque de firmas de un acta).  El patron se queda con
            # cinco palabras, y la sexta quedaba a la vista.
            fin_linea = text.find("\n", end)
            fin_linea = len(text) if fin_linea == -1 else fin_linea
            for siguiente in _PALABRA_DE_NOMBRE_RE.finditer(text, end, fin_linea):
                if text[end:siguiente.start()].strip():
                    break
                if not es_nombre(siguiente):
                    break
                end = siguiente.end()
            value = text[start:end]
            if _INSTITUTION_NAME_RE.search(value):
                continue
            tokens = _name_tokens(value)
            if not tokens or not any(gazetteer.is_person_token(t) for t in tokens):
                continue
            entities.append(
                PiiEntity(
                    entity_type="PERSON",
                    start=start,
                    end=end,
                    score=0.90,
                    source="deterministic_regex",
                )
            )
        return entities

    @staticmethod
    def _looks_like_toponym(value: str) -> bool:
        """True if *value* is a municipality/province name with no given-name
        token — i.e. a place misclassified as PERSON (INE gazetteer)."""
        norm = gazetteer.normalize(value)
        if norm not in gazetteer.toponyms():
            return False
        return not any(t in gazetteer.given_names() for t in norm.split())

    @staticmethod
    def _is_institutional_address(text: str, start: int, end: int, addr_text: str) -> bool:
        """True for issuer/signing-location addresses (no residential dwelling).

        Caller guarantees the span has no floor/door marker.  Institutional iff:
        followed by a signing date ("…, a 1 de junio de 2024"), uses "s/n" as the
        number, or is preceded by a signing/issuer cue ("…documento en", a campus
        locator, or an issuer letterhead "·" separator).
        """
        if _SIGN_DATE_TAIL_RE.match(text[end:end + 40]):
            return True
        if _SN_RE.search(addr_text):
            return True
        if _ISSUER_PREFIX_RE.search(text[max(0, start - 40):start]):
            return True
        return False

    @staticmethod
    def _detect_address_gazetteer(text: str) -> list[PiiEntity]:
        """Compositional ADDRESS detection: <street type> … <CP> [municipio].

        Recovers unlabeled addresses (no "Domicilio:" anchor) that the
        context-based patterns miss.  The postal code's first two digits must be
        a valid province (01–52); when a recognised municipality follows whose
        INE province matches the CP, the span is extended through it and scored
        higher (boundary confirmed by the gazetteer).

        Institutional/issuer addresses (signing locations, ayuntamiento/hospital/
        campus premises) are skipped: they are not personal data and the GT does
        not annotate them.  A residential dwelling marker (floor + door) overrides
        the institutional guards, as it never appears on institutional premises.
        """
        if not settings.gazetteer_address:
            return []

        entities: list[PiiEntity] = []
        for m in _ADDRESS_GAZETTEER_RE.finditer(text):
            cp = m.group("cp")
            province = cp[:2]
            if province not in gazetteer.provinces():
                continue

            start = m.start("addr")
            end = m.end("cp")
            score = 0.62

            muni = m.group("muni")
            if muni:
                muni_end = PiiAnalyzer._confirm_municipality(muni, province)
                if muni_end is not None:
                    end = m.start("muni") + muni_end
                    score = 0.80

            addr_text = text[start:end]
            if not _FLOOR_DOOR_RE.search(addr_text) and PiiAnalyzer._is_institutional_address(
                text, start, end, addr_text
            ):
                continue

            entities.append(
                PiiEntity(
                    entity_type="ADDRESS",
                    start=start,
                    end=end,
                    score=score,
                    source="deterministic_regex",
                )
            )
        return entities

    # embedded inside ADDRESS spans after _merge_overlaps.
    _CP_IN_ADDRESS_RE = re.compile(r"\b(?:0[1-9]|[1-4]\d|5[0-2])\d{3}\b")

    @staticmethod
    def _extract_postal_codes_from_addresses(
        text: str,
        entities: list[PiiEntity],
    ) -> list[PiiEntity]:
        """Extract POSTAL_CODE entities embedded in ADDRESS spans.

        ADDRESS labeled_field (priority 5) absorbs any POSTAL_CODE direct_regex
        (priority 2) in _merge_overlaps.  Running this after the merge creates
        the POSTAL_CODE entities without going through overlap resolution again.
        """
        existing_cp = {
            (e.start, e.end) for e in entities if e.entity_type == "POSTAL_CODE"
        }
        result: list[PiiEntity] = []
        for e in entities:
            if e.entity_type != "ADDRESS":
                continue
            # Extract postal codes from any ADDRESS span that was detected by a
            # high-confidence source.  The old restriction to labeled_field only
            # was needed when a standalone ADDRESS regex ended at the postal code
            # boundary; the current prose patterns (domicilio:/domiciliado en)
            # capture the full address including the city after the CP, so
            # extracting the embedded CP is now safe for all sources.
            if e.source not in {
                "labeled_field",
                "no_colon_labeled_field",
                "deterministic_regex",
            }:
                continue
            addr_text = text[e.start : e.end]
            for m in PiiAnalyzer._CP_IN_ADDRESS_RE.finditer(addr_text):
                cp_start = e.start + m.start()
                cp_end = e.start + m.end()
                if (cp_start, cp_end) not in existing_cp:
                    result.append(
                        PiiEntity(
                            entity_type="POSTAL_CODE",
                            start=cp_start,
                            end=cp_end,
                            score=0.88,
                            source="deterministic_regex",
                        )
                    )
        return result