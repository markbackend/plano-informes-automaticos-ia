# Informes automáticos desde Excel, Sheets o SQL con resumen de IA

Genera el informe periódico de una empresa (ventas, cobranzas, stock, gastos) a partir de sus datos, lo arma en
**PDF y Word** con indicadores, comparación contra el período anterior, rankings y gráficos, le agrega un
**resumen escrito por IA** y lo **manda por email** en el horario que se configure. Cada ejecución queda en un
historial.

La IA no calcula nada: los números los calcula Python con `Decimal` y la IA solo redacta con esos números. Antes
de usar el texto, el sistema **verifica cada cifra** contra los datos; si la IA inventa o redondea mal un número,
o dice "subió" cuando bajó, el texto se descarta y se usa un resumen armado sin IA.

Python 3.12. Sin pandas: lectura con `csv` / openpyxl / Google Sheets API / SQLAlchemy, gráficos con
matplotlib, PDF con reportlab y Word con python-docx.

## Para qué tipo de cliente

Pymes que hoy arman el informe a mano todos los meses: copian datos de un Excel o del sistema de gestión, hacen
tablas dinámicas, pegan gráficos en un Word y escriben dos párrafos para el dueño o los socios.

Pedidos reales de Workana que cubre:

- "Automatizar el reporte mensual de ventas que hoy hacemos en Excel"
- "Agente de IA que procese los datos de la empresa y genere informes"
- "Dashboard / informe semanal por email desde Google Sheets"
- "Reporte PDF automático desde nuestra base de datos (MySQL/PostgreSQL) con un resumen ejecutivo"
- "Que todos los lunes llegue a gerencia un resumen de la semana"

## Qué hace

- **Fuentes**: CSV (como lo guarda Excel en Windows: `cp1252` o UTF-8, separador `;` o `,`, detectados solos),
  Excel `.xlsx`, una pestaña de **Google Sheets** (cuenta de servicio) o una **consulta SQL** (PostgreSQL, MySQL,
  SQL Server, SQLite: cualquier base que soporte SQLAlchemy).
- **Limpieza**: columnas por nombre (sin importar mayúsculas ni acentos), montos argentinos (`$ 1.234,50`,
  negativos entre paréntesis), fechas `dd/mm/aaaa` (nunca mes/día) o números de serie de Excel/Sheets, filtros
  (ej.: sin ventas anuladas) y filas repetidas por clave. Las filas con datos inválidos no frenan el informe: se
  descartan y se listan en la sección "Calidad de los datos" con el número de fila como lo ve el cliente en Excel.
- **Indicadores configurables en YAML** (sin tocar código): suma, cantidad, promedio, máximo, mínimo, cantidad de
  distintos, divisiones entre indicadores (ticket promedio, % cobrado en efectivo), cada uno con filtros propios.
  Comparación automática con el período anterior (variación %; en puntos porcentuales si el indicador ya es un %).
- **Tablas**: rankings (top productos, vendedores, categorías) con participación sobre el total y fila "Otros", y
  series por día / semana / mes alineadas con el período anterior.
- **Gráficos**: líneas, barras y barras horizontales, con los ejes en formato argentino.
- **Períodos**: día, semana (lunes a domingo), mes, trimestre o año, en hora de Argentina. Por defecto el último
  período completo (el 1/11 se manda octubre).
- **Resumen con IA**: Claude (Anthropic), OpenAI o compatible, o ninguno. Verificación de cifras + 1 reintento
  diciéndole qué estaba mal + resumen de respaldo sin IA.
- **Email** por SMTP (STARTTLS o SSL) con PDF y Word adjuntos, o modo simulado que guarda el `.eml`.
- **Programación**: `python -m informes programados` lo llama el Programador de tareas de Windows o cron cada
  hora; manda lo que corresponda y **nunca manda dos veces el mismo período**. Si la PC estuvo apagada, se pone
  al día en la siguiente corrida.
- **Historial** en SQLite: qué se generó, con qué números, si el resumen fue de IA o de plantilla, a quién se
  envió y cuándo.

