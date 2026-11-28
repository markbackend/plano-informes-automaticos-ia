from pathlib import Path

import pytest

from informes.definicion import ErrorDefinicion, cargar, desde_dict
from tests.conftest import RAIZ, definicion_minima


def test_las_definiciones_de_ejemplo_cargan():
    d = cargar(RAIZ / "definiciones" / "ventas_mensual.yaml")
    assert d.id == "ventas_mensual" and d.periodo == "mes" and d.fuente.tipo == "csv"
    assert [i.id for i in d.indicadores][:3] == ["ventas", "operaciones", "ticket"]
    assert d.columna("fecha").obligatoria  # la columna de fecha del período es obligatoria siempre
    assert d.envio.para == ["gerencia@example.com"] and d.programacion.hora_minuto == (8, 0)
    for nombre in ("ventas_sql.yaml", "ventas_sheets.yaml"):
        assert cargar(RAIZ / "definiciones" / "ejemplos" / nombre).titulo


def test_forma_corta_de_columna_y_valores_por_defecto():
    d = definicion_minima()
    assert d.columna("producto").origen == "Producto" and d.columna("producto").tipo == "texto"
    assert d.formatos == ["pdf", "word"] and d.resumen_ia is True and d.envio is None


def test_junta_todos_los_errores_con_el_campo_a_corregir():
    with pytest.raises(ErrorDefinicion) as e:
        definicion_minima(
            indicadores=[
                {"id": "Ventas Totales", "titulo": "x", "operacion": "suma", "columna": "producto"},
                {"id": "b", "titulo": "y", "operacion": "promediar", "columna": "total"},
                {"id": "c", "titulo": "z", "operacion": "division", "numerador": "nada", "denominador": "b"},
            ],
            tablas=[{"id": "t", "titulo": "T", "agrupar_por": "inexistente", "columna": "total"}],
            graficos=[{"tabla": "otra"}],
        )
    texto = str(e.value)
    assert "indicadores[0].id" in texto                         # id con mayúsculas/espacios
    assert "tiene que ser una columna de tipo monto" in texto   # sumar un texto
    assert "indicadores[1].operacion" in texto                  # operación desconocida
    assert "indicadores[2].numerador" in texto                  # división con referencia inexistente
    assert "tablas[0].agrupar_por" in texto and "graficos[0].tabla" in texto


@pytest.mark.parametrize("cambios, fragmento", [
    ({"fuente": {"tipo": "xml"}}, "fuente.tipo"),
    ({"fuente": {"tipo": "sql", "conexion": "ventas"}}, "fuente.consulta"),
    ({"fuente": {"tipo": "sheets", "planilla_id": "abc"}}, "hoja"),
    ({"periodo": {"tipo": "mes", "columna_fecha": "producto"}}, "tiene que ser de tipo fecha"),
    ({"envio": {"para": ["no-es-un-mail"]}}, "email inválido"),
    ({"envio": {"para": ["a@b.com"], "asunto": "Hola {titulo.__class__}"}}, "desconocido"),
    ({"envio": {"para": ["a@b.com"], "asunto": "Hola\nBcc: x@y.com"}}, "saltos de línea"),
    ({"programacion": {"frecuencia": "mensual", "hora": "25:00"}}, "HH:MM"),
    ({"programacion": {"frecuencia": "mensual", "dia": 31}}, "programacion.dia"),
    ({"clave_unica": ["comprobante"]}, "clave_unica"),
    ({"filtros": [{"columna": "medio", "operador": "en", "valor": "Efectivo"}]}, "tiene que ser una lista"),
])
def test_errores_de_configuracion(cambios, fragmento):
    with pytest.raises(ErrorDefinicion, match=fragmento):
        definicion_minima(**cambios)


def test_dos_columnas_no_pueden_leer_el_mismo_encabezado():
    with pytest.raises(ErrorDefinicion, match="mismo encabezado"):
        definicion_minima(columnas={"fecha": {"origen": "Fecha", "tipo": "fecha"}, "a": "Total",
                                    "total": {"origen": "total", "tipo": "monto"}})


def test_yaml_roto_o_vacio(tmp_path: Path):
    roto = tmp_path / "roto.yaml"
    roto.write_text("titulo: [sin cerrar", encoding="utf-8")
    with pytest.raises(ErrorDefinicion, match="sintaxis"):
        cargar(roto)
    vacio = tmp_path / "vacio.yaml"
    vacio.write_text("", encoding="utf-8")
    with pytest.raises(ErrorDefinicion, match="vacía"):
        cargar(vacio)
    with pytest.raises(ErrorDefinicion, match="No existe"):
        cargar(tmp_path / "no.yaml")


def test_yaml_no_ejecuta_etiquetas_de_python(tmp_path: Path):
    malo = tmp_path / "malo.yaml"
    malo.write_text("titulo: !!python/object/apply:os.system ['echo hackeado']\n", encoding="utf-8")
    with pytest.raises(ErrorDefinicion):
        cargar(malo)  # safe_load: no ejecuta nada


def test_emails_como_texto_separado_por_comas():
    d = desde_dict({**_base(), "envio": {"para": "a@empresa.com; b@empresa.com"}}, "x")
    assert d.envio.para == ["a@empresa.com", "b@empresa.com"]


def _base():
    return {"titulo": "T", "fuente": {"tipo": "csv", "ruta": "a.csv"},
            "columnas": {"fecha": {"tipo": "fecha"}, "total": {"tipo": "monto"}},
            "indicadores": [{"id": "v", "titulo": "V", "columna": "total"}]}
