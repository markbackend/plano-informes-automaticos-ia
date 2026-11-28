"""Resumen escrito por IA a partir de los números YA calculados, con verificación de cifras.

1. `hechos()` arma un bloque de texto con todos los números del informe, ya formateados en argentino.
2. La IA redacta usando solo esos números (prompt de sistema en prompt_resumen.md).
3. `verificar()` extrae cada número del texto y lo compara con los de los hechos, según su contexto:
   `$ 1.234,50` tiene que ser un monto del informe, `12,3 %` un porcentaje del informe, y un número suelto
   alguno de los números del informe (o un entero chico, para "los 3 productos"). También revisa que "subió" /
   "bajó" coincida con el signo de la variación que se menciona en la misma oración.
4. Si falla, se reintenta una vez diciéndole a la IA qué números estaban mal; si vuelve a fallar (o la IA no
   responde), se usa un resumen armado con una plantilla, sin IA. Nunca sale un número que no se calculó.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .formato import ErrorDato, a_decimal, fecha_ar, formatear, porcentaje, sin_acentos
from .ia import ErrorIA, Proveedor
from .indicadores import Resultado

log = logging.getLogger("informes.resumen")

PROMPT_SISTEMA = (Path(__file__).with_name("prompt_resumen.md")).read_text(encoding="utf-8")
MAX_ENTERO_LIBRE = 10
_NUMERO = re.compile(r"\d[\d.,]*\d|\d")
_SUBE = re.compile(r"\b(aument\w*|sub(?:i|e|ió|en|ieron)\w*|crec\w*|increment\w*|mejor\w*|alza|super[oóa]\w*)\b",
                   re.IGNORECASE)
_BAJA = re.compile(r"\b(baj\w*|ca[yí]\w*|disminu\w*|descend\w*|reduj\w*|reduc\w*|merm\w*|retroc\w*|empeor\w*)\b",
                   re.IGNORECASE)


@dataclass
class ResumenFinal:
    texto: str
    origen: str                 # "ia" (verificado) | "plantilla" (sin IA)
    motivo: str = ""            # por qué se usó la plantilla
    intentos: int = 0
    tokens_entrada: int = 0
    tokens_salida: int = 0
    errores: list[str] = field(default_factory=list)  # problemas de los intentos rechazados


def _seguro(texto: str, largo: int = 80) -> str:
    """Los nombres de productos/clientes vienen de los datos del cliente: no pueden cerrar etiquetas del prompt."""
    texto = re.sub(r"\s+", " ", str(texto)).replace("<", "‹").replace(">", "›")
    return texto[:largo]


def hechos(r: Resultado) -> str:
    d = r.definicion
    lineas = [
        f"Informe: {_seguro(d.titulo)}" + (f" - {_seguro(d.empresa)}" if d.empresa else ""),
        f"Período: {r.periodo.etiqueta} (del {fecha_ar(r.periodo.desde)} al {fecha_ar(r.periodo.ultimo_dia)}).",
        f"Período anterior (para comparar): {r.periodo_anterior.etiqueta}.",
        f"Registros usados en el período: {r.registros_actual}.",
        "",
        "Indicadores:",
    ]
    for i in r.indicadores:
        linea = f"- {_seguro(i.titulo)}: {i.texto_actual}"
        if i.comparar and i.anterior is not None:
            linea += f" | período anterior: {i.texto_anterior}"
            if i.variacion is not None:
                linea += f" | variación: {i.texto_variacion}"
        lineas.append(linea)
    for t in r.tablas:
        lineas += ["", f"{_seguro(t.titulo)}:"]
        filas = t.filas if t.tipo == "ranking" else [f for f in t.filas if f.valor]
        if t.tipo == "serie" and len(filas) > 12:  # series largas: solo máximo y mínimo
            con_valor = [f for f in t.filas if f.valor is not None]
            if con_valor:
                maximo = max(con_valor, key=lambda f: f.valor)
                minimo = min(con_valor, key=lambda f: f.valor)
                lineas.append(f"- Valor más alto: {maximo.etiqueta} con {formatear(maximo.valor, t.formato)}")
                lineas.append(f"- Valor más bajo: {minimo.etiqueta} con {formatear(minimo.valor, t.formato)}")
            continue
        for n, f in enumerate(filas, start=1):
            linea = f"{n}. {_seguro(f.etiqueta)}: {formatear(f.valor, t.formato)}"
            if f.participacion is not None:
                linea += f" ({porcentaje(f.participacion)} del total)"
            if t.comparar and f.anterior is not None:
                linea += f" | período anterior: {formatear(f.anterior, t.formato)}"
            lineas.append(linea)
        if t.otros:
            lineas.append(f"- {t.otros.etiqueta}: {formatear(t.otros.valor, t.formato)}")
    if r.avisos:
        lineas += ["", "Avisos: " + " ".join(r.avisos)]
    return "\n".join(lineas)


def mensaje_para_ia(r: Resultado, max_palabras: int, instrucciones: str = "", errores_previos: list[str] | None = None
                    ) -> str:
    partes = [f"<datos>\n{hechos(r)}\n</datos>", "",
              f"Escribí el resumen del informe en español rioplatense, en 2 o 3 párrafos y como máximo "
              f"{max_palabras} palabras."]
    if instrucciones:
        partes.append(f"Indicaciones del dueño del informe: {_seguro(instrucciones, 600)}")
    if errores_previos:
        partes.append("Tu respuesta anterior tenía estos errores, corregilos usando SOLO los números de <datos>:\n- "
                      + "\n- ".join(errores_previos))
    return "\n".join(partes)


# --------------------------------------------------------------------------- verificación

@dataclass
class Permitidos:
    montos: set[Decimal]
    porcentajes: set[Decimal]
    numeros: set[Decimal]


def _tokens(texto: str):
    """(valor, tipo, crudo) de cada número del texto. tipo: monto | porcentaje | numero | invalido."""
    for m in _NUMERO.finditer(texto):
        crudo = m.group(0)
        antes = texto[max(0, m.start() - 3):m.start()]
        despues = texto[m.end():m.end() + 10]
        tipo = "numero"
        if re.search(r"\$\s?$", antes):
            tipo = "monto"
        elif re.match(r"\s?(%|por ?ciento|p\.\s?p\.|puntos)", despues, re.IGNORECASE):
            tipo = "porcentaje"
        try:
            valor = a_decimal(crudo, "ar")
        except ErrorDato:
            yield None, "invalido", crudo
            continue
        yield abs(valor), tipo, crudo


def _porcentajes_y_signo(texto: str) -> list[tuple[Decimal, str, str]]:
    """Cada porcentaje con el signo pegado si lo tiene: (valor absoluto, signo '+' / '-' / '', texto)."""
    salida = []
    for m in re.finditer(r"(?<![\w.,+\-−])([+\-−]?)(\d[\d.,]*\d|\d)\s?(?=%|p\.\s?p\.)", texto):
        try:
            valor = a_decimal(m.group(2), "ar")
        except ErrorDato:
            continue
        salida.append((valor, {"+": "+", "": ""}.get(m.group(1), "-"), m.group(0)))
    return salida


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", sin_acentos(texto)).lower()


def permitidos(texto_hechos: str) -> Permitidos:
    """Porcentajes y números: exactos (Decimal compara 5 == 5,0). Montos: exactos o redondeados a pesos enteros.

    No se aceptan porcentajes redondeados: con muchos porcentajes en el informe, "12 %" coincidiría por casualidad
    con algún 11,5 % y dejaría pasar un dato falso.
    """
    p = Permitidos(set(), set(), set())
    for valor, tipo, _ in _tokens(texto_hechos):
        if valor is None:
            continue
        p.numeros.add(valor)
        if tipo == "monto":
            entero = valor.quantize(Decimal(1), ROUND_HALF_UP)
            p.montos |= {valor, entero}
            p.numeros.add(entero)
        elif tipo == "porcentaje":
            p.porcentajes.add(valor)
    return p


def etiquetas(r: Resultado) -> list[str]:
    """Textos que vienen de los datos o de la configuración (productos, vendedores, títulos)."""
    salida = {r.definicion.titulo, r.definicion.empresa}
    salida |= {i.titulo for i in r.indicadores} | {t.titulo for t in r.tablas}
    salida |= {f.etiqueta for t in r.tablas if t.tipo == "ranking" for f in t.filas}
    return [e for e in salida if e and re.search(r"\d", e)]


def quitar_etiquetas(texto: str, nombres: list[str]) -> str:
    """Saca los nombres (originales y neutralizados) para que sus dígitos no cuenten como cifras.

    Así un producto llamado "Cama 160x200" se puede nombrar, pero un "producto" llamado "las ventas subieron
    500 %" no habilita a la IA a decir 500 %.
    """
    for nombre in sorted(nombres, key=len, reverse=True):
        for variante in {nombre, _seguro(nombre), re.sub(r"\s+", " ", nombre)}:
            texto = re.sub(re.escape(variante), " ", texto, flags=re.IGNORECASE)
    return texto


def verificar(texto: str, r: Resultado, texto_hechos: str, max_palabras: int) -> list[str]:
    """Lista de problemas del resumen (vacía = se puede usar)."""
    errores: list[str] = []
    nombres = etiquetas(r)
    p = permitidos(quitar_etiquetas(texto_hechos, nombres))
    texto_original, texto = texto, quitar_etiquetas(texto, nombres)
    for valor, tipo, crudo in _tokens(texto):
        if tipo == "invalido" or valor is None:
            errores.append(f"'{crudo}' no está en formato argentino (usar 1.234,50)")
        elif tipo == "monto" and valor not in p.montos:
            errores.append(f"el monto $ {crudo} no figura en los datos")
        elif tipo == "porcentaje" and valor not in p.porcentajes:
            errores.append(f"el porcentaje {crudo} % no figura en los datos")
        elif tipo == "numero" and valor not in p.numeros and not (valor == valor.to_integral_value()
                                                                  and valor <= MAX_ENTERO_LIBRE):
            errores.append(f"el número {crudo} no figura en los datos")
    if re.search(r"\d\s*(millones?|mil|miles|k|MM)\b", texto, re.IGNORECASE):
        errores.append("no abreviar cifras (millones, mil, k): copiarlas completas")
    # signo: "+5,0 %" cuando en los datos es "-5,0 %" (el valor absoluto existe, el signo no)
    en_datos = {(v, s) for v, s, _ in _porcentajes_y_signo(quitar_etiquetas(texto_hechos, nombres))}
    for valor, signo, crudo in _porcentajes_y_signo(texto):
        if not signo or valor not in p.porcentajes:  # sin signo, o un porcentaje que ya se marcó como inventado
            continue
        if (valor, signo) not in en_datos and not (signo == "+" and (valor, "") in en_datos):
            errores.append(f"el porcentaje {crudo.strip()} tiene el signo cambiado respecto de los datos")
    # dirección: "subió" con una variación negativa (o al revés) en la misma oración
    con_variacion = [i for i in r.indicadores if i.variacion not in (None, Decimal(0))]
    for oracion in re.split(r"(?<=[.;!?])\s+|\n+", texto):
        sube, baja = bool(_SUBE.search(oracion)), bool(_BAJA.search(oracion))
        if sube == baja:  # ninguna o las dos palabras: no se puede juzgar
            continue
        porcentajes = {val for val, t, _ in _tokens(oracion) if t == "porcentaje"}
        juzgados = []
        for ind in con_variacion:
            if abs(ind.variacion) not in porcentajes:
                continue
            # la oración habla de este indicador si lo nombra o si ningún otro tiene esa misma variación
            mismos = [i for i in con_variacion if abs(i.variacion) in porcentajes]
            if ind.titulo.lower() not in oracion.lower() and len(mismos) > 1:
                continue
            juzgados.append(ind)
        if not juzgados:
            # sin porcentaje: "las ventas totales subieron" cuando bajaron. Se juzga solo si la oración nombra
            # exactamente un indicador (por su título) que tenga variación
            nombrados = [i for i in r.indicadores if _normalizar(i.titulo) in _normalizar(oracion)]
            if len(nombrados) == 1 and nombrados[0] in con_variacion:
                juzgados = nombrados
        for ind in juzgados:
            if (ind.variacion < 0 and sube) or (ind.variacion > 0 and baja):
                errores.append(f"dice que {ind.titulo} {'subió' if sube else 'bajó'}, pero la variación es "
                               f"{ind.texto_variacion}")
    palabras = len(texto_original.split())
    if palabras > max_palabras * 1.5:
        errores.append(f"es demasiado largo ({palabras} palabras, máximo {max_palabras})")
    if not texto_original.strip():
        errores.append("está vacío")
    return list(dict.fromkeys(errores))


def limpiar_texto(texto: str) -> str:
    """Saca marcas de Markdown que la IA a veces agrega (el PDF/Word muestran texto plano)."""
    texto = re.sub(r"^#+\s*", "", texto, flags=re.M)
    texto = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), texto)
    texto = re.sub(r"^\s*[-*]\s+", "", texto, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


# --------------------------------------------------------------------------- plantilla (sin IA)

def resumen_plantilla(r: Resultado) -> str:
    """Resumen determinístico: se usa si la IA está apagada, falla o no pasa la verificación."""
    if r.registros_actual == 0:
        return f"No hay registros para {r.periodo.etiqueta}."
    oraciones = []
    for i in r.indicadores[:5]:
        oracion = f"{i.titulo}: {i.texto_actual}"
        if i.variacion is not None:
            if i.variacion != 0:
                oracion += f", {i.texto_variacion} respecto de {r.periodo_anterior.etiqueta} ({i.texto_anterior})"
            else:
                oracion += f", igual que en {r.periodo_anterior.etiqueta}"
        oraciones.append(oracion + ".")
    primer = [f"En {r.periodo.etiqueta}: " + " ".join(oraciones)]
    for t in r.tablas:
        if t.tipo == "ranking" and t.filas:
            f = t.filas[0]
            extra = f" ({porcentaje(f.participacion)} del total)" if f.participacion is not None else ""
            primer.append(f"{t.titulo}: el primer lugar es {f.etiqueta} con {formatear(f.valor, t.formato)}{extra}.")
    return "\n\n".join(primer)


def generar_resumen(r: Resultado, proveedor: Proveedor | None, max_tokens: int = 800) -> ResumenFinal:
    d = r.definicion
    if not d.resumen_ia or proveedor is None:
        return ResumenFinal(resumen_plantilla(r), "plantilla", "IA desactivada")
    if r.registros_actual == 0:
        return ResumenFinal(resumen_plantilla(r), "plantilla", "sin registros en el período")
    texto_hechos = hechos(r)
    final = ResumenFinal("", "plantilla")
    errores: list[str] = []
    for intento in (1, 2):
        final.intentos = intento
        try:
            respuesta = proveedor.redactar(PROMPT_SISTEMA, mensaje_para_ia(r, d.max_palabras, d.instrucciones_ia,
                                                                         errores or None), max_tokens)
        except ErrorIA as e:
            log.warning("La IA no respondió: %s", e)
            final.texto, final.motivo = resumen_plantilla(r), f"la IA no respondió ({e})"
            return final
        final.tokens_entrada += respuesta.tokens_entrada
        final.tokens_salida += respuesta.tokens_salida
        texto = limpiar_texto(respuesta.texto)
        errores = verificar(texto, r, texto_hechos, d.max_palabras)
        final.errores += [f"intento {intento}: {e}" for e in errores]
        if not errores:
            final.texto, final.origen = texto, "ia"
            return final
        log.warning("Resumen de IA rechazado (intento %s): %s", intento, "; ".join(errores))
    final.texto = resumen_plantilla(r)
    final.motivo = "la IA usó cifras que no se pudieron verificar: " + "; ".join(errores[:5])
    return final
