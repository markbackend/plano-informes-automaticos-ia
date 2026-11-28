"""De la tabla cruda a registros tipados (Decimal, date, texto) + reporte de calidad de datos.

Las filas con problemas no frenan el informe: se descartan y se informan con el número de fila tal como lo ve
el cliente en Excel (fila 1 = encabezados), para que las pueda corregir.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .definicion import Definicion, Filtro
from .formato import ErrorDato, a_decimal, a_fecha, a_texto, normalizar_encabezado
from .fuentes import ErrorFuente, TablaCruda

MAX_EJEMPLOS = 50


@dataclass
class ProblemaFila:
    fila: int
    columna: str
    valor: str
    motivo: str


@dataclass
class Calidad:
    origen: str = ""
    filas_leidas: int = 0
    filas_validas: int = 0
    descartadas: int = 0
    duplicadas: int = 0
    filtradas: int = 0
    problemas: list[ProblemaFila] = field(default_factory=list)  # hasta MAX_EJEMPLOS
    avisos: list[str] = field(default_factory=list)

    def resumen(self) -> str:
        def n(cantidad: int, singular: str, plural: str) -> str:
            return f"{cantidad} {singular if cantidad == 1 else plural}"

        partes = [n(self.filas_leidas, "fila leída", "filas leídas"), n(self.filas_validas, "usada", "usadas")]
        if self.descartadas:
            partes.append(n(self.descartadas, "descartada", "descartadas") + " por datos inválidos")
        if self.duplicadas:
            partes.append(n(self.duplicadas, "repetida", "repetidas"))
        if self.filtradas:
            partes.append(n(self.filtradas, "excluida", "excluidas") + " por filtro")
        return ", ".join(partes)


@dataclass
class Datos:
    registros: list[dict[str, Any]]
    calidad: Calidad


def convertir(valor: Any, tipo: str, formato_numeros: str, zona=None) -> Any:
    if isinstance(valor, str) and not valor.strip():
        valor = None
    if tipo == "fecha":
        return a_fecha(valor, zona)
    if tipo in ("monto", "numero"):
        return a_decimal(valor, formato_numeros)
    return a_texto(valor)


def _comparable(valor: Any) -> Any:
    return normalizar_encabezado(valor) if isinstance(valor, str) else valor


def cumple(registro: dict[str, Any], filtro: Filtro, definicion: Definicion, zona=None) -> bool:
    actual = registro.get(filtro.columna)
    if filtro.operador == "vacio":
        return actual is None
    if filtro.operador == "no_vacio":
        return actual is not None
    tipo = definicion.columna(filtro.columna).tipo

    def tipar(v: Any) -> Any:
        try:
            return convertir(v, tipo, definicion.fuente.formato_numeros, zona)
        except ErrorDato as e:
            raise ErrorFuente(f"Filtro sobre {filtro.columna!r}: valor {v!r} inválido ({e})") from e

    if filtro.operador in ("en", "no_en"):
        opciones = {_comparable(tipar(v)) for v in filtro.valor}
        dentro = _comparable(actual) in opciones
        return dentro if filtro.operador == "en" else not dentro
    esperado = _comparable(tipar(filtro.valor))
    actual = _comparable(actual)
    if filtro.operador == "igual":
        return actual == esperado
    if filtro.operador == "distinto":
        return actual != esperado
    if actual is None or esperado is None:
        return False
    try:
        return {"mayor": actual > esperado, "mayor_igual": actual >= esperado,
                "menor": actual < esperado, "menor_igual": actual <= esperado}[filtro.operador]
    except TypeError as e:
        raise ErrorFuente(f"Filtro {filtro.operador!r} no aplica a la columna {filtro.columna!r}") from e


def limpiar(tabla: TablaCruda, definicion: Definicion, zona=None) -> Datos:
    calidad = Calidad(origen=tabla.origen, filas_leidas=len(tabla.filas), avisos=list(tabla.avisos))
    indice: dict[str, int] = {}
    for i, encabezado in enumerate(tabla.encabezados):
        clave = normalizar_encabezado(encabezado)
        if clave and clave not in indice:
            indice[clave] = i
        elif clave:
            calidad.avisos.append(f"El encabezado {encabezado!r} está repetido: se usa la primera columna")
    faltan = [c.origen for c in definicion.columnas if normalizar_encabezado(c.origen) not in indice]
    if faltan:
        raise ErrorFuente(f"En {tabla.origen or 'la fuente'} faltan las columnas: {', '.join(faltan)}. "
                          f"Encabezados encontrados: {', '.join(h for h in tabla.encabezados if h)}")
    posiciones = [(c, indice[normalizar_encabezado(c.origen)]) for c in definicion.columnas]

    registros: list[dict[str, Any]] = []
    vistos: set[tuple] = set()
    for numero, fila in tabla.filas:
        registro: dict[str, Any] = {"_fila": numero}
        problema = None
        for columna, pos in posiciones:
            crudo = fila[pos] if pos < len(fila) else None
            try:
                valor = convertir(crudo, columna.tipo, definicion.fuente.formato_numeros, zona)
            except ErrorDato as e:
                problema = ProblemaFila(numero, columna.origen, str(crudo)[:60], str(e))
                break
            if valor is None and columna.obligatoria:
                problema = ProblemaFila(numero, columna.origen, "", "celda vacía en una columna obligatoria")
                break
            registro[columna.nombre] = valor
        if problema:
            calidad.descartadas += 1
            if len(calidad.problemas) < MAX_EJEMPLOS:
                calidad.problemas.append(problema)
            continue
        if not all(cumple(registro, f, definicion, zona) for f in definicion.filtros):
            calidad.filtradas += 1
            continue
        if definicion.clave_unica:
            clave = tuple(_comparable(registro.get(c)) for c in definicion.clave_unica)
            if None in clave:  # sin comprobante no se puede saber si es la misma venta: se cuenta (no se descarta)
                registros.append(registro)
                continue
            if clave in vistos:
                calidad.duplicadas += 1
                continue
            vistos.add(clave)
        registros.append(registro)
    calidad.filas_validas = len(registros)
    if calidad.filas_leidas and calidad.descartadas / calidad.filas_leidas > 0.2:
        calidad.avisos.append(f"Atención: se descartó el {calidad.descartadas * 100 // calidad.filas_leidas} % de "
                              "las filas por datos inválidos. Revisar el formato de la fuente.")
    return Datos(registros, calidad)


def total_decimal(valores: list[Decimal]) -> Decimal:
    return sum(valores, Decimal(0))
