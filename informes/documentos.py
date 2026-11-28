"""El informe en PDF (reportlab) y Word (python-docx), con la misma estructura:

encabezado -> indicadores (actual / anterior / variación) -> resumen -> gráficos -> tablas -> calidad de datos.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from .formato import fecha_ar, fecha_hora_ar, formatear, porcentaje
from .indicadores import Resultado, ResultadoTabla
from .resumen import ResumenFinal

AZUL_OSCURO = "#1F4E78"
VERDE = "#1a7f37"
ROJO = "#c62828"


@dataclass
class Contenido:
    resultado: Resultado
    resumen: ResumenFinal
    graficos: list[tuple]      # (Grafico, Path)
    generado: datetime         # hora argentina

    @property
    def nota_resumen(self) -> str:
        if self.resumen.origen == "ia":
            return ("Redactado con IA a partir de los números de este informe. Todas las cifras del texto se "
                    "verificaron automáticamente contra los datos.")
        return "Resumen automático armado con los números del informe (sin IA)."


def _sin_cortes(texto: str) -> str:
    """Espacio duro entre '$' y el número, y entre el número y '%', para que no queden en renglones distintos."""
    texto = re.sub(r"\$ (?=[\d-])", "$ ", texto)
    return re.sub(r"(?<=\d) (?=%|p\.p\.)", " ", texto)


def nombre_archivo(resultado: Resultado) -> str:
    base = f"{resultado.definicion.id}_{resultado.periodo.clave}"
    return re.sub(r"[^\w\-]+", "_", base).strip("_")


def _filas_tabla(t: ResultadoTabla) -> tuple[list[str], list[list[str]]]:
    if t.tipo == "serie":
        encabezado = ["Período", "Valor"] + (["Anterior"] if t.comparar else [])
        filas = [[f.etiqueta, formatear(f.valor, t.formato)] + ([formatear(f.anterior, t.formato)] if t.comparar
                                                                 else []) for f in t.filas]
        if t.total is not None:
            filas.append(["Total", formatear(t.total, t.formato)] + ([""] if t.comparar else []))
        return encabezado, filas
    con_part = any(f.participacion is not None for f in t.filas)
    encabezado = ["#", "Nombre", "Valor"] + (["% del total"] if con_part else []) + (
        ["Anterior"] if t.comparar else [])
    filas = []
    for n, f in enumerate(t.filas, start=1):
        fila = [str(n), f.etiqueta, formatear(f.valor, t.formato)]
        if con_part:
            fila.append(porcentaje(f.participacion) if f.participacion is not None else "")
        if t.comparar:
            fila.append(formatear(f.anterior, t.formato) if f.anterior is not None else "-")
        filas.append(fila)
    if t.otros:
        fila = ["", t.otros.etiqueta, formatear(t.otros.valor, t.formato)]
        if con_part:
            fila.append(porcentaje(t.otros.participacion) if t.otros.participacion is not None else "")
        if t.comparar:
            fila.append("")
        filas.append(fila)
    if t.total is not None and t.filas:
        filas.append(["", "Total", formatear(t.total, t.formato)] + ([porcentaje(100)] if con_part else []) + (
            [""] if t.comparar else []))
    return encabezado, filas


def _metadatos(c: Contenido) -> list[str]:
    r = c.resultado
    lineas = [f"Período: {r.periodo.etiqueta} (del {fecha_ar(r.periodo.desde)} al {fecha_ar(r.periodo.ultimo_dia)})",
              f"Comparado con: {r.periodo_anterior.etiqueta}",
              f"Generado: {fecha_hora_ar(c.generado)}"]
    if r.calidad.origen:
        lineas.append(f"Fuente: {r.calidad.origen}")
    return lineas


def _filas_kpi(r: Resultado) -> list[list[str]]:
    return [[i.titulo, i.texto_actual, i.texto_anterior if i.comparar else "-",
             i.texto_variacion or "-"] for i in r.indicadores]


def _calidad(r: Resultado) -> list[str]:
    lineas = [r.calidad.resumen().capitalize() + "."]
    lineas += r.calidad.avisos + r.avisos
    for p in r.calidad.problemas[:10]:
        lineas.append(f"Fila {p.fila}, columna {p.columna}: {p.motivo}")
    if len(r.calidad.problemas) > 10 or r.calidad.descartadas > len(r.calidad.problemas[:10]):
        resto = r.calidad.descartadas - min(10, len(r.calidad.problemas))
        if resto > 0:
            lineas.append(f"... y {resto} filas más con problemas.")
    return lineas


# --------------------------------------------------------------------------- PDF

def generar_pdf(c: Contenido, ruta: Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    r, d = c.resultado, c.resultado.definicion
    doc = SimpleDocTemplate(str(ruta), pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm,
                            topMargin=1.6 * cm, bottomMargin=1.6 * cm, title=f"{d.titulo} - {r.periodo.etiqueta}",
                            author=d.empresa or "Informe automático")
    est = getSampleStyleSheet()
    normal = est["BodyText"].clone("normal", fontSize=9.5, leading=13.5)
    chico = normal.clone("chico", fontSize=8, leading=10.5, textColor=colors.HexColor("#555555"))
    celda = normal.clone("celda", fontSize=8.5, leading=10.5)
    celda_der = celda.clone("celda_der", alignment=TA_RIGHT)
    cabecera = celda.clone("cabecera", fontName="Helvetica-Bold", textColor=colors.white)
    cabecera_der = cabecera.clone("cabecera_der", alignment=TA_RIGHT)
    h1 = est["Title"].clone("h1", alignment=0, fontSize=18, leading=22, spaceAfter=2)
    h2 = est["Heading2"].clone("h2", fontSize=12.5, textColor=colors.HexColor(AZUL_OSCURO), spaceBefore=12,
                               keepWithNext=1)
    ancho = A4[0] - doc.leftMargin - doc.rightMargin

    def tabla(encabezado: list[str], filas: list[list[str]], anchos: list[float], derecha_desde: int,
              colores: dict[tuple[int, int], str] | None = None) -> Table:
        datos = [[Paragraph(escape(h), cabecera_der if i >= derecha_desde else cabecera)
                  for i, h in enumerate(encabezado)]]
        for n, fila in enumerate(filas, start=1):
            renglon = []
            for i, v in enumerate(fila):
                estilo_celda = celda_der if i >= derecha_desde else celda
                color = (colores or {}).get((n, i))
                if color:
                    estilo_celda = estilo_celda.clone(f"c{n}_{i}", textColor=colors.HexColor(color),
                                                      fontName="Helvetica-Bold")
                renglon.append(Paragraph(escape(v), estilo_celda))
            datos.append(renglon)
        t = Table(datos, colWidths=anchos, repeatRows=1)
        estilo = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(AZUL_OSCURO)),
                  ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F6FA")]),
                  ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9D3DE")),
                  ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                  ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        t.setStyle(TableStyle(estilo))
        return t

    historia: list = [Paragraph(escape(d.titulo), h1)]
    if d.empresa:
        historia.append(Paragraph(f"<b>{escape(d.empresa)}</b>", normal))
    for linea in _metadatos(c):
        historia.append(Paragraph(escape(linea), chico))

    historia.append(Paragraph("Indicadores", h2))
    colores = {}
    for n, i in enumerate(r.indicadores, start=1):
        if i.variacion is not None and i.variacion != 0:
            colores[(n, 3)] = VERDE if i.variacion > 0 else ROJO
    historia.append(tabla(["Indicador", r.periodo.etiqueta.capitalize(), r.periodo_anterior.etiqueta.capitalize(),
                           "Variación"], _filas_kpi(r), [ancho * 0.37, ancho * 0.23, ancho * 0.23, ancho * 0.17], 1,
                          colores))

    historia.append(Paragraph("Resumen", h2))
    for parrafo in [p for p in c.resumen.texto.split("\n") if p.strip()]:
        historia.append(Paragraph(escape(_sin_cortes(parrafo.strip())), normal))
        historia.append(Spacer(1, 4))
    historia.append(Paragraph(escape(c.nota_resumen), chico))

    for grafico, ruta_png in c.graficos:
        from PIL import Image as PILImage
        with PILImage.open(ruta_png) as im:
            w, h = im.size
        historia.append(Spacer(1, 10))
        historia.append(KeepTogether([Image(str(ruta_png), width=ancho, height=ancho * h / w)]))

    for t in r.tablas:
        encabezado, filas = _filas_tabla(t)
        if not filas:
            continue
        if t.tipo == "serie":
            anchos = [ancho * 0.4, ancho * 0.3, ancho * 0.3][:len(encabezado)]
            derecha = 1
        else:
            fijos = {"#": 0.06, "Valor": 0.2, "% del total": 0.14, "Anterior": 0.2}
            nombre = 1 - sum(fijos[h] for h in encabezado if h in fijos)
            anchos = [ancho * fijos.get(h, nombre) for h in encabezado]
            derecha = 2
        historia.append(Paragraph(escape(t.titulo), h2))
        historia.append(tabla(encabezado, filas, anchos, derecha))

    historia.append(Paragraph("Calidad de los datos", h2))
    for linea in _calidad(r):
        historia.append(Paragraph(escape(linea), chico))

    def pie(lienzo, documento):
        lienzo.saveState()
        lienzo.setFont("Helvetica", 7.5)
        lienzo.setFillColor(colors.HexColor("#777777"))
        lienzo.drawString(doc.leftMargin, 0.9 * cm, f"{d.titulo} - {r.periodo.etiqueta}")
        lienzo.drawRightString(A4[0] - doc.rightMargin, 0.9 * cm, f"Página {documento.page}")
        lienzo.restoreState()

    ruta.parent.mkdir(parents=True, exist_ok=True)
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return ruta


# --------------------------------------------------------------------------- Word

def generar_word(c: Contenido, ruta: Path) -> Path:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    r, d = c.resultado, c.resultado.definicion
    doc = Document()
    seccion = doc.sections[0]
    seccion.page_width, seccion.page_height = Cm(21), Cm(29.7)  # A4
    for margen in ("left_margin", "right_margin"):
        setattr(seccion, margen, Cm(1.8))
    for margen in ("top_margin", "bottom_margin"):
        setattr(seccion, margen, Cm(1.6))
    estilo = doc.styles["Normal"]
    estilo.font.name = "Calibri"
    estilo.font.size = Pt(10)
    doc.core_properties.title = f"{d.titulo} - {r.periodo.etiqueta}"
    doc.core_properties.author = d.empresa or "Informe automático"

    def gris(parrafo, tamano: float = 8.5) -> None:
        for run in parrafo.runs:
            run.font.size = Pt(tamano)
            run.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

    def sombrear(celda, color: str) -> None:
        tc = celda._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), color.lstrip("#"))
        tc.append(shd)

    def tabla(encabezado: list[str], filas: list[list[str]], derecha_desde: int,
              colores: dict[tuple[int, int], str] | None = None) -> None:
        t = doc.add_table(rows=1, cols=len(encabezado))
        t.style = "Table Grid"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, (celda, texto) in enumerate(zip(t.rows[0].cells, encabezado)):
            celda.text = texto
            sombrear(celda, AZUL_OSCURO)
            p = celda.paragraphs[0]
            if i >= derecha_desde:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            for run in p.runs:
                run.font.bold = True
                run.font.size = Pt(9)
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        for n, fila in enumerate(filas, start=1):
            celdas = t.add_row().cells
            for i, (celda, texto) in enumerate(zip(celdas, fila)):
                celda.text = texto
                p = celda.paragraphs[0]
                if i >= derecha_desde:
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in p.runs:
                    run.font.size = Pt(9)
                    color = (colores or {}).get((n, i))
                    if color:
                        run.font.color.rgb = RGBColor.from_string(color.lstrip("#").upper())
                if n % 2 == 0:
                    sombrear(celda, "#F2F6FA")

    doc.add_heading(d.titulo, level=0)
    if d.empresa:
        doc.add_paragraph().add_run(d.empresa).bold = True
    for linea in _metadatos(c):
        p = doc.add_paragraph(linea)
        p.paragraph_format.space_after = Pt(0)
        gris(p, 9)

    doc.add_heading("Indicadores", level=1)
    colores = {}
    for n, i in enumerate(r.indicadores, start=1):
        if i.variacion is not None and i.variacion != 0:
            colores[(n, 3)] = VERDE if i.variacion > 0 else ROJO
    tabla(["Indicador", r.periodo.etiqueta.capitalize(), r.periodo_anterior.etiqueta.capitalize(), "Variación"],
          _filas_kpi(r), 1, colores)

    doc.add_heading("Resumen", level=1)
    for parrafo in [p for p in c.resumen.texto.split("\n") if p.strip()]:
        doc.add_paragraph(_sin_cortes(parrafo.strip()))
    gris(doc.add_paragraph(c.nota_resumen))

    for _grafico, ruta_png in c.graficos:
        doc.add_picture(str(ruta_png), width=Cm(17))

    for t in r.tablas:
        encabezado, filas = _filas_tabla(t)
        if not filas:
            continue
        doc.add_heading(t.titulo, level=1)
        tabla(encabezado, filas, 1 if t.tipo == "serie" else 2)

    doc.add_heading("Calidad de los datos", level=1)
    for linea in _calidad(r):
        gris(doc.add_paragraph(linea), 9)

    ruta.parent.mkdir(parents=True, exist_ok=True)
    doc.save(ruta)
    return ruta


def generar(c: Contenido, carpeta: Path, formatos: list[str]) -> list[Path]:
    base = nombre_archivo(c.resultado)
    archivos = []
    for formato in formatos:
        ruta = carpeta / f"{base}.{'pdf' if formato == 'pdf' else 'docx'}"
        try:
            archivos.append(generar_pdf(c, ruta) if formato == "pdf" else generar_word(c, ruta))
        except PermissionError as e:
            raise PermissionError(f"No se pudo escribir {ruta.name}: ¿está abierto en otro programa?") from e
    return archivos
