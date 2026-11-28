"""Cálculo de indicadores, rankings y series con Decimal (nunca float), período actual contra anterior."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .definicion import Definicion, Tabla
from .formato import clave_texto, fecha_ar, formatear, porcentaje
from .limpieza import Calidad, cumple
from .periodos import Periodo, subperiodos

CIEN = Decimal(100)
SIN_DATO = "(sin dato)"


@dataclass
class ValorIndicador:
    id: str
    titulo: str
    formato: str
    actual: Decimal | None
    anterior: Decimal | None
    comparar: bool

    @property
    def en_puntos(self) -> bool:
        """Un indicador que ya es un porcentaje se compara en puntos porcentuales (21 % -> 25 % = +4 p.p.)."""
        return self.formato == "porcentaje"

    @property
    def variacion(self) -> Decimal | None:
        """Variación porcentual contra el período anterior (None si no hay base para comparar)."""
        if not self.comparar or self.actual is None or self.anterior is None:
            return None
        if self.en_puntos:
            return (self.actual - self.anterior).quantize(Decimal("0.1"), ROUND_HALF_UP)
        if self.anterior == 0:
            return None
        return ((self.actual - self.anterior) / abs(self.anterior) * CIEN).quantize(Decimal("0.1"), ROUND_HALF_UP)

    @property
    def texto_actual(self) -> str:
        return formatear(self.actual, self.formato)

    @property
    def texto_anterior(self) -> str:
        return formatear(self.anterior, self.formato)

    @property
    def texto_variacion(self) -> str:
        v = self.variacion
        if v is None:
            return ""
        if self.en_puntos:
            return porcentaje(v, 1, signo=True).replace(" %", " p.p.")
        return porcentaje(v, 1, signo=True)


@dataclass
class FilaTabla:
    etiqueta: str
    valor: Decimal | None
    anterior: Decimal | None = None
    participacion: Decimal | None = None  # % sobre el total de la tabla


@dataclass
class ResultadoTabla:
    id: str
    titulo: str
    tipo: str
    formato: str
    comparar: bool
    filas: list[FilaTabla]
    total: Decimal | None = None
    otros: FilaTabla | None = None  # lo que quedó fuera del ranking


@dataclass
class Resultado:
    definicion: Definicion
    periodo: Periodo
    periodo_anterior: Periodo
    indicadores: list[ValorIndicador]
    tablas: list[ResultadoTabla]
    calidad: Calidad
    registros_actual: int
    registros_anterior: int
    avisos: list[str] = field(default_factory=list)

    def indicador(self, ident: str) -> ValorIndicador:
        return next(i for i in self.indicadores if i.id == ident)

    def tabla(self, ident: str) -> ResultadoTabla:
        return next(t for t in self.tablas if t.id == ident)


def operar(registros: list[dict[str, Any]], operacion: str, columna: str | None) -> Decimal | None:
    if operacion == "contar":
        if columna:
            return Decimal(sum(1 for r in registros if r.get(columna) is not None))
        return Decimal(len(registros))
    if operacion == "contar_distintos":
        return Decimal(len({clave_texto(r.get(columna)) for r in registros if r.get(columna) is not None}))
    valores = [r[columna] for r in registros if r.get(columna) is not None]
    if not valores:
        return Decimal(0) if operacion == "suma" else None
    if operacion == "suma":
        return sum(valores, Decimal(0))
    if operacion == "promedio":
        return (sum(valores, Decimal(0)) / len(valores)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    if operacion == "maximo":
        return max(valores)
    if operacion == "minimo":
        return min(valores)
    raise ValueError(f"Operación desconocida: {operacion}")


def _dividir(a: Decimal | None, b: Decimal | None, por_cien: bool) -> Decimal | None:
    if a is None or b in (None, Decimal(0)):
        return None
    resultado = a / b * (CIEN if por_cien else 1)
    return resultado.quantize(Decimal("0.01"), ROUND_HALF_UP)


def _filtrar(registros: list[dict], filtros, definicion: Definicion, zona) -> list[dict]:
    if not filtros:
        return registros
    return [r for r in registros if all(cumple(r, f, definicion, zona) for f in filtros)]


def calcular_indicadores(definicion: Definicion, actual: list[dict], anterior: list[dict], zona=None
                         ) -> list[ValorIndicador]:
    salida: dict[str, ValorIndicador] = {}
    for ind in definicion.indicadores:
        if ind.operacion == "division":
            num, den = salida[ind.numerador], salida[ind.denominador]
            valor = ValorIndicador(ind.id, ind.titulo, ind.formato, _dividir(num.actual, den.actual, ind.por_cien),
                                   _dividir(num.anterior, den.anterior, ind.por_cien), ind.comparar)
        else:
            valor = ValorIndicador(
                ind.id, ind.titulo, ind.formato,
                operar(_filtrar(actual, ind.filtros, definicion, zona), ind.operacion, ind.columna),
                operar(_filtrar(anterior, ind.filtros, definicion, zona), ind.operacion, ind.columna),
                ind.comparar)
        salida[ind.id] = valor
    return list(salida.values())


def _agrupar(registros: list[dict], columna: str) -> dict[Any, list[dict]]:
    """Agrupa sin distinguir mayúsculas, acentos ni espacios ('Lucía' = 'LUCIA ')."""
    grupos: dict[Any, list[dict]] = {}
    for r in registros:
        grupos.setdefault(clave_texto(r.get(columna)), []).append(r)
    return grupos


def _nombre_del_grupo(registros: list[dict], columna: str) -> Any:
    """Cómo mostrar el grupo: la forma de escribirlo que más se repite (si empatan, la primera)."""
    conteo = Counter(r.get(columna) for r in registros)
    return max(conteo, key=lambda v: conteo[v])


def _etiqueta(valor: Any) -> str:
    if valor is None:
        return SIN_DATO
    if hasattr(valor, "strftime"):
        return fecha_ar(valor)
    return str(valor)


def calcular_tabla(tabla: Tabla, definicion: Definicion, periodo: Periodo, anterior_periodo: Periodo,
                   actual: list[dict], anterior: list[dict], zona=None) -> ResultadoTabla:
    actual = _filtrar(actual, tabla.filtros, definicion, zona)
    anterior = _filtrar(anterior, tabla.filtros, definicion, zona)
    if tabla.tipo == "serie":
        filas = []
        partes_ant = subperiodos(anterior_periodo, tabla.agrupar_fecha)
        col = definicion.columna_fecha
        for i, parte in enumerate(subperiodos(periodo, tabla.agrupar_fecha)):
            en_parte = [r for r in actual if parte.contiene(r[col])]
            valor_ant = None
            if tabla.comparar and i < len(partes_ant):
                valor_ant = operar([r for r in anterior if partes_ant[i].contiene(r[col])], tabla.operacion,
                                   tabla.columna)
            etiqueta = fecha_ar(parte.desde)[:5] if tabla.agrupar_fecha == "dia" else (
                f"Sem. {fecha_ar(parte.desde)[:5]}" if tabla.agrupar_fecha == "semana" else parte.etiqueta)
            filas.append(FilaTabla(etiqueta, operar(en_parte, tabla.operacion, tabla.columna), valor_ant))
        total = operar(actual, tabla.operacion, tabla.columna) if tabla.operacion in ("suma", "contar") else None
        return ResultadoTabla(tabla.id, tabla.titulo, "serie", tabla.formato, tabla.comparar, filas, total)

    grupos = _agrupar(actual, tabla.agrupar_por)
    grupos_ant = _agrupar(anterior, tabla.agrupar_por)
    nombres = {clave: _nombre_del_grupo(regs, tabla.agrupar_por) for clave, regs in grupos.items()}
    calculados = [(clave, operar(regs, tabla.operacion, tabla.columna)) for clave, regs in grupos.items()]
    # orden estable: por valor (sin valor al final) y, si empatan, por nombre
    signo = -1 if tabla.orden == "desc" else 1
    calculados.sort(key=lambda kv: (kv[1] is None, signo * kv[1] if kv[1] is not None else 0,
                                    _etiqueta(nombres[kv[0]]).lower()))
    sumable = tabla.operacion in ("suma", "contar")
    total = sum((v for _, v in calculados if v is not None), Decimal(0)) if sumable else None
    filas = []
    for clave, valor in calculados[:tabla.limite]:
        valor_ant = operar(grupos_ant[clave], tabla.operacion, tabla.columna) if (
            tabla.comparar and clave in grupos_ant) else None
        part = (valor / total * CIEN).quantize(Decimal("0.1"), ROUND_HALF_UP) if (
            sumable and total and valor is not None) else None
        filas.append(FilaTabla(_etiqueta(nombres[clave]), valor, valor_ant, part))
    otros = None
    resto = calculados[tabla.limite:]
    if resto and sumable:
        valor_resto = sum((v for _, v in resto if v is not None), Decimal(0))
        part = (valor_resto / total * CIEN).quantize(Decimal("0.1"), ROUND_HALF_UP) if total else None
        otros = FilaTabla(f"Otros ({len(resto)})", valor_resto, None, part)
    return ResultadoTabla(tabla.id, tabla.titulo, "ranking", tabla.formato, tabla.comparar, filas, total, otros)


def calcular(definicion: Definicion, registros: list[dict], periodo: Periodo, calidad: Calidad,
             zona=None) -> Resultado:
    anterior_periodo = periodo.anterior()
    col = definicion.columna_fecha
    actual = [r for r in registros if periodo.contiene(r[col])]
    anterior = [r for r in registros if anterior_periodo.contiene(r[col])]
    avisos = []
    if not actual:
        avisos.append(f"No hay registros en el período ({periodo.etiqueta}).")
    if not anterior:
        avisos.append(f"No hay registros del período anterior ({anterior_periodo.etiqueta}): no se compara.")
    return Resultado(
        definicion=definicion, periodo=periodo, periodo_anterior=anterior_periodo,
        indicadores=calcular_indicadores(definicion, actual, anterior, zona),
        tablas=[calcular_tabla(t, definicion, periodo, anterior_periodo, actual, anterior, zona)
                for t in definicion.tablas],
        calidad=calidad, registros_actual=len(actual), registros_anterior=len(anterior), avisos=avisos,
    )
