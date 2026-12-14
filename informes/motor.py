"""Orquesta un informe: leer -> limpiar -> calcular -> resumen IA verificado -> gráficos -> PDF/Word -> email -> historial."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import documentos
from .config import Ajustes
from .correo import Enviador, ErrorEnvio, ResultadoEnvio, armar_mensaje, crear_enviador
from .definicion import DIAS_SEMANA, Definicion, Programacion
from .fuentes import Fuente, crear_fuente
from .graficos import generar_graficos
from .historial import Historial, ahora_utc
from .ia import Proveedor, crear_proveedor
from .indicadores import Resultado, calcular
from .limpieza import limpiar
from .periodos import Periodo, interpretar
from .resumen import ResumenFinal, generar_resumen

log = logging.getLogger("informes.motor")


@dataclass
class Servicios:
    """Todo lo externo, inyectable para probar sin red ni cuentas."""
    ajustes: Ajustes
    historial: Historial
    proveedor_ia: Proveedor | None
    enviador: Enviador
    fuente: Fuente | None = None                       # si se pasa, reemplaza a la del YAML (pruebas)
    reloj: Callable[[], datetime] = lambda: datetime.now(timezone.utc)

    @classmethod
    def desde_ajustes(cls, ajustes: Ajustes) -> "Servicios":
        return cls(ajustes=ajustes, historial=Historial(ajustes.ruta_historial),
                   proveedor_ia=crear_proveedor(ajustes), enviador=crear_enviador(ajustes))

    def ahora(self) -> datetime:
        return self.reloj().astimezone(self.ajustes.zona)


@dataclass
class Informe:
    ejecucion_id: int
    resultado: Resultado
    resumen: ResumenFinal
    archivos: list[Path]
    envio: ResultadoEnvio | None = None
    envio_estado: str = "no_pedido"   # no_pedido | enviado | ya_enviado | incierto | fallido
    envio_error: str = ""
    avisos: list[str] = field(default_factory=list)


def _valores_indicadores(r: Resultado) -> dict:
    return {i.id: {"actual": str(i.actual) if i.actual is not None else None,
                   "anterior": str(i.anterior) if i.anterior is not None else None,
                   "variacion": str(i.variacion) if i.variacion is not None else None} for i in r.indicadores}


def generar(definicion: Definicion, s: Servicios, periodo: str | None = None, enviar: bool = False,
            forzar: bool = False, origen: str = "manual") -> Informe:
    if enviar and definicion.envio is None:  # antes de leer y generar todo para nada
        raise ErrorEnvio(f"El informe {definicion.id} no tiene bloque 'envio' en el YAML (destinatarios)")
    if enviar and getattr(s.enviador, "es_real", False) and definicion.direcciones_de_ejemplo():
        # el YAML de ejemplo (o uno copiado sin adaptar): con SMTP real no se manda nada (EMAIL_MODO=archivo sí)
        raise ErrorEnvio("No se envía a direcciones de ejemplo.\n" + "\n".join(definicion.direcciones_de_ejemplo()))
    ahora = s.ahora()
    p: Periodo = interpretar(definicion.periodo, periodo, ahora.date())
    if p.desde > ahora.date():
        raise ValueError(f"El período {p.etiqueta} todavía no empezó")
    ident = s.historial.iniciar(definicion.id, p.clave, origen)
    log.info("Informe %s, período %s (ejecución %s)", definicion.id, p.clave, ident)
    try:
        fuente = s.fuente or crear_fuente(definicion, s.ajustes)
        tabla = fuente.leer(p.anterior().desde, p.hasta)
        datos = limpiar(tabla, definicion, s.ajustes.zona)
        resultado = calcular(definicion, datos.registros, p, datos.calidad, s.ajustes.zona)
        if p.contiene(ahora.date()):
            resultado.avisos.append(f"El período todavía no terminó: datos hasta el {ahora:%d/%m/%Y %H:%M}.")
        resumen = generar_resumen(resultado, s.proveedor_ia, s.ajustes.max_tokens_resumen)
        carpeta = s.ajustes.carpeta_salidas / definicion.id / p.clave
        graficos = generar_graficos(resultado, carpeta / "graficos")
        contenido = documentos.Contenido(resultado, resumen, graficos, ahora.replace(tzinfo=None))
        archivos = documentos.generar(contenido, carpeta, definicion.formatos)
    except Exception as e:
        s.historial.actualizar(ident, estado="error", fin_utc=ahora_utc(), error=f"{type(e).__name__}: {e}"[:1000])
        raise
    s.historial.actualizar(
        ident, estado="generado", fin_utc=ahora_utc(), archivos=[str(a) for a in archivos],
        indicadores=_valores_indicadores(resultado), resumen=resumen.texto, resumen_origen=resumen.origen,
        resumen_motivo=resumen.motivo or None, tokens_ia=resumen.tokens_entrada + resumen.tokens_salida,
        filas_leidas=datos.calidad.filas_leidas, filas_descartadas=datos.calidad.descartadas)
    informe = Informe(ident, resultado, resumen, archivos, avisos=resultado.avisos + datos.calidad.avisos)
    if resumen.origen == "plantilla" and definicion.resumen_ia and resumen.motivo:
        informe.avisos.append(f"Resumen sin IA: {resumen.motivo}")
    if enviar:
        _enviar(informe, definicion, s, forzar)
    return informe


def _enviar(informe: Informe, d: Definicion, s: Servicios, forzar: bool) -> None:
    r = informe.resultado
    if d.envio is None:
        raise ErrorEnvio(f"El informe {d.id} no tiene bloque 'envio' en el YAML")
    if not forzar:
        previo = s.historial.estado_periodo(d.id, r.periodo.clave)
        if previo == "enviado":
            informe.envio_estado = "ya_enviado"
            s.historial.actualizar(informe.ejecucion_id, error="no se reenvió: el período ya se había enviado")
            log.info("%s %s ya se había enviado: no se reenvía (usar --forzar)", d.id, r.periodo.clave)
            return
    # el mail se arma ANTES de reservar el envío: si falla algo local (plantilla, adjuntos), el período no queda
    # marcado 'enviando' (incierto) sin que haya salido nada
    campos = {"titulo": d.titulo, "periodo": r.periodo.etiqueta, "empresa": d.empresa, "resumen": informe.resumen.texto}
    try:
        mensaje = armar_mensaje(
            s.ajustes.email_remitente, d.envio.para, d.envio.asunto.format_map(campos),
            d.envio.cuerpo.format_map(campos), informe.archivos, d.envio.cc, d.envio.cco,
            s.ajustes.email_responder_a, s.ajustes.max_mb_adjuntos)
    except ErrorEnvio as e:
        informe.envio_estado, informe.envio_error = "fallido", str(e)
        s.historial.actualizar(informe.ejecucion_id, estado="envio_fallido", error=str(e)[:1000])
        log.error("No se pudo armar el email de %s %s: %s", d.id, r.periodo.clave, e)
        return
    except Exception as e:
        s.historial.actualizar(informe.ejecucion_id, estado="envio_fallido",
                               error=f"No se pudo armar el email: {type(e).__name__}: {e}"[:1000])
        raise
    if forzar:
        s.historial.actualizar(informe.ejecucion_id, estado="enviando")
    elif not s.historial.marcar_enviando(informe.ejecucion_id, d.id, r.periodo.clave):
        informe.envio_estado = "incierto"
        informe.envio_error = ("Hay un envío de este período sin confirmar (estado 'enviando'): revisar si llegó "
                               "y, si no, reenviar con --forzar")
        s.historial.actualizar(informe.ejecucion_id, error=informe.envio_error)
        log.warning(informe.envio_error)
        return
    try:
        resultado = s.enviador.enviar(mensaje)
    except ErrorEnvio as e:
        informe.envio_estado, informe.envio_error = "fallido", str(e)
        s.historial.actualizar(informe.ejecucion_id, estado="envio_fallido", error=str(e)[:1000])
        log.error("No se pudo enviar %s %s: %s", d.id, r.periodo.clave, e)
        return
    informe.envio, informe.envio_estado = resultado, "enviado"
    if resultado.rechazados:
        informe.avisos.append(f"Destinatarios rechazados: {', '.join(resultado.rechazados)}")
    try:
        s.historial.actualizar(informe.ejecucion_id, estado="enviado", enviado_utc=ahora_utc(),
                               message_id=resultado.message_id, destinatarios=", ".join(resultado.aceptados),
                               error=("rechazados: " + str(resultado.rechazados)) if resultado.rechazados else None)
    except Exception as e:  # el mail YA salió: no se pierde ni se reenvía; queda 'enviando' (incierto) + aviso
        log.critical("El email de %s %s se envió (Message-ID %s) pero no se pudo registrar: %s",
                     d.id, r.periodo.clave, resultado.message_id, e)
        try:
            with (s.ajustes.carpeta_datos / "envios_sin_registrar.log").open("a", encoding="utf-8") as f:
                f.write(f"{ahora_utc()}\t{d.id}\t{r.periodo.clave}\t{resultado.message_id}\t"
                        f"{', '.join(resultado.aceptados)}\n")
        except OSError:
            pass
        informe.avisos.append("El email se envió pero no se pudo guardar en el historial (ver el log)")


# --------------------------------------------------------------------------- programados

def momento_programado(prog: Programacion, ahora: datetime) -> datetime:
    """El último momento programado que corresponde al ciclo actual (hoy / esta semana / este mes)."""
    h, m = prog.hora_minuto
    hoy = ahora.date()
    if prog.frecuencia == "diaria":
        dia = hoy
    elif prog.frecuencia == "semanal":
        dia = hoy - timedelta(days=hoy.weekday()) + timedelta(days=DIAS_SEMANA.index(prog.dia_semana))
    else:
        dia = hoy.replace(day=prog.dia)
    return datetime.combine(dia, time(h, m), tzinfo=ahora.tzinfo)


def correr_programados(definiciones: list[Definicion], s: Servicios) -> list[tuple[Definicion, str, Informe | None]]:
    """Genera y envía los informes cuyo horario ya pasó y cuyo período anterior todavía no se envió.

    Pensado para que el Programador de tareas / cron lo llame cada hora: si la PC estuvo apagada, se pone al día
    en la siguiente corrida, y nunca manda dos veces el mismo período.
    """
    ahora = s.ahora()
    salida = []
    for d in definiciones:
        if d.programacion is None:
            continue
        if d.envio is not None and getattr(s.enviador, "es_real", False) and d.direcciones_de_ejemplo():
            salida.append((d, f"salteado: {d.direcciones_de_ejemplo()[0]} (si es el informe de ejemplo, borrá "
                              f"{d.archivo or d.id + '.yaml'} o sacalo de la carpeta)", None))
            continue
        if ahora < momento_programado(d.programacion, ahora):
            salida.append((d, "todavía no es la hora", None))
            continue
        periodo = interpretar(d.periodo, "anterior", ahora.date())
        previo = s.historial.estado_periodo(d.id, periodo.clave)
        if previo == "enviado":
            salida.append((d, f"{periodo.clave} ya enviado", None))
            continue
        if previo == "enviando":
            salida.append((d, f"{periodo.clave} con envío sin confirmar: revisar a mano", None))
            continue
        try:
            informe = generar(d, s, "anterior", enviar=d.envio is not None, origen="programado")
            salida.append((d, f"{periodo.clave} {informe.envio_estado}", informe))
        except Exception as e:  # un informe roto no frena a los demás
            log.exception("Falló el informe programado %s", d.id)
            salida.append((d, f"error: {type(e).__name__}: {e}", None))
    return salida
