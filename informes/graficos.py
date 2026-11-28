"""Gráficos PNG con matplotlib (backend Agg, sin ventana), con números en formato argentino.

matplotlib no es thread-safe: se usa la API de objetos (Figure, sin pyplot) y un lock.
Estilo: barras finas, grilla tenue, un solo eje; azul = período actual, naranja = anterior (con leyenda).
"""
from __future__ import annotations

import threading
from decimal import Decimal
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

from .definicion import Grafico  # noqa: E402
from .formato import formatear, numero_ar  # noqa: E402
from .indicadores import ResultadoTabla  # noqa: E402

AZUL = "#257de0"
NARANJA = "#f47230"
TEXTO = "#191919"
TEXTO_SECUNDARIO = "#666666"
GRILLA = "#e6e6e6"
_LOCK = threading.Lock()


def _m(texto: str) -> str:
    """matplotlib toma lo que está entre dos '$' como fórmula: 'Combo $5 y $10' rompería el gráfico."""
    return texto.replace("$", r"\$")


def _eje_ar(formato: str):
    def f(valor, _pos):
        v = Decimal(str(valor))
        if formato in ("monto", "monto_entero"):
            return _m("$ " + numero_ar(v, 0))
        if formato == "porcentaje":
            return numero_ar(v, 0) + " %"
        return numero_ar(v, 0 if v == v.to_integral_value() else 1)
    return FuncFormatter(f)


def _recortar(texto: str, largo: int = 28) -> str:
    return _m(texto if len(texto) <= largo else texto[:largo - 1] + "…")


def _estilo(ax) -> None:
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    for lado in ("left", "bottom"):
        ax.spines[lado].set_color("#bbbbbb")
    ax.tick_params(colors=TEXTO_SECUNDARIO, labelsize=8)
    ax.set_axisbelow(True)


def dibujar(tabla: ResultadoTabla, grafico: Grafico, ruta: Path, etiqueta_actual: str,
            etiqueta_anterior: str) -> Path | None:
    """Dibuja el gráfico y devuelve la ruta del PNG (None si no hay datos para graficar)."""
    filas = [f for f in tabla.filas if f.valor is not None]
    if not filas:
        return None
    etiquetas = [_recortar(f.etiqueta) for f in filas]
    valores = [float(f.valor) for f in filas]
    anteriores = [float(f.anterior) if f.anterior is not None else None for f in filas]
    hay_anterior = tabla.comparar and any(a is not None for a in anteriores)
    titulo = _m(grafico.titulo or tabla.titulo)
    etiqueta_actual, etiqueta_anterior = _m(etiqueta_actual), _m(etiqueta_anterior)

    with _LOCK:
        fig = Figure(figsize=(7.2, 3.6 if grafico.tipo != "barras_h" else max(2.4, 0.42 * len(filas) + 1.2)),
                     dpi=150)
        ax = fig.add_subplot()
        _estilo(ax)
        if grafico.tipo == "linea":
            x = list(range(len(filas)))
            ax.plot(x, valores, color=AZUL, linewidth=2, marker="o", markersize=4, label=etiqueta_actual)
            if hay_anterior:
                xa = [i for i, a in zip(x, anteriores) if a is not None]
                ax.plot(xa, [a for a in anteriores if a is not None], color=NARANJA, linewidth=1.5,
                        linestyle="--", marker="o", markersize=3, label=etiqueta_anterior)
            paso = max(1, len(x) // 12)
            ax.set_xticks(x[::paso], etiquetas[::paso], rotation=0)
            ax.yaxis.set_major_formatter(_eje_ar(tabla.formato))
            ax.yaxis.set_major_locator(MaxNLocator(5))
            ax.grid(axis="y", color=GRILLA, linewidth=0.8)
            ax.set_ylim(bottom=min(0, min(valores)))
        elif grafico.tipo == "barras_h":
            y = list(range(len(filas)))[::-1]  # el primero del ranking arriba
            alto = 0.38 if hay_anterior else 0.6
            ax.barh([p + (alto / 2 if hay_anterior else 0) for p in y], valores, height=alto, color=AZUL,
                    label=etiqueta_actual)
            if hay_anterior:
                ax.barh([p - alto / 2 for p in y], [a or 0 for a in anteriores], height=alto, color=NARANJA,
                        label=etiqueta_anterior)
            ax.set_yticks(y, etiquetas)
            ax.xaxis.set_major_formatter(_eje_ar(tabla.formato))
            ax.xaxis.set_major_locator(MaxNLocator(5))
            ax.grid(axis="x", color=GRILLA, linewidth=0.8)
            maximo = max(valores + [a or 0 for a in anteriores])
            ax.set_xlim(0, maximo * 1.22 if maximo > 0 else 1)
            for p, f in zip(y, filas):  # etiqueta directa solo del valor actual
                ax.text(float(f.valor), p + (alto / 2 if hay_anterior else 0), "  " + _m(formatear(f.valor, tabla.formato)),
                        va="center", fontsize=7, color=TEXTO)
        else:
            x = list(range(len(filas)))
            ancho = 0.38 if hay_anterior else 0.6
            ax.bar([p - (ancho / 2 if hay_anterior else 0) for p in x], valores, width=ancho, color=AZUL,
                   label=etiqueta_actual)
            if hay_anterior:
                ax.bar([p + ancho / 2 for p in x], [a or 0 for a in anteriores], width=ancho, color=NARANJA,
                       label=etiqueta_anterior)
            paso = max(1, len(x) // 12)
            ax.set_xticks(x[::paso], etiquetas[::paso], rotation=30 if len(filas) > 6 else 0,
                          ha="right" if len(filas) > 6 else "center")
            ax.yaxis.set_major_formatter(_eje_ar(tabla.formato))
            ax.yaxis.set_major_locator(MaxNLocator(5))
            ax.grid(axis="y", color=GRILLA, linewidth=0.8)
        ax.set_title(titulo, loc="left", fontsize=10, color=TEXTO, pad=10)
        if hay_anterior:
            ax.legend(frameon=False, fontsize=8, loc="best")
        fig.tight_layout()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(ruta, format="png", facecolor="white")
    return ruta


def generar_graficos(resultado, carpeta: Path) -> list[tuple[Grafico, Path]]:
    salida = []
    tablas = {t.id: t for t in resultado.tablas}
    for n, g in enumerate(resultado.definicion.graficos, start=1):
        ruta = dibujar(tablas[g.tabla], g, carpeta / f"grafico_{n}_{g.tabla}.png",
                       resultado.periodo.etiqueta.capitalize(), resultado.periodo_anterior.etiqueta.capitalize())
        if ruta:
            salida.append((g, ruta))
    return salida
