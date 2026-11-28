"""Base SQL (PostgreSQL, MySQL, SQL Server, SQLite...) con SQLAlchemy 2.

La consulta va en el YAML y recibe los parámetros :desde y :hasta (fechas). Defensas:
- solo una sentencia SELECT / WITH, sin palabras de escritura (es una red de seguridad, no la defensa principal);
- se ejecuta dentro de una transacción que se descarta;
- la defensa real: la URL del .env usa un USUARIO DE SOLO LECTURA (ver README).
"""
from __future__ import annotations

import logging
import re
from datetime import date

from . import ErrorFuente, TablaCruda

log = logging.getLogger("informes.sql")

_PROHIBIDAS = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|attach|detach|pragma|"
    r"vacuum|exec|execute|call|copy|into|lock|set|load_file|outfile|dumpfile)\b", re.IGNORECASE)


def quitar_comentarios_y_textos(sql: str) -> str:
    sin_bloques = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sin_lineas = re.sub(r"--[^\n]*", " ", sin_bloques)
    return re.sub(r"'(?:[^']|'')*'", "''", sin_lineas)  # los textos entre comillas no cuentan como palabras


def validar_consulta(sql: str) -> str:
    if not sql or not sql.strip():
        raise ErrorFuente("La consulta SQL está vacía")
    limpia = quitar_comentarios_y_textos(sql).strip().rstrip(";").strip()
    if ";" in limpia:
        raise ErrorFuente("La consulta tiene más de una sentencia (';'): solo se permite un SELECT")
    if not re.match(r"^(select|with)\b", limpia, re.IGNORECASE):
        raise ErrorFuente("La consulta tiene que empezar con SELECT o WITH")
    prohibida = _PROHIBIDAS.search(limpia)
    if prohibida:
        raise ErrorFuente(f"La consulta usa {prohibida.group(0).upper()!r}: el informe solo puede leer datos")
    return sql.strip().rstrip(";")


def _secretos_de_url(url: str) -> list[str]:
    secretos = [url]
    m = re.match(r"^[^:]+://([^:@/]*):([^@]*)@", url)
    if m and m.group(2):
        secretos.append(m.group(2))
    return secretos


class FuenteSQL:
    def __init__(self, url: str, consulta: str, ajustes, engine=None):
        self.consulta = validar_consulta(consulta)
        self.url, self.ajustes, self._engine = url, ajustes, engine

    def _sin_secretos(self, texto: str) -> str:
        """Los mensajes de SQLAlchemy/drivers pueden repetir la URL con la clave: nunca salen al usuario ni al log."""
        for secreto in sorted(_secretos_de_url(self.url), key=len, reverse=True):
            texto = texto.replace(secreto, "***")
        return texto

    def _motor(self):
        if self._engine is None:
            from sqlalchemy import create_engine
            try:
                self._engine = create_engine(self.url, pool_pre_ping=True)
            except Exception as e:  # driver no instalado, URL mal escrita...
                detalle = self._sin_secretos(str(e).splitlines()[0] if str(e) else "")[:150]
                raise ErrorFuente(f"URL de base de datos inválida o driver no instalado ({type(e).__name__}: "
                                  f"{detalle})") from None
        return self._engine

    def leer(self, desde: date, hasta: date) -> TablaCruda:
        from sqlalchemy import Date, bindparam, text
        from sqlalchemy.exc import SQLAlchemyError

        motor = self._motor()
        usados = [k for k in ("desde", "hasta") if re.search(rf":{k}\b", self.consulta)]
        # tipados como Date: cada dialecto convierte la fecha como corresponde (SQLite la pasa a 'AAAA-MM-DD')
        sentencia = text(self.consulta).bindparams(*(bindparam(k, type_=Date) for k in usados))
        parametros = {k: {"desde": desde, "hasta": hasta}[k] for k in usados}
        try:
            with motor.connect() as conexion:
                transaccion = conexion.begin()
                try:
                    resultado = conexion.execute(sentencia, parametros)
                    encabezados = [str(c) for c in resultado.keys()]
                    filas = []
                    for numero, fila in enumerate(resultado, start=1):
                        if numero > self.ajustes.max_filas:
                            raise ErrorFuente(f"La consulta devolvió más de {self.ajustes.max_filas} filas "
                                              "(MAX_FILAS): filtrá por :desde y :hasta")
                        filas.append((numero, list(fila)))
                finally:
                    transaccion.rollback()
        except SQLAlchemyError as e:
            # el mensaje del driver puede traer datos de la conexión: al usuario solo el tipo y la primera línea
            texto = str(getattr(e, "orig", e))
            detalle = self._sin_secretos(texto.splitlines()[0] if texto else "")[:200]
            raise ErrorFuente(f"Error en la consulta SQL ({type(e).__name__}): {detalle}") from None
        log.info("SQL: %s filas", len(filas))
        return TablaCruda(encabezados, filas, origen="base de datos")
