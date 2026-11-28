"""Historial de ejecuciones en SQLite: qué informe, qué período, qué se generó, si se envió y a quién.

Sirve para (1) ver "qué pasó con el informe de octubre", (2) no mandar dos veces el mismo período cuando la
tarea programada corre de nuevo, y (3) no perder un envío que ya salió aunque falle algo local:
antes de mandar se marca 'enviando'; si el proceso muere ahí, queda 'incierto' y NO se reenvía solo.
Fechas en UTC (ISO 8601 con zona) en la base; se muestran en hora argentina.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ESQUEMA = """
CREATE TABLE IF NOT EXISTS ejecuciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    informe TEXT NOT NULL,
    periodo TEXT NOT NULL,
    origen TEXT NOT NULL,                 -- manual | programado
    estado TEXT NOT NULL,                 -- generando | generado | error | enviando | enviado | envio_fallido
    inicio_utc TEXT NOT NULL,
    fin_utc TEXT,
    archivos TEXT NOT NULL DEFAULT '[]',
    indicadores TEXT NOT NULL DEFAULT '{}',
    resumen TEXT,
    resumen_origen TEXT,                  -- ia | plantilla
    resumen_motivo TEXT,
    tokens_ia INTEGER NOT NULL DEFAULT 0,
    filas_leidas INTEGER,
    filas_descartadas INTEGER,
    destinatarios TEXT,
    message_id TEXT,
    enviado_utc TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS ix_ejecuciones_informe ON ejecuciones (informe, periodo, id);
"""
ESTADOS_ENVIADO = ("enviado",)
ESTADOS_INCIERTOS = ("enviando",)


def ahora_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Ejecucion:
    id: int
    informe: str
    periodo: str
    origen: str
    estado: str
    inicio_utc: str
    fin_utc: str | None
    archivos: list[str]
    indicadores: dict[str, Any]
    resumen: str | None
    resumen_origen: str | None
    resumen_motivo: str | None
    tokens_ia: int
    filas_leidas: int | None
    filas_descartadas: int | None
    destinatarios: str | None
    message_id: str | None
    enviado_utc: str | None
    error: str | None


class Historial:
    def __init__(self, ruta: Path):
        self.ruta = Path(ruta)
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conectar()) as c, c:
            c.executescript(ESQUEMA)

    def _conectar(self) -> sqlite3.Connection:
        conexion = sqlite3.connect(self.ruta, timeout=15)
        conexion.row_factory = sqlite3.Row
        conexion.execute("PRAGMA journal_mode=WAL")
        conexion.execute("PRAGMA busy_timeout=15000")
        return conexion

    def iniciar(self, informe: str, periodo: str, origen: str) -> int:
        with closing(self._conectar()) as c, c:
            cur = c.execute("INSERT INTO ejecuciones (informe, periodo, origen, estado, inicio_utc) "
                            "VALUES (?, ?, ?, 'generando', ?)", (informe, periodo, origen, ahora_utc()))
            return int(cur.lastrowid)

    _CAMPOS = {"estado", "fin_utc", "archivos", "indicadores", "resumen", "resumen_origen", "resumen_motivo",
               "tokens_ia", "filas_leidas", "filas_descartadas", "destinatarios", "message_id", "enviado_utc",
               "error"}

    def actualizar(self, ident: int, **campos: Any) -> None:
        desconocidos = set(campos) - self._CAMPOS  # lista blanca de columnas: nunca se arma SQL con texto libre
        if desconocidos:
            raise ValueError(f"Campos desconocidos: {desconocidos}")
        valores = {k: json.dumps(v, ensure_ascii=False, default=str) if k in ("archivos", "indicadores") else v
                   for k, v in campos.items()}
        asignaciones = ", ".join(f"{k} = ?" for k in valores)
        with closing(self._conectar()) as c, c:
            c.execute(f"UPDATE ejecuciones SET {asignaciones} WHERE id = ?", (*valores.values(), ident))

    def marcar_enviando(self, ident: int, informe: str, periodo: str) -> bool:
        """Reserva el envío del período de forma atómica: False si otro proceso ya lo envió o lo está enviando."""
        with closing(self._conectar()) as c:
            c.isolation_level = None  # transacción manual
            c.execute("BEGIN IMMEDIATE")
            try:
                ocupado = c.execute(
                    "SELECT 1 FROM ejecuciones WHERE informe = ? AND periodo = ? AND id != ? AND estado IN "
                    "('enviado', 'enviando') LIMIT 1", (informe, periodo, ident)).fetchone()
                if ocupado:
                    c.execute("ROLLBACK")
                    return False
                c.execute("UPDATE ejecuciones SET estado = 'enviando' WHERE id = ?", (ident,))
                c.execute("COMMIT")
                return True
            except Exception:
                c.execute("ROLLBACK")
                raise

    def obtener(self, ident: int) -> Ejecucion | None:
        with closing(self._conectar()) as c:
            fila = c.execute("SELECT * FROM ejecuciones WHERE id = ?", (ident,)).fetchone()
        return self._a_ejecucion(fila) if fila else None

    def listar(self, informe: str | None = None, limite: int = 20) -> list[Ejecucion]:
        limite = max(1, min(int(limite), 500))
        with closing(self._conectar()) as c:
            if informe:
                filas = c.execute("SELECT * FROM ejecuciones WHERE informe = ? ORDER BY id DESC LIMIT ?",
                                  (informe, limite)).fetchall()
            else:
                filas = c.execute("SELECT * FROM ejecuciones ORDER BY id DESC LIMIT ?", (limite,)).fetchall()
        return [self._a_ejecucion(f) for f in filas]

    def estado_periodo(self, informe: str, periodo: str) -> str | None:
        """'enviado', 'enviando' (incierto), u otro estado de la última ejecución; None si nunca corrió."""
        with closing(self._conectar()) as c:
            for estado in ("enviado", "enviando"):
                if c.execute("SELECT 1 FROM ejecuciones WHERE informe = ? AND periodo = ? AND estado = ? LIMIT 1",
                             (informe, periodo, estado)).fetchone():
                    return estado
            fila = c.execute("SELECT estado FROM ejecuciones WHERE informe = ? AND periodo = ? ORDER BY id DESC "
                             "LIMIT 1", (informe, periodo)).fetchone()
        return fila["estado"] if fila else None

    @staticmethod
    def _a_ejecucion(fila: sqlite3.Row) -> Ejecucion:
        d = dict(fila)
        d["archivos"] = json.loads(d["archivos"] or "[]")
        d["indicadores"] = json.loads(d["indicadores"] or "{}")
        return Ejecucion(**d)
