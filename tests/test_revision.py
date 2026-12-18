"""Pruebas de los problemas encontrados en la segunda vuelta (relectura del código)."""
from datetime import date
from decimal import Decimal

import pytest

from informes.definicion import Grafico
from informes.fuentes import ErrorFuente, TablaCruda
from informes.fuentes.sql import FuenteSQL
from informes.graficos import dibujar
from informes.indicadores import calcular
from informes.limpieza import limpiar
from informes.motor import generar
from informes.periodos import interpretar
from tests.conftest import definicion_minima

OCTUBRE = interpretar("mes", "2026-10", date(2026, 11, 28))


def test_url_con_clave_no_aparece_en_los_errores(ajustes):
    with pytest.raises(ErrorFuente) as e:
        FuenteSQL("motorinventado://lector:ClaveDePrueba1@db.interna/ventas", "SELECT 1", ajustes).leer(
            date(2026, 1, 1), date(2026, 2, 1))
    assert "ClaveDePrueba1" not in str(e.value) and e.value.__cause__ is None
    with pytest.raises(ErrorFuente) as e2:
        FuenteSQL("postgresql+psycopg://lector:ClaveDePrueba1@db.interna/ventas", "SELECT 1", ajustes).leer(
            date(2026, 1, 1), date(2026, 2, 1))  # sin driver instalado o sin red: igual sin la clave
    assert "ClaveDePrueba1" not in str(e2.value)


def test_mismo_nombre_con_otra_escritura_es_el_mismo_grupo():
    filas = [("01/10/2026", "Lucía", "$ 100,00", "x"), ("02/10/2026", "LUCIA ", "$ 50,00", "x"),
             ("03/10/2026", "Lucía", "$ 10,00", "x"), ("04/10/2026", "Tomás", "$ 70,00", "x")]
    d = definicion_minima(
        indicadores=[{"id": "vendedores", "titulo": "Vendedores", "operacion": "contar_distintos",
                      "columna": "producto"}],
        tablas=[{"id": "t", "titulo": "T", "agrupar_por": "producto", "columna": "total", "formato": "monto"}])
    t = TablaCruda(["Fecha", "Producto", "Total", "Medio"], [(n, list(f)) for n, f in enumerate(filas, start=2)])
    datos = limpiar(t, d)
    r = calcular(d, datos.registros, OCTUBRE, datos.calidad)
    assert r.indicadores[0].actual == 2
    assert [(f.etiqueta, f.valor) for f in r.tablas[0].filas] == [("Lucía", Decimal("160.00")),
                                                                   ("Tomás", Decimal("70.00"))]


def test_signos_pesos_en_nombres_no_rompen_los_graficos(tmp_path):
    # sin escapar, matplotlib falla con ValueError al dibujar "Promo $2x1^$" (lo toma como fórmula incompleta)
    filas = [("01/10/2026", "Promo $2x1^$", "$ 100,00", "x"), ("01/09/2026", "Promo $2x1^$", "$ 80,00", "x")]
    d = definicion_minima(tablas=[{"id": "t", "titulo": "Ventas en $ y en $$", "agrupar_por": "producto",
                                   "columna": "total", "formato": "monto"}])
    t = TablaCruda(["Fecha", "Producto", "Total", "Medio"], [(n, list(f)) for n, f in enumerate(filas, start=2)])
    datos = limpiar(t, d)
    r = calcular(d, datos.registros, OCTUBRE, datos.calidad)
    for tipo in ("barras", "barras_h", "linea"):
        ruta = dibujar(r.tablas[0], Grafico("t", tipo), tmp_path / f"{tipo}.png", "Oct $", "Sep $")
        assert ruta.stat().st_size > 5000


def test_caracteres_de_control_no_rompen_el_word(definicion, servicios, tmp_path, ejemplos):
    csv = tmp_path / "sucio.csv"
    texto = ejemplos["csv"].read_bytes().decode("cp1252")
    texto = texto.replace(";Lucía;", ";Lu\x01cía\x08;")  # el vendedor aparece en la tabla "Ventas por vendedor"
    csv.write_bytes(texto.encode("cp1252"))
    definicion.fuente.ruta = str(csv)
    informe = generar(definicion, servicios, "2026-10")
    vendedores = [f.etiqueta for f in informe.resultado.tabla("por_vendedor").filas]
    assert "Lucía" in vendedores
    from docx import Document
    celdas = [c.text for t in Document(str(informe.archivos[1])).tables for fila in t.rows for c in fila.cells]
    assert "Lucía" in celdas
