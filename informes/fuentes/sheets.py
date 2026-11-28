"""Google Sheets: lee una pestaña (o un rango) con la API v4 values.get.

Se pide UNFORMATTED_VALUE + SERIAL_NUMBER: los números llegan como número y las fechas como número de serie,
sin depender de la configuración regional de la planilla (una planilla en inglés formatearía 1,234.50).
Google omite las celdas vacías del final de cada fila: se completan con None.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any
from urllib.parse import quote

import httpx

from . import ErrorFuente, TablaCruda
from .google import ClienteGoogle, CuentaServicio, ErrorGoogle, SCOPE_SHEETS_LECTURA

log = logging.getLogger("informes.sheets")


def rango_a1(hoja: str) -> str:
    return "'" + hoja.replace("'", "''") + "'"


class FuenteSheets:
    def __init__(self, cliente: ClienteGoogle, planilla_id: str, hoja: str | None, rango: str | None,
                 fila_encabezado: int = 1, base_url: str = "https://sheets.googleapis.com/v4",
                 max_filas: int = 500_000):
        self.cliente, self.planilla_id = cliente, planilla_id
        self.rango = rango or rango_a1(hoja or "")
        self.fila_encabezado, self.base_url, self.max_filas = fila_encabezado, base_url.rstrip("/"), max_filas

    def leer(self, desde: date | None = None, hasta: date | None = None) -> TablaCruda:
        url = f"{self.base_url}/spreadsheets/{quote(self.planilla_id, safe='')}/values/{quote(self.rango, safe='')}"
        params = {"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER",
                  "majorDimension": "ROWS"}
        try:
            datos = self.cliente.get(url, params)
        except ErrorGoogle as e:
            ayuda = ""
            if e.estado == 403:
                ayuda = " Compartí la planilla (como lector) con el email de la cuenta de servicio."
            elif e.estado == 404:
                ayuda = " Revisá planilla_id."
            elif e.estado == 400:
                ayuda = " Revisá el nombre de la pestaña o el rango."
            raise ErrorFuente(f"No pude leer la planilla: {e}.{ayuda}") from e
        valores: list[list[Any]] = datos.get("values") or []  # si el rango está vacío, Google no manda "values"
        if len(valores) < self.fila_encabezado:
            raise ErrorFuente("La planilla está vacía o no tiene la fila de encabezados")
        encabezados = [str(c).strip() for c in valores[self.fila_encabezado - 1]]
        ancho = len(encabezados)
        filas = []
        for numero, fila in enumerate(valores[self.fila_encabezado:], start=self.fila_encabezado + 1):
            if not any(c not in (None, "") for c in fila):
                continue
            if len(filas) >= self.max_filas:
                raise ErrorFuente(f"La planilla tiene más de {self.max_filas} filas (MAX_FILAS)")
            filas.append((numero, list(fila) + [None] * (ancho - len(fila))))
        log.info("Sheets %s: %s filas", self.rango, len(filas))
        return TablaCruda(encabezados, filas, origen=f"Google Sheets ({self.rango})")


def crear_fuente_sheets(fuente, ajustes, http: httpx.Client | None = None) -> FuenteSheets:
    if not ajustes.google_credenciales:
        raise ErrorFuente("Falta GOOGLE_CREDENCIALES en el .env (ruta al JSON de la cuenta de servicio)")
    http = http or httpx.Client(timeout=httpx.Timeout(60, connect=10))
    try:
        auth = CuentaServicio.desde_archivo(ajustes.google_credenciales, scopes=[SCOPE_SHEETS_LECTURA], http=http)
    except ErrorGoogle as e:
        raise ErrorFuente(str(e)) from e
    return FuenteSheets(ClienteGoogle(http, auth), fuente.planilla_id, fuente.hoja, fuente.rango,
                        fuente.fila_encabezado, ajustes.google_sheets_url, ajustes.max_filas)
