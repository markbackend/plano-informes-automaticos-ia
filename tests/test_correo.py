from email import message_from_bytes, policy

import pytest

from informes.correo import ErrorEnvio, EnviadorArchivo, EnviadorSMTP, armar_mensaje
from informes.smtp_simulado import ServidorSMTPSimulado


@pytest.fixture
def adjuntos(tmp_path):
    pdf = tmp_path / "ventas_2026-10.pdf"
    pdf.write_bytes(b"%PDF-1.4 prueba")
    docx = tmp_path / "ventas_2026-10.docx"
    docx.write_bytes(b"PK\x03\x04 prueba")
    return [pdf, docx]


def _mensaje(adjuntos, **extra):
    datos = dict(remitente="Informes <informes@empresa.com>", para=["gerencia@empresa.com"],
                 asunto="Informe de ventas - octubre de 2026", cuerpo="Hola, va el informe de Peña SRL.",
                 adjuntos=adjuntos)
    datos.update(extra)
    return armar_mensaje(**datos)


def test_mensaje_con_adjuntos_y_acentos(adjuntos):
    m = _mensaje(adjuntos, cc=["contador@empresa.com"], responder_a="dueño@empresa.com")
    leido = message_from_bytes(bytes(m), policy=policy.default)
    assert leido["Subject"] == "Informe de ventas - octubre de 2026"
    assert "Peña SRL" in leido.get_body(("plain",)).get_content()
    nombres = {a.get_filename(): a.get_content_type() for a in leido.iter_attachments()}
    assert nombres == {"ventas_2026-10.pdf": "application/pdf",
                       "ventas_2026-10.docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    assert leido["Message-ID"].endswith("@empresa.com>")


def test_no_permite_inyectar_encabezados(adjuntos):
    m = _mensaje(adjuntos, asunto="Hola\r\nBcc: espia@malo.com")
    assert m.get_all("Bcc") is None and "\n" not in m["Subject"]


def test_limite_de_tamano_y_sin_destinatarios(adjuntos):
    with pytest.raises(ErrorEnvio, match="pesan"):
        _mensaje(adjuntos, max_mb=0)
    with pytest.raises(ErrorEnvio, match="destinatarios"):
        _mensaje(adjuntos, para=[])


def test_envio_smtp_real_contra_servidor_simulado(adjuntos):
    with ServidorSMTPSimulado() as servidor:
        enviador = EnviadorSMTP("127.0.0.1", servidor.puerto, "ninguna", timeout=5)
        resultado = enviador.enviar(_mensaje(adjuntos, cc=["c@empresa.com"], cco=["oculto@empresa.com"]))
    assert resultado.aceptados == ["gerencia@empresa.com", "c@empresa.com", "oculto@empresa.com"]
    recibido = servidor.recibidos[0]
    assert set(recibido.destinatarios) == {"gerencia@empresa.com", "c@empresa.com", "oculto@empresa.com"}
    assert recibido.remitente == "informes@empresa.com"
    assert "Bcc" not in recibido.mensaje and b"oculto@empresa.com" not in recibido.datos  # la copia oculta no viaja
    assert len(list(recibido.mensaje.iter_attachments())) == 2


def test_smtp_con_usuario_y_clave(adjuntos):
    with ServidorSMTPSimulado(usuario="informes", clave="secreta") as servidor:
        EnviadorSMTP("127.0.0.1", servidor.puerto, "ninguna", "informes", "secreta", timeout=5).enviar(
            _mensaje(adjuntos))
        with pytest.raises(ErrorEnvio, match="contraseña de aplicación"):
            EnviadorSMTP("127.0.0.1", servidor.puerto, "ninguna", "informes", "otra", timeout=5).enviar(
                _mensaje(adjuntos))
    assert len(servidor.recibidos) == 1


def test_smtp_destinatarios_rechazados(adjuntos):
    with ServidorSMTPSimulado() as servidor:
        servidor.estado.rechazar = {"no-existe@empresa.com"}
        enviador = EnviadorSMTP("127.0.0.1", servidor.puerto, "ninguna", timeout=5)
        parcial = enviador.enviar(_mensaje(adjuntos, para=["gerencia@empresa.com", "no-existe@empresa.com"]))
        assert parcial.aceptados == ["gerencia@empresa.com"] and "no-existe@empresa.com" in parcial.rechazados
        with pytest.raises(ErrorEnvio, match="todos los destinatarios"):
            enviador.enviar(_mensaje(adjuntos, para=["no-existe@empresa.com"]))


def test_smtp_starttls_no_soportado_y_servidor_caido(adjuntos):
    with ServidorSMTPSimulado() as servidor:
        with pytest.raises(ErrorEnvio, match="STARTTLS"):
            EnviadorSMTP("127.0.0.1", servidor.puerto, "starttls", timeout=5).enviar(_mensaje(adjuntos))
        puerto = servidor.puerto
    with pytest.raises(ErrorEnvio, match="No se pudo enviar"):
        EnviadorSMTP("127.0.0.1", puerto, "ninguna", timeout=2).enviar(_mensaje(adjuntos))


def test_enviador_simulado_guarda_eml(tmp_path, adjuntos):
    enviador = EnviadorArchivo(tmp_path / "emails")
    r = enviador.enviar(_mensaje(adjuntos))
    archivos = list((tmp_path / "emails").glob("*.eml"))
    assert len(archivos) == 1 and r.aceptados == ["gerencia@empresa.com"]
    assert message_from_bytes(archivos[0].read_bytes(), policy=policy.default)["To"] == "gerencia@empresa.com"
