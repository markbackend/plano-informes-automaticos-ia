import json
from datetime import date
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from informes.definicion import Fuente
from informes.fuentes import ErrorFuente, crear_fuente
from informes.fuentes.archivos import FuenteCSV, FuenteExcel
from informes.fuentes.google import ClienteGoogle, CuentaServicio, ErrorGoogle, verificar_jwt
from informes.fuentes.sheets import FuenteSheets
from informes.fuentes.sql import FuenteSQL, validar_consulta
from informes.limpieza import limpiar
from tests.conftest import definicion_minima

CSV = "Fecha;Producto;Total;Medio\n01/10/2026;Peña;$ 1.500,50;Efectivo\n02/10/2026;Ñandú;$ 200,00;Débito\n"


# --------------------------------------------------------------------------- CSV

@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
def test_csv_en_los_encodings_de_excel(tmp_path, ajustes, encoding):
    ruta = tmp_path / "v.csv"
    ruta.write_bytes(CSV.encode(encoding))
    tabla = FuenteCSV(ruta, Fuente("csv"), ajustes).leer()
    assert tabla.encabezados == ["Fecha", "Producto", "Total", "Medio"]
    assert [f[1][1] for f in tabla.filas] == ["Peña", "Ñandú"]  # sin "PeÃ±a"
    assert tabla.filas[0][0] == 2  # número de fila como en Excel


@pytest.mark.parametrize("separador", [",", "\t", "|"])
def test_csv_detecta_separador(tmp_path, ajustes, separador):
    ruta = tmp_path / "v.csv"
    ruta.write_text('Fecha{0}Producto{0}Total\n01/10/2026{0}"Mesa, roble"{0}"1.500,50"\n'.format(separador),
                    encoding="utf-8")
    tabla = FuenteCSV(ruta, Fuente("csv"), ajustes).leer()
    assert tabla.filas[0][1] == ["01/10/2026", "Mesa, roble", "1.500,50"]


def test_csv_fila_de_encabezado_y_filas_vacias(tmp_path, ajustes):
    ruta = tmp_path / "v.csv"
    ruta.write_text("Reporte de ventas\n\nFecha;Total\n01/10/2026;5\n;\n03/10/2026;7\n", encoding="utf-8")
    tabla = FuenteCSV(ruta, Fuente("csv", fila_encabezado=3, separador=";"), ajustes).leer()
    assert tabla.encabezados == ["Fecha", "Total"] and [n for n, _ in tabla.filas] == [4, 6]


def test_csv_errores_claros(tmp_path, ajustes):
    with pytest.raises(ErrorFuente, match="No existe"):
        FuenteCSV(tmp_path / "no.csv", Fuente("csv"), ajustes).leer()
    grande = tmp_path / "g.csv"
    grande.write_bytes(b"a;b\n" + b"1;2\n" * 300_000)
    ajustes.max_mb_archivo = 1
    with pytest.raises(ErrorFuente, match="MAX_MB_ARCHIVO"):
        FuenteCSV(grande, Fuente("csv"), ajustes).leer()
    ajustes.max_mb_archivo, ajustes.max_filas = 50, 10
    with pytest.raises(ErrorFuente, match="MAX_FILAS"):
        FuenteCSV(grande, Fuente("csv"), ajustes).leer()
    vacio = tmp_path / "v.csv"
    vacio.write_text("", encoding="utf-8")
    with pytest.raises(ErrorFuente, match="vacío"):
        FuenteCSV(vacio, Fuente("csv"), ajustes).leer()


# --------------------------------------------------------------------------- Excel

def test_excel_lee_fechas_y_numeros_reales(ejemplos, ajustes):
    tabla = FuenteExcel(ejemplos["excel"], Fuente("excel", hoja="Ventas"), ajustes).leer()
    assert tabla.encabezados[0] == "Fecha" and len(tabla.filas) > 500
    datos = limpiar(tabla, definicion_minima(columnas={"fecha": {"origen": "Fecha", "tipo": "fecha"},
                                                       "total": {"origen": "Total", "tipo": "monto"}}))
    assert datos.calidad.descartadas == 0 and datos.registros[0]["fecha"] == date(2026, 8, 1)


