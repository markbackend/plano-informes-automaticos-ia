import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from ejemplos.crear_ejemplos import crear  # noqa: E402
from informes.config import Ajustes  # noqa: E402
from informes.correo import EnviadorArchivo  # noqa: E402
from informes.definicion import cargar, desde_dict  # noqa: E402
from informes.historial import Historial  # noqa: E402
from informes.ia import ProveedorFalso  # noqa: E402
from informes.motor import Servicios  # noqa: E402

# 28/11/2026 10:00 en Argentina (13:00 UTC): el "período anterior" mensual es octubre de 2026
AHORA = datetime(2026, 11, 28, 13, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="session")
def ejemplos(tmp_path_factory) -> dict[str, Path]:
    return crear(tmp_path_factory.mktemp("ejemplos"))


@pytest.fixture
def ajustes(tmp_path) -> Ajustes:
    return Ajustes(carpeta_datos=tmp_path / "datos", carpeta_salidas=tmp_path / "salidas",
                   carpeta_emails=tmp_path / "emails", proveedor_ia="falso")


@pytest.fixture
def definicion(ejemplos):
    d = cargar(RAIZ / "definiciones" / "ventas_mensual.yaml")
    d.fuente.ruta = str(ejemplos["csv"])
    return d


@pytest.fixture
def servicios(ajustes):
    return Servicios(ajustes=ajustes, historial=Historial(ajustes.ruta_historial), proveedor_ia=ProveedorFalso(),
                     enviador=EnviadorArchivo(ajustes.carpeta_emails), reloj=lambda: AHORA)


def definicion_minima(**cambios):
    """Definición chica para pruebas de cálculo: fecha, producto, total, medio."""
    base = {
        "titulo": "Prueba",
        "fuente": {"tipo": "csv", "ruta": "x.csv"},
        "columnas": {"fecha": {"origen": "Fecha", "tipo": "fecha"}, "producto": "Producto",
                     "total": {"origen": "Total", "tipo": "monto"}, "medio": "Medio"},
        "periodo": {"tipo": "mes"},
        "indicadores": [{"id": "ventas", "titulo": "Ventas", "operacion": "suma", "columna": "total",
                         "formato": "monto"}],
    }
    base.update(cambios)
    return desde_dict(base, "prueba")
