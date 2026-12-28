# Prueba de Presidio de serie como detector alternativo

Fase de prueba, diciembre de 2026: ¿sirve Presidio «tal como viene», sin nuestras capas, como
detector que se pueda elegir en la interfaz?  Nada de esta carpeta cambia el servicio: el
comportamiento por defecto sigue siendo el de c13 (`es_core_news_md` más todas nuestras capas).

**Decisión (28-12-2026): no se sigue con la fase 2.  El servicio se queda con
`es_core_news_md`.**  Los modelos descargados y los resultados se borraron; esta carpeta guarda
solo el script (`medir.py`) y este documento, para poder repetir la prueba.  Resultados y
motivos: [Resultados](#resultados); el diseño de la opción, como referencia:
[Fase 2](#fase-2-diseño-sin-implementar).

## Qué hay que instalar y descargar

**Paquetes de Python:** ninguno.  Todo lo que usa el script ya está en `docker/requirements.txt`
(`presidio_analyzer`, `spacy`, `transformers`, `spacy-huggingface-pipelines`, `huggingface_hub`,
`PyMuPDF`, `openpyxl` y `psutil`).  No hace falta `sentencepiece` si se descarga el
`tokenizer.json` como se indica abajo.

**Corpus:** los PDF digitales del generador en `../corpus-generator/output/pdfs` y `labels`,
y los corpus de `evaluation/{word,excel,csv,texto,json}/corpus/`.  La configuración d) compara
además con `evaluation/reference/c13/`.  Nada de `data/samples/`.

**Modelos**, solo para b), c) y d): en `data/model/`, que no se sube al repositorio.  Se cargan
sin red (`HF_HUB_OFFLINE=1`).  Antes de descargarlos, comprobar que la licencia sigue siendo la
de la tabla de modelos:

```bash
# es_core_news_lg 3.8.0 (GPL-3.0, 568 MB): la rueda de spaCy, descomprimida
curl -LO https://github.com/explosion/spacy-models/releases/download/es_core_news_lg-3.8.0/es_core_news_lg-3.8.0-py3-none-any.whl
python -c "import zipfile; zipfile.ZipFile('es_core_news_lg-3.8.0-py3-none-any.whl').extractall('tmp')"
mv tmp/es_core_news_lg/es_core_news_lg-3.8.0 data/model/

# Davlan/xlm-roberta-base-ner-hrl (AFL-3.0, 1,1 GB)
hf download Davlan/xlm-roberta-base-ner-hrl --include "*.json" model.safetensors sentencepiece.bpe.model \
    --local-dir data/model/xlm-roberta-base-ner-hrl
# El modelo no trae tokenizer.json y convertirlo pide una version de protobuf que el
# entorno no tiene: se usa el del modelo base (MIT), el mismo tokenizador (se comprobo
# que da los mismos ids que el original en nueve textos).
hf download FacebookAI/xlm-roberta-base tokenizer.json --local-dir tmp
mv tmp/tokenizer.json data/model/xlm-roberta-base-ner-hrl/
```

Sin los modelos, b), c) y d) se paran avisando de qué falta.

## Cómo se ejecuta

Los resultados salen en `evaluation/presidio/resultados/`, que no se sube al repositorio.
En CPU, a), b) y `nuestro` tardan unos minutos; c), unos 5 (738 ms por PDF); d), unos 20
(2,4 s por PDF más las lecturas), y necesita el puerto 8000 libre.

```bash
python -m evaluation.presidio.medir detector --config nuestro       # el mismo texto, con nuestro analizador
python -m evaluation.presidio.medir detector --config presidio_md   # a) de serie con es_core_news_md
python -m evaluation.presidio.medir detector --config presidio_lg   # b) de serie con es_core_news_lg
python -m evaluation.presidio.medir detector --config presidio_trf  # c) de serie con transformers
python -m evaluation.presidio.medir informe                         # tablas y ejemplos -> resultados/informe.md
python -m evaluation.presidio.medir pipeline --modelo lg            # d) nuestra pipeline con otro modelo
```