def test_excel_hoja_inexistente_xls_y_archivo_falso(ejemplos, ajustes, tmp_path):
    with pytest.raises(ErrorFuente, match="Hojas: Ventas"):
        FuenteExcel(ejemplos["excel"], Fuente("excel", hoja="Enero"), ajustes).leer()
    viejo = tmp_path / "viejo.xls"
    viejo.write_bytes(b"\xd0\xcf\x11\xe0 cosas")
    with pytest.raises(ErrorFuente, match=r"\.xls"):
        FuenteExcel(viejo, Fuente("excel"), ajustes).leer()
    falso = tmp_path / "falso.xlsx"
    falso.write_text("no soy un excel", encoding="utf-8")
    with pytest.raises(ErrorFuente, match="no es un archivo .xlsx"):
        FuenteExcel(falso, Fuente("excel"), ajustes).leer()


# --------------------------------------------------------------------------- Google Sheets

class TokenFijo:
    def __init__(self):
        self.invalidado = 0

    def token(self):
        return "tok-123"

    def invalidar(self):
        self.invalidado += 1


def _sheets(respuestas, pedidos):
    def manejar(request: httpx.Request):
        pedidos.append(request)
        return respuestas.pop(0)
    cliente = ClienteGoogle(httpx.Client(transport=httpx.MockTransport(manejar)), TokenFijo(), espera=lambda s: None)
    return FuenteSheets(cliente, "ID-planilla", "Ventas 2026", None)


def test_sheets_pide_valores_sin_formato_y_completa_filas_cortas():
    pedidos = []
    valores = [["Fecha", "Producto", "Total", "Nota"], [46296, "Mesa", 1500.5],  # Google omite celdas vacías finales
               [], [46297, "Silla", 200, "ok"]]
    fuente = _sheets([httpx.Response(200, json={"range": "'Ventas 2026'!A1:D4", "values": valores})], pedidos)
    tabla = fuente.leer()
    url = pedidos[0].url
    assert url.path == "/v4/spreadsheets/ID-planilla/values/'Ventas 2026'"
    assert url.params["valueRenderOption"] == "UNFORMATTED_VALUE"
    assert url.params["dateTimeRenderOption"] == "SERIAL_NUMBER"
    assert pedidos[0].headers["authorization"] == "Bearer tok-123"
    assert tabla.filas[0] == (2, [46296, "Mesa", 1500.5, None])
    assert [n for n, _ in tabla.filas] == [2, 4]  # la fila vacía se saltea, la numeración se mantiene
    d = definicion_minima(columnas={"fecha": {"origen": "Fecha", "tipo": "fecha"},
                                    "total": {"origen": "Total", "tipo": "monto"}})
    datos = limpiar(tabla, d)
    assert datos.registros[0]["fecha"] == date(2026, 10, 1)  # número de serie -> fecha


def test_sheets_reintenta_429_y_renueva_token_401():
    pedidos = []
    respuestas = [httpx.Response(429, json={"error": {"message": "cuota", "status": "RESOURCE_EXHAUSTED"}}),
                  httpx.Response(401, json={"error": {"message": "vencido"}}),
                  httpx.Response(200, json={"values": [["Fecha"], [46296]]})]
    fuente = _sheets(respuestas, pedidos)
    assert len(fuente.leer().filas) == 1 and len(pedidos) == 3
    assert fuente.cliente.auth.invalidado == 1


@pytest.mark.parametrize("estado, ayuda", [(403, "Compartí la planilla"), (404, "planilla_id"), (400, "pestaña")])
def test_sheets_errores_con_ayuda(estado, ayuda):
    fuente = _sheets([httpx.Response(estado, json={"error": {"message": "x", "errors": [{"reason": "forbidden"}]}})],
                     [])
    with pytest.raises(ErrorFuente, match=ayuda):
        fuente.leer()


def test_sheets_vacia():
    with pytest.raises(ErrorFuente, match="vacía"):
        _sheets([httpx.Response(200, json={"range": "A1:Z1000"})], []).leer()  # sin "values"


def test_cuenta_de_servicio_firma_un_jwt_valido_y_lo_reutiliza():
    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = clave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode()
    recibidos = []

    def token(request: httpx.Request):
        recibidos.append(parse_qs(request.content.decode()))
        return httpx.Response(200, json={"access_token": "ya29.x", "expires_in": 3600})

    reloj = [1_800_000_000.0]
    cuenta = CuentaServicio({"client_email": "bot@proy.iam.gserviceaccount.com", "private_key": pem},
                            ["https://www.googleapis.com/auth/spreadsheets.readonly"],
                            httpx.Client(transport=httpx.MockTransport(token)), reloj=lambda: reloj[0])
    assert cuenta.token() == "ya29.x" and cuenta.token() == "ya29.x"
    assert len(recibidos) == 1  # el segundo usa el token en caché
    claims = verificar_jwt(recibidos[0]["assertion"][0], clave.public_key())
    assert claims["iss"] == "bot@proy.iam.gserviceaccount.com" and claims["exp"] - claims["iat"] == 3600
    assert claims["scope"].endswith("spreadsheets.readonly")
    reloj[0] += 3600  # vencido: pide otro
    cuenta.token()
    assert len(recibidos) == 2


