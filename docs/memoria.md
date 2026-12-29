# Memoria del anonimizador de documentos

Qué hace el anonimizador, cómo lo hace y cómo sabemos que funciona. Está escrita para quien no ha
seguido el proyecto. El detalle para mantener el código está en la
[referencia técnica](referencia_tecnica.md), y los pasos para instalarlo y desplegarlo, en el
[README](../README.md).

---

## Índice

1. [Qué es el proyecto](#1-qué-es-el-proyecto)
2. [Qué datos anonimiza](#2-qué-datos-anonimiza)
3. [Cómo se detectan los datos](#3-cómo-se-detectan-los-datos)
4. [Cómo se anonimiza un documento](#4-cómo-se-anonimiza-un-documento)
5. [Seudonimización reversible](#5-seudonimización-reversible)
6. [Metadatos](#6-metadatos)
7. [Privacidad del propio servicio](#7-privacidad-del-propio-servicio)
8. [Interfaz y API](#8-interfaz-y-api)
9. [Evaluación](#9-evaluación)
10. [Métricas](#10-métricas)
11. [Despliegue](#11-despliegue)
12. [Limitaciones conocidas](#12-limitaciones-conocidas)

---

## 1. Qué es el proyecto

El Ajuntament de València tiene que publicar o entregar a terceros documentos administrativos
—resoluciones, notificaciones, contratos, nóminas, expedientes enteros— sin los datos personales
de quienes aparecen en ellos. Hacerlo a mano es lento y es fácil que se escape algo.

El anonimizador, desarrollado por la Universitat de València (IDAL) para el Ajuntament, es un
servicio que recibe un PDF, una imagen, un Word, un Excel, un CSV, un texto o un JSON, encuentra los datos personales (nombres, DNI, direcciones, teléfonos,
cuentas bancarias…) y devuelve el mismo documento con esos datos **eliminados de verdad**, junto
con un informe de lo que ha hecho y de lo que conviene revisar a mano. Trabaja en castellano y en valenciano, con documentos digitales, escaneados o mezcla de
ambos, desde una página hasta expedientes de cientos. Funciona en un servidor propio, sin enviar
nada a internet.

---

## 2. Qué datos anonimiza

Unos treinta tipos de dato, agrupados como los ve el usuario en la pantalla:

| Grupo | Qué incluye | Ejemplo |
|---|---|---|
| Datos personales | Nombre, DNI, NIE, Seguridad Social, pasaporte, tarjeta sanitaria, lugar de nacimiento | «Marta Ferrer Soler», «48291736K» |
| Datos bancarios y económicos | Cuenta bancaria, tarjeta, importes, presupuestos de obra, póliza | «ES91 2100 0418 4502 0005 1332» |
| Contacto y dirección | Domicilio, código postal, teléfono, correo, referencia catastral | «C/ de Cuba 14, 3º B, 46006 València» |
| Empresas y documentos | Empresa privada, CIF, número de expediente y de registro, código de verificación, matrícula, códigos QR y de barras | «Registre d'entrada: 2023/045812» |
| Fechas | Fecha de nacimiento y cualquier otra fecha | «nacida el 14/03/1981» |
| Acceso y datos técnicos | Nombre de usuario, contraseña (también PIN y claves o códigos de acceso), dirección web, dirección IP | «Contraseña: Valencia2024!», «192.168.10.4» |
| Filas de tabla | Filas enteras de tablas de interesados o de cargos | una fila «expediente – interesado» |

**Todo viene activado**, y el usuario puede desmarcar cualquier tipo antes de procesar un
documento (por ejemplo, dejar visibles las fechas). Lo que se deja sin tachar
queda escrito en el informe.

**Decisiones de criterio:**

- **Firmas**: la rúbrica (el garabato) se conserva; el nombre escrito junto a ella sí se tacha.
- **Número de colegiado**: nunca se tacha, por requisito del ayuntamiento.
- **Importes**: solo se tachan si van ligados a una persona o a una cuenta (una nómina, una
  transferencia). Los importes de un presupuesto de obra (precios, mediciones, totales de partida
  y de ejecución material) son un tipo aparte, **marcado por defecto como los demás**, que se
  desmarca cuando el presupuesto debe quedar a la vista.
- **Fechas**: se tachan todas, no solo la de nacimiento.
- **Instituciones públicas**: su nombre no se tacha, ni su teléfono o dirección en el membrete.
- **Número de expediente**: se tacha, en todos sus formatos, también el municipal
  («E-03001-2022-000074-00»). Si el usuario lo desmarca, no se tacha ninguno.
- **Contraseñas**: una contraseña no tiene ningún valor en un documento publicado y da acceso a
  cosas, así que se tacha por defecto, como todo, y se puede desmarcar, como todo. Como puede ser
  cualquier cosa, se encuentra por su **etiqueta** («Contraseña:», «Contrasenya:», «PIN:», «Clau
  d'accés:»), en la misma línea, en la siguiente, bajo su columna o en la frase («su contraseña
  provisional es…»), nunca por su forma. Al nombre de usuario se le pide además forma de usuario:
  «Usuario registrado» no es el usuario «registrado».
- **Pendiente de decisión del ayuntamiento**: **los cargos que firman** (hoy el nombre de un
  secretario o un rector se tacha como el de cualquiera).

La lista completa de tipos y sus reglas: [referencia técnica](referencia_tecnica.md#catálogo-de-tipos-y-reglas).

---

## 3. Cómo se detectan los datos

No hay una sola técnica: cada tipo de dato se encuentra mejor de una manera, y el anonimizador
combina varias. Lo que una no ve, lo ve otra.

- **Patrones con validación.** Muchos datos tienen una forma fija: un DNI son ocho cifras y una
  letra, un IBAN empieza por «ES» y lleva 22 cifras. Además, la letra del DNI y dos cifras del IBAN
  son un **dígito de control** calculado a partir del resto, así que se puede comprobar si el
  número es coherente. «48291736K» tiene la forma y la letra correcta: es un DNI. El dígito de
  control refuerza la detección, pero no la descarta: un DNI con una cifra mal leída sigue siendo
  un DNI.
- **Campos con etiqueta.** En formularios y fichas, la etiqueta dice qué es el valor: lo que sigue a
  «Nombre:», «Domicilio:» o «Teléfono:» es un nombre, una dirección o un teléfono. Funciona también
  en valenciano («Nom i cognoms:», «Domicili:»), con las etiquetas bilingües de los impresos de la
  Generalitat («COGNOMS / APELLIDOS») y con el valor en la línea de debajo.
- **Tablas.** En una tabla, la cabecera de la columna dice qué hay debajo: bajo «Beneficiario/a» o
  «Nombre y apellidos» van nombres, estén o no en el padrón («Oluwaseun Adeyemi»). En un PDF, donde
  una tabla son palabras colocadas en filas, las columnas se rehacen por la posición de las palabras.
- **Domicilios en una frase.** «Reside en C/ dels Tarongers, 3, bajo» o «amb domicili al carrer de
  la Séquia, 21»: el verbo de residencia dice que lo que sigue es un domicilio, aunque no lleve
  código postal.
- **Un modelo de lenguaje** que reconoce nombres de persona, de empresas y de lugares por el
  contexto de la frase («…comparece Pedro Albert Gil, vecino de…»), aunque no lleven etiqueta.
- **El padrón del INE.** Las listas oficiales de nombres, apellidos y municipios sirven para
  confirmar lo dudoso: si el modelo propone «Libre Designación» como nombre, no está en el padrón y
  se descarta; si propone «Pedro», sí. También comprueban que el código postal de una dirección
  corresponde a su municipio.
- **El filtro institucional.** Los documentos llevan los datos de contacto del propio ayuntamiento
  o de la entidad que los emite (teléfono de la centralita, dirección de la sede). No son datos
  personales y se dejan a la vista. El filtro los reconoce por estar en el membrete o el pie junto
  al nombre de la institución. Un dato con etiqueta de persona («Domicilio del interesado») nunca
  se aparta.
- **Conversaciones.** Los tickets de soporte y los correos tienen su propia forma: turnos que
  empiezan por «Usuario:» o «Soporte:», saludos y despedidas con el nombre de pila («Hola Eva»,
  «Un saludo, Emilio»), una firma sola en la última línea, citas con el día de la semana («el
  lunes día 1 de junio») y enlaces de reunión. El nombre tras el saludo se tapa en cualquier
  texto; la firma suelta y la fecha sin año, solo en un texto con forma de conversación, porque
  en un acta o una resolución una fecha sin año suele ser la de una norma y una línea suelta con
  mayúsculas, un título. «Usuario:» al principio de un turno es el que habla, no la etiqueta de un
  nombre de usuario, y un enlace de Zoom o Teams se tapa entero, como una contraseña: quien lo
  tiene entra en la reunión. La evaluación de 12.357 tickets reales contra la anotación de un
  modelo de lenguaje (28 de diciembre) señaló lo que aún se escapaba: el DNI escrito de otras
  formas (siete cifras, con la letra en minúscula o a medio tapar), los teléfonos entre
  paréntesis, los números de expediente de Segex (siete cifras y una letra que no cuadra como
  DNI), fechas con guiones, sellos de tiempo y horas, usuarios y contraseñas dentro de una frase
  («la contraseña es …») y nombres en firmas con otra forma (iniciales, mayúsculas, «A/A»). Y lo
  que se tapaba de más: aplicaciones (SECA, Edge), frases tras «firma» en minúscula, la palabra
  «DNI» tomada por pasaporte y un año seguido de una palabra tomado por matrícula.
- **Tolerancia a los errores del OCR.** Al leer un escaneo, el programa confunde a veces letras y
  cifras: lee la «B» final de un DNI como un «8», o la «O» de un IBAN como un «0». Esas confusiones
  típicas se tienen en cuenta: «48291736 8» tras la etiqueta «DNI» se reconoce como DNI porque el
  8 se parece a la B que exige el control. También se unen los teléfonos y cuentas partidos en dos
  líneas.

Una vez detectado un dato, se tacha **en todas sus apariciones** del documento, también donde por
sí solo no se habría reconocido (el nombre del interesado repetido sin etiqueta en un párrafo),
salvo en el contacto del ayuntamiento: el pie con su código postal se queda aunque un vecino viva
en el mismo municipio.

Detalle de cada vía: [referencia técnica](referencia_tecnica.md#detección).

---

## 4. Cómo se anonimiza un documento

### El recorrido

```mermaid
flowchart TD
    A["PDF de entrada"] --> B["Abrir y preparar:<br/>anotaciones y campos visibles<br/>pasan a la página"]
    B --> C{"Para cada página:<br/>¿tiene texto digital?"}
    C -- "Sí: página digital" --> D["Leer el texto<br/>directamente del PDF"]
    C -- "No, o es una imagen escaneada" --> E["Leer la imagen con OCR<br/>(MinerU y EasyOCR),<br/>enderezándola si está girada"]
    D --> F["Detectar los datos personales<br/>(patrones, etiquetas, modelo de lenguaje,<br/>padrón, filtro institucional)"]
    E --> F
    F --> G["Tachar: borrar el texto del PDF<br/>o sustituir los píxeles de la imagen"]
    G --> H["Volver a leer lo tachado<br/>(red de seguridad):<br/>lo que aún se lee, se tapa;<br/>lo ilegible, se tapa entero"]
    H --> I["Verificar el resultado<br/>y limpiar metadatos<br/>y contenido oculto"]
    I --> J["PDF anonimizado<br/>+ informe"]
```

Leído como texto: el PDF entra y se prepara; **cada página** se clasifica según tenga texto digital
o sea una imagen; las digitales se leen directamente y las escaneadas por OCR; en el texto leído se
detectan los datos; se tachan borrándolos de verdad; se vuelve a leer el resultado para tapar lo
que aún se vea; se verifica, se limpian los metadatos y sale el PDF con su informe.

### Tres tipos de documento, decididos página a página

- **Digital**: generado por ordenador (un Word guardado como PDF). El texto está dentro del fichero
  y se puede seleccionar. Se lee directamente, sin errores.
- **Escaneado**: una fotografía del papel. No tiene texto, solo imagen; hay que leerla con
  **OCR** (reconocimiento óptico de caracteres: un programa que «lee» la imagen y la convierte en
  texto).
- **Híbrido**: mezcla de los dos, que es lo habitual en un expediente real (un oficio digital con
  la copia escaneada de un DNI detrás).

La decisión se toma **página a página**: en un expediente híbrido, las páginas digitales conservan
su texto seleccionable y solo las escaneadas pasan por OCR. Si una página digital lleva una imagen
pegada (la foto de un DNI dentro de un oficio), la imagen se lee aparte.

Las **imágenes sueltas** (JPEG, PNG, TIFF) se tratan como una página escaneada, con todo lo que eso
supone, y salen en su mismo formato: un JPEG anonimizado es un JPEG con los datos tapados y sin
los datos de la cámara ni del GPS.

Una foto de móvil o un escaneo con la hoja torcida no se dan por ilegibles a la primera. Si ni girada
se lee, se endereza, se recorta la hoja del fondo corrigiendo la perspectiva y, si es texto claro
sobre oscuro, se prueba con los colores invertidos. Solo lo que sigue sin leerse se tapa entero, y
la pantalla dice por qué.

Los **documentos de Word** (.docx) salen como Word, sin barras: cada dato se sustituye por su tipo
(«[DNI]», «[NOMBRE]») y el resto del documento conserva su texto y su formato. Se revisa todo lo que
un Word guarda: cabeceras, pies, tablas, cuadros de texto y notas; se aceptan los cambios con
control de cambios y se quitan comentarios, propiedades, texto oculto y objetos incrustados; las
fotos que lleve dentro pasan por el mismo tratamiento que las imágenes, salvo las muy pequeñas (un
logo o el emblema de la cabecera), que se dejan como en un PDF. Si una imagen se tapa entera, el
aviso dice cuál («la imagen de la cabecera», «la imagen 2 del cuerpo»): un Word no tiene páginas.
Mientras se procesa, la pantalla enseña «parte 3 de 12 (imágenes y texto)». Los .doc antiguos se
rechazan con un mensaje que explica cómo guardarlos en el formato nuevo.

Los **textos** (.txt) y los **Markdown** (.md) salen en su mismo formato y en la misma codificación
en que llegaron, también las antiguas de Windows o de MS-DOS, que son las de muchos textos de la
administración: leerlas mal rompería las tildes y, con ellas, los nombres. Cada dato se sustituye
por su tipo, como en Word. En un Markdown la sintaxis no se toca (encabezados, listas, tablas,
enlaces, imágenes, código) y se revisa también dentro de los enlaces: un «mailto:» o una dirección
con un nombre o un DNI. Un texto no tiene metadatos: «solo quitar metadatos» lo devuelve igual y lo
dice.

Los **CSV** se tratan como una hoja de Excel, con la misma lógica de columnas (por la cabecera o
por lo que contienen, observaciones analizadas celda a celda, importes de personas y de
presupuestos de obra, casillas desmarcadas), y salen como el mismo CSV: mismo separador (punto y
coma, coma o tabulador), mismas comillas, misma codificación y mismos saltos de línea; solo cambian
los campos con datos.

Los **JSON** (.json) y **JSON Lines** (.jsonl, .ndjson: un JSON por línea) salen como el mismo
JSON: mismas claves en el mismo orden, mismas listas, misma codificación, mismo sangrado y mismos
saltos de línea; solo cambian los valores con datos, y la salida se comprueba antes de entregarla
(si no tuviera la misma forma, no se entrega). Las claves hacen de cabecera, en castellano,
valenciano o inglés, también juntas a la manera de un programa («fechaNacimiento»,
«last_name», «mobilePhone») o en plural: el valor bajo «dni» pasa a «[DNI]». Una clave que no dice
de quién es («nombre», «name») solo cuenta si el valor parece un nombre de persona, para no tapar el
nombre de un departamento o de un trámite. En una lista de objetos, una clave que no dice nada se
reconoce por lo que contienen sus valores, como una columna de Excel. Los textos largos
(observaciones, descripciones) se analizan enteros; los cortos, solo por lo que tiene forma fija.
Un número que es un dato (un teléfono, un código postal) pasa a ser el texto del marcador:
`"telefono": 676410293` sale `"telefono": "[TELÉFONO]"`; los demás números, los verdaderos y falsos
y los nulos no se tocan. Una clave que es en sí un dato (un DNI usado como clave) pasa a un
marcador numerado (`[DNI_1]`, `[DNI_2]`), para que dos claves no acaben iguales. Se rechaza el JSON
mal escrito (el aviso dice la línea y la columna del error), el que tiene más de 64 niveles unos
dentro de otros y el que tiene más valores de los que se revisan de una vez.

Las **hojas de Excel** (.xlsx) se tratan por columnas: la columna con datos personales (por el nombre
de su cabecera o, si no dice nada, por lo que contiene) conserva su cabecera y cada celda pasa a
llevar el tipo de dato entre corchetes; las columnas de texto libre se analizan celda a celda. Se
revisan también las hojas ocultas, las fórmulas que copian un dato, los comentarios, los nombres
definidos y las tablas dinámicas, que se eliminan porque guardan una copia de los datos. Lo que no
es una celda ni un párrafo también es contenido del fichero: listas desplegables, reglas de formato,
filtros, títulos de gráficos, textos dentro de fórmulas, nombres de marcador o de controles de Word.
Todo ese texto pasa por el mismo analizador. Las fechas y las direcciones web de una columna que
no es personal («Fecha de entrada», «Enlace») se sustituyen también si su casilla está marcada,
como en el PDF; si no se quieren tachar, se desmarca la casilla. Las columnas se reconocen también con abreviaturas
(«Nº documento», «F. Nac.»), en una ficha en vertical (rótulos en la primera columna) o repartidas
(una cuenta bancaria en entidad, oficina, DC y cuenta). Los
importes siguen la regla del PDF: los de una hoja que trata de personas pasan a «[IMPORTE]» (la suma
y la media se quedan con su valor; el máximo y el mínimo, no, porque señalan a una persona); los de
un presupuesto de obra, salvo que se desmarque su casilla. Como en el PDF y en el Word, un tipo
desmarcado se queda a la vista en toda la hoja: en su columna, en las fórmulas y en el texto libre.

### El OCR: dos motores

- **MinerU** es un modelo de inteligencia artificial que lee la página entera entendiendo su
  estructura: sigue el orden de lectura, distingue párrafos y tablas. Da un texto de calidad, sobre
  el que se buscan los datos.
- **EasyOCR** lee palabra por palabra y da la **posición exacta** de cada una en la imagen, que es lo
  que hace falta para saber dónde tachar.

Se usan los dos porque cada uno hace bien una parte: MinerU entiende mejor qué dice la página y
EasyOCR sabe mejor dónde está cada palabra. EasyOCR hace además la relectura de control y sustituye
a MinerU si no está disponible.

Las páginas escaneadas **giradas** (un folio escaneado de lado) se detectan porque el OCR devuelve
ruido; se prueban los otros giros y se elige el que da un texto con sentido.

### Eliminar el dato de verdad

Tachar no es pintar una barra negra encima. En un PDF, una barra pintada es un dibujo más, puesto
**sobre** el texto: el texto sigue debajo. Basta con seleccionarlo y copiarlo, o abrir el fichero
con otro programa, para recuperar el dato. Muchos casos de datos filtrados en documentos públicos
son exactamente eso.

Por eso el anonimizador **elimina** el dato:

- En una **página digital**, borra del fichero las letras que forman el dato. Donde estaba el texto
  queda un recuadro negro, pero debajo ya no hay nada que seleccionar ni copiar.
- En una **página escaneada**, sustituye los píxeles de la imagen donde estaba el dato por píxeles
  negros y reconstruye la página con esa imagen. El dato ya no existe en ninguna parte del fichero.

### Tratamientos especiales

- **Copias de DNI**: se tapan enteras, las dos caras. El reverso se reconoce por su zona de lectura
  mecánica (las líneas con «IDESP» y rellenos «<», que llevan el número y el nombre), aunque esté
  girado o el OCR la lea con algún signo de más. En una copia escaneada se intenta tapar solo la tarjeta, si el resto de la página se puede
  conservar; una foto o una imagen suelta de la tarjeta se tapa entera.
- **Autoliquidaciones** (impresos de tasas e impuestos): se tapan enteras; llevan datos personales
  y fiscales por toda la página.
- **Planos de obra**: solo se analiza el cajetín (el recuadro con el promotor, el arquitecto y la
  fecha); el dibujo se deja intacto.
- **Imágenes pegadas** en una página con texto: se leen por separado; si son la copia de un
  documento de identidad se tapan enteras; si llevan otro texto (un escrito escaneado), pasan por el
  mismo tratamiento que esa imagen dentro de un Word, y se tapan solo sus datos.
- **Códigos QR y de barras**: se leen y se tapan (un QR suele llevar dentro datos del documento).

Detalle: [referencia técnica](referencia_tecnica.md#tratamientos-especiales).

### La red de seguridad y el verificador

Después de tachar, el anonimizador **vuelve a leer** el resultado. En las páginas escaneadas, si
algún dato sigue leyéndose (porque una barra quedó corta, por ejemplo), se tapa en ese momento: es
la **red de seguridad**. En el documento entero, un **verificador** repasa el texto que se puede
extraer, los metadatos y el propio fichero en busca de datos que hayan sobrevivido; si encuentra
algo, el informe pide revisión manual. En Word y en Excel hace lo mismo: vuelve a leer el documento
entero, celda a celda y párrafo a párrafo, también lo que no se tocó, y lo pasa por el analizador.

Y una regla de prudencia: **lo que no se puede leer no se entrega sin revisar**. Una página
escaneada que el OCR no consigue leer, o que tarda demasiado, se tapa entera en lugar de entregarse
tal cual. El informe lo dice, página por página.

Detalle: [referencia técnica](referencia_tecnica.md#red-de-seguridad-y-verificación).

---

## 5. Seudonimización reversible

Además de anonimizar, el servicio puede **seudonimizar** un Word, un Markdown, un texto o un JSON: cambiar
cada dato personal por una etiqueta numerada (`[PERSONA_1]`, `[DNI_1]`) y guardar aparte, cifrada,
la tabla que dice qué dato hay detrás de cada etiqueta. Sirve para pasar un documento por un modelo
de lenguaje externo sin que vea los datos, y después devolverlos al texto que el modelo responde.

**Seudonimizar no es anonimizar**: con la tabla y su contraseña los datos se recuperan, así que el
documento con etiquetas sigue conteniendo datos personales (RGPD, artículo 4.5). La pantalla y el
informe lo dicen. Viene **desactivada** y se activa por configuración: el servidor del
ayuntamiento va sin HTTPS, y sin HTTPS la contraseña viaja sin cifrar por la red.

### El recorrido

```mermaid
flowchart TD
    A["El usuario sube el documento<br/>y escribe una contraseña<br/>(12 caracteres o más)"] --> B["El servidor convierte la contraseña<br/>en una clave y la olvida;<br/>la clave solo vive en memoria"]
    B --> C["Detectar los datos personales<br/>(la misma detección que al anonimizar)"]
    C --> D["Cada dato pasa a su etiqueta:<br/>el mismo dato, la misma etiqueta"]
    D --> E["Cifrar la tabla<br/>etiqueta → dato"]
    E --> F["Descargar el documento con etiquetas<br/>y la tabla cifrada (.tabla)"]
    F --> G["El usuario pasa el documento<br/>por el modelo de lenguaje"]
    G --> H["Pestaña «Recuperar datos»:<br/>la respuesta del modelo,<br/>la tabla y la contraseña"]
    H --> I["El servidor abre la tabla<br/>y devuelve los datos a su sitio,<br/>sin guardar nada"]
```

Leído como texto: el usuario sube el documento con una contraseña; el servidor la convierte en una
clave y no la guarda; detecta los datos igual que al anonimizar y cambia cada uno por su etiqueta;
cifra la tabla con la clave y entrega el documento con etiquetas y la tabla. El usuario pasa el
documento por el modelo de lenguaje y, con la respuesta, la tabla y la contraseña, recupera los
datos en la pestaña «Recuperar datos».

**Qué se queda en el servidor**: el original se borra al terminar; el documento con etiquetas y la
tabla, **siempre cifrada**, se guardan seis horas para descargarlos y se borran solos. La
contraseña no se guarda nunca, y la recuperación no guarda nada.

### Las etiquetas

- **Numeradas por tipo**, en el orden del documento: la primera persona es `[PERSONA_1]`, la
  segunda `[PERSONA_2]`; el primer DNI, `[DNI_1]`. En mayúsculas y sin tildes, porque un modelo
  puede quitarlas pero nunca las pone.
- **El mismo dato, la misma etiqueta**, aunque esté escrito distinto: «TERESA NAVARRO» y «Teresa
  Navarro», o «611 203 945» y «+34 611203945». Pero «Sra. López» y «María López Pérez» llevan
  etiquetas distintas: unir por error a dos personas cambiaría sus nombres al recuperar.
- **Lo que no es texto corrido** de un Word (controles de formulario, formas) lleva el marcador de
  su tipo (`[NOMBRE]`) y las imágenes se tapan: eso no se puede recuperar, y el informe dice
  cuántos datos son.
- **En un JSON**, un número que es un dato pasa a ser el texto de su etiqueta
  (`"telefono": "[TELEFONO_1]"`) y al recuperar vuelve a ser número, sin comillas; una clave que
  es un dato lleva también su etiqueta y vuelve igual. La vuelta deja el fichero byte a byte.
- **Las contraseñas no se guardan**: una contraseña, un PIN o una clave de acceso sale como
  `[CONTRASENA]`, sin número, y no entra en la tabla. Recuperarla no sirve para nada legítimo, y
  guardarla, aunque sea cifrada, sería hacer otra copia de una credencial. El informe dice cuántas
  se han suprimido y que no se pueden recuperar.

### La tabla y la contraseña

La tabla se cifra con **AES-256-GCM**, un cifrado estándar (el mismo que protege las páginas web
seguras): sin la contraseña es ilegible, y si alguien cambia un solo byte, se nota. La clave sale de la contraseña
con **scrypt**, un cálculo lento a propósito: probar contraseñas a ciegas cuesta mucho. **Si se
pierde la contraseña o la tabla, los datos no se recuperan**: nadie puede, tampoco el servicio. El
documento con etiquetas sigue sirviendo, pero ya solo con etiquetas.

### La recuperación

- **Exacta**: si se le da el documento con etiquetas tal cual salió, cada dato vuelve a su sitio
  como estaba escrito (en texto, Markdown y JSON, idéntico al original).
- **Tolerante**: con la respuesta del modelo, reconoce la etiqueta aunque la haya cambiado:
  `[Persona_1]`, `{PERSONA_1}`, `[PERSONA 1]`, `[PERSON_1]` o `**PERSONA_1**` vuelven a ser el
  nombre. No adivina: una etiqueta que no está en la tabla (`[PERSONA_9]`) se deja como está y se
  avisa, y «la persona 1 de la lista» es texto normal.

Medición: 23 documentos con 102 datos, ninguno queda a la vista, los 23 vuelven idénticos, y las
etiquetas alteradas de seis formas se recuperan todas.

Detalle: [referencia técnica](referencia_tecnica.md#seudonimización-reversible).

---

## 6. Metadatos

Un PDF lleva más información que la que se ve en la página: el autor y el programa con que se creó,
fechas, comentarios con el nombre de quien los escribió, marcadores, ficheros adjuntos, versiones
anteriores del documento guardadas dentro, y, en las fotos, el modelo del móvil, la fecha y las
coordenadas GPS de donde se hizo.

El principio es que **en el PDF entregado no queda nada oculto ni interactivo**: todo lo que se ve
ha pasado por el análisis, y lo demás se elimina. Las notas visibles y los campos de formulario
rellenos se integran en la página antes del análisis, para que lo que lleven se tache como el
resto; los comentarios, adjuntos, marcadores, metadatos de las fotos y versiones anteriores se
eliminan. Las fotos que se conservan pierden sus metadatos sin perder calidad.

**Solo quitar metadatos** es un segundo modo, para cuando el contenido puede publicarse tal cual:
la misma limpieza, sin analizar ni tachar nada. Los comentarios se eliminan (no se integran,
porque nadie revisa lo que lleven), los campos de formulario pasan a la página y el texto que no
se ve (en blanco sobre blanco, invisible o bajo una imagen, como la capa de OCR de un escaneado)
se quita. La pantalla y el informe dicen que el contenido NO se ha revisado, y la descarga se
llama `…_sin_metadatos.pdf`. En los dos modos, si el documento llevaba firma digital, se avisa de que deja de ser
válida.

**Seudonimizar** es un tercer modo, distinto de los otros dos y **desactivado por defecto**. Sirve
para pasar un documento de Word, Markdown, texto o JSON por un modelo de lenguaje (un resumen, una
traducción) sin que el modelo vea los datos personales. Cada dato pasa a una etiqueta numerada y
consistente —`[PERSONA_1]`, `[DNI_1]`: el mismo dato lleva siempre la misma etiqueta aunque cambie
de mayúsculas, tildes o puntuación— y, aparte, se entrega una **tabla** con el valor de cada
etiqueta, cifrada con una contraseña que pone el usuario (AES-256). En la pestaña «Recuperar
datos», el texto que devuelva el modelo, la tabla y la contraseña dan de vuelta el texto con los
datos reales; se reconocen las etiquetas aunque el modelo las haya cambiado de mayúsculas, les haya
quitado los corchetes o las haya traducido, y se avisa de las que no se pueden resolver, sin
adivinar. El servidor no guarda ni la tabla en claro ni la contraseña.

Seudonimizar **no es anonimizar**: quien tiene la tabla vuelve atrás, así que para el RGPD (artículo
4.5) el documento con etiquetas sigue conteniendo datos personales. Enviarlo a un modelo de
lenguaje externo necesita la misma base legal y el mismo contrato con el proveedor que enviar el
original; lo que el proceso no detecte llega al modelo; y el contexto («el concejal de Urbanismo»)
puede identificar a alguien sin ningún dato etiquetado. La pantalla lo dice al elegir el modo y en
cada resultado, y el informe lo lleva en su primera caja. Como la contraseña viaja en la petición,
el modo solo debe activarse con el servicio detrás de HTTPS.

Se comprueba con dos herramientas independientes del anonimizador, **ExifTool** y **qpdf**, que
examinan el fichero entregado y dicen qué queda. Sobre documentos preparados a propósito con toda
esa carga, en los tres tipos de documento, no queda nada.

Detalle y lista completa: [referencia técnica](referencia_tecnica.md#metadatos-y-contenido-oculto).

---

## 7. Privacidad del propio servicio

El anonimizador maneja documentos con datos personales, así que también tiene que cuidar los
suyos:

- **El original se borra** en cuanto termina el proceso.
- **El resultado se guarda seis horas** para poder descargarlo y después se borra solo. Al
  arrancar, el servicio borra lo que hubiera quedado de una ejecución anterior.
- **El servidor no guarda el nombre del fichero** (suele llevar el del interesado), y el informe de
  un trabajo no incluye los datos encontrados, solo cuántos y de qué tipo.
- **Los registros no guardan datos personales**: no se escribe texto de los documentos, y un filtro
  tapa por si acaso cualquier DNI, teléfono, correo o cuenta.
- **La tabla de seudónimos no se guarda en claro**: se cifra con la contraseña del usuario en
  cuanto se genera y se borra con el documento. La contraseña no se guarda ni se registra; solo la
  clave derivada vive en memoria mientras el documento espera su turno.
- **No hay usuarios ni contraseñas**, por decisión del proyecto: el servicio está pensado para una
  red interna a la que solo llega quien debe usarlo, o para ponerle la autenticación delante en el
  servidor web del ayuntamiento. Por la misma razón no existe un listado de documentos: para
  descargar uno hay que conocer su identificador.

Detalle: [referencia técnica](referencia_tecnica.md#retención-registro-y-acceso).

---

## 8. Interfaz y API

**La página web** (en la dirección del servicio) permite:

- subir uno o varios documentos a la vez (hasta 10 por tanda, de hasta 200 MB y 300 páginas cada
  uno);
- elegir qué tipos de dato ocultar, por grupos o uno a uno, o solo quitar los metadatos;
- seguir el avance de cada documento página a página;
- **parar** un documento y quedarse con las páginas ya hechas, o **eliminarlo** sin descargar nada;
- descargar el resultado, un **informe en PDF** para leer y el informe técnico (JSON).

Cada campo de contraseña (la de la tabla al seudonimizar, su repetición y la de «Recuperar datos»)
lleva un **ojo** para verla u ocultarla. Va con el teclado, el lector de pantalla dice «Mostrar
contraseña» u «Ocultar contraseña» según lo que hará, y la contraseña se vuelve a ocultar al
enviar, al cambiar de pestaña y cuando la página deja de verse.

El informe en PDF está escrito para quien no sabe informática. Empieza por si hay que revisar algo
y qué; después cuántos datos de cada tipo se han ocultado, un mapa de páginas (con datos, sin
datos, a revisar, tachadas enteras) y en qué página está cada uno, las páginas tachadas enteras y
por qué, y los metadatos eliminados. **No lleva ningún valor** de los datos ocultados ni el nombre
del fichero: solo la fecha, el número de páginas y el identificador del trabajo, porque se
descarga y puede acabar en cualquier sitio.

**Cada instalación pone su nombre y su contacto** sin tocar el programa: el título, la
institución, a quién avisar cuando algo falla (con correo, teléfono y web), la red desde la que se
usa, un aviso, un enlace a la guía y un logo van en un fichero, `interfaz.toml`, en una carpeta que
se monta en el contenedor. Se relee al cambiarlo, sin reiniciar. Es solo presentación: no cambia
nada de cómo se anonimiza. Un fichero mal escrito no tumba el servicio: lo que no vale vuelve a su
valor por defecto y el registro dice qué y por qué. Y lo que se lee del fichero se muestra siempre
como texto, nunca como HTML, para que no se pueda colar nada en la página.

La página no necesita internet. Del documento, el navegador solo recuerda el nombre del fichero,
para que al volver a la página la lista diga cuál es, y solo mientras el documento sigue en el
servidor: lo borra cuando caduca a las seis horas, al pulsar Eliminar o cuando el servidor dice que
ya no existe. El nombre nunca llega al servidor.

**La API** (interfaz para otros programas) ofrece lo mismo: subir un documento a una cola
(`POST /jobs`, con `?treatment=metadata_only` para solo quitar metadatos), consultar su estado
(`GET /jobs/{id}`), descargar el resultado, el informe técnico o el informe en PDF
(`GET /jobs/{id}/report.pdf`), pararlo o eliminarlo, consultar el catálogo de tipos
(`GET /entity-types`) y comprobar el estado del servicio (`GET /health/ready`). Su documentación
interactiva está en `/docs`.

Detalle: [interfaz](referencia_tecnica.md#interfaz-web) y [API](referencia_tecnica.md#api).

---

## 9. Evaluación

### Documentos de prueba

No se puede medir la calidad con documentos reales: habría que saber de antemano dónde está cada
dato personal, y no se pueden compartir. Por eso se usa un **corpus sintético**: documentos
administrativos generados por ordenador con datos inventados, de los que se sabe exactamente qué
datos llevan y dónde (la «verdad de referencia»).

Hay tres corpus, uno por tipo de documento: **400 digitales, 28 escaneados y 24 híbridos**. Se
miden por separado porque cada uno sigue un camino distinto y falla de manera distinta: si se
sumaran, los 400 digitales taparían lo que pasa en los escaneados, que son los difíciles.

### Qué se mide

- **Precisión**: de todo lo que el anonimizador tacha como dato personal, qué parte lo es de verdad.
  Baja cuando tacha de más.
- **Recall** (exhaustividad): de todos los datos personales que hay, qué parte encuentra. Baja
  cuando se le escapan datos.
- **F1**: un solo número que combina los dos; solo es alto si los dos lo son. Va de 0 a 1.

Se cuenta de dos maneras. **Por valor**: cada dato distinto de un documento cuenta una vez (un DNI
que aparece tres veces es un dato), porque una vez detectado se tachan todas sus apariciones. **Por
aparición**: cada vez que aparece; es más estricta.

### La lectura de barras: mirar el PDF entregado

Las cifras anteriores comparan la **lista** de datos que el anonimizador dice haber encontrado con
la lista de los que había. Pero que un dato esté en la lista no garantiza que haya quedado tapado:
una barra puede quedar corta o desplazada, o tapar el dato de al lado. Durante el proyecto pasó, y
las cifras no lo veían.

Por eso se añadió la **lectura de barras**: se abre cada PDF entregado, se intenta leer cada dato de
la verdad de referencia y se cuenta cuántos siguen legibles (**fugas**). Es la prueba de lo que de
verdad recibe quien abre el documento.

Detalle de cómo se cuenta y cómo se mide: [referencia técnica](referencia_tecnica.md#evaluación).

### Usuario y contraseña: su propio banco

El corpus sintético no lleva contraseñas, así que el usuario y la contraseña se miden con un banco
aparte, con datos inventados: 33 casos en castellano y valenciano (con etiqueta en la misma línea o
en la siguiente, en la frase, correo como usuario, PIN, códigos de activación) y dos tablas, más las
trampas que no deben tocarse («Usuario registrado», «la contraseña debe tener 8 caracteres»). Se
genera en PDF digital, PDF escaneado, Word, texto, Excel y CSV, y se mide leyendo la salida.

Resultado (03-12-2026): **35 de 35 secretos tapados** en PDF digital, escaneado, Word y texto, y
**10 de 10** en Excel y CSV, sin ninguna fuga. Ninguna palabra de más en digital, Word, texto,
Excel ni CSV. En el escaneado, cuando el motor de posición no sitúa el valor exacto dentro de la
línea leída, tapa la línea entera, y con ella la etiqueta o el resto de la frase (30 palabras en
todo el banco): sobra, pero no se escapa nada. Los tres corpus de PDF, los de Word, Excel, CSV,
texto, imágenes y seudonimización y la lectura de barras dieron lo mismo que la referencia c10.

### JSON: su propio corpus

El JSON se mide con 16 ficheros inventados: una ficha de expediente, listados de solicitantes en
castellano, valenciano e inglés, claves que no dicen nada, números que son datos, claves que son
datos, textos libres, credenciales, caracteres escapados, «nombre» de cosas que no son personas, un
JSON Lines, uno sin datos, uno con una casilla desmarcada y dos que hay que rechazar (mal escrito y
demasiado profundo). Se mira la salida: que sea el mismo JSON, qué datos quedan, qué texto
legítimo cambia, que cada clave lleve su marcador, que «solo quitar metadatos» lo deje igual y,
en seis de ellos, que seudonimizar y recuperar devuelva el fichero byte a byte.

Resultado (04-12-2026): **161 de 161 datos tapados**, ninguno de los 35 textos legítimos
cambiado, **52 de 52 claves** con su marcador o intactas según toque, el mismo JSON en todos, el
fichero sin datos idéntico, las **6 vueltas exactas** y los 2 rechazos con su aviso. Añadir las
claves en inglés a la lista que comparten Excel, CSV y JSON no cambia nada en los corpus de Excel
y CSV.

---

## 10. Métricas

Medición de referencia (**c13**), 22 de diciembre de 2026 (el banco y la lectura de barras, el 27):

| Documentos | F1 por valor | Precisión | Recall | F1 por aparición |
|---|---|---|---|---|
| Digitales (400) | **0,956** | 0,927 | 0,986 | 0,953 |
| Escaneados (28) | **0,946** | 0,943 | 0,950 | 0,911 |
| Híbridos (24) | **0,934** | 0,942 | 0,927 | 0,903 |
| **Media** | **0,945** | | | 0,922 |

La media es **aritmética**: cada tipo de documento pesa lo mismo, por la razón de la sección
anterior.

Frente a c10 (2 de diciembre, la referencia anterior), los digitales suben de 0,953 a 0,956: un
organismo («Ayuntamiento de…», «Ajuntament de…», «Diputación de…») o un cargo ya no entra en un
nombre de persona, y el municipio que sigue a «Ayuntamiento de» no se toma por apellido. Tachan 30
textos de más menos (28 de ellos nombres), dejan sin tapar 2 nombres menos, no aparece ningún error
nuevo y el texto tachado de más baja de 2.897 a 2.536 caracteres. Los híbridos quedan igual. Los
escaneados bajan de 0,947 a 0,946 por un solo texto: el número de expediente de un contrato, que el
OCR lee mal y el corpus no marca como dato, se tapa ahora como expediente (no queda nada a la
vista). c13 recoge también lo de los tickets de soporte en texto plano, que los PDF no tienen.

Frente a c8 (18 de noviembre), c10 subió los digitales de 0,952 a 0,953:
detectan 4 NIE más (un NIE válido ya no se pierde cuando otra detección lo pisa) y tachan 12
nombres de más menos (los cargos, como «Teniente de Alcalde», ya no se toman por personas).
Escaneados e híbridos quedan igual. Frente a c4 (19 de octubre), los digitales tachan 45 nombres
de más menos. El F1 por aparición de los escaneados baja de 0,915 a 0,912 desde el 3 de noviembre:
una aparición de un dato pasa de tapada entera a tapada en parte.

Evolución de la media del F1 por valor, desde la primera medición, antes de las mejoras:

| Línea base | c1 | c2 | c3 | c4 | c8 | c10 | c13 |
|---|---|---|---|---|---|---|---|
| 0,839 | 0,913 | 0,937 | 0,944 | 0,944 | 0,945 | 0,945 | **0,945** |

El mayor salto fue el de los documentos híbridos, que al principio se trataban como digitales y
no se leían sus páginas escaneadas. c4 no buscaba subir la media sino cubrir casos que el corpus no
tenía (imágenes pegadas, formularios, páginas giradas, dos columnas), sin perder nada. Entre c4 y
c8 el trabajo fue sobre todo Word, Excel, texto y CSV; en los PDF solo cambió lo que se toma por
nombre de persona. c10 recoge lo que enseñó el acta de un pleno (copias de DNI e imágenes pegadas,
tablas de personas, cargos), y c13 lo de los tickets de soporte y los membretes de los organismos.
c4, c8 y c10 quedan en la evolución como referencias históricas.

**Lectura de barras** (porcentaje de datos tapados en el PDF entregado):

| Documentos | Tapado | Fugas |
|---|---|---|
| Digitales (muestra de 100) | 99,2 % | 13 |
| Escaneados (28) | 99,7 % | 1 |
| Híbridos (24) | 98,7 % | 6 |

De las 20 fugas, **8 son datos personales de verdad**: domicilios de particulares escritos dentro
de una frase. Las demás son el domicilio social de la empresa o universidad empleadora (un contacto
institucional que los documentos de prueba marcan como personal) y un domicilio de un contrato
escaneado que la lectura no puede clasificar. El nombre del secretario que firmaba un certificado,
que se leía hasta c10, ya queda tapado, y las dos fechas de un certificado escaneado que se leían en
c4 también.

Además de los corpus, se comprueba que no queda ningún dato a la vista en una batería de 107
formatos reales de teléfonos y direcciones, sin tomar por dato ninguna de 23 trampas (importes,
números de expediente…), y en documentos construidos con lo más difícil (copias de DNI giradas,
con sellos, dentro de expedientes).

El informe de calidad completo, para quien no ha seguido el trabajo, está en
[`evaluation/informe_final.html`](../evaluation/informe_final.html).

### Detectores alternativos evaluados

En diciembre de 2026 se estudiaron dos detectores que podrían ofrecerse como alternativa en la
interfaz.  Ninguno se adopta.  El servicio sigue con `es_core_news_md` y todas sus capas.

**Redact (Desert Ant Labs)** se descartó sin medirlo, por la licencia:
- no es libre, y hay que aceptar un contrato al descargarlo;
- llama a su servidor de licencias;
- el uso sin red y por lotes exige un contrato aparte;
- no tiene valenciano ni catalán.

**Presidio de serie** se midió con el mismo evaluador y los mismos corpus que c13, sobre el
texto plano de cada documento.  Se probaron todos los reconocedores que Presidio trae para
castellano con tres modelos de NER:
- `es_core_news_md`, el actual;
- `es_core_news_lg`, el grande de spaCy;
- `Davlan/xlm-roberta-base-ner-hrl`, de transformers.

«Nuestro analizador» es el del servicio sobre ese mismo texto, la comparación justa.  En los PDF
digitales:

| Configuración | F1 por valor | Datos tapados | ms por documento | Memoria |
|---|---|---|---|---|
| **c13** (servicio completo) | **0,956** | — | — | — |
| Nuestro analizador, mismo texto | 0,873 | 93,9 % | 121 | 981 MB |
| Presidio + `es_core_news_md` | 0,392 | 53,3 % | 71 | 1.245 MB |
| Presidio + `es_core_news_lg` | 0,368 | 54,3 % | 74 | 1.797 MB |
| Presidio + transformers | 0,403 | 43,9 % | 738 | 1.983 MB |

Datos tapados en los demás corpus, aunque el tipo no coincida.  c13 los tapa todos en los cinco:

| Corpus | Nuestro analizador | Presidio + `md` | Presidio + `lg` | Presidio + transformers |
|---|---|---|---|---|
| Word | 90,2 % | 52,9 % | 51,0 % | 45,1 % |
| Excel | 98,2 % | 73,3 % | 71,0 % | 51,1 % |
| CSV | 97,4 % | 73,7 % | 74,2 % | 52,1 % |
| Texto | 100 % | 60,8 % | 60,8 % | 56,9 % |
| JSON | 89,4 % | 63,1 % | 64,4 % | 46,2 % |

Por qué no se sigue:
- **Le faltan tipos.**  Presidio no tiene direcciones, código postal, fecha de nacimiento,
  expedientes, NSS, pasaporte, CIF ni matrículas.
- **Personas.**  Su F1 en personas queda entre 0,47 y 0,52, frente a 0,890.  Toma por personas
  organismos, cargos y textos en mayúsculas.
- **Valenciano.**  Con los modelos de spaCy, en los documentos en valenciano solo el 27 % de lo
  que marca como persona lo es.
- **Lo que hace bien ya lo hacemos.**  Solo iguala o mejora un poco a c13 en DNI y NIE.
- **Modelo grande.**  Como `es_core_news_lg` mejoraba algo las personas, se midió también
  nuestra pipeline completa con él.  El PDF digital baja de 0,9556 a 0,9548 y 10 contratos pasan
  a pedir revisión manual.  En Word tapa un texto que no es un dato.  Los demás corpus quedan
  igual, y la imagen crecería 600 MB.

Si se vuelve a buscar otro detector, lo que valdría la pena probar es un NER entrenado en
catalán (`projecte-aina/roberta-base-ca-v2-cased-ner`, Apache-2.0), añadido a nuestras capas.
El script para repetir la prueba, qué hay que descargar y el diseño de cómo sería la opción en
la interfaz están en [`evaluation/presidio/LEEME.md`](../evaluation/presidio/LEEME.md).

---

## 11. Despliegue

El anonimizador se entrega como una **imagen Docker**: un paquete que lleva dentro el programa, sus
librerías y los modelos de inteligencia artificial, y que se arranca con una orden. **No necesita
internet**: no descarga nada al arrancar (se ha probado sin red). Usa una tarjeta gráfica (GPU) de
NVIDIA del servidor, elegida por configuración; sin ella funciona, pero los escaneados no son
viables. Viaja como un fichero de unos 6,6 GB con su huella para comprobar que llega entero.

Los pasos para instalarlo y configurarlo están en el [README](../README.md#despliegue-con-docker);
las decisiones técnicas del despliegue, en la [referencia técnica](referencia_tecnica.md#despliegue).

---

## 12. Limitaciones conocidas

- **Domicilios dentro de una frase.** Un domicilio escrito en mitad de un párrafo («domiciliado en
  Ctra. de España, 60, Entresuelo Centro, 08002 Barcelona») puede quedar sin detectar, con su
  código postal. Son las únicas fugas de datos personales de verdad en la medición de referencia (8 de 21).
- **Documentos de prueba sintéticos.** Las cifras se han medido sobre documentos generados; con
  expedientes reales, sobre todo escaneados de mala calidad, pueden ser peores.
- **Tipos sin medir.** Algunos tipos se detectan pero no aparecen en los documentos de prueba, así
  que su calidad no está medida: referencia catastral, filas de tabla, número de serie de
  certificado, tarjeta de crédito, tarjeta sanitaria, póliza y número de registro. El usuario y la
  contraseña se miden aparte, con su banco de pruebas (sección 9).
- **Contraseñas sin etiqueta.** Una contraseña suelta, sin su etiqueta ni su columna, no se
  detecta: no hay forma que la distinga de cualquier otra palabra. Y en una frase, una contraseña
  que es una palabra del diccionario («su contraseña es girasol») tampoco.
- **JSON.** Solo JSON estándar: con comentarios o comas al final (JSON5, JSONC) se rechaza y se
  dice dónde. Un identificador numérico («id», «userId» con un número) no se toma como dato, y un
  valor bajo una clave genérica («nombre») que no parece una persona se queda; un texto corto que
  no está bajo ninguna clave reconocible solo se tapa si tiene forma fija (DNI, teléfono, correo).
  Una clave que es un dato lleva marcador numerado también al anonimizar, para que el JSON siga
  siendo válido.
- **Cargos que firman, pendiente de decisión.** Hoy se tachan como cualquier nombre. Si se decide
  dejarlos visibles, tendrá que ser con una regla que distinga cargo de particular, no por la
  posición en la página.
- **Tickets de soporte.** Un apellido común escrito en minúscula detrás del nombre («Antonio
  Ferrer lopez») no se une al nombre, porque «lopez» es también palabra del diccionario; uno raro
  sí («Antonio Minguez carrion»). La ciudad detrás de la hora de una cita («1 jun 2026 11:00
  Madrid») no se tapa. La firma suelta y la fecha sin año ni día de la semana solo se tapan en un
  texto con forma de conversación: en otro documento se quedan como antes. Un número de expediente
  que el OCR lee mal («CTM2621») se tapa como expediente aunque el corpus de prueba no lo cuente
  como dato: es el único texto que c13 tapa de más en los escaneados.
- **Lugar de nacimiento.** Solo se reconoce cuando va tras su etiqueta («Lugar de nacimiento:»).
- **Rótulos tachados de más.** Cuando un rótulo sin dos puntos va seguido del dato en la línea de
  debajo («NIF / DNI del titular» y el número debajo), puede tacharse también parte del rótulo. Se
  pierde texto que no es personal, no se filtra nada. En fotos y escaneados, cuando no se puede
  asegurar dónde empieza el dato dentro de una línea, la barra se come la etiqueta («DNI:»,
  «DIRECCIÓN:») antes que dejar a la vista parte del dato: es el lado prudente, aceptado.
- **Carnets con poco texto decorativo.** Un carnet de fondo oscuro con letras decorativas y poco
  texto puede no leerse ni con los colores invertidos y salir tapado entero. Es el fallo seguro y se
  acepta: relajar la regla de qué es legible dejaría pasar por texto el ruido de una página girada.
- **Varios nombres seguidos en una fila**, separados por un solo espacio: solo se detecta el último.
- **Membrete de documentos escaneados.** El teléfono de la centralita puede salir tachado aunque es
  institucional, y un código postal compartido por el destinatario y la institución se tacha en los
  dos sitios.
- **Nombres dudosos.** El filtro con el padrón no se aplica a todos los nombres que propone el modelo
  de lenguaje: algunas frases institucionales o nombres de calle pueden tacharse como si fueran
  personas.
- **Marcas de agua.** En algunos documentos con marca de agua aparece un tachado grande que tapa
  contenido que no es personal.
- **Planos de obra.** Si no se encuentra el cajetín, la página se entrega intacta y se avisa para
  revisarla a mano. La fecha del cajetín puede leerse mal; falta comprobarlo con más planos reales.
- **Accesibilidad.** El PDF entregado pierde la estructura que usan los lectores de pantalla,
  porque esa estructura guarda copias del texto que sobrevivirían al tachado. Es una decisión de
  seguridad con un coste: la normativa de accesibilidad también se aplica a los PDF que el
  ayuntamiento publique en su web. Queda pendiente valorar si se puede conservar la estructura
  vaciando solo esas copias.
- **Metadatos que no se limpian.** Las imágenes en formatos poco habituales (JPEG 2000) o
  incrustadas de forma poco común conservan sus metadatos; no se han visto en ningún documento de
  prueba. El perfil de color de una foto se conserva y puede nombrar el modelo del dispositivo.
- **Sin GPU.** El servicio arranca, pero cada página escaneada tarda más que el tiempo máximo de
  lectura y sale tapada entera.
- **Velocidad.** Una página escaneada girada tarda unos 20 segundos más; un expediente escaneado de
  cientos de páginas lleva horas.
- **Sin usuarios ni contraseñas, y trabajos en memoria.** La protección depende de la red; si el
  servicio se reinicia, los documentos que estaban en cola o en proceso se pierden y hay que volver
  a subirlos.
