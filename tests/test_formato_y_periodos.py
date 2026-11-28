from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from informes.formato import (ErrorDato, a_decimal, a_fecha, a_texto, formatear, normalizar_encabezado, numero_ar,
                              pesos, porcentaje)
from informes.periodos import interpretar, periodo_que_contiene, subperiodos

AR = ZoneInfo("America/Argentina/Buenos_Aires")


@pytest.mark.parametrize("texto, esperado", [
    ("$ 1.234,50", "1234.50"), ("1.234.567,89", "1234567.89"), ("1234,5", "1234.5"), ("1.234", "1234"),
    ("1234.50", "1234.50"), ("-$ 150,00", "-150.00"), ("(150,00)", "-150.00"), ("$ 1.500", "1500"),
    ("ARS 2.000,10", "2000.10"), ("0,5", "0.5"), ("+12", "12"), (15000.5, "15000.5"), (0.1, "0.1"), (7, "7"),
])
def test_decimal_argentino(texto, esperado):
    assert a_decimal(texto) == Decimal(esperado)


@pytest.mark.parametrize("texto", ["1,234.56", "12,34,56", "1.23.4", "abc", "1.234,5,6", "--5x", True])
def test_decimal_rechaza_ambiguos_o_basura(texto):
    with pytest.raises(ErrorDato):
        a_decimal(texto)


def test_decimal_formato_ingles_y_vacios():
    assert a_decimal("1,234.56", "en") == Decimal("1234.56")
    with pytest.raises(ErrorDato):
        a_decimal("1.234,56", "en")
    assert a_decimal("") is None and a_decimal(None) is None and a_decimal("  - ") is None
    with pytest.raises(ErrorDato):
        a_decimal(float("nan"))


@pytest.mark.parametrize("valor, esperado", [
    ("19/11/2026", date(2026, 11, 19)), ("05/03/26", date(2026, 3, 5)), ("2026-11-19", date(2026, 11, 19)),
    ("19-11-2026", date(2026, 11, 19)), ("19/11/2026 23:15", date(2026, 11, 19)),
    (datetime(2026, 11, 19, 8, 0), date(2026, 11, 19)), (46345, date(2026, 11, 19)),  # número de serie
    (46345.75, date(2026, 11, 19)),
])
def test_fechas(valor, esperado):
    assert a_fecha(valor) == esperado


def test_fecha_dia_mes_nunca_mes_dia_y_rechazos():
    assert a_fecha("03/04/2026") == date(2026, 4, 3)  # 3 de abril, no 4 de marzo
    for malo in ("31/02/2026", "11/31/2026", "mañana", 0, True):
        with pytest.raises(ErrorDato):
            a_fecha(malo)


def test_fecha_con_zona_se_pasa_a_argentina():
    # 02:00 UTC del 1/11 son las 23:00 del 31/10 en Argentina: la venta es de octubre
    assert a_fecha(datetime(2026, 11, 1, 2, 0, tzinfo=timezone.utc), AR) == date(2026, 10, 31)
    assert a_fecha("2026-11-01T02:00:00Z", AR) == date(2026, 10, 31)


def test_salida_argentina_sin_depender_del_locale():
    assert pesos(Decimal("1234567.891")) == "$ 1.234.567,89"
    assert pesos(Decimal("-150")) == "-$ 150,00"
    assert pesos(Decimal("999.995")) == "$ 1.000,00"
    assert numero_ar(Decimal("1234567.5"), 0) == "1.234.568"
    assert porcentaje(Decimal("12.345"), 1, signo=True) == "+12,3 %"
    assert porcentaje(Decimal("-4"), 1, signo=True) == "-4,0 %"
    assert formatear(Decimal("1500"), "monto_entero") == "$ 1.500"
    assert formatear(Decimal("12.50"), "numero") == "12,50"
    assert formatear(None, "monto") == "sin datos"


def test_textos_y_encabezados():
    assert normalizar_encabezado("  Facturación   Total ") == "facturacion total"
    assert a_texto(1001.0) == "1001"
    assert a_texto("  Peña   SRL ") == "Peña SRL"
    assert a_texto("   ") is None


def test_periodos_mes_semana_trimestre():
    hoy = date(2026, 11, 28)
    octubre = interpretar("mes", None, hoy)
    assert (octubre.desde, octubre.hasta, octubre.clave, octubre.etiqueta) == (
        date(2026, 10, 1), date(2026, 11, 1), "2026-10", "octubre de 2026")
    assert octubre.anterior().clave == "2026-09"
    assert interpretar("mes", "actual", hoy).clave == "2026-11"
    assert interpretar("mes", "2026-01", hoy).anterior().clave == "2025-12"  # cruce de año
    assert interpretar("mes", "02/2026", hoy).clave == "2026-02"
    semana = interpretar("semana", None, hoy)  # sábado 28/11 -> semana anterior: lunes 16 a domingo 22
    assert semana.desde == date(2026, 11, 16) and semana.ultimo_dia == date(2026, 11, 22)
    assert semana.clave == "2026-W47"
    assert interpretar("trimestre", "2026-T1", hoy).anterior().clave == "2025-T4"
    assert interpretar("anio", "2026", hoy).anterior().etiqueta == "año 2025"
    assert interpretar("dia", "2026-03-01", hoy).anterior().desde == date(2026, 2, 28)


def test_periodo_invalido_da_mensaje_con_ejemplo():
    with pytest.raises(ValueError, match="2026-10"):
        interpretar("mes", "octubre", date(2026, 11, 28))
    with pytest.raises(ValueError):
        interpretar("mes", "2026-13", date(2026, 11, 28))
    with pytest.raises(ValueError):
        periodo_que_contiene("quincena", date(2026, 11, 28))


def test_subperiodos_cubren_el_periodo_sin_huecos():
    octubre = interpretar("mes", "2026-10", date(2026, 11, 28))
    dias = subperiodos(octubre, "dia")
    assert len(dias) == 31 and dias[0].desde == octubre.desde and dias[-1].hasta == octubre.hasta
    semanas = subperiodos(octubre, "semana")
    assert semanas[0].desde <= octubre.desde and semanas[-1].hasta >= octubre.hasta
    assert all(a.hasta == b.desde for a, b in zip(semanas, semanas[1:]))
    assert sum(1 for d in octubre.dias()) == (octubre.hasta - octubre.desde) // timedelta(days=1)
