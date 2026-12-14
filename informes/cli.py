"""Línea de comandos.

    python -m informes generar definiciones/ventas.yaml [--periodo 2026-10] [--enviar] [--forzar]
    python -m informes programados [--carpeta definiciones]       (lo llama el Programador de tareas / cron)
    python -m informes validar definiciones/ventas.yaml            (revisa el YAML y lee la fuente)
    python -m informes historial [--informe ventas] [--limite 20]
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from .config import Ajustes, ErrorConfiguracion
from .correo import ErrorEnvio
from .definicion import ErrorDefinicion, cargar
from .formato import normalizar_encabezado
from .fuentes import ErrorFuente, crear_fuente
from .motor import Servicios, correr_programados, generar
from .periodos import interpretar


def _configurar_log(detallado: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if detallado else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for ruidoso in ("httpx", "httpcore", "matplotlib", "PIL"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)


def _hora_local(iso: str | None, ajustes: Ajustes) -> str:
    if not iso:
        return "-"
    return datetime.fromisoformat(iso).astimezone(ajustes.zona).strftime("%d/%m/%Y %H:%M")


def cmd_generar(args, ajustes: Ajustes) -> int:
    definicion = cargar(args.definicion)
    s = Servicios.desde_ajustes(ajustes)
    informe = generar(definicion, s, args.periodo, enviar=args.enviar, forzar=args.forzar)
    r = informe.resultado
    print(f"\n{definicion.titulo} - {r.periodo.etiqueta} (ejecución {informe.ejecucion_id})")
    for i in r.indicadores:
        print(f"  {i.titulo:<30} {i.texto_actual:>20}  {i.texto_variacion}")
    print(f"\nResumen ({'IA verificada' if informe.resumen.origen == 'ia' else 'plantilla, sin IA'}):")
    print("  " + informe.resumen.texto.replace("\n", "\n  "))
    print("\nArchivos:")
    for a in informe.archivos:
        print(f"  {a}")
    if args.enviar:
        print(f"\nEnvío: {informe.envio_estado}" + (f" ({informe.envio_error})" if informe.envio_error else ""))
        if informe.envio:
            print(f"  a: {', '.join(informe.envio.aceptados)}  [{informe.envio.detalle}]")
    for aviso in informe.avisos:
        print(f"AVISO: {aviso}")
    return 1 if informe.envio_estado in ("fallido", "incierto") else 0


def cmd_programados(args, ajustes: Ajustes) -> int:
    carpeta = Path(args.carpeta)
    if not carpeta.is_dir():  # si no, la tarea programada "anda" todos los días sin mandar nada
        raise ErrorConfiguracion(f"No existe la carpeta de definiciones {carpeta.resolve()}")
    definiciones, errores = [], 0
    for ruta in sorted(carpeta.glob("*.yaml")) + sorted(carpeta.glob("*.yml")):
        try:
            definiciones.append(cargar(ruta))
        except ErrorDefinicion as e:
            errores += 1
            logging.error("%s: %s", ruta.name, e)
    if not errores and not any(d.programacion for d in definiciones):
        raise ErrorConfiguracion(f"No hay definiciones con 'programacion' en {carpeta.resolve()}")
    s = Servicios.desde_ajustes(ajustes)
    for d, estado, _ in correr_programados(definiciones, s):
        print(f"{d.id}: {estado}")
        if not estado.startswith("salteado") and d.programacion:
            for arreglo in d.direcciones_de_ejemplo():  # EMAIL_MODO=archivo: se genera, pero avisar
                print(f"AVISO: {arreglo}")
        if (estado.startswith(("error", "salteado")) or "fallido" in estado
                or "sin confirmar" in estado):
            errores += 1
    return 1 if errores else 0


def cmd_validar(args, ajustes: Ajustes) -> int:
    d = cargar(args.definicion)
    print(f"Definición OK: {d.id} ({d.titulo}), fuente {d.fuente.tipo}, período {d.periodo}, "
          f"{len(d.indicadores)} indicadores, {len(d.tablas)} tablas, {len(d.graficos)} gráficos")
    for arreglo in d.direcciones_de_ejemplo():  # con EMAIL_MODO=smtp, enviar/programados no mandan a estas
        print(f"AVISO: {arreglo}")
    p = interpretar(d.periodo, args.periodo, datetime.now(ajustes.zona).date())
    tabla = crear_fuente(d, ajustes).leer(p.anterior().desde, p.hasta)
    print(f"Fuente: {tabla.origen}, {len(tabla.filas)} filas")
    print(f"Encabezados: {', '.join(h for h in tabla.encabezados if h)}")
    encontrados = {normalizar_encabezado(h) for h in tabla.encabezados}
    for c in d.columnas:
        marca = "ok " if normalizar_encabezado(c.origen) in encontrados else "FALTA"
        print(f"  [{marca}] {c.nombre} <- {c.origen!r} ({c.tipo})")
    return 0


def cmd_historial(args, ajustes: Ajustes) -> int:
    s = Servicios.desde_ajustes(ajustes)
    filas = s.historial.listar(args.informe, args.limite)
    if not filas:
        print("Sin ejecuciones todavía.")
    for e in filas:
        print(f"#{e.id:<4} {e.informe:<20} {e.periodo:<10} {e.estado:<14} {_hora_local(e.inicio_utc, ajustes)}  "
              f"resumen: {e.resumen_origen or '-':<9} enviado: {_hora_local(e.enviado_utc, ajustes)}"
              + (f"  ({e.error})" if e.error else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m informes", description="Informes automáticos con resumen de IA")
    parser.add_argument("-v", "--detallado", action="store_true", help="log detallado")
    sub = parser.add_subparsers(dest="comando", required=True)
    g = sub.add_parser("generar", help="genera un informe (y opcionalmente lo envía)")
    g.add_argument("definicion")
    g.add_argument("--periodo", help="anterior (por defecto), actual, 2026-10, 2026-W43, 2026-T4, 2026...")
    g.add_argument("--enviar", action="store_true", help="enviar por email a los destinatarios del YAML")
    g.add_argument("--forzar", action="store_true", help="reenviar aunque el período ya se haya enviado")
    p = sub.add_parser("programados", help="corre los informes con 'programacion' cuya hora ya pasó")
    p.add_argument("--carpeta", default="definiciones")
    v = sub.add_parser("validar", help="revisa la definición y que la fuente tenga las columnas")
    v.add_argument("definicion")
    v.add_argument("--periodo")
    h = sub.add_parser("historial", help="últimas ejecuciones")
    h.add_argument("--informe")
    h.add_argument("--limite", type=int, default=20)
    args = parser.parse_args(argv)
    _configurar_log(args.detallado)
    comandos = {"generar": cmd_generar, "programados": cmd_programados, "validar": cmd_validar,
                "historial": cmd_historial}
    try:
        ajustes = Ajustes.desde_entorno()
        return comandos[args.comando](args, ajustes)
    except (ErrorConfiguracion, ErrorDefinicion, ErrorFuente, ErrorEnvio, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 - mensaje claro + detalle en el log
        logging.getLogger("informes").exception("Error inesperado")
        print(f"ERROR inesperado ({type(e).__name__}). Ver el detalle arriba.", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