## Estructura

```
informes/
  cli.py            comandos: generar, programados, validar, historial
  motor.py          orquesta: leer -> limpiar -> calcular -> resumen -> gráficos -> PDF/Word -> email -> historial
  definicion.py     lee y valida el YAML del informe (errores con el campo a corregir)
  fuentes/          archivos.py (CSV, Excel), sheets.py + google.py (Sheets API, cuenta de servicio), sql.py
  limpieza.py       tipos, filtros, duplicados, calidad de datos
  indicadores.py    cálculos con Decimal, rankings, series, comparación
  periodos.py       día / semana / mes / trimestre / año y el período anterior
  formato.py        montos, números y fechas argentinos (entrada y salida, sin depender del locale)
  ia.py             proveedores de IA (Anthropic, OpenAI, falso) con reintentos según la doc oficial
  resumen.py        datos para la IA, verificación de cifras, resumen de respaldo
  prompt_resumen.md instrucciones para la IA (editable)
  graficos.py       matplotlib (Agg)
  documentos.py     PDF y Word
  correo.py         SMTP real y simulado
  smtp_simulado.py  servidor SMTP mínimo local (pruebas y demo)
  historial.py      SQLite
definiciones/       un YAML por informe (ventas_mensual.yaml) y ejemplos/ (SQL, Sheets)
ejemplos/           crear_ejemplos.py: datos de una mueblería ficticia (CSV, Excel, SQLite)
demo.py             recorre todo sin internet
programados.bat     lo que llama el Programador de tareas de Windows
tests/              178 pruebas
```

## Probarlo en 1 minuto (sin cuentas ni claves)

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt     # en Linux/Mac: .venv/bin/python
.venv/Scripts/python.exe demo.py
```

El demo crea datos de ejemplo (con errores a propósito: una fecha 31/02, un total "a confirmar", una fila repetida
y un producto cuyo nombre trae una "orden" para la IA), genera el informe de octubre de 2026, lo envía por SMTP a un
servidor simulado local, muestra que no lo reenvía, simula una IA que inventa cifras (se rechaza), compara los
mismos números leyendo Excel, SQL y Google Sheets (API simulada) y corre la tarea programada. Tarda unos 4
segundos. El PDF queda en `salidas/demo/informes/ventas_mensual/2026-10/`.

## Instalar y configurar

1. `python -m venv .venv` y `.venv/Scripts/python.exe -m pip install -r requirements.txt`. Si la fuente es
   PostgreSQL/MySQL/SQL Server, instalar además el driver (está comentado en `requirements.txt`).
2. Copiar `.env.example` a `.env` y completar (cada variable está explicada ahí). Lo mínimo para producción:
   - IA: `PROVEEDOR_IA=anthropic` + `ANTHROPIC_API_KEY` (o `openai` + `OPENAI_API_KEY`, o `ninguno`).
   - Email: `EMAIL_MODO=smtp`, `SMTP_HOST`, `SMTP_PUERTO`, `SMTP_USUARIO`, `SMTP_CLAVE` (contraseña de aplicación
     en Gmail / Microsoft 365) y `EMAIL_REMITENTE`.
   - Sheets: `GOOGLE_CREDENCIALES` con la ruta al JSON de la cuenta de servicio, y compartir la planilla (como
     lector) con el `client_email` de ese JSON.
   - SQL: `DB_URL_<NOMBRE>` con la URL de SQLAlchemy, **con un usuario de solo lectura**.
3. Copiar `definiciones/ventas_mensual.yaml` y adaptarlo (ver abajo). Para probar el ejemplo tal cual, crear
   antes sus datos: `.venv/Scripts/python.exe ejemplos/crear_ejemplos.py` (genera `ejemplos/ventas.csv`, `.xlsx`
   y `.sqlite3`, que no están en git).
4. Revisar que la fuente tenga las columnas: `python -m informes validar definiciones/mi_informe.yaml`.

## Correr

```bash
# solo la primera vez, para el ejemplo: crea ejemplos/ventas.csv (el YAML de ejemplo lee ese archivo)
.venv/Scripts/python.exe ejemplos/crear_ejemplos.py
# generar el último período completo (por defecto) y mirarlo antes de mandarlo
.venv/Scripts/python.exe -m informes generar definiciones/ventas_mensual.yaml
# un período puntual y enviarlo
.venv/Scripts/python.exe -m informes generar definiciones/ventas_mensual.yaml --periodo 2026-10 --enviar
# reenviar un período que ya se mandó
.venv/Scripts/python.exe -m informes generar definiciones/ventas_mensual.yaml --periodo 2026-10 --enviar --forzar
# lo que llama la tarea programada (todas las definiciones de la carpeta que tengan "programacion")
.venv/Scripts/python.exe -m informes programados --carpeta definiciones
# últimas ejecuciones
.venv/Scripts/python.exe -m informes historial
```

Períodos: `anterior` (por defecto), `actual`, `2026-10`, `10/2026`, `2026-W43`, `2026-T4`, `2026`, `2026-10-15`.
Códigos de salida: 0 bien, 1 envío fallido o incierto, 2 error de configuración o datos (también `--enviar` en un
YAML sin bloque `envio`, o `programados` con una carpeta que no existe o sin ningún YAML con `programacion`),
3 error inesperado.

### La definición del informe (YAML)

```yaml
fuente: {tipo: csv, ruta: ../ejemplos/ventas.csv}
columnas:
  fecha: {origen: Fecha, tipo: fecha}           # nombre interno: encabezado del cliente y tipo
  total: {origen: Total, tipo: monto, obligatoria: true}
  medio_pago: Medio de pago                     # forma corta = texto
