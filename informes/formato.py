"""Números, montos y fechas en formato argentino, sin depender del locale del sistema.

Entrada (texto del cliente -> Decimal / date) y salida (Decimal / date -> texto para el informe).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

_MILES_AR = re.compile(r"^\d{1,3}(\.\d{3})+$")
_AR_CON_COMA = re.compile(r"^(\d{1,3}(\.\d{3})+|\d+),\d+$")
_EXCEL_EPOCA = date(1899, 12, 30)  # día 0 de Excel y de Google Sheets (SERIAL_NUMBER)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿]")


class ErrorDato(ValueError):
    """Un valor de una celda que no se pudo interpretar."""


# --------------------------------------------------------------------------- entrada

def sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def normalizar_encabezado(texto: object) -> str:
    """'  Fecha de Venta ' -> 'fecha de venta'; 'Facturación' -> 'facturacion'."""
    return re.sub(r"\s+", " ", sin_acentos(str(texto or "")).strip().lower())


def a_decimal(valor: object, formato: str = "ar") -> Decimal | None:
    """Convierte una celda a Decimal.

    formato="ar": `$ 1.234,50`, `1234,5`, `1.234` (miles), `1234.50` (un punto sin grupo de 3 = decimal).
    formato="en": `1,234.50`. Rechaza lo ambiguo en vez de adivinar. Vacío -> None.
    Acepta negativos con `-` o entre paréntesis (contable).
    """
    if valor is None:
        return None
    if isinstance(valor, bool):
        raise ErrorDato(f"No es un número: {valor!r}")
    if isinstance(valor, Decimal):
        return valor
    if isinstance(valor, int):
        return Decimal(valor)
    if isinstance(valor, float):
        if valor != valor or valor in (float("inf"), float("-inf")):
            raise ErrorDato("Número inválido (NaN o infinito)")
        return Decimal(repr(valor))  # repr: el decimal más corto que representa el float (0.1 -> '0.1')
    texto = str(valor).replace(" ", " ").replace(" ", " ").strip()
    if texto in ("", "-", "--"):
        return None
    negativo = False
    if texto.startswith("(") and texto.endswith(")"):
        negativo, texto = True, texto[1:-1]
    texto = texto.replace("$", "").replace("ARS", "").replace("USD", "").replace("U$S", "").replace(" ", "")
    if texto.startswith("-"):
        negativo, texto = not negativo, texto[1:]
    elif texto.startswith("+"):
        texto = texto[1:]
    if not texto or not re.fullmatch(r"[\d.,]+", texto):
        raise ErrorDato(f"No es un número: {valor!r}")
    if formato == "en":
        if not re.fullmatch(r"(\d{1,3}(,\d{3})+|\d+)(\.\d+)?", texto):
            raise ErrorDato(f"Número con formato inesperado: {valor!r}")
        limpio = texto.replace(",", "")
    else:
        if "," in texto:
            if not _AR_CON_COMA.fullmatch(texto):
                raise ErrorDato(f"Número ambiguo o con formato inglés: {valor!r} (se espera 1.234,50)")
            limpio = texto.replace(".", "").replace(",", ".")
        elif "." in texto:
            limpio = texto.replace(".", "") if _MILES_AR.fullmatch(texto) else texto
            if limpio.count(".") > 1:
                raise ErrorDato(f"Número con formato inesperado: {valor!r}")
        else:
            limpio = texto
    try:
        numero = Decimal(limpio)
    except InvalidOperation as e:
        raise ErrorDato(f"No es un número: {valor!r}") from e
    return -numero if negativo else numero


_FORMATOS_FECHA = ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y %H:%M",
                   "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M")


def a_fecha(valor: object, zona=None) -> date | None:
    """Convierte una celda a fecha (día/mes/año, nunca mes/día).

    Acepta date/datetime (Excel), número de serie (Excel / Google Sheets SERIAL_NUMBER) y texto con formatos
    explícitos. Si viene un datetime con zona, se pasa a `zona` (Argentina) antes de tomar el día.
    """
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return None
    if isinstance(valor, datetime):
        if valor.tzinfo is not None and zona is not None:
            valor = valor.astimezone(zona)
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, bool):
        raise ErrorDato(f"No es una fecha: {valor!r}")
    if isinstance(valor, (int, float, Decimal)):
        dias = float(valor)
        if not 1 <= dias < 2958466:  # hasta 31/12/9999
            raise ErrorDato(f"Número de serie de fecha fuera de rango: {valor!r}")
        return _EXCEL_EPOCA + timedelta(days=int(dias))
    texto = str(valor).strip()
    if texto.endswith("Z") or re.search(r"[+-]\d{2}:\d{2}$", texto):
        try:
            return a_fecha(datetime.fromisoformat(texto.replace("Z", "+00:00")), zona)
        except ValueError as e:
            raise ErrorDato(f"Fecha inválida: {valor!r}") from e
    for formato in _FORMATOS_FECHA:
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\.\d{1,6}", texto):  # 2026-10-15 10:30:00.000 (SQL)
        try:
            return datetime.fromisoformat(texto.replace(" ", "T")).date()
        except ValueError:
            pass
    raise ErrorDato(f"Fecha inválida o con formato desconocido: {valor!r} (se espera dd/mm/aaaa)")


def a_texto(valor: object) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)  # códigos numéricos que Excel guarda como 1001.0
    texto = _CONTROL.sub("", str(valor))  # caracteres de control de archivos sucios: rompen el Word (XML)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto or None


def clave_texto(valor: object) -> object:
    """Clave para agrupar/contar: 'Lucía', 'LUCIA ' y 'lucia' son la misma persona."""
    return normalizar_encabezado(valor) if isinstance(valor, str) else valor


# --------------------------------------------------------------------------- salida

def _redondear(valor: Decimal, decimales: int) -> Decimal:
    return Decimal(valor).quantize(Decimal(1).scaleb(-decimales), ROUND_HALF_UP)


def numero_ar(valor: Decimal | int | float, decimales: int = 0) -> str:
    """1234567.891 -> '1.234.568' (0 decimales) o '1.234.567,89' (2)."""
    v = _redondear(Decimal(str(valor)), decimales)
    texto = f"{abs(v):,.{decimales}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + texto


def pesos(valor: Decimal | int | float, decimales: int = 2) -> str:
    """'$ 1.234.567,89' | '-$ 150,00'."""
    v = _redondear(Decimal(str(valor)), decimales)
    return ("-" if v < 0 else "") + "$ " + numero_ar(abs(v), decimales)


def porcentaje(valor: Decimal, decimales: int = 1, signo: bool = False) -> str:
    """Decimal('12.345') -> '12,3 %' ; con signo: '+12,3 %' / '-4,0 %'."""
    v = _redondear(valor, decimales)
    texto = numero_ar(abs(v), decimales) + " %"
    if v < 0:
        return "-" + texto
    return ("+" + texto) if signo and v > 0 else texto


def formatear(valor: Decimal | int | None, formato: str) -> str:
    """Formatos de indicador: monto, monto_entero, entero, numero, porcentaje."""
    if valor is None:
        return "sin datos"
    if formato == "monto":
        return pesos(valor, 2)
    if formato == "monto_entero":
        return pesos(valor, 0)
    if formato == "entero":
        return numero_ar(valor, 0)
    if formato == "porcentaje":
        return porcentaje(Decimal(valor), 1)
    return numero_ar(valor, 2 if _redondear(Decimal(valor), 2) % 1 else 0)


def fecha_ar(valor: date | datetime) -> str:
    return valor.strftime("%d/%m/%Y")


def fecha_hora_ar(valor: datetime) -> str:
    return valor.strftime("%d/%m/%Y %H:%M")


def fecha_larga(valor: date) -> str:
    """'15 de octubre de 2026'."""
    return f"{valor.day} de {MESES[valor.month - 1]} de {valor.year}"