`--corpus word,excel` y `--limite N` sirven para una prueba corta.  Qué hace cada parte del script:

- `corpus` saca el texto plano de cada corpus: PDF digital (PyMuPDF, por página), Word
  (cada párrafo de cuerpo, cabeceras, pies, notas y comentarios), Excel (una línea por fila,
  celdas separadas por tabuladores), CSV, texto y JSON (el fichero tal cual).  El ground truth
  es el de c13: las etiquetas del generador para los PDF y `etiquetas.json` para los demás.
- `detector` puntúa con `evaluation.metrics.evaluate_document`, el mismo evaluador de c13, con
  las mismas exclusiones.  Los resultados salen con el formato de c13, así que también se
  comparan con `python -m evaluation.comparar_eval`.
- `nuestro` es nuestro analizador sobre ese mismo texto plano.  Es la comparación justa con
  Presidio.  c13 es el servicio completo, que además separa zonas, lee QR e imágenes y conoce
  el formato (celdas, claves de JSON, columnas de CSV): por eso queda por encima de `nuestro`.
- `pipeline` arranca el servicio con `NER_SPACY_MODEL` o `NER_ENGINE` en su entorno
  (variables que el servicio ya lee; ni `.env` ni `app/` cambian) y mide como c13.  Las
  lecturas escriben encima de las de c13 en `evaluation/<corpus>/`: el script las guarda antes
  y las restaura al acabar, pase lo que pase.
- `informe` escribe las tablas frente a c13 y los ejemplos.

## Investigación (Presidio 2.2.362)

### Reconocedores predefinidos

Con `load_predefined_recognizers(languages=["es"])`, Presidio carga para castellano 13 reconocedores:

| Reconocedor | Tipo | Para castellano |
|---|---|---|
| `EsNifRecognizer` | `ES_NIF` | Propio de `es`.  Solo el NIF de persona: 8 cifras y letra, con dígito de control; no admite puntos («29.384.751-C») |
| `EsNieRecognizer` | `ES_NIE` | Propio de `es`, con dígito de control |
| `CreditCardRecognizer` | `CREDIT_CARD` | Declarado para `es`, con palabras de contexto en castellano |
| `EmailRecognizer`, `UrlRecognizer`, `IpRecognizer`, `IbanRecognizer`, `DateRecognizer`, `PhoneRecognizer`, `CryptoRecognizer`, `MacAddressRecognizer`, `MedicalLicenseRecognizer` | los suyos | Sin idioma: se cargan para cualquiera, también `es`, pero sus palabras de contexto están en inglés («email», «phone», «birthday»…), así que en castellano no suben la puntuación |
| `SpacyRecognizer` (o el de transformers) | `PERSON`, `LOCATION`, `ORGANIZATION`, `DATE_TIME`, `NRP` | El NER del modelo que se cargue |

- **Teléfono:** `PhoneRecognizer` valida con `phonenumbers` solo para las regiones US, UK, DE,
  FE, IL, IN, CA y BR.  España no está, así que un móvil español sin `+34` no sale.
  Añadir `ES` es configuración (`supported_regions`), no lógica, pero ya no sería «de serie».
- **Solo para inglés:** los demás reconocedores (SSN, pasaporte, carné, banco y NPI de EE. UU.;
  NHS, NINO, pasaporte, código postal y matrícula del Reino Unido; Australia, India, Singapur,
  Nigeria; ABA).  Se podrían registrar para `es` sin tocar su lógica, pero ninguno corresponde
  a un dato español.  Correo, URL, IP, IBAN, tarjeta, fecha y teléfono ya se cargan para `es`
  sin hacer nada.
- **Sin equivalente en Presidio:** dirección, código postal español, fecha de nacimiento
  (distinta de otra fecha), CIF, NSS, pasaporte español, matrícula, referencia catastral,
  expediente, registro, importe, CSV, QR, usuario, contraseña y lugar de nacimiento.

### Motores de NLP y modelos