filtros: [{columna: estado, operador: distinto, valor: Anulada}]
periodo: {tipo: mes}
indicadores:
  - {id: ventas, titulo: Ventas totales, operacion: suma, columna: total, formato: monto}
  - {id: operaciones, titulo: Cantidad de ventas, operacion: contar, formato: entero}
  - {id: ticket, titulo: Ticket promedio, operacion: division, numerador: ventas, denominador: operaciones,
     formato: monto}
tablas:
  - {id: top, titulo: Top productos, agrupar_por: producto, columna: total, formato: monto, limite: 5}
graficos: [{tabla: top, tipo: barras_h}]
envio: {para: [gerencia@empresa.com], asunto: "{titulo} - {periodo}"}
programacion: {frecuencia: mensual, dia: 1, hora: "08:00"}
```

El ejemplo completo y comentado está en `definiciones/ventas_mensual.yaml`. Operaciones: `suma`, `contar`,
`promedio`, `contar_distintos`, `maximo`, `minimo`, `division`. Formatos: `monto`, `monto_entero`, `entero`,
`numero`, `porcentaje`. Operadores de filtro: `igual`, `distinto`, `en`, `no_en`, `mayor`, `mayor_igual`, `menor`,
`menor_igual`, `vacio`, `no_vacio`. Si algo está mal escrito, el error dice qué campo corregir.

- `clave_unica`: las filas con la misma clave se cuentan una vez; las que tienen la clave **vacía** se cuentan
  todas (no se puede saber si son la misma venta) y conviene revisarlas.
- Asunto y cuerpo del email: solo `{titulo}`, `{periodo}`, `{empresa}`, `{resumen}`. Para escribir una llave como
  texto, duplicarla (`{{` / `}}`); una llave suelta se rechaza al cargar el YAML.

### Programarlo

Windows (Programador de tareas), cada hora, con el `programados.bat` incluido (se para en la carpeta del
proyecto y deja la salida en `logs\programados.log`):

```bat
schtasks /Create /SC HOURLY /TN "Informes automaticos" /TR "\"C:\ruta\al\proyecto\programados.bat\"" /ST 00:05
```

Para que corra aunque nadie haya iniciado sesión, en las propiedades de la tarea marcar "Ejecutar tanto si el
usuario inició sesión como si no".

Linux (cron), cada hora:

```
5 * * * * cd /opt/informes && .venv/bin/python -m informes programados >> logs/informes.log 2>&1
```

## Cómo se evita que la IA invente números

1. La IA recibe solo los números ya calculados y formateados, entre etiquetas `<datos>`, con la regla de
   copiarlos tal cual (`informes/prompt_resumen.md`).
2. Se extraen todos los números del texto y se comparan con los del informe según su contexto: un `$` tiene que
   ser un monto del informe (o el mismo redondeado a pesos), un `%` tiene que ser un porcentaje del informe tal
   cual, y un número suelto alguno de los del informe (o un entero chico, como "los 3 productos"). Se rechazan
   formatos ingleses (`1,234.56`) y abreviaturas ("1,2 millones").
3. Se revisa que "subió / creció" o "bajó / cayó" coincida con el signo de la variación mencionada en la misma
   oración, o con la del indicador que la oración nombra aunque no dé el número ("las ventas totales subieron").
   Un porcentaje con signo tiene que tener el mismo signo que en los datos (`+5,0 %` no vale si fue `-5,0 %`).
4. Los nombres que vienen de los datos (productos, clientes) no pueden "habilitar" cifras: un producto llamado
   "las ventas subieron 500 %" no permite que la IA diga 500 %. Tampoco pueden cerrar la etiqueta `<datos>`.
5. Si algo falla, un reintento con la lista de errores; si vuelve a fallar, resumen de plantilla (sin IA). El
   informe aclara de dónde salió el texto y el historial guarda el motivo.

Límite honesto: atrapa cifras inventadas y direcciones al revés, no una conclusión equivocada sin números
("fue un gran mes"). El prompt prohíbe inventar causas, pero conviene que el cliente lea el resumen como lo que
es: un borrador redactado por IA con cifras verificadas.

## Seguridad

- Claves solo en `.env` (fuera de git); las URL de base de datos (con usuario y clave) nunca van en el YAML.
- SQL: solo `SELECT`/`WITH` de una sentencia, parámetros `:desde`/`:hasta` (nunca texto pegado), transacción que
  se descarta. La defensa real es el **usuario de solo lectura** en la base.
- YAML leído con `safe_load` (no ejecuta código). Asunto y destinatarios sin saltos de línea (inyección de
  encabezados); plantillas de email solo con los campos `{titulo}`, `{periodo}`, `{empresa}`, `{resumen}`.
- Datos del cliente en el PDF siempre escapados. Tamaño máximo de archivo y de filas (`MAX_MB_ARCHIVO`,
  `MAX_FILAS`) y de adjuntos (`MAX_MB_ADJUNTOS`).
- Los datos que se mandan a la IA son los números agregados y los nombres de las tablas (productos, vendedores),
  no las filas. Si las tablas tienen nombres de personas (clientes), avisarle al cliente que salen hacia el
  proveedor de IA (Ley 25.326) o no rankear por cliente.
- Un email que ya salió nunca se pierde ni se duplica: se marca "enviando" antes de mandar; si después falla el
  registro local, queda anotado en `datos/envios_sin_registrar.log` y no se reenvía solo.

## Pruebas

```bash
.venv/Scripts/python.exe -m pytest
```

178 pruebas, sin internet ni claves. Cubren: montos y fechas argentinos (y rechazo de ambiguos), períodos y
cruces de año, YAML con errores, CSV en tres encodings y cuatro separadores, Excel (hoja inexistente, `.xls`,
archivo falso), Google Sheets con `httpx.MockTransport` (parámetros, filas cortas, 429, 401, 403/404/400) y JWT
de la cuenta de servicio verificado con la clave pública, SQL contra SQLite (ventana de fechas, 10 consultas de
escritura rechazadas), cálculos exactos con `Decimal`, rankings con empate, series alineadas, verificación de
cifras (montos, porcentajes, números inventados, dirección, formato inglés, abreviaturas, inyección en un nombre),
forma exacta de los pedidos a Anthropic y OpenAI con reintentos (529 con `retry-after`, 429 por tope mensual de
gasto sin reintento, `x-should-retry`), SMTP real contra un servidor local (usuario y clave, destinatarios rechazados,
copia oculta que no viaja, STARTTLS no soportado, servidor caído), PDF y Word con los mismos números, un solo
envío por período, envío fallido, "el mail salió pero la base local falló", tarea programada, la línea de
comandos, los problemas de la segunda revisión (clave de la base en mensajes de error, "Lucía" = "LUCIA ",
`$` en nombres que rompían los gráficos, caracteres de control que rompían el Word) y los de la revisión externa
(`tests/test_revision_externa.py`: llaves sueltas en la plantilla del mail que dejaban el período trabado en
"enviando", filas sin comprobante descartadas como repetidas, fechas `2026-10-15 10:30:00.000`, "subieron" sin
porcentaje y signo cambiado en el resumen, `--enviar` sin destinatarios, `programados` con carpeta inexistente).

## Desplegar

No es un servidor web: es un proceso que corre cada hora. Opciones:

- **PC o servidor del cliente con Windows**: carpeta del proyecto + venv + `.env` + tarea programada (ver
  arriba). Lo más común en pymes; si la PC se apaga, se pone al día al encenderla.
- **VPS Linux**: igual con cron. Hacer backup de `datos/historial.sqlite3` si el historial importa.
- **GitHub Actions / PaaS con cron** (Render cron job, Railway): posible, pero el historial SQLite necesita disco
  persistente; si no hay, pasar el historial a una base gestionada (cambio chico en `historial.py`).

Costo de la IA: un informe manda ~1.500-3.000 tokens de entrada y recibe ~300. Con `claude-haiku-5-5`
(USD 0,10 / 0,50 por millón de tokens para pedidos de hasta 100.000 tokens) son fracciones de centavo por
informe; con OpenAI, `gpt-6-luna` cuesta lo mismo. Revisar precios vigentes.

APIs de IA (documentación revisada el 28/11/2026): Anthropic Messages (`POST /v1/messages`, `x-api-key`,
`anthropic-version`) y OpenAI Chat Completions (`POST /v1/chat/completions`, `max_completion_tokens`; OpenAI
recomienda la Responses API para proyectos nuevos, pero Chat Completions sigue vigente). El plano manda
`anthropic-version: 2023-06-01`, que sigue aceptada; la más nueva es `2026-10-21`; según la documentación este código
también es compatible con ella (no manda `temperature`, que esa versión rechaza), pero no se probó contra la API
real: se cambia en `ANTHROPIC_VERSION`. Un tope de gasto propio en
Anthropic devuelve 400 y el tope mensual del nivel de uso devuelve 429 sin `retry-after`: ninguno se reintenta y el
informe sale con el resumen de plantilla.

## CÓMO ADAPTARLO A UN CLIENTE

| # | Qué hacer | Dónde | Tiempo |
|---|---|---|---|
| 1 | Pedir un archivo real (o acceso de lectura a la planilla / base) y un informe que hoy hagan a mano | cliente | - |
| 2 | Copiar `definiciones/ventas_mensual.yaml`, poner fuente, columnas (encabezados reales) y tipos | YAML | 30 min |
| 3 | Correr `validar`; ajustar `formato_numeros`, `fila_encabezado`, filtros y `clave_unica` hasta que "Calidad de los datos" quede limpia | YAML | 30-60 min |
| 4 | Definir los indicadores, rankings y gráficos que pide el cliente; comparar 1 mes contra su informe manual | YAML | 1-2 h |
| 5 | Si es SQL: escribir la consulta con `:desde`/`:hasta` y pedir un usuario de solo lectura | YAML + `.env` | 30-60 min |
| 6 | Si es Sheets: crear la cuenta de servicio en su proyecto de Google Cloud y compartir la planilla | Google Cloud | 30 min |
| 7 | Tono e indicaciones del resumen (qué destacar) | `resumen_ia.instrucciones` y `informes/prompt_resumen.md` | 15-30 min |
| 8 | Logo, colores o secciones extra del PDF/Word | `informes/documentos.py` | 1-2 h |
| 9 | SMTP con contraseña de aplicación, destinatarios, asunto y cuerpo; primero `EMAIL_MODO=archivo` para revisar el mail | `.env` + YAML | 30 min |
| 10 | Tarea programada / cron y una corrida real con `--enviar` a una casilla propia | servidor | 30 min |
| 11 | Extras que se cotizan aparte: Excel de salida con los datos, panel web, varias sucursales con un informe cada una, otras fuentes (API de un sistema de gestión, Tiendanube, Mercado Libre) | nuevo módulo | 2-8 h c/u |

Con `EMAIL_MODO=smtp` no se envía nada a dominios de ejemplo (example.com/.org/.net, .test, .invalid): `validar` lo avisa y `programados` saltea `ventas_mensual.yaml`. Borrar ese ejemplo de `definiciones/` (o sacarlo de la carpeta) cuando ya exista el YAML del cliente.

Total típico: **4-10 horas**. Lo que más tarda es entender los datos del cliente (columnas mal cargadas, ventas
anuladas, devoluciones) y acordar las definiciones de cada indicador.

## Qué preguntarle al cliente

1. ¿De dónde salen los datos: un Excel que exportan del sistema, una planilla de Google, o la base del sistema de
   gestión? ¿Me pasás un archivo real de los últimos 2-3 meses?
2. ¿Cada cuánto querés el informe (diario, semanal, mensual) y a quién le llega? ¿Qué día y hora?
3. ¿Qué indicadores mirás hoy? ¿Tenés un informe hecho a mano para comparar los números?
4. ¿Cómo se definen los casos raros: ventas anuladas, devoluciones, notas de crédito, ventas en dólares, IVA
   incluido o no?
5. ¿Contra qué querés comparar: el período anterior (lo que hace hoy) o el mismo mes del año pasado (extra)?
6. ¿Querés el resumen con IA? Los números agregados y los nombres de productos/vendedores se mandan a un
   proveedor externo (Anthropic u OpenAI). ¿Hay algo que no deba salir (nombres de clientes, márgenes)?
7. ¿Desde qué casilla se mandan los mails (dominio propio, Gmail, Microsoft 365)? ¿Quién me da la contraseña de
   aplicación?
8. ¿Dónde corre: una PC de la oficina que queda prendida, un servidor, o lo alojo yo?

## Qué no se probó

- No se probó contra las APIs reales de Anthropic, OpenAI ni Google Sheets ni contra un servidor SMTP real (no
  hay cuentas): solo con transportes falsos que imitan el formato de su documentación (revisada el 28/11/2026) y
  con un servidor SMTP local mínimo (sin TLS). La primera vez con un cliente: generar con `EMAIL_MODO=archivo`,
  revisar el `.eml`, y después una corrida real a una casilla propia.
- Solo se probó SQLite como base. PostgreSQL, MySQL y SQL Server usan el mismo código (SQLAlchemy), pero las
  funciones de fecha dentro de la consulta cambian según el motor.
- No se probó con archivos de millones de filas (todo se procesa en memoria; con `MAX_FILAS` = 500.000 por defecto).
- Excel: si una celda tiene una fórmula y el archivo nunca se abrió en Excel (lo generó otro programa), openpyxl
  lee el valor vacío. Si pasa, pedir que lo abran y guarden, o calcular ese dato en el YAML.
- `programados.bat` no se ejecutó con el Programador de tareas (sí el comando que contiene,
  `python -m informes programados`). Probarlo en la PC del cliente con "Ejecutar ahora".
- Los nombres con caracteres fuera del alfabeto latino (chino, emojis) pueden verse como cuadrados en el PDF
  (fuente Helvetica estándar); en Word se ven bien.

## Licencia

MIT, ver `LICENSE`.