def test_credenciales_que_no_son_de_cuenta_de_servicio(tmp_path):
    ruta = tmp_path / "cred.json"
    ruta.write_text(json.dumps({"type": "authorized_user"}), encoding="utf-8")
    with pytest.raises(ErrorGoogle, match="cuenta de servicio"):
        CuentaServicio.desde_archivo(ruta, scopes=[], http=httpx.Client())


def test_crear_fuente_sheets_sin_credenciales(ajustes):
    d = definicion_minima(fuente={"tipo": "sheets", "planilla_id": "x", "hoja": "Ventas"})
    with pytest.raises(ErrorFuente, match="GOOGLE_CREDENCIALES"):
        crear_fuente(d, ajustes)


# --------------------------------------------------------------------------- SQL

CONSULTA = ("SELECT fecha, producto, total_centavos / 100.0 AS total, medio_pago AS medio FROM ventas "
            "WHERE fecha >= :desde AND fecha < :hasta AND estado <> 'Anulada' ORDER BY id")


def test_sql_lee_solo_la_ventana_pedida(ejemplos, ajustes):
    fuente = FuenteSQL(f"sqlite:///{ejemplos['sqlite']}", CONSULTA, ajustes)
    tabla = fuente.leer(date(2026, 10, 1), date(2026, 11, 1))
    assert tabla.encabezados == ["fecha", "producto", "total", "medio"]
    assert {f[1][0][:7] for f in tabla.filas} == {"2026-10"}
    d = definicion_minima(fuente={"tipo": "sql", "conexion": "x", "consulta": CONSULTA, "formato_numeros": "en"},
                          columnas={"fecha": {"tipo": "fecha"}, "total": {"tipo": "monto"}})
    datos = limpiar(tabla, d)
    assert datos.calidad.descartadas == 0 and datos.registros[0]["fecha"] == date(2026, 10, 1)


@pytest.mark.parametrize("consulta", [
    "DROP TABLE ventas", "SELECT 1; DROP TABLE ventas", "DELETE FROM ventas", "UPDATE ventas SET total_centavos=0",
    "WITH x AS (DELETE FROM ventas RETURNING *) SELECT * FROM x", "SELECT * INTO copia FROM ventas",
    "ATTACH DATABASE 'otra.db' AS o", "PRAGMA writable_schema=1", "", "SELECT 1 /* ; */ ; INSERT INTO v VALUES(1)",
])
def test_sql_solo_lectura(consulta):
    with pytest.raises(ErrorFuente):
        validar_consulta(consulta)


def test_sql_permite_palabras_en_textos_y_comentarios():
    validar_consulta("SELECT * FROM ventas WHERE estado <> 'update pendiente' -- delete no aplica\n;")
    validar_consulta("with v as (select * from ventas) select replace(producto, 'a', 'b') from v")


def test_sql_errores_sin_filtrar_datos_de_conexion(ejemplos, ajustes):
    fuente = FuenteSQL(f"sqlite:///{ejemplos['sqlite']}", "SELECT columna_que_no_existe FROM ventas", ajustes)
    with pytest.raises(ErrorFuente, match="Error en la consulta SQL"):
        fuente.leer(date(2026, 10, 1), date(2026, 11, 1))
    with pytest.raises(ErrorFuente, match="driver"):
        FuenteSQL("motorinventado://u:clave@host/db", "SELECT 1", ajustes).leer(date(2026, 1, 1), date(2026, 2, 1))


def test_sql_url_sale_del_env_y_no_del_yaml(monkeypatch, ajustes):
    from informes.config import ErrorConfiguracion
    monkeypatch.delenv("DB_URL_VENTAS", raising=False)
    with pytest.raises(ErrorConfiguracion, match="DB_URL_VENTAS"):
        ajustes.url_base_datos("ventas")
    monkeypatch.setenv("DB_URL_VENTAS", "sqlite:///x.db")
    assert ajustes.url_base_datos("ventas") == "sqlite:///x.db"
    with pytest.raises(ErrorConfiguracion):
        ajustes.url_base_datos("../../etc")
