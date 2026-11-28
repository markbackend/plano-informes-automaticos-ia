"""Bugs encontrados en la revisión externa (alguien que no escribió el código). Cada prueba fallaba antes del arreglo."""
from datetime import date

import pytest
import yaml

from informes.cli import main
from informes.definicion import ErrorDefinicion
from informes.fuentes import TablaCruda
from informes.indicadores import calcular
from informes.limpieza import limpiar
from informes.motor import correr_programados, generar
from informes.periodos import interpretar
from informes.resumen import hechos, verificar
from tests.conftest import RAIZ, definicion_minima

OCTUBRE = interpretar("mes", "2026-10", date(2026, 11, 28))
ENVIO = {"para": ["gerencia@example.com"]}


# --------------------------------------------------------------------------- email: llaves sueltas en la plantilla

@pytest.mark.parametrize("cuerpo", ["Hola {titulo}, el total va entre { y }", "Precios en pesos }", "Hola {"])
def test_llave_suelta_en_la_plantilla_se_rechaza_al_cargar(cuerpo):
    # antes pasaba la validación y explotaba recién en str.format_map, en el momento de enviar
    with pytest.raises(ErrorDefinicion, match="envio.cuerpo"):
        definicion_minima(envio={**ENVIO, "cuerpo": cuerpo})


def test_llaves_dobles_son_texto_literal():
    d = definicion_minima(envio={**ENVIO, "cuerpo": "Formato {{json}} - {titulo}"})
    assert d.envio.cuerpo.format_map({"titulo": "X"}) == "Formato {json} - X"


def test_error_armando_el_mail_no_deja_el_periodo_trabado_en_enviando(definicion, servicios):
    # antes: se marcaba 'enviando' y después format_map lanzaba ValueError -> el período quedaba "incierto" para
    # siempre (la tarea programada no lo volvía a intentar) aunque no había salido ningún mail
    definicion.envio.cuerpo = "Hola }"  # se saltea la validación del YAML a propósito
    with pytest.raises(ValueError):
        generar(definicion, servicios, "2026-10", enviar=True)
    assert servicios.historial.estado_periodo(definicion.id, "2026-10") != "enviando"
    definicion.envio.cuerpo = "Hola {titulo}"
    informe = generar(definicion, servicios, "2026-10", enviar=True)
    assert informe.envio_estado == "enviado"


# --------------------------------------------------------------------------- limpieza

def test_clave_unica_vacia_no_cuenta_como_repetida():
    # antes: todas las filas sin comprobante tenían la clave (None,) y se descartaban como "repetidas" menos una
    d = definicion_minima(columnas={"fecha": {"origen": "Fecha", "tipo": "fecha"}, "comprobante": "Comprobante",
                                    "total": {"origen": "Total", "tipo": "monto"}},
                          clave_unica=["comprobante"])
    filas = [("01/10/2026", "", "$ 100,00"), ("02/10/2026", "", "$ 200,00"), ("03/10/2026", "A-1", "$ 50,00"),
             ("03/10/2026", "A-1", "$ 50,00")]
    datos = limpiar(TablaCruda(["Fecha", "Comprobante", "Total"], [(n, list(f)) for n, f in enumerate(filas, 2)]), d)
    assert len(datos.registros) == 3 and datos.calidad.duplicadas == 1
    assert sum(r["total"] for r in datos.registros) == 350


@pytest.mark.parametrize("texto, esperado", [
    ("2026-10-15 10:30:00.000", date(2026, 10, 15)),     # export de SQL Server / SQLite con milisegundos
    ("2026-10-15 10:30:00.123456", date(2026, 10, 15)),
    ("2026-10-15T23:59:59.5", date(2026, 10, 15)),
])
def test_fechas_iso_con_fraccion_de_segundo(texto, esperado):
    from informes.formato import a_fecha
    assert a_fecha(texto) == esperado


# --------------------------------------------------------------------------- verificación del resumen de IA

