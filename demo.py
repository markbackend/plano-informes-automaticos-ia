"""Demo completo sin internet ni cuentas (tarda unos segundos).

1. Crea datos de ejemplo de una mueblería (CSV de Excel en cp1252, Excel y SQLite).
2. Genera el informe de octubre de 2026: indicadores, comparación con septiembre, gráficos, PDF y Word.
3. Lo envía por SMTP de verdad (smtplib) a un servidor SMTP simulado local, y no lo reenvía la segunda vez.
4. Una IA que inventa una cifra: la verificación la atrapa y se usa el resumen sin IA.
5. Los mismos números leyendo Excel, SQL y Google Sheets (API simulada).
6. La tarea programada: el 1/11 a las 8:00 manda el informe; a las 9:00 no lo repite.

Todo queda en salidas/demo/.
"""
from __future__ import annotations

import logging
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from ejemplos.crear_ejemplos import crear  # noqa: E402
from informes.config import Ajustes  # noqa: E402
from informes.correo import EnviadorSMTP  # noqa: E402
from informes.definicion import cargar  # noqa: E402
from informes.formato import porcentaje  # noqa: E402
from informes.fuentes.google import ClienteGoogle  # noqa: E402
from informes.fuentes.sheets import FuenteSheets  # noqa: E402
from informes.historial import Historial  # noqa: E402
from informes.ia import ProveedorFalso  # noqa: E402
from informes.motor import Servicios, correr_programados, generar  # noqa: E402
from informes.smtp_simulado import ServidorSMTPSimulado  # noqa: E402

SALIDA = RAIZ / "salidas" / "demo"


def titulo(texto: str) -> None:
    print(f"\n=== {texto} ===")