Presidio admite tres motores de NLP: spaCy, Stanza y transformers (este último a través de
`spacy-huggingface-pipelines`, que ya está en el entorno y en la imagen).  Trae además
reconocedores aparte para GLiNER y para un NER de Hugging Face.  Los de LangExtract, Azure y
AHDS llaman a servicios externos y no sirven aquí.

| Modelo | Licencia | Tamaño | CPU/GPU | Valoración |
|---|---|---|---|---|
| `es_core_news_md` 3.8.0 (el actual) | GPL-3.0 (AnCora) | 42 MB | CPU | Referencia |
| **`es_core_news_lg` 3.8.0** | GPL-3.0 (AnCora) | 568 MB (603 MB descomprimido) | CPU (spaCy solo usaría la GPU con CuPy, que no está) | **Medido (b)** |
| **`Davlan/xlm-roberta-base-ner-hrl`** | AFL-3.0 (aprobada por la OSI); base XLM-R, MIT | 1,1 GB | CPU por defecto (Presidio no lo manda a la GPU); con GPU iría más rápido | **Medido (c).**  PER, LOC, ORG y DATE en 10 idiomas, castellano entre ellos |
| `es_dep_news_trf` 3.8.0 | GPL-3.0 | 408 MB | Mejor con GPU | No probado: es el modelo de spaCy sin NER |
| `mrm8488/bert-spanish-cased-finetuned-ner` | **No declara licencia** | 439 MB | CPU/GPU | Descartado: sin licencia, y según `.env` ya empeoró las personas |
| `MMG/xlm-roberta-large-ner-spanish` | **No declara licencia** | 2,2 GB | GPU | Descartado: sin licencia |
| `Babelscape/wikineural-multilingual-ner` | **CC BY-NC-SA 4.0** (no comercial) | 709 MB | CPU/GPU | Descartado: condiciones no comerciales |
| `PlanTL-GOB-ES/roberta-*-bne-capitel-ner` (BSC) | Apache-2.0 | — | — | Ya no está publicado en Hugging Face; las copias de terceros no se pueden verificar |
| `urchade/gliner_multi_pii-v1` (GLiNER) | Apache-2.0 | 1,2 GB | Mejor con GPU | No probado: necesita el paquete `gliner`, que no está |

Casi todos los NER de castellano, Davlan incluido, se ajustaron para el castellano con CoNLL-2002,
un corpus de noticias de EFE distribuido para investigación.

### Valenciano y catalán

Ninguno de los modelos medidos está entrenado en valenciano ni en catalán.  Hay modelos
catalanes con licencia libre:
- `ca_core_news_sm/md/lg/trf` de spaCy: GPL-3.0; 574 MB el `lg`.
- `projecte-aina/roberta-base-ca-v2-cased-ner`: Apache-2.0, 496 MB, entrenado con AnCora-Ca-NER.

Presidio analiza cada texto en un solo idioma, así que usarlos exigiría detectar el idioma de
cada trozo.  Nuestros documentos mezclan castellano y valenciano en la misma página.

## Tabla de tipos

Lo que devuelve Presidio, en nuestros tipos (`TIPOS` en `medir.py`):

| Presidio | Nuestro tipo | Nota |
|---|---|---|
| `PERSON` | `PERSON` | |
| `LOCATION` | `LOCATION` | Como en nuestro sistema: fuera de la métrica global.  Presidio no tiene dirección; cuánto toca de cada dirección etiquetada se mide aparte |
| `ORGANIZATION` | `ORGANIZATION` | Cuenta en la métrica global: el corpus etiqueta la razón social de empresa privada |
| `DATE_TIME` | `DATE_TIME` | No distingue la fecha de nacimiento: se publica también el F1 con las fechas juntas |
| `ES_NIF` | `ES_DNI` | Solo reconoce el NIF de persona |
| `ES_NIE` | `ES_NIE` | |
| `EMAIL_ADDRESS`, `PHONE_NUMBER`, `IBAN_CODE`, `URL`, `IP_ADDRESS`, `CREDIT_CARD` | el mismo | |
| `NRP`, `CRYPTO`, `MAC_ADDRESS`, `MEDICAL_LICENSE` | el mismo | Sin equivalente: si salen, son falsos positivos |

