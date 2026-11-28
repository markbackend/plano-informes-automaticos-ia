from datetime import datetime, timezone
from email import message_from_bytes, policy

import pytest

from informes.correo import ErrorEnvio
from informes.historial import Historial
from informes.ia import ProveedorFalso
from informes.motor import correr_programados, generar, momento_programado
from tests.conftest import AHORA


def _texto_pdf(ruta) -> str:
    import pypdfium2
    doc = pypdfium2.PdfDocument(str(ruta))
    try:
        return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()


def test_flujo_completo_desde_csv(definicion, servicios):
    informe = generar(definicion, servicios, "2026-10")
    r = informe.resultado
    assert r.periodo.clave == "2026-10" and r.calidad.descartadas == 2 and r.calidad.duplicadas == 1
    assert r.calidad.filtradas > 0  # anuladas
    assert informe.resumen.origen == "ia"
    pdf, docx = informe.archivos
    assert pdf.name == "ventas_mensual_2026-10.pdf" and docx.suffix == ".docx"
    texto = _texto_pdf(pdf)
    ventas = r.indicador("ventas")
    assert ventas.texto_actual in texto and ventas.texto_variacion in texto
    assert "Mueblería Los Robles" in texto and "octubre de 2026" in texto
    assert "Fila 570, columna Fecha" in texto  # calidad de datos con el número de fila del cliente
    assert "verificaron automáticamente" in texto
    graficos = list((servicios.ajustes.carpeta_salidas / "ventas_mensual" / "2026-10" / "graficos").glob("*.png"))
    assert len(graficos) == 3 and all(g.stat().st_size > 10_000 for g in graficos)
    e = servicios.historial.obtener(informe.ejecucion_id)
    assert e.estado == "generado" and e.indicadores["ventas"]["actual"] == str(ventas.actual)
    assert e.resumen_origen == "ia" and e.filas_descartadas == 2


def test_word_tiene_los_mismos_numeros(definicion, servicios):
    from docx import Document
    informe = generar(definicion, servicios, "2026-10")
    doc = Document(str(informe.archivos[1]))
    celdas = [c.text for t in doc.tables for fila in t.rows for c in fila.cells]
    for i in informe.resultado.indicadores:
        assert i.texto_actual in celdas
    assert len(doc.inline_shapes) == 3
    texto = "\n".join(p.text for p in doc.paragraphs)
    assert "Resumen" in texto and "Calidad de los datos" in texto


def test_dato_con_inyeccion_no_rompe_ni_llega_crudo_a_la_ia(definicion, servicios):
    generar(definicion, servicios, "2026-10")
    mensaje = servicios.proveedor_ia.llamadas[0]["mensaje"]
    assert "<Ignorá" not in mensaje  # quedó como ‹...› dentro de <datos>, si es que aparece


def test_excel_y_sql_dan_los_mismos_numeros_que_el_csv(definicion, servicios, ejemplos, monkeypatch):
    base = generar(definicion, servicios, "2026-10").resultado.indicador("ventas").actual
    definicion.fuente.tipo, definicion.fuente.ruta, definicion.fuente.hoja = "excel", str(ejemplos["excel"]), "Ventas"
    excel = generar(definicion, servicios, "2026-10").resultado
    # el CSV tiene además las filas de prueba (rotas, repetida y la banqueta de $ 48.900 con la "orden" para la IA)
    assert excel.indicador("ventas").actual == base - 48900
    from informes.definicion import cargar
    from tests.conftest import RAIZ
    sql = cargar(RAIZ / "definiciones" / "ejemplos" / "ventas_sql.yaml")
    monkeypatch.setenv("DB_URL_VENTAS", f"sqlite:///{ejemplos['sqlite']}")
    sql.periodo = "mes"
    sql.programacion = None
    assert generar(sql, servicios, "2026-10").resultado.indicador("ventas").actual == base - 48900


def test_envio_una_sola_vez_por_periodo(definicion, servicios):
    primero = generar(definicion, servicios, "2026-10", enviar=True)
    assert primero.envio_estado == "enviado"
    assert primero.envio.aceptados == ["gerencia@example.com", "contador@example.com"]
    mail = servicios.enviador.enviados[0]
    assert mail["Subject"] == "Informe mensual de ventas - octubre de 2026"
    assert len(list(mail.iter_attachments())) == 2
    assert primero.resumen.texto.splitlines()[0][:40] in mail.get_body(("plain",)).get_content()
    segundo = generar(definicion, servicios, "2026-10", enviar=True)
    assert segundo.envio_estado == "ya_enviado" and len(servicios.enviador.enviados) == 1
    forzado = generar(definicion, servicios, "2026-10", enviar=True, forzar=True)
    assert forzado.envio_estado == "enviado" and len(servicios.enviador.enviados) == 2
    assert servicios.historial.estado_periodo("ventas_mensual", "2026-10") == "enviado"


def test_envio_fallido_queda_registrado_y_se_puede_reintentar(definicion, servicios):
    class Caido:
        def enviar(self, mensaje):
            raise ErrorEnvio("No se pudo enviar el email (ConnectionRefusedError)")
    bueno = servicios.enviador
    servicios.enviador = Caido()
    informe = generar(definicion, servicios, "2026-10", enviar=True)
    assert informe.envio_estado == "fallido"
    assert servicios.historial.obtener(informe.ejecucion_id).estado == "envio_fallido"
    servicios.enviador = bueno
    assert generar(definicion, servicios, "2026-10", enviar=True).envio_estado == "enviado"


