"""CSV (encodings de Excel en Windows, separador ; o ,) y Excel .xlsx (openpyxl, solo lectura)."""
from __future__ import annotations

import csv
import io
import logging
import zipfile
from datetime import date
from pathlib import Path

from . import ErrorFuente, TablaCruda

log = logging.getLogger("informes.fuentes")

ENCODINGS = ("utf-8-sig", "cp1252")  # nunca latin-1 primero: decodifica todo sin error y esconde el problema


def _controlar_archivo(ruta: Path, max_mb: int) -> None:
    if not ruta.is_file():
        raise ErrorFuente(f"No existe el archivo {ruta}")
    tamano = ruta.stat().st_size
    if tamano > max_mb * 1024 * 1024:
        raise ErrorFuente(f"{ruta.name} pesa {tamano // (1024 * 1024)} MB (máximo {max_mb} MB, MAX_MB_ARCHIVO)")


def decodificar(datos: bytes, encoding: str | None = None) -> tuple[str, str]:
    """Devuelve (texto, encoding usado)."""
    candidatos = (encoding,) if encoding else ENCODINGS
    for enc in candidatos:
        try:
            return datos.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    raise ErrorFuente(f"No pude leer el texto con {', '.join(candidatos)}. Guardalo como 'CSV UTF-8' desde Excel")


def detectar_separador(muestra: str) -> str:
    try:
        return csv.Sniffer().sniff(muestra, delimiters=";,\t|").delimiter
    except csv.Error:
        primera = muestra.splitlines()[0] if muestra else ""
        return max((";", ",", "\t", "|"), key=primera.count)


class FuenteCSV:
    def __init__(self, ruta: Path, fuente, ajustes):
        self.ruta, self.fuente, self.ajustes = Path(ruta), fuente, ajustes

    def leer(self, desde: date | None = None, hasta: date | None = None) -> TablaCruda:
        _controlar_archivo(self.ruta, self.ajustes.max_mb_archivo)
        try:
            datos = self.ruta.read_bytes()
        except PermissionError as e:
            raise ErrorFuente(f"Sin permiso para leer {self.ruta.name} (¿está abierto en Excel?)") from e
        texto, encoding = decodificar(datos, self.fuente.encoding)
        separador = self.fuente.separador or detectar_separador(texto[:5000])
        lector = csv.reader(io.StringIO(texto, newline=""), delimiter=separador)
        encabezados: list[str] = []
        filas = []
        try:
            for numero, fila in enumerate(lector, start=1):
                if numero < self.fuente.fila_encabezado:
                    continue
                if numero == self.fuente.fila_encabezado:
                    encabezados = [c.strip() for c in fila]
                    continue
                if not any(c.strip() for c in fila):
                    continue
                if len(filas) >= self.ajustes.max_filas:
                    raise ErrorFuente(f"{self.ruta.name} tiene más de {self.ajustes.max_filas} filas (MAX_FILAS)")
                filas.append((numero, fila))
        except csv.Error as e:
            raise ErrorFuente(f"{self.ruta.name}: CSV mal formado ({e})") from e
        if not encabezados:
            raise ErrorFuente(f"{self.ruta.name} está vacío o no tiene la fila de encabezados")
        log.info("CSV %s: %s filas (encoding %s, separador %r)", self.ruta.name, len(filas), encoding, separador)
        return TablaCruda(encabezados, filas, origen=self.ruta.name)


class FuenteExcel:
    def __init__(self, ruta: Path, fuente, ajustes):
        self.ruta, self.fuente, self.ajustes = Path(ruta), fuente, ajustes

    def leer(self, desde: date | None = None, hasta: date | None = None) -> TablaCruda:
        from openpyxl import load_workbook

        _controlar_archivo(self.ruta, self.ajustes.max_mb_archivo)
        sufijo = self.ruta.suffix.lower()
        if sufijo == ".xls":
            raise ErrorFuente(f"{self.ruta.name} es un Excel viejo (.xls): abrilo y guardalo como .xlsx")
        if sufijo not in (".xlsx", ".xlsm") or not zipfile.is_zipfile(self.ruta):
            raise ErrorFuente(f"{self.ruta.name} no es un archivo .xlsx válido")
        try:
            # data_only: el valor calculado de las fórmulas (el que guardó Excel), no la fórmula
            libro = load_workbook(self.ruta, read_only=True, data_only=True)
        except PermissionError as e:
            raise ErrorFuente(f"Sin permiso para leer {self.ruta.name} (¿está abierto en Excel?)") from e
        except Exception as e:  # openpyxl lanza varias excepciones distintas para archivos rotos
            raise ErrorFuente(f"No pude abrir {self.ruta.name}: {type(e).__name__}") from e
        try:
            if self.fuente.hoja:
                if self.fuente.hoja not in libro.sheetnames:
                    raise ErrorFuente(f"{self.ruta.name} no tiene la hoja {self.fuente.hoja!r}. "
                                      f"Hojas: {', '.join(libro.sheetnames)}")
                hoja = libro[self.fuente.hoja]
            else:
                hoja = libro.worksheets[0]
            encabezados: list[str] = []
            filas = []
            for numero, fila in enumerate(hoja.iter_rows(values_only=True), start=1):
                if numero < self.fuente.fila_encabezado:
                    continue
                if numero == self.fuente.fila_encabezado:
                    encabezados = ["" if c is None else str(c).strip() for c in fila]
                    continue
                if not any(c is not None and str(c).strip() != "" for c in fila):
                    continue
                if len(filas) >= self.ajustes.max_filas:
                    raise ErrorFuente(f"{self.ruta.name} tiene más de {self.ajustes.max_filas} filas (MAX_FILAS)")
                filas.append((numero, list(fila)))
            titulo = hoja.title
        finally:
            libro.close()
        if not any(encabezados):
            raise ErrorFuente(f"{self.ruta.name}: la fila {self.fuente.fila_encabezado} no tiene encabezados")
        while encabezados and not encabezados[-1]:
            encabezados.pop()
        log.info("Excel %s (%s): %s filas", self.ruta.name, titulo, len(filas))
        return TablaCruda(encabezados, filas, origen=f"{self.ruta.name} (hoja {titulo})")
