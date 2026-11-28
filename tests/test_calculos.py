from datetime import date
from decimal import Decimal

import pytest

from informes.fuentes import ErrorFuente, TablaCruda
from informes.indicadores import calcular
from informes.limpieza import limpiar
from informes.periodos import interpretar
from tests.conftest import definicion_minima

ENC = ["Fecha", "Producto", "Total", "Medio"]
OCTUBRE = interpretar("mes", "2026-10", date(2026, 11, 28))


def tabla(*filas):
    return TablaCruda(ENC, [(n, list(f)) for n, f in enumerate(filas, start=2)], origen="prueba.csv")


FILAS = [
    ("15/09/2026", "Mesa", "$ 1.000,00", "Efectivo"),
    ("20/09/2026", "Silla", "$ 1.000,00", "Débito"),
    ("01/10/2026", "Mesa", "$ 1.500,50", "Efectivo"),
    ("02/10/2026", "Silla", "$ 300,25", "Débito"),
    ("02/10/2026", "Silla", "$ 199,25", "Efectivo"),
    ("31/10/2026", "Lámpara", "$ 0,10", "Débito"),
    ("01/11/2026", "Mesa", "$ 9.999,00", "Efectivo"),  # fuera del período
]


def test_limpieza_tipa_y_reporta_filas_malas_con_su_numero():
    datos = limpiar(tabla(*FILAS, ("40/10/2026", "Mesa", "$ 5", "x"), ("03/10/2026", "Mesa", "abc", "x"),
                          ("", "Mesa", "$ 5", "x")), definicion_minima())
    assert len(datos.registros) == 7
    assert datos.registros[2] == {"_fila": 4, "fecha": date(2026, 10, 1), "producto": "Mesa",
                                  "total": Decimal("1500.50"), "medio": "Efectivo"}
    assert datos.calidad.descartadas == 3
    assert [(p.fila, p.columna) for p in datos.calidad.problemas] == [(9, "Fecha"), (10, "Total"), (11, "Fecha")]
    assert "obligatoria" in datos.calidad.problemas[2].motivo


def test_columna_faltante_frena_con_los_encabezados_encontrados():
    t = TablaCruda(["Fecha", "Importe"], [(2, ["01/10/2026", "5"])], origen="ventas.csv")
    with pytest.raises(ErrorFuente, match="faltan las columnas: Producto, Total, Medio.*Importe"):
        limpiar(t, definicion_minima())


def test_encabezados_sin_importar_mayusculas_ni_acentos_y_repetidos():
    t = TablaCruda([" FECHA ", "producto", "TOTAL", "medio", "Total"], [(2, ["01/10/2026", "a", "1", "b", "9"])])
    datos = limpiar(t, definicion_minima())
    assert datos.registros[0]["total"] == Decimal(1)
    assert any("repetido" in a for a in datos.calidad.avisos)


def test_muchas_filas_malas_generan_aviso():
    datos = limpiar(tabla(*[("xx", "a", "1", "b")] * 3, ("01/10/2026", "a", "1", "b")), definicion_minima())
    assert any("75 %" in a for a in datos.calidad.avisos)


def test_filtros_y_duplicados():
    d = definicion_minima(filtros=[{"columna": "medio", "operador": "distinto", "valor": "débito"}],
                          clave_unica=["fecha", "producto"])
    datos = limpiar(tabla(*FILAS), d)
    assert datos.calidad.filtradas == 3  # compara sin mayúsculas ni acentos: "débito" == "Débito"
    assert all(r["medio"] == "Efectivo" for r in datos.registros)
    d2 = definicion_minima(clave_unica=["producto"])
    assert limpiar(tabla(*FILAS), d2).calidad.duplicadas == 4


@pytest.mark.parametrize("filtro, cantidad", [
    ({"columna": "total", "operador": "mayor", "valor": "1.000"}, 2),
    ({"columna": "total", "operador": "menor_igual", "valor": 300.25}, 3),
    ({"columna": "fecha", "operador": "mayor_igual", "valor": "02/10/2026"}, 4),
    ({"columna": "producto", "operador": "en", "valor": ["mesa", "LÁMPARA"]}, 4),
    ({"columna": "producto", "operador": "no_en", "valor": ["Mesa"]}, 4),
    ({"columna": "medio", "operador": "no_vacio"}, 7),
])
def test_operadores_de_filtro(filtro, cantidad):
    assert len(limpiar(tabla(*FILAS), definicion_minima(filtros=[filtro])).registros) == cantidad


def _resultado(**cambios):
    d = definicion_minima(**cambios)
    datos = limpiar(tabla(*FILAS), d)
    return calcular(d, datos.registros, OCTUBRE, datos.calidad)