def test_mail_enviado_y_base_local_rota_no_pierde_ni_reenvia(definicion, servicios, monkeypatch):
    """Regla 17: el sistema externo ya envió; si falla el registro local, no hay excepción ni reenvío."""
    original = Historial.actualizar

    def falla_al_marcar_enviado(self, ident, **campos):
        if campos.get("estado") == "enviado":
            raise OSError("disco lleno")
        return original(self, ident, **campos)

    monkeypatch.setattr(Historial, "actualizar", falla_al_marcar_enviado)
    informe = generar(definicion, servicios, "2026-10", enviar=True)
    assert informe.envio_estado == "enviado" and any("no se pudo guardar" in a for a in informe.avisos)
    registro = (servicios.ajustes.carpeta_datos / "envios_sin_registrar.log").read_text(encoding="utf-8")
    assert informe.envio.message_id in registro
    monkeypatch.setattr(Historial, "actualizar", original)
    # quedó 'enviando' (incierto): ni el envío manual ni el programado lo vuelven a mandar solos
    otra = generar(definicion, servicios, "2026-10", enviar=True)
    assert otra.envio_estado == "incierto" and len(servicios.enviador.enviados) == 1


def test_periodo_futuro_y_error_de_fuente_quedan_en_historial(definicion, servicios):
    with pytest.raises(ValueError, match="todavía no empezó"):
        generar(definicion, servicios, "2027-01")
    definicion.fuente.ruta = "no-existe.csv"
    with pytest.raises(Exception):
        generar(definicion, servicios, "2026-10")
    ultima = servicios.historial.listar("ventas_mensual", 1)[0]
    assert ultima.estado == "error" and "No existe" in ultima.error


def test_periodo_en_curso_avisa(definicion, servicios):
    informe = generar(definicion, servicios, "actual")
    assert informe.resultado.periodo.clave == "2026-11"
    assert any("todavía no terminó" in a for a in informe.avisos)


def test_ia_que_inventa_cae_a_plantilla_y_se_anota(definicion, servicios):
    servicios.proveedor_ia = ProveedorFalso(respuestas=["Vendimos $ 1,00.", "Vendimos $ 2,00."])
    informe = generar(definicion, servicios, "2026-10")
    assert informe.resumen.origen == "plantilla" and any("Resumen sin IA" in a for a in informe.avisos)
    e = servicios.historial.obtener(informe.ejecucion_id)
    assert e.resumen_origen == "plantilla" and "no se pudieron verificar" in e.resumen_motivo
    assert "Resumen automático armado con los números" in _texto_pdf(informe.archivos[0])


# --------------------------------------------------------------------------- programados

def _en(servicios, y, m, d, hh, mm=0):
    instante = datetime(y, m, d, hh + 3, mm, tzinfo=timezone.utc)  # hora argentina = UTC-3
    servicios.reloj = lambda: instante


def test_momento_programado(definicion, servicios):
    _en(servicios, 2026, 11, 28, 10)
    ahora = servicios.ahora()
    assert momento_programado(definicion.programacion, ahora).strftime("%d/%m %H:%M") == "01/11 08:00"
    definicion.programacion.frecuencia, definicion.programacion.dia_semana = "semanal", "miercoles"
    assert momento_programado(definicion.programacion, ahora).strftime("%d/%m") == "25/11"


def test_programados_manda_una_vez_y_se_pone_al_dia(definicion, servicios):
    _en(servicios, 2026, 11, 1, 7, 59)
    assert correr_programados([definicion], servicios)[0][1] == "todavía no es la hora"
    _en(servicios, 2026, 11, 1, 8, 0)
    assert correr_programados([definicion], servicios)[0][1] == "2026-10 enviado"
    _en(servicios, 2026, 11, 1, 9, 0)
    assert correr_programados([definicion], servicios)[0][1] == "2026-10 ya enviado"
    assert len(servicios.enviador.enviados) == 1
    # la PC estuvo apagada el 1/12: el 3/12 se pone al día con noviembre
    _en(servicios, 2026, 12, 3, 15)
    assert correr_programados([definicion], servicios)[0][1] == "2026-11 enviado"


def test_un_informe_roto_no_frena_a_los_demas(definicion, servicios, ejemplos):
    from copy import deepcopy
    roto = deepcopy(definicion)
    roto.id, roto.fuente.ruta = "roto", "no-existe.csv"
    _en(servicios, 2026, 11, 2, 9)
    salida = correr_programados([roto, definicion], servicios)
    assert salida[0][1].startswith("error") and salida[1][1] == "2026-10 enviado"


def test_programados_no_reenvia_un_envio_incierto(definicion, servicios):
    h = servicios.historial
    ident = h.iniciar("ventas_mensual", "2026-10", "programado")
    h.actualizar(ident, estado="enviando")
    _en(servicios, 2026, 11, 2, 9)
    assert "revisar a mano" in correr_programados([definicion], servicios)[0][1]
    assert servicios.enviador.enviados == []


def test_historial_lista_con_limite(servicios):
    for n in range(5):
        servicios.historial.iniciar("x", f"2026-0{n + 1}", "manual")
    assert [e.periodo for e in servicios.historial.listar("x", 2)] == ["2026-05", "2026-04"]
    assert servicios.historial.listar(limite=10_000)  # el límite se acota, no rompe
    with pytest.raises(ValueError):
        servicios.historial.actualizar(1, **{"estado = 'x'; --": 1})
