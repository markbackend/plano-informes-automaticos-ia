"""Ajustes del sistema leídos del entorno (.env). Las claves nunca van en el YAML del informe."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ErrorConfiguracion(ValueError):
    pass


def _entero(nombre: str, defecto: int, minimo: int = 0) -> int:
    texto = os.environ.get(nombre, "").strip()
    if not texto:
        return defecto
    try:
        valor = int(texto)
    except ValueError as e:
        raise ErrorConfiguracion(f"{nombre} tiene que ser un número entero (vino {texto!r})") from e
    if valor < minimo:
        raise ErrorConfiguracion(f"{nombre} tiene que ser >= {minimo}")
    return valor


def _texto(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


@dataclass
class Ajustes:
    zona_horaria: str = "America/Argentina/Buenos_Aires"
    carpeta_datos: Path = Path("datos")
    carpeta_salidas: Path = Path("salidas/informes")

    proveedor_ia: str = "falso"  # falso | anthropic | openai | ninguno
    anthropic_api_key: str = ""
    anthropic_modelo: str = "claude-haiku-5-5"
    anthropic_url: str = "https://api.anthropic.com"
    anthropic_version: str = "2023-06-01"
    openai_api_key: str = ""
    openai_modelo: str = "gpt-6-luna"
    openai_url: str = "https://api.openai.com"
    timeout_ia: int = 30
    max_tokens_resumen: int = 800

    email_modo: str = "archivo"  # archivo (simulado: guarda .eml) | smtp
    email_remitente: str = "Informes <informes@example.com>"
    email_responder_a: str = ""
    carpeta_emails: Path = Path("salidas/emails")
    smtp_host: str = ""
    smtp_puerto: int = 587
    smtp_seguridad: str = "starttls"  # starttls | ssl | ninguna
    smtp_usuario: str = ""
    smtp_clave: str = field(default="", repr=False)
    smtp_timeout: int = 30
    max_mb_adjuntos: int = 20

    google_credenciales: str = ""
    google_sheets_url: str = "https://sheets.googleapis.com/v4"

    max_filas: int = 500_000
    max_mb_archivo: int = 50

    @property
    def zona(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.zona_horaria)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ErrorConfiguracion(f"Zona horaria desconocida: {self.zona_horaria!r}") from e

    @property
    def ruta_historial(self) -> Path:
        return self.carpeta_datos / "historial.sqlite3"

    def url_base_datos(self, conexion: str) -> str:
        """La URL de una base va en el .env como DB_URL_<NOMBRE> (tiene usuario y clave)."""
        if not re.fullmatch(r"[A-Za-z0-9_]+", conexion or ""):
            raise ErrorConfiguracion(f"Nombre de conexión inválido: {conexion!r} (solo letras, números y _)")
        nombre = f"DB_URL_{conexion.upper()}"
        url = os.environ.get(nombre, "").strip()
        if not url:
            raise ErrorConfiguracion(f"Falta la variable {nombre} en el .env (URL de SQLAlchemy de la base)")
        return url

    @classmethod
    def desde_entorno(cls, cargar_env: bool = True) -> "Ajustes":
        if cargar_env:
            try:
                from dotenv import load_dotenv
                load_dotenv()
            except ImportError:  # pragma: no cover
                pass
        a = cls(
            zona_horaria=_texto("ZONA_HORARIA", cls.zona_horaria),
            carpeta_datos=Path(_texto("CARPETA_DATOS", "datos")),
            carpeta_salidas=Path(_texto("CARPETA_SALIDAS", "salidas/informes")),
            proveedor_ia=_texto("PROVEEDOR_IA", "falso").lower(),
            anthropic_api_key=_texto("ANTHROPIC_API_KEY"),
            anthropic_modelo=_texto("ANTHROPIC_MODELO", cls.anthropic_modelo),
            anthropic_url=_texto("ANTHROPIC_URL", cls.anthropic_url),
            anthropic_version=_texto("ANTHROPIC_VERSION", cls.anthropic_version),
            openai_api_key=_texto("OPENAI_API_KEY"),
            openai_modelo=_texto("OPENAI_MODELO", cls.openai_modelo),
            openai_url=_texto("OPENAI_URL", cls.openai_url),
            timeout_ia=_entero("TIMEOUT_IA", 30, 1),
            max_tokens_resumen=_entero("MAX_TOKENS_RESUMEN", 800, 100),
            email_modo=_texto("EMAIL_MODO", "archivo").lower(),
            email_remitente=_texto("EMAIL_REMITENTE", cls.email_remitente),
            email_responder_a=_texto("EMAIL_RESPONDER_A"),
            carpeta_emails=Path(_texto("CARPETA_EMAILS", "salidas/emails")),
            smtp_host=_texto("SMTP_HOST"),
            smtp_puerto=_entero("SMTP_PUERTO", 587, 1),
            smtp_seguridad=_texto("SMTP_SEGURIDAD", "starttls").lower(),
            smtp_usuario=_texto("SMTP_USUARIO"),
            smtp_clave=os.environ.get("SMTP_CLAVE", ""),
            smtp_timeout=_entero("SMTP_TIMEOUT", 30, 1),
            max_mb_adjuntos=_entero("MAX_MB_ADJUNTOS", 20, 1),
            google_credenciales=_texto("GOOGLE_CREDENCIALES"),
            google_sheets_url=_texto("GOOGLE_SHEETS_URL", cls.google_sheets_url),
            max_filas=_entero("MAX_FILAS", 500_000, 1),
            max_mb_archivo=_entero("MAX_MB_ARCHIVO", 50, 1),
        )
        a.validar()
        return a

    def validar(self) -> None:
        if self.proveedor_ia not in ("falso", "anthropic", "openai", "ninguno"):
            raise ErrorConfiguracion("PROVEEDOR_IA tiene que ser falso, anthropic, openai o ninguno")
        if self.email_modo not in ("archivo", "smtp"):
            raise ErrorConfiguracion("EMAIL_MODO tiene que ser archivo o smtp")
        if self.smtp_seguridad not in ("starttls", "ssl", "ninguna"):
            raise ErrorConfiguracion("SMTP_SEGURIDAD tiene que ser starttls, ssl o ninguna")
        if self.email_modo == "smtp" and not self.smtp_host:
            raise ErrorConfiguracion("EMAIL_MODO=smtp necesita SMTP_HOST")
        self.zona  # valida la zona horaria