## Resultados

Medido el 28-12-2026 frente a c13, en CPU (ninguna configuración usa la GPU para el NER).
El detalle completo, con los ejemplos, se regenera con `medir informe`.

### a), b) y c): Presidio de serie

F1 por valor con el evaluador de c13.  «Tapado»: valores etiquetados que quedarían tapados
aunque el tipo no coincida.  Es lo que mide la lectura de c13 en los corpus que no son PDF.

| Corpus | c13 | nuestro (mismo texto) | a) presidio_md | b) presidio_lg | c) presidio_trf |
|---|---|---|---|---|---|
| PDF digital (400), F1 | **0,956** | 0,873 | 0,392 | 0,368 | 0,403 |
| PDF digital, tapado | — | 93,9 % | 53,3 % | 54,3 % | 43,9 % |
| Word (12), tapado | 51/51 | 90,2 % | 52,9 % | 51,0 % | 45,1 % |
| Excel (10), tapado | 225/225 | 98,2 % | 73,3 % | 71,0 % | 51,1 % |
| CSV (13), tapado | 194/194 | 97,4 % | 73,7 % | 74,2 % | 52,1 % |
| Texto (11), tapado | 51/51 | 100 % | 60,8 % | 60,8 % | 56,9 % |
| JSON (16), tapado | 161/161 | 89,4 % | 63,1 % | 64,4 % | 46,2 % |
| ms por documento (PDF) | — | 121 | 71 | 74 | 738 |
| Memoria del proceso (MB) | — | 981 | 1.245 | 1.797 | 1.983 |

Por tipo, en el PDF digital (F1; entre paréntesis, no detectados / detecciones de más):

| Tipo | c13 | a) md | b) lg | c) trf |
|---|---|---|---|---|
| PERSON | 0,890 (3/208) | 0,498 (158/1.250) | **0,522 (113/1.251)** | 0,471 (284/1.005) |
| ADDRESS | 0,903 | 0 (382/0) | 0 | 0 |
| POSTAL_CODE | 0,961 | 0 | 0 | 0 |
| ES_DNI | 0,987 (5/7) | 0,994 (5/0) | 0,994 | 0,994 |
| ES_NIE | 0,974 | 0,982 | 0,982 | 0,982 |
| PHONE_NUMBER | 0,867 (41/57) | 0,329 (194/487) | 0,329 | 0,329 |
| EMAIL_ADDRESS | 0,981 | 0,983 | 0,983 | 0,983 |
| IBAN_CODE | 0,998 | 0,886 (52/0) | 0,886 | 0,886 |
| DATE_OF_BIRTH | 0,941 | 0 (no la distingue) | 0 | 0 |
| DATE_TIME | 0,962 | 0,410 (610/337) | 0,410 | 0,410 |
| ORGANIZATION | 0,900 (2/0) | 0,002 (9/2.343) | 0,003 (5/3.489) | 0,012 (0/1.750) |
| URL | 1,000 | 0,643 (3/387) | 0,643 | 0,643 |
| Expediente, NSS, pasaporte, CIF, matrícula, importe | 0,91–1,00 | 0 (no los tiene) | 0 | 0 |

PERSON por idioma del documento, F1 (recall):

| | es | va | mixto |
|---|---|---|---|
| nuestro (mismo texto) | 0,887 (0,998) | 0,891 (1,000) | 0,884 (1,000) |
| a) presidio_md | 0,551 (0,794) | 0,412 (0,846) | 0,556 (0,820) |
| b) presidio_lg | 0,585 (0,858) | 0,428 (0,887) | 0,572 (0,863) |
| c) presidio_trf | 0,466 (0,657) | 0,481 (0,688) | 0,465 (0,667) |

Lo que se ve en los ejemplos:

