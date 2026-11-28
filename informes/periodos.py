"""Períodos de informe (día, semana, mes, trimestre, año) y su período anterior.

Un período es un rango de fechas [desde, hasta) en hora argentina. "anterior" = el último período completo
(lo normal para un informe programado: el 1/11 se manda el de octubre).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from .formato import MESES, fecha_ar

TIPOS = ("dia", "semana", "mes", "trimestre", "anio")


@dataclass(frozen=True)
class Periodo:
    tipo: str
    desde: date  # incluido
    hasta: date  # excluido

    @property
    def clave(self) -> str:
        """Identificador estable para el historial: 2026-10, 2026-W43, 2026-T4, 2026, 2026-10-15."""
        d = self.desde
        if self.tipo == "dia":
            return d.isoformat()
        if self.tipo == "semana":
            anio, semana, _ = d.isocalendar()
            return f"{anio}-W{semana:02d}"
        if self.tipo == "mes":
            return f"{d.year}-{d.month:02d}"
        if self.tipo == "trimestre":
            return f"{d.year}-T{(d.month - 1) // 3 + 1}"
        return str(d.year)

    @property
    def etiqueta(self) -> str:
        """Texto para el informe: 'octubre de 2026', 'semana del 19/10/2026 al 25/10/2026'..."""
        d = self.desde
        if self.tipo == "dia":
            return fecha_ar(d)
        if self.tipo == "semana":
            return f"semana del {fecha_ar(d)} al {fecha_ar(self.hasta - timedelta(days=1))}"
        if self.tipo == "mes":
            return f"{MESES[d.month - 1]} de {d.year}"
        if self.tipo == "trimestre":
            return f"{(d.month - 1) // 3 + 1}.º trimestre de {d.year}"
        return f"año {d.year}"

    @property
    def ultimo_dia(self) -> date:
        return self.hasta - timedelta(days=1)

    def contiene(self, dia: date) -> bool:
        return self.desde <= dia < self.hasta

    def anterior(self) -> "Periodo":
        return periodo_que_contiene(self.tipo, self.desde - timedelta(days=1))

    def siguiente(self) -> "Periodo":
        return periodo_que_contiene(self.tipo, self.hasta)

    def dias(self) -> list[date]:
        return [self.desde + timedelta(days=i) for i in range((self.hasta - self.desde).days)]


def _sumar_meses(d: date, meses: int) -> date:
    total = d.year * 12 + (d.month - 1) + meses
    return date(total // 12, total % 12 + 1, 1)


def periodo_que_contiene(tipo: str, dia: date) -> Periodo:
    if tipo not in TIPOS:
        raise ValueError(f"Tipo de período desconocido: {tipo!r}. Válidos: {', '.join(TIPOS)}")
    if tipo == "dia":
        return Periodo(tipo, dia, dia + timedelta(days=1))
    if tipo == "semana":
        lunes = dia - timedelta(days=dia.weekday())
        return Periodo(tipo, lunes, lunes + timedelta(days=7))
    if tipo == "mes":
        inicio = date(dia.year, dia.month, 1)
        return Periodo(tipo, inicio, _sumar_meses(inicio, 1))
    if tipo == "trimestre":
        inicio = date(dia.year, (dia.month - 1) // 3 * 3 + 1, 1)
        return Periodo(tipo, inicio, _sumar_meses(inicio, 3))
    return Periodo(tipo, date(dia.year, 1, 1), date(dia.year + 1, 1, 1))


def interpretar(tipo: str, texto: str | None, hoy: date) -> Periodo:
    """'anterior' (por defecto), 'actual', o una clave explícita: 2026-10, 2026-W43, 2026-T4, 2026, 2026-10-15."""
    texto = (texto or "anterior").strip().lower()
    if texto == "anterior":
        return periodo_que_contiene(tipo, hoy).anterior()
    if texto == "actual":
        return periodo_que_contiene(tipo, hoy)
    try:
        if tipo == "dia":
            dia = date.fromisoformat(texto) if "-" in texto else None
            if dia is None:
                from .formato import a_fecha
                dia = a_fecha(texto)
        elif tipo == "semana":
            m = re.fullmatch(r"(\d{4})-w(\d{1,2})", texto)
            if not m:
                raise ValueError
            dia = date.fromisocalendar(int(m[1]), int(m[2]), 1)
        elif tipo == "mes":
            m = re.fullmatch(r"(\d{4})-(\d{1,2})", texto) or re.fullmatch(r"(\d{1,2})/(\d{4})", texto)
            if not m:
                raise ValueError
            anio, mes = (int(m[1]), int(m[2])) if len(m[1]) == 4 else (int(m[2]), int(m[1]))
            dia = date(anio, mes, 1)
        elif tipo == "trimestre":
            m = re.fullmatch(r"(\d{4})-[tq]([1-4])", texto)
            if not m:
                raise ValueError
            dia = date(int(m[1]), (int(m[2]) - 1) * 3 + 1, 1)
        else:
            if not re.fullmatch(r"\d{4}", texto):
                raise ValueError
            dia = date(int(texto), 1, 1)
    except (ValueError, TypeError) as e:
        ejemplos = {"dia": "2026-10-15", "semana": "2026-W43", "mes": "2026-10", "trimestre": "2026-T4",
                    "anio": "2026"}
        raise ValueError(f"Período inválido {texto!r} para tipo {tipo!r} (ejemplo: {ejemplos.get(tipo)}, "
                         f"'anterior' o 'actual')") from e
    if dia is None:
        raise ValueError(f"Período inválido {texto!r}")
    return periodo_que_contiene(tipo, dia)


def subperiodos(periodo: Periodo, tipo: str) -> list[Periodo]:
    """Divide un período en partes (ej.: un mes en días o semanas) para la serie del gráfico."""
    partes, actual = [], periodo_que_contiene(tipo, periodo.desde)
    while actual.desde < periodo.hasta:
        partes.append(actual)
        actual = actual.siguiente()
    return partes