@pytest.fixture
def resultado():
    filas = [("10/09/2026", "Mesa", "$ 1.000,00"), ("11/09/2026", "Silla", "$ 1.000,00"),
             ("01/10/2026", "Mesa", "$ 1.500,50"), ("02/10/2026", "Silla", "$ 300,25"),
             ("03/10/2026", "Silla", "$ 100,00")]
    d = definicion_minima(
        columnas={"fecha": {"origen": "Fecha", "tipo": "fecha"}, "producto": "Producto",
                  "total": {"origen": "Total", "tipo": "monto"}},
        indicadores=[{"id": "ventas", "titulo": "Ventas totales", "columna": "total", "formato": "monto"},
                     {"id": "ops", "titulo": "Cantidad de ventas", "operacion": "contar", "formato": "entero"}])
    datos = limpiar(TablaCruda(["Fecha", "Producto", "Total"], [(n, list(f)) for n, f in enumerate(filas, 2)]), d)
    return calcular(d, datos.registros, OCTUBRE, datos.calidad)  # ventas -5,0 %, cantidad +50,0 %


@pytest.mark.parametrize("texto", [
    "Las ventas totales subieron frente a septiembre.",                 # bajaron 5,0 % y no se dice el número
    "En octubre las Ventas Totales crecieron respecto del mes anterior.",
    "La cantidad de ventas cayó en el mes.",                            # subió 50,0 %
])
def test_direccion_al_reves_sin_porcentaje(resultado, texto):
    errores = verificar(texto, resultado, hechos(resultado), 180)
    assert any("pero la variación es" in e for e in errores), errores


@pytest.mark.parametrize("texto", [
    "Las ventas totales variaron +5,0 % frente a septiembre.",           # la variación real es -5,0 %
    "La cantidad de ventas tuvo una variación de -50,0 %.",              # la real es +50,0 %
])
def test_signo_cambiado_en_un_porcentaje(resultado, texto):
    errores = verificar(texto, resultado, hechos(resultado), 180)
    assert any("signo" in e for e in errores), errores


def test_textos_correctos_siguen_pasando(resultado):
    for texto in ("Las ventas totales bajaron frente a septiembre y la cantidad de ventas subió.",
                  "Las ventas totales bajaron.", "La cantidad de ventas creció un 50,0 %.",
                  "Las ventas totales variaron -5,0 % y la cantidad de ventas +50,0 %.",
                  "Mesa explica una parte de las ventas totales del mes."):
        assert verificar(texto, resultado, hechos(resultado), 180) == [], texto


# --------------------------------------------------------------------------- línea de comandos

@pytest.fixture
def entorno(tmp_path, monkeypatch, ejemplos):
    monkeypatch.chdir(tmp_path)
    for clave, valor in {"CARPETA_DATOS": tmp_path / "datos", "CARPETA_SALIDAS": tmp_path / "salidas",
                         "CARPETA_EMAILS": tmp_path / "emails", "PROVEEDOR_IA": "falso", "EMAIL_MODO": "archivo"}.items():
        monkeypatch.setenv(clave, str(valor))
    datos = yaml.safe_load((RAIZ / "definiciones" / "ventas_mensual.yaml").read_text(encoding="utf-8"))
    datos["fuente"]["ruta"] = str(ejemplos["csv"])
    del datos["envio"]
    (tmp_path / "sin_envio.yaml").write_text(yaml.safe_dump(datos, allow_unicode=True), encoding="utf-8")
    return tmp_path


def test_enviar_sin_bloque_envio_da_error_claro_sin_generar(entorno, capsys):
    # antes: generaba todo, después ErrorEnvio caía en "ERROR inesperado" (código 3) con un traceback
    assert main(["generar", "sin_envio.yaml", "--periodo", "2026-10", "--enviar"]) == 2
    assert "no tiene bloque 'envio'" in capsys.readouterr().err
    assert not (entorno / "salidas").exists()


def test_programados_con_carpeta_inexistente_falla(entorno, capsys):
    # antes: no encontraba ningún YAML, no hacía nada y salía con 0 (la tarea programada "andaba" sin mandar nada)
    assert main(["programados", "--carpeta", "no_existe"]) == 2
    assert "no_existe" in capsys.readouterr().err


def test_programados_sin_definiciones_programadas_avisa(entorno, capsys):
    (entorno / "vacia").mkdir()
    assert main(["programados", "--carpeta", "vacia"]) == 2
    assert "No hay definiciones" in capsys.readouterr().err
