# Aprendizaje antes de programar este plano

Fecha: 2026-11-28. Lo que leí, de dónde, y qué no pude confirmar.

## 1. Mi guía y los planos existentes

- `conocimiento/INDICE.md` (17 reglas). Las que más pesan acá: dinero en `Decimal` (nunca float), fechas con
  formato explícito `%d/%m/%Y` y zona `America/Argentina/Buenos_Aires`, secretos solo en `.env`, llamados externos
  con timeout y reintento acotado, pruebas sin red, y **lo irreversible no se pierde** (un email que ya salió no se
  vuelve a mandar aunque falle algo local).
- `14-archivos-excel-pdf-scraping.md`: CSV del cliente probando `utf-8-sig` y después `cp1252` (nunca latin-1
  primero), separador con `csv.Sniffer`, columnas por nombre, errores por número de fila como la ve el cliente en
  Excel; openpyxl devuelve fechas como `datetime` y `None` en fórmulas de archivos nunca abiertos en Excel; `.xls`
  viejo no lo lee.
- `15-ia-en-backends.md`: proveedor real + falso con la misma interfaz, modelo en `.env`, salida validada por el
  backend ("la IA propone, el backend decide"), timeout y respaldo si la IA falla.
- `16-automatizaciones-sheets-bots.md`: Sheets con cuenta de servicio (compartir la planilla con su email), leer
  por encabezado, backoff ante 429; tareas periódicas con cron / Programador de tareas, no un `while True`.
- `17-datos-argentina.md`: `$ 1.234.567,89` sin depender del locale del servidor (función `pesos()` probada),
  rechazar `1,234.56` por ambiguo.
- Planos reutilizados (copiados, sin modificarlos):
  - `plano-chatbot-documentos-ia/docbot/ia.py`: proveedores Anthropic / OpenAI / falso y POST con reintento. Lo
    adapté a una sola llamada `redactar(sistema, mensaje, max_tokens)`.
  - `plano-google-calendar-sheets/app/google/{auth,cliente}.py`: JWT RS256 de cuenta de servicio y cliente HTTP con
    reintento ante 429/5xx y renovación de token ante 401.
  - `plano-scraping-a-excel-word-pdf/scraper/exportar.py`: estilo de PDF (reportlab) y Word (python-docx).

## 2. Google Sheets API v4 (leer valores)

Fuentes:
- values.get: https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/get
- ValueRange (filas vacías al final): https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values
- ValueRenderOption: https://developers.google.com/workspace/sheets/api/reference/rest/v4/ValueRenderOption
- DateTimeRenderOption: https://developers.google.com/workspace/sheets/api/reference/rest/v4/DateTimeRenderOption
- Límites: https://developers.google.com/workspace/sheets/api/limits

Lo que aprendí:
- `GET https://sheets.googleapis.com/v4/spreadsheets/{id}/values/{rango}` con `valueRenderOption`
  (`FORMATTED_VALUE` por defecto, `UNFORMATTED_VALUE`, `FORMULA`) y `dateTimeRenderOption` (`SERIAL_NUMBER` por
  defecto, `FORMATTED_STRING`; se ignora si el valor es `FORMATTED_VALUE`).
- `FORMATTED_VALUE` formatea con la **configuración regional de la planilla**, no la del usuario: una planilla en
  inglés devuelve `1,234.50` y una argentina `1.234,50`. Por eso pido `UNFORMATTED_VALUE` + `SERIAL_NUMBER`:
  números como número y fechas como número de serie (días desde el **30/12/1899**, la parte decimal es la hora).
- **Las filas y columnas vacías del final no vienen**: cada fila puede ser más corta que el encabezado y hay que
  completarla.
- Alcance mínimo para leer: `https://www.googleapis.com/auth/spreadsheets.readonly`.
- Límites: 300 lecturas por minuto por proyecto y **60 por minuto por usuario por proyecto**; al pasarse, 429 y
  backoff exponencial truncado (máximo 32-64 s). Un informe hace 1 lectura por pestaña: no hay riesgo.
  Los pedidos de más de 180 s se cortan.

## 3. Anthropic (Claude) y OpenAI

Fuentes:
- Modelos: https://platform.claude.com/docs/en/about-claude/models/overview
- Errores: https://platform.claude.com/docs/en/api/errors
- Messages API: https://docs.anthropic.com/en/api/messages
- OpenAI Chat Completions: https://platform.openai.com/docs/api-reference/chat

Lo que aprendí (verificado hoy en la página de modelos):
- Modelos vigentes: `claude-haiku-5-5` (desde USD 0,10 / 0,50 por millón de tokens de entrada / salida, se retira
  no antes del 07/10/2027), `claude-sonnet-5-5` (USD 2 / 10), `claude-opus-5-5` (USD 4 / 20). Para un resumen de
  ~200 palabras alcanza Haiku. El modelo va en el `.env`.
- Errores: 400 (también al llegar a un tope de gasto propio), 401, 402, 403, 404, 409, 413, 429, 500, 504 y 529
  (sobrecargado). Regla de la doc: seguir `x-should-retry` si viene; si no, reintentar conexión, timeouts, 408,
  409, 429 y >= 500, respetando `retry-after`. **Un 429 por tope de gasto no trae `retry-after` y sigue fallando**
  (`error.details.error_code = enforced_spend_limit_reached`): no tiene sentido insistir. Cada respuesta trae
  `request-id` (lo dejo en el log).
- OpenAI: `POST /v1/chat/completions`, `max_completion_tokens`, `choices[0].message.content`. Modelo por defecto
  `gpt-6-luna` (lo verificó el plano-chatbot-documentos-ia ayer en la página de deprecaciones).

