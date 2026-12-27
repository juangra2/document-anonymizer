# Evolucion de las metricas de los PDF

`transicion_contabilidad.json` lleva cada medicion, desde la linea base del
28-09-2026 hasta la referencia vigente (`evaluation/reference/`): F1 por valor y
por aparicion, precision, recall, sobre-redaccion y lectura de barras de cada
corpus.  Es lo que lee el informe final (`evaluation/informe_final.py`) para su
tabla de evolucion.  Los resultados completos de cada medicion no se guardan: los
de la referencia vigente estan en `evaluation/reference/`, y una medicion vieja
se puede repetir con el codigo de su commit.

La linea base (28-09-2026, antes del arreglo unificado) se midio con 400 digitales,
32 escaneados y 26 hibridos; los 26 hibridos iban desviados al camino digital, que
es el defecto que el arreglo elimino.

## Como se cuenta

Desde el 06-10-2026, por valor y con paginas en negro.  El evaluador cuenta ahora cada valor UNA vez por documento ("¿se detecto este
valor?"), no aparicion por aparicion; si cada aparicion queda tapada lo mide la
lectura de barras.  Y un valor que solo aparece en paginas que salen enteras en
negro (>= 90 % de pixeles oscuros en la salida) cuenta como detectado.  Ademas
quedan fuera los defectos conocidos del corpus —el telefono "(618) 741-017" y
los 10 QR fantasma del hibrido—, listados con lo que hay que corregir en el
generador y la exclusion que hay que quitar al regenerar en UN solo sitio:
`evaluation/defectos_corpus.py`.  Desde este cambio el evaluador guarda en cada
resultado la lista de detecciones y las paginas en negro, asi que las proximas
medidas se recuentan exactas, no reconstruidas.

Y una deteccion que es una VARIANTE de un dato ya detectado exacto ("Luis
Molina Medina NIF /" junto a "Luis Molina Medina") no cuenta como falso
positivo: es el mismo dato con el limite mal.  Si es mas larga que el dato, la
barra se come lo de al lado: eso se cuenta como SOBRE-REDACCION y se publica al
lado del F1, porque es justo la queja del ayuntamiento.

La tabla guarda los dos numeros:

| | F1 por aparicion | F1 por valor | sobre-redaccion |
|---|---|---|---|
| **linea base** (antes del arreglo, reconstruida) | | | |
| digital | 0.9276 | 0.9262 | >= 69 |
| escaneado | 0.8495 | 0.8718 | — |
| hibrido | 0.7065 | 0.7179 | >= 1 |
| media | 0.8279 | 0.8386 | |
| **c1** (06-10-2026: zxing + CSV) | | | |
| digital | 0.9363 | 0.9376 | 390 (2891 caracteres) |
| escaneado * | 0.8559 | 0.8822 | 15 (78) |
| hibrido | 0.8690 | 0.9197 | 19 (184) |
| media | 0.8871 | 0.9132 | |
| **c2** (07-10-2026: todo lo de c1 y ademas bucle de MinerU, DNI con la letra leida como cifra, IBAN y correo por su forma, filtro institucional en los dos caminos, contacto en cabecera y pie, telefonos con puntos y prefijo, expediente/registro, direcciones en prosa y en varias lineas, Pg. y Partida) | | | |
| digital | 0.9352 | 0.9366 | 390 (2891) |
| escaneado | 0.9157 | 0.9486 | 15 (78) |
| hibrido | 0.8778 | 0.9267 | 19 (184) |
| media | 0.9096 | 0.9373 | |
| **c3** (14-10-2026: c2 y ademas barrido de todas las apariciones en el digital, texto de menos de 2 puntos fuera, cabecera y pie con mas tipos y con nombres, etiquetas de dato personal en el filtro institucional, pasaporte pegado, salto de linea a mitad de direccion) | | | |
| digital | 0.9470 | 0.9499 | 403 (2988) |
| escaneado | 0.9157 | 0.9486 | 15 (78) |
| hibrido | 0.8885 | 0.9330 | 20 (197) |
| media | 0.9171 | 0.9438 | |
| **c4** (19-10-2026: c3 y ademas imagenes pegadas leidas recortadas, formularios (registro, recibo, CSV, importe, lugar de nacimiento), celdas de MinerU, paginas giradas, dos columnas, firmas en fila, telefono partido) | | | |
| digital | 0.9471 | 0.9498 | 381 (2897) |
| escaneado | 0.9149 | 0.9474 | 15 (78) |
| hibrido | 0.9028 | 0.9345 | 20 (197) |
| media | 0.9216 | 0.9439 | |
| **c8** (18-11-2026, nueva referencia: c4 y ademas titulos en mayusculas, nombre tras un rotulo, palabras comunes que no son nombres, identificadores con guiones bajos y ficheros con extension) | | | |
| digital | 0.9490 | 0.9521 | 381 (2897) |
| escaneado ** | 0.9122 | 0.9474 | 14 (73) |
| hibrido | 0.9033 | 0.9345 | 20 (197) |
| media | 0.9215 | 0.9447 | |
| **c10** (02-12-2026, nueva referencia: c8 y ademas lo del acta de un pleno: copia de DNI pegada, imagen pegada como en Word, columnas de persona, DNI/NIE validos siempre, domicilio tras verbo de residencia, cargos, barrido que respeta el codigo postal del pie institucional) | | | |
| digital | 0.9501 | 0.9533 | 381 (2897) |
| escaneado | 0.9122 | 0.9474 | 14 (73) |
| hibrido | 0.9033 | 0.9345 | 20 (197) |
| media | 0.9219 | 0.9451 | |
| **c13** (22-12-2026, nueva referencia: c10 y ademas los tickets de soporte en texto plano y, en los PDF, organismos y cargos que no entran en un nombre ni dejan el municipio como apellido) | | | |
| digital | 0.9525 | 0.9556 | 326 (2536) |
| escaneado | 0.9113 | 0.9462 | 14 (73) |
| hibrido | 0.9033 | 0.9345 | 18 (178) |
| media | 0.9224 | 0.9454 | |

Todas las filas recontadas el 07-10-2026 con el evaluador actual (incluidas las
exclusiones domicilio_institucional y lugar_infraccion_sin_etiquetar), asi que
son comparables entre si.

\* 2 escaneados de c1 agotaron el tiempo por pagina con la maquina cargada; la
fila lleva su repeticion con la maquina libre.

\*\* El F1 por aparicion del escaneado baja de 0.9149 a 0.9122 desde c6
(03-11-2026, entre c4 y c8): un dato pasa de acierto exacto a parcial; el F1
por valor no cambia.  c8 no se recuenta: ya se midio con el evaluador actual.

Como leerlo: la mejora del pipeline es la diferencia entre filas de la misma
columna; la de la contabilidad, la diferencia entre columnas de la misma fila.
La linea base se reconstruyo desde los FN/FP que guardo, sin la lista de
detecciones: perdia las variantes, asi que su sobre-redaccion es una cota
inferior.  c1 es la primera medida exacta.  Una version anterior de esta tabla
daba para c1 una precision por valor inflada: la reconstruccion ponia el texto
exacto de la etiqueta y borraba las variantes, que entonces contaban como
falsos positivos.
"Por aparicion" ya no es exactamente el F1 guardado (0.924 en digital) porque
incluye las exclusiones de defectos del corpus.
