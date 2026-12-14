"""El YAML de ejemplo (gerencia@example.com) no tiene que salir por SMTP real ni en la tarea programada."""
import smtplib

import pytest

from informes.cli import main
from informes.correo import EnviadorSMTP, ErrorEnvio, armar_mensaje
from tests.conftest import RAIZ
from tests.test_cli import entorno  # noqa: F401 - fixture: carpeta definiciones/ con el YAML de ejemplo

ARREGLO = ("Arreglo: en definiciones/ventas_mensual.yaml, envio.para, poné el mail real del cliente en lugar de "
           "gerencia@example.com")


@pytest.fixture
def smtp_real(entorno, monkeypatch):  # noqa: F811
    """EMAIL_MODO=smtp contra un host de verdad; cualquier conexión queda registrada (y falla)."""
    conexiones = []

    def conectar(*args, **kwargs):
        conexiones.append(args)
        raise OSError("no debería conectarse")

    monkeypatch.setattr(smtplib, "SMTP", conectar)
    monkeypatch.setattr(smtplib, "SMTP_SSL", conectar)
    monkeypatch.setenv("EMAIL_MODO", "smtp")
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    return conexiones


def test_el_yaml_de_ejemplo_sigue_siendo_el_de_muestra():
    texto = (RAIZ / "definiciones" / "ventas_mensual.yaml").read_text(encoding="utf-8")
    assert "Mueblería Los Robles" in texto and "gerencia@example.com" in texto


def test_dominios_de_ejemplo():
    from informes.correo import es_de_ejemplo
    for email in ("gerencia@example.com", "a@EXAMPLE.org", "x@ventas.example.net", "a@empresa.test",
                  "a@algo.example", "a@b.invalid"):
        assert es_de_ejemplo(email), email
    for email in ("gerencia@losrobles.com.ar", "a@gmail.com", "a@example.com.ar", "a@testing.com"):
        assert not es_de_ejemplo(email), email


def test_enviar_por_smtp_real_se_niega_con_el_valor_exacto(smtp_real, capsys):
    codigo = main(["generar", "definiciones/ventas_mensual.yaml", "--periodo", "2026-10", "--enviar"])
    err = capsys.readouterr().err
    assert codigo == 2
    assert ARREGLO in err
    assert "envio.cc, poné el mail real del cliente en lugar de contador@example.com" in err
    assert smtp_real == []


def test_programados_saltea_el_ejemplo_y_avisa(smtp_real, capsys):
    assert main(["programados", "--carpeta", "definiciones"]) == 1
    salida = capsys.readouterr().out
    assert "ventas_mensual: salteado: " + ARREGLO in salida
    assert "borrá definiciones/ventas_mensual.yaml o sacalo de la carpeta" in salida
    assert smtp_real == []


def test_validar_lo_muestra_como_aviso(entorno, capsys):  # noqa: F811
    assert main(["validar", "definiciones/ventas_mensual.yaml", "--periodo", "2026-10"]) == 0
    assert "AVISO: " + ARREGLO in capsys.readouterr().out


def test_modo_archivo_sigue_generando_el_ejemplo_pero_avisa(entorno, capsys):  # noqa: F811
    assert main(["programados", "--carpeta", "definiciones"]) == 0
    salida = capsys.readouterr().out
    assert "ventas_mensual: 2026-" in salida and "AVISO: " + ARREGLO in salida


def test_enviador_smtp_real_no_conecta_si_el_mail_es_de_ejemplo(tmp_path, monkeypatch):
    conexiones = []
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: conexiones.append(a))
    mensaje = armar_mensaje("Informes <informes@losrobles.com.ar>", ["gerencia@example.com"], "Asunto", "Cuerpo", [])
    with pytest.raises(ErrorEnvio, match="en lugar de gerencia@example.com"):
        EnviadorSMTP("smtp.gmail.com", 587).enviar(mensaje)
    assert conexiones == []