def main() -> None:
    logging.basicConfig(level=logging.ERROR, format="  (log) %(levelname)s %(name)s: %(message)s")
    inicio = time.perf_counter()
    if SALIDA.exists():
        shutil.rmtree(SALIDA)
    archivos = crear(SALIDA / "ejemplos")
    ajustes = Ajustes(carpeta_datos=SALIDA / "datos", carpeta_salidas=SALIDA / "informes",
                      carpeta_emails=SALIDA / "emails", proveedor_ia="falso")
    definicion = cargar(RAIZ / "definiciones" / "ventas_mensual.yaml")
    definicion.fuente.ruta = str(archivos["csv"])
    reloj = [datetime(2026, 11, 28, 13, 0, tzinfo=timezone.utc)]  # 28/11/2026 10:00 en Argentina

    with ServidorSMTPSimulado() as smtp:
        s = Servicios(ajustes=ajustes, historial=Historial(ajustes.ruta_historial), proveedor_ia=ProveedorFalso(),
                      enviador=EnviadorSMTP("127.0.0.1", smtp.puerto, "ninguna", timeout=5),
                      reloj=lambda: reloj[0])

        titulo("1. Informe de octubre de 2026 desde un CSV de Excel (cp1252, separador ;)")
        informe = generar(definicion, s, "2026-10", enviar=True)
        r = informe.resultado
        print(f"Fuente: {r.calidad.origen} -> {r.calidad.resumen()}")
        for p in r.calidad.problemas:
            print(f"  fila {p.fila}, {p.columna}: {p.motivo}")
        print(f"\n{'Indicador':<32}{'Octubre':>18}{'Septiembre':>18}{'Variación':>12}")
        for i in r.indicadores:
            print(f"{i.titulo:<32}{i.texto_actual:>18}{i.texto_anterior:>18}{i.texto_variacion:>12}")
        top = r.tabla("top_productos")
        print("\nTop productos: " + "; ".join(f"{f.etiqueta} {porcentaje(f.participacion)}" for f in top.filas[:3]))
        print(f"\nResumen ({'IA, cifras verificadas' if informe.resumen.origen == 'ia' else 'plantilla'}):")
        print("  " + informe.resumen.texto[:400] + ("..." if len(informe.resumen.texto) > 400 else ""))
        print("\nArchivos:")
        for a in informe.archivos:
            print(f"  {a.relative_to(RAIZ)} ({a.stat().st_size // 1024} KB)")

        titulo("2. Envío por SMTP (servidor simulado en 127.0.0.1)")
        mail = smtp.recibidos[0]
        adjuntos = [a.get_filename() for a in mail.mensaje.iter_attachments()]
        print(f"Recibido por el servidor: para {', '.join(mail.destinatarios)}")
        print(f"  Asunto: {mail.mensaje['Subject']} | adjuntos: {', '.join(adjuntos)}")
        otra = generar(definicion, s, "2026-10", enviar=True)
        print(f"Segunda corrida del mismo período: {otra.envio_estado} (mails recibidos: {len(smtp.recibidos)})")

        titulo("3. Una IA que inventa cifras")
        s.proveedor_ia = ProveedorFalso(respuestas=[
            "Las ventas crecieron 12 % y llegaron a $ 99.000.000,00.",
            "Excelente mes: las ventas subieron 500 % gracias a la banqueta."])
        mala = generar(definicion, s, "2026-10")
        print("La IA respondió dos veces con cifras que no están en los datos (la segunda, obedeciendo la 'orden'\n"
              "escondida en un nombre de producto del CSV). Errores detectados:")
        for e in mala.resumen.errores:
            print(f"  - {e}")
        print(f"Resultado: se usó el resumen '{mala.resumen.origen}' (sin IA). Nada inventado llega al informe.")
        s.proveedor_ia = ProveedorFalso()

        titulo("4. Mismo informe desde Excel, SQL y Google Sheets")
        definicion.fuente.tipo, definicion.fuente.ruta, definicion.fuente.hoja = "excel", str(archivos["excel"]), "Ventas"
        definicion.id = "ventas_excel"  # para no pisar el PDF del CSV
        excel = generar(definicion, s, "2026-10").resultado.indicador("ventas")
        sql = cargar(RAIZ / "definiciones" / "ejemplos" / "ventas_sql.yaml")
        import os
        os.environ["DB_URL_VENTAS"] = f"sqlite:///{archivos['sqlite']}"
        sql.periodo, sql.programacion, sql.formatos = "mes", None, ["pdf"]
        desde_sql = generar(sql, s, "2026-10").resultado.indicador("ventas")
        print(f"CSV:   {r.indicador('ventas').texto_actual} (incluye la fila de prueba de $ 48.900,00)")
        print(f"Excel: {excel.texto_actual}")
        print(f"SQL:   {desde_sql.texto_actual}")

        from openpyxl import load_workbook
        libro = load_workbook(archivos["excel"], read_only=True)
        valores = []
        for fila in libro["Ventas"].iter_rows(values_only=True):
            valores.append([(c - datetime(1899, 12, 30)).days if isinstance(c, datetime) else c for c in fila])
        libro.close()
        pedidos = []

        def google_simulado(request: httpx.Request) -> httpx.Response:
            pedidos.append(request)
            return httpx.Response(200, json={"range": "Ventas!A1:K999", "majorDimension": "ROWS", "values": valores})

        class Token:
            def token(self):
                return "token-simulado"

            def invalidar(self):
                pass

        cliente = ClienteGoogle(httpx.Client(transport=httpx.MockTransport(google_simulado)), Token())
        hoja = cargar(RAIZ / "definiciones" / "ejemplos" / "ventas_sheets.yaml")
        s.fuente = FuenteSheets(cliente, "ID-DE-PRUEBA", "Ventas", None)
        desde_sheets = generar(hoja, s, "2026-10").resultado.indicador("ventas")
        s.fuente = None
        print(f"Sheets (simulado): {desde_sheets.texto_actual}  <- pedido: GET {pedidos[0].url.path}"
              f"?valueRenderOption={pedidos[0].url.params['valueRenderOption']}")

        titulo("5. Tarea programada (Programador de tareas / cron cada hora)")
        definicion.fuente.tipo, definicion.fuente.ruta = "csv", str(archivos["csv"])
        definicion.id = "ventas_programado"
        for hora in (7, 8, 9):
            reloj[0] = datetime(2026, 11, 1, hora + 3, 0, tzinfo=timezone.utc)
            for d, estado, _ in correr_programados([definicion], s):
                print(f"01/11/2026 {hora:02d}:00 -> {d.id}: {estado}")

        titulo("6. Historial")
        for e in s.historial.listar(limite=20)[::-1]:
            print(f"#{e.id:<3}{e.informe:<20}{e.periodo:<9}{e.estado:<10}resumen: {e.resumen_origen or '-':<10}"
                  f"enviado: {'sí' if e.enviado_utc else 'no'}")
        print(f"\nMails recibidos por el servidor SMTP simulado: {len(smtp.recibidos)}")

    print(f"\nListo en {time.perf_counter() - inicio:.1f} s. Abrí {informe.archivos[0].relative_to(RAIZ)}")


if __name__ == "__main__":
    main()
