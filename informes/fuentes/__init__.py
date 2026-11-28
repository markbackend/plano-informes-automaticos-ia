"""Fuentes de datos. Todas devuelven una TablaCruda (encabezados + filas con su número de fila original).

    crear_fuente(definicion, ajustes) -> Fuente  con  leer(desde, hasta) -> TablaCruda

`desde`/`hasta` es la ventana que necesita el informe (período anterior + actual): SQL la usa para no traer toda
la base; los archivos y Sheets se leen enteros y se filtran después.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol


class ErrorFuente(RuntimeError):
    """No se pudo leer la fuente (archivo inexistente, sin permiso, consulta inválida...)."""


@dataclass
class TablaCruda:
    encabezados: list[str]
    filas: list[tuple[int, list[Any]]]          # (número de fila como lo ve el cliente, valores)
    origen: str = ""                            # descripción para el informe ("ventas.csv", "Sheets: Ventas")
    avisos: list[str] = field(default_factory=list)


class Fuente(Protocol):
    def leer(self, desde: date, hasta: date) -> TablaCruda: ...


def crear_fuente(definicion, ajustes, http=None) -> Fuente:
    tipo = definicion.fuente.tipo
    if tipo == "csv":
        from .archivos import FuenteCSV
        return FuenteCSV(definicion.ruta_fuente(), definicion.fuente, ajustes)
    if tipo == "excel":
        from .archivos import FuenteExcel
        return FuenteExcel(definicion.ruta_fuente(), definicion.fuente, ajustes)
    if tipo == "sheets":
        from .sheets import crear_fuente_sheets
        return crear_fuente_sheets(definicion.fuente, ajustes, http)
    if tipo == "sql":
        from .sql import FuenteSQL
        return FuenteSQL(ajustes.url_base_datos(definicion.fuente.conexion), definicion.fuente.consulta, ajustes)
    raise ErrorFuente(f"Tipo de fuente desconocido: {tipo}")