- **Direcciones:** ninguna.  Presidio no tiene el tipo, y su NER da trozos sueltos como
  LOCATION («Madrid», «Calle de Cervantes»).  Toca entre 415 y 425 de las 426 direcciones, pero no tapa
  entera ninguna; nuestro analizador tapa enteras 376.  Ejemplo: «Avda. de Cervantes, 102, Bajo Centro, 03002
  Alicante».
- **Organismos y cargos tomados como persona:** 119 con a), 102 con b) y 89 con c), frente a
  37 de nuestro analizador sobre el mismo texto.  c13 tiene esos mismos 37: «Ajuntament de
  Sueca (en adelante», «Universitat Politècnica de Llevant (en adelante»…, una limitación
  nuestra que queda anotada.  Ejemplos de Presidio:
  - «Técnico», «Jefe» y «servei i d'acord amb»;
  - «Jutjat Contenciós-Administratiu»;
  - «Ruiz Torres\nUniversitat Politècnica de Llevant»;
  - «Ayuntamiento\nCristina Medina Garrido\nAyuntamiento», con el nombre dentro.
- **Mayúsculas:** b) da 208 PERSON de más en mayúsculas («CLÀUSULES», «PZ1908559», «Y5688567Z»),
  a) 52 (identificadores, IBAN y DNI tomados por nombres) y c) 27, frente a 2 nuestros.  En
  cambio parte los nombres en mayúsculas («LUIS\nTORRES», «NAVARRO», «PILAR\nMEDINA»).
- **Valenciano:** con a) y b) la precisión de PERSON cae a 0,27–0,28 en los documentos en
  valenciano, frente a 0,42–0,44 en castellano; c) no empeora con el valenciano, pero detecta
  menos nombres en general.
- **Nombres que coge Presidio y nuestro analizador no:** uno, «Sofía Guerrero Cruz»
  (`contrato_prestacion_servicios_0028`), y lo cogen las tres configuraciones.  Nombres que
  coge nuestro analizador y Presidio no: 158 con a), 113 con b) y 284 con c), por ejemplo «Rosa Cruz
  Martín», «Lucía Medina Calvo» y «Teresa Cruz Lozano».
- **Teléfono:** Presidio pierde 194 de 361 porque no valida números españoles sin +34.  Saca
  además 487 de más: trozos de IBAN, de expedientes y de NSS.
- **Lo que hace mejor:** DNI y NIE, con dígito de control y sin ninguna detección de más.  Nada
  que no tengamos ya.

### d) Nuestra pipeline completa con es_core_news_lg

b) mejora a a) en personas (F1 0,498 → 0,522; nombres sin detectar 158 → 113), así que se
midió nuestra pipeline completa con `es_core_news_lg` en lugar de `es_core_news_md`.  La medición
es la de c13: PDF digital por la API y las cinco lecturas de la salida.

| | c13 (`md`) | d) (`lg`) |
|---|---|---|
| PDF digital, F1 | **0,9556** | 0,9548 |
| PERSON, F1 (no detectados / de más) | 0,890 (3/208) | 0,885 (4/218) |
| Resto de tipos del PDF | | iguales |
| Documentos que piden revisión manual | — | +10 contratos laborales (la verificación final ve 2–3 «restos» que no son datos) |
| Word | 51/51 tapados, 0 de más | 51/51, **1 de más**: «Compte bancari / Cuenta bancaria» |
| Excel, CSV, texto y JSON | todo tapado, nada de más | igual |
| Tiempo por PDF | 2,7 s | 2,4 s (sin diferencia real: otro momento de la máquina) |
| Memoria del modelo | ~40 MB | ~600 MB |

En PERSON aparecen 45 detecciones de más y desaparecen 35:
- Cambia «San Pascual Baylón» por «Clínica San Pascual Baylón».
- Aparecen nombres de pila sueltos en mayúsculas («RAFAEL», «NURIA») y «Bienes Inmuebles».
- Aparece «Tinent d'Alcalde».
- Se pierde un nombre: «Pilar Garrido González» (`contrato_laboral_0038`).

**No mejora c13, y empeora un poco.**