def test_indicadores_exactos_con_decimal():
    r = _resultado(indicadores=[
        {"id": "ventas", "titulo": "Ventas", "columna": "total", "formato": "monto"},
        {"id": "ops", "titulo": "Operaciones", "operacion": "contar", "formato": "entero"},
        {"id": "ticket", "titulo": "Ticket", "operacion": "division", "numerador": "ventas", "denominador": "ops",
         "formato": "monto"},
        {"id": "prom", "titulo": "Promedio", "operacion": "promedio", "columna": "total"},
        {"id": "max", "titulo": "Máx", "operacion": "maximo", "columna": "total"},
        {"id": "min", "titulo": "Mín", "operacion": "minimo", "columna": "total"},
        {"id": "prods", "titulo": "Productos", "operacion": "contar_distintos", "columna": "producto"},
        {"id": "efvo", "titulo": "Efectivo", "columna": "total",
         "filtros": [{"columna": "medio", "operador": "igual", "valor": "Efectivo"}]},
        {"id": "pct", "titulo": "% efectivo", "operacion": "division", "numerador": "efvo", "denominador": "ventas",
         "por_cien": True, "formato": "porcentaje"},
    ])
    v = {i.id: i for i in r.indicadores}
    assert v["ventas"].actual == Decimal("2000.10")  # 1500,50 + 300,25 + 199,25 + 0,10 (con float daría 2000.0999...)
    assert v["ventas"].anterior == Decimal("2000.00")
    assert v["ventas"].variacion == Decimal("0.0") and v["ventas"].texto_variacion == "0,0 %"
    assert v["ops"].actual == 4 and v["ops"].anterior == 2 and v["ops"].texto_variacion == "+100,0 %"
    assert v["ticket"].actual == Decimal("500.03") and v["ticket"].texto_actual == "$ 500,03"
    assert v["ticket"].texto_variacion == "-50,0 %"
    assert v["prom"].actual == Decimal("500.03") and v["max"].actual == Decimal("1500.50")
    assert v["min"].actual == Decimal("0.10") and v["prods"].actual == 3
    assert v["pct"].actual == Decimal("84.98") and v["pct"].anterior == Decimal("50.00")
    assert v["pct"].texto_variacion == "+35,0 p.p."  # un porcentaje se compara en puntos
    assert r.registros_actual == 4 and r.registros_anterior == 2 and not r.avisos


def test_sin_periodo_anterior_no_compara_y_avisa():
    d = definicion_minima()
    datos = limpiar(tabla(*FILAS[2:]), d)
    r = calcular(d, datos.registros, OCTUBRE, datos.calidad)
    assert r.indicadores[0].variacion is None and r.indicadores[0].texto_variacion == ""
    assert any("período anterior" in a for a in r.avisos)
    r2 = calcular(d, datos.registros, interpretar("mes", "2026-08", date(2026, 11, 28)), datos.calidad)
    assert r2.indicadores[0].actual == 0 and any("No hay registros en el período" in a for a in r2.avisos)


def test_ranking_orden_estable_participacion_y_otros():
    r = _resultado(tablas=[{"id": "top", "titulo": "Top", "agrupar_por": "producto", "columna": "total",
                            "formato": "monto", "limite": 2}])
    t = r.tablas[0]
    assert [(f.etiqueta, f.valor) for f in t.filas] == [("Mesa", Decimal("1500.50")), ("Silla", Decimal("499.50"))]
    assert t.filas[0].participacion == Decimal("75.0") and t.filas[0].anterior == Decimal("1000.00")
    assert t.otros.etiqueta == "Otros (1)" and t.otros.valor == Decimal("0.10")
    assert t.total == Decimal("2000.10")
    # empate: se ordena por nombre para que el informe salga siempre igual
    r2 = _resultado(tablas=[{"id": "t", "titulo": "T", "agrupar_por": "medio", "operacion": "contar"}])
    assert [(f.etiqueta, f.valor) for f in r2.tablas[0].filas] == [("Débito", 2), ("Efectivo", 2)]
    r3 = _resultado(tablas=[{"id": "t", "titulo": "T", "agrupar_por": "producto", "columna": "total",
                             "orden": "asc"}])
    assert r3.tablas[0].filas[0].etiqueta == "Lámpara"


def test_serie_por_dia_alineada_con_el_mes_anterior():
    r = _resultado(tablas=[{"id": "dias", "titulo": "Por día", "tipo": "serie", "columna": "total"}])
    t = r.tablas[0]
    assert len(t.filas) == 31 and t.filas[0].etiqueta == "01/10"
    assert t.filas[1].valor == Decimal("499.50") and t.filas[14].anterior == Decimal("1000.00")  # 15/9 vs 15/10
    assert t.filas[30].anterior is None  # septiembre tiene 30 días
    assert t.total == Decimal("2000.10")
    semanas = _resultado(tablas=[{"id": "s", "titulo": "S", "tipo": "serie", "agrupar_fecha": "semana",
                                  "columna": "total"}]).tablas[0]
    assert semanas.filas[0].etiqueta == "Sem. 28/09"  # semanas de lunes a domingo; solo suman datos del mes
    assert sum(f.valor for f in semanas.filas) == Decimal("2000.10")