Trampa principal de este plano: **los LLM se equivocan con números** (suman, redondean o "completan" cifras).
Diseño: los números los calcula Python con `Decimal`; la IA solo recibe los números ya calculados y formateados
y tiene que copiarlos tal cual. Después el backend **extrae cada número del texto y lo compara** con los que se
le pasaron (con su contexto: `$` = monto, `%` = porcentaje) y revisa que "subió/bajó" coincida con el signo de la
variación. Si algo no coincide, un reintento con la lista de errores; si vuelve a fallar, se usa un resumen
escrito por plantilla (sin IA) y queda anotado en el historial.

## 4. Email (SMTP)

Fuentes:
- smtplib: https://docs.python.org/3/library/smtplib.html
- email, ejemplos: https://docs.python.org/3/library/email.examples.html

Lo que aprendí:
- `SMTP(host, port, timeout=...)` + `starttls()` (puerto 587, después **volver a llamar `ehlo()`**) o
  `SMTP_SSL` (465, TLS desde el inicio). Como context manager manda QUIT solo.
- `send_message(msg)` toma los destinatarios de To/Cc/Bcc y **nunca transmite el Bcc**.
- `sendmail` **solo lanza error si se rechazan todos los destinatarios**; si se rechaza alguno, devuelve un dict
  con los rechazados → hay que revisarlo y avisar (lo guardo en el historial).
- Excepciones: `SMTPException` (hija de `OSError`) y sus hijas `SMTPAuthenticationError`,
  `SMTPRecipientsRefused`, `SMTPSenderRefused`, `SMTPServerDisconnected`, `SMTPDataError`...; un timeout da
  `TimeoutError`.
- Gmail / Microsoft 365 piden contraseña de aplicación o un servicio transaccional (tema 16); para que no caiga en
  spam, SPF/DKIM en el dominio del remitente.

## 5. Bases SQL (SQLAlchemy 2)

Fuentes:
- Engines y URLs: https://docs.sqlalchemy.org/en/20/core/engines.html
- Conexiones y `text()`: https://docs.sqlalchemy.org/en/20/core/connections.html

Lo que aprendí:
- `create_engine("postgresql+psycopg://...")`, `"mysql+pymysql://..."`, `"mssql+pyodbc://..."`, `"sqlite:///ruta"`.
  Si la contraseña tiene caracteres especiales, armar con `URL.create()` (o escaparla).
- En 2.x `conn.execute()` no acepta texto suelto: `text("... WHERE fecha >= :desde")` con parámetros.
  Uso siempre parámetros con nombre (`:desde`, `:hasta`), nunca f-strings.
- La consulta la escribe quien configura el informe, no un usuario final, pero igual: solo una sentencia
  `SELECT`/`WITH`, sin palabras de escritura, transacción que se descarta al final, y **usuario de base de solo
  lectura** (la defensa real, va en el README).
- El driver de PostgreSQL/MySQL/SQL Server no viene en `requirements.txt` (se instala el que use el cliente).

## 6. matplotlib

Fuentes:
- FAQ (threads): https://matplotlib.org/stable/users/faq.html
- Backends: https://matplotlib.org/stable/users/explain/figure/backends.html

Lo que aprendí: matplotlib **no es thread-safe**; en servidores se usa el backend `Agg` (sin ventana), elegido
antes de importar `pyplot`, y se cierra cada figura (`plt.close`) para no perder memoria. Uso la API orientada a
objetos (`Figure()`) con un lock. Los ejes con formato argentino requieren un `FuncFormatter` propio (el de
matplotlib usa el formato inglés). Estilo: barras finas, grilla tenue, un solo eje, colores de la paleta de
referencia de la guía de visualización (azul `#257de0` actual, naranja `#f47230` anterior).

## 6 bis. Revisión externa de la documentación (28/11/2026)

Lo verificó de nuevo el revisor contra las páginas oficiales:
- Google Sheets values.get, ValueRange (filas/columnas vacías del final no vienen), SERIAL_NUMBER desde el
  30/12/1899, límites (300 / 60 por minuto, 429, backoff de 32-64 s, 180 s) y alcance `spreadsheets.readonly`:
  coinciden. JWT de cuenta de servicio (RS256, `aud` = token URL, `exp` máximo 1 h): coincide.
- Anthropic: `claude-haiku-5-5` vigente (se retira no antes del 07/10/2027); USD 0,10 / 0,50 vale para pedidos de
  hasta 100.000 tokens. `anthropic-version` más nueva: `2026-10-21` (rechaza `temperature`/`top_p`/`top_k`, que
  el plano no manda); `2023-06-01` sigue aceptada. **Corrección**: un tope de gasto propio devuelve **400**; el 429
  sin `retry-after` con `enforced_spend_limit_reached` es el tope mensual del nivel de uso.
- OpenAI: la documentación se mudó a developers.openai.com. Chat Completions sigue vigente (recomiendan Responses
  para proyectos nuevos), `max_completion_tokens` reemplaza a `max_tokens`, `gpt-6-luna` existe (USD 0,10 / 0,50).
  No se pudo confirmar el encabezado `x-request-id` (el código lo usa solo para el log).

## 7. Qué no pude confirmar

- No probé contra Google, Anthropic, OpenAI ni un SMTP real (no hay cuentas). Todo se probó con transportes
  falsos que imitan el formato de la documentación y con un servidor SMTP local mínimo.
- No probé PostgreSQL ni MySQL: solo SQLite a través de SQLAlchemy (el código es el mismo, cambia la URL y el
  driver; las funciones de fecha de cada motor en la consulta sí cambian).
- La verificación de cifras atrapa números inventados y "subió" cuando bajó; no atrapa una conclusión equivocada
  sin números ("el mejor mes del año") si los datos no la contradicen de forma comprobable. Por eso el prompt la
  prohíbe y el informe marca el texto como redactado por IA.