### Recomendación

**No seguir con la fase 2 con Presidio de serie, en ninguna configuración, ni cambiar
`es_core_news_md` por `es_core_news_lg`:**
- Presidio de serie deja a la vista entre el 26 % y el 56 % de los datos.
- No tiene direcciones, fecha de nacimiento, expedientes ni los identificadores españoles salvo
  DNI y NIE.
- Toma muchos organismos, cargos y textos en mayúsculas por personas.
- Lo único que hace bien (DNI, NIE, correo) ya lo hacemos igual.
- Con `es_core_news_lg` dentro de nuestra pipeline, el resultado no mejora y la imagen crece
  600 MB.

Si se quiere ofrecer otro detector, lo que valdría la pena probar es un NER entrenado en
valenciano (`projecte-aina/roberta-base-ca-v2-cased-ner`, Apache-2.0) añadido a nuestras capas.
Presidio de serie no lo es.

## Fase 2 (diseño, sin implementar)

No se implementa: queda como referencia por si se retoma la idea.

**En la interfaz y la API:**
- Un selector «Detector» junto a las casillas de tipos, con dos valores:
  - «Completo (recomendado)», el de ahora y **valor por defecto**;
  - «Presidio de serie (experimental)».
- En la API, el parámetro `detector=completo|presidio`; sin él, `completo`.
- El administrador decide si el selector se ve, con un campo en `config/interfaz.toml`
  (desactivado por defecto).
- Con «Presidio de serie»:
  - las casillas de los tipos que no tiene se desactivan y se explica por qué: dirección, código
    postal, fecha de nacimiento, CIF, NSS, pasaporte, matrícula, referencia catastral,
    expediente, registro, importe, CSV, QR, usuario, contraseña y lugar de nacimiento;
  - el informe lleva un aviso con código («detector reducido: estos tipos no se buscan») y el
    estado `completed_with_warnings`, para que nadie lo tome por un resultado completo;
  - no se mezcla con nuestras capas: si se mezclara, dejaría de ser «de serie», y sería otra
    configuración que habría que medir.
- La seudonimización funciona igual con cualquier detector: solo cambia qué se detecta.
- El selector no cambia el camino del documento: el OCR, las zonas, las imágenes y la
  verificación final son los mismos; solo cambia el analizador de texto.

**En el código:**
- El servicio tiene un solo `PiiAnalyzer`; habría que crear el de Presidio aparte, al usarlo
  por primera vez.
- Si se usa `es_core_news_md`, se comparte el modelo de spaCy y la memoria apenas crece.
- `/health` comprueba el modelo de spaCy con `spacy.util.is_package`: un modelo dado por ruta
  (como `data/model/es_core_news_lg-3.8.0`) sale como ausente y el servicio se declara «no
  listo», aunque funciona.  Habría que aceptar también una ruta que exista.

**En Docker:**
- Los modelos nuevos irían como MinerU y EasyOCR: en `data/model/`, fuera del repositorio.
- Entrarían en la imagen con `COPY data/model/<modelo> /opt/modelos/<modelo>`, con
  `NER_SPACY_MODEL` o `NER_TRANSFORMERS_MODEL` apuntando ahí y `HF_HUB_OFFLINE=1`, que ya está.
- Otra opción: montarlos de solo lectura desde el servidor.
- `spacy-huggingface-pipelines` y `transformers` ya están en la imagen; no hace falta ninguna
  dependencia nueva.

**Cuánto crecería la imagen (unos 11 GB ahora):**

| Opción | Crece |
|---|---|
| Presidio de serie con `es_core_news_md` | 0 (Presidio y el modelo ya están) |
| con `es_core_news_lg` | +600 MB |
| con Davlan (transformers) | +1,1 GB |
| un NER catalán de Aina | +500 MB |

**Atribución y licencias:** `THIRD_PARTY_LICENSES.md` tendría que listar cada modelo nuevo con
su licencia (GPL-3.0 el `lg`, AFL-3.0 el de Davlan, MIT el tokenizador base).
