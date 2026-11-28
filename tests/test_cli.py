import pytest
import yaml

from informes.cli import main
from tests.conftest import RAIZ


@pytest.fixture
def entorno(tmp_path, monkeypatch, ejemplos):
    monkeypatch.chdir(tmp_path)  # sin .env: las pruebas no leen el del desarrollador
    for clave, valor in {"CARPETA_DATOS": tmp_path / "datos", "CARPETA_SALIDAS": tmp_path / "salidas",
                         "CARPETA_EMAILS": tmp_path / "emails", "PROVEEDOR_IA": "falso", "EMAIL_MODO": "archivo"}.items():
        monkeypatch.setenv(clave, str(valor))
    datos = yaml.safe_load((RAIZ / "definiciones" / "ventas_mensual.yaml").read_text(encoding="utf-8"))
    datos["fuente"]["ruta"] = str(ejemplos["csv"])
    carpeta = tmp_path / "definiciones"
    carpeta.mkdir()
    (carpeta / "ventas_mensual.yaml").write_text(yaml.safe_dump(datos, allow_unicode=True), encoding="utf-8")
    return tmp_path


def test_generar_enviar_e_historial(entorno, capsys):
    assert main(["generar", "definiciones/ventas_mensual.yaml", "--periodo", "2026-10", "--enviar"]) == 0
    salida = capsys.readouterr().out
    assert "octubre de 2026" in salida and "Envío: enviado" in salida and "$ 97.346.830,50" in salida
    assert len(list((entorno / "emails").glob("*.eml"))) == 1
    assert main(["historial"]) == 0
    assert "ventas_mensual" in capsys.readouterr().out


def test_validar_muestra_columnas(entorno, capsys):
    assert main(["validar", "definiciones/ventas_mensual.yaml", "--periodo", "2026-10"]) == 0
    salida = capsys.readouterr().out
    assert "[ok ] categoria <- 'Categoría'" in salida and "FALTA" not in salida


def test_errores_dan_codigo_y_mensaje_claro(entorno, capsys, monkeypatch):
    assert main(["generar", "definiciones/no-existe.yaml"]) == 2
    assert "No existe el archivo" in capsys.readouterr().err
    assert main(["generar", "definiciones/ventas_mensual.yaml", "--periodo", "octubre"]) == 2
    monkeypatch.setenv("PROVEEDOR_IA", "chatgpt")
    assert main(["historial"]) == 2
    assert "PROVEEDOR_IA" in capsys.readouterr().err


def test_programados_desde_la_carpeta(entorno, capsys):
    assert main(["programados", "--carpeta", "definiciones"]) == 0
    assert "ventas_mensual: 2026-" in capsys.readouterr().out
