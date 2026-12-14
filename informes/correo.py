"""Envío del informe por email.

Interfaz única `enviar(mensaje) -> ResultadoEnvio` con dos implementaciones:
- EnviadorSMTP: SMTP real (STARTTLS en 587, SSL en 465, o sin cifrado solo para pruebas locales).
- EnviadorArchivo: SIMULADO, guarda el .eml en una carpeta (sirve para probar sin servidor y para revisar el
  mail antes de activar el envío real).
"""
from __future__ import annotations

import logging
import mimetypes
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Protocol

log = logging.getLogger("informes.correo")


class ErrorEnvio(RuntimeError):
    pass


@dataclass
class ResultadoEnvio:
    message_id: str
    aceptados: list[str]
    rechazados: dict[str, str] = field(default_factory=dict)
    detalle: str = ""


class Enviador(Protocol):
    def enviar(self, mensaje: EmailMessage) -> ResultadoEnvio: ...


# Dominios reservados para ejemplos (RFC 2606 / 6761): un mail ahí no le llega a nadie. Si aparecen en un envío
# por SMTP real es que quedó el YAML de ejemplo (gerencia@example.com) sin adaptar.
DOMINIOS_EJEMPLO = ("example.com", "example.org", "example.net")
TLD_EJEMPLO = ("example", "test", "invalid")
_HOSTS_LOCALES = ("127.0.0.1", "localhost", "::1")


def es_de_ejemplo(email: str) -> bool:
    dominio = email.rpartition("@")[2].strip().lower().rstrip(".>")
    return (dominio in DOMINIOS_EJEMPLO or any(dominio.endswith("." + d) for d in DOMINIOS_EJEMPLO)
            or dominio.rpartition(".")[2] in TLD_EJEMPLO)


def _sin_saltos(texto: str) -> str:
    return re.sub(r"[\r\n]+", " ", texto).strip()


def destinatarios(mensaje: EmailMessage) -> list[str]:
    salida = []
    for campo in ("To", "Cc", "Bcc"):
        for parte in (mensaje.get_all(campo) or []):
            for direccion in str(parte).split(","):
                email = parseaddr(direccion)[1]
                if email and email not in salida:
                    salida.append(email)
    return salida


def armar_mensaje(remitente: str, para: list[str], asunto: str, cuerpo: str, adjuntos: list[Path],
                  cc: list[str] | None = None, cco: list[str] | None = None, responder_a: str = "",
                  max_mb: int = 20, fecha: datetime | None = None) -> EmailMessage:
    if not para:
        raise ErrorEnvio("No hay destinatarios")
    total = sum(p.stat().st_size for p in adjuntos)
    if total > max_mb * 1024 * 1024:
        raise ErrorEnvio(f"Los adjuntos pesan {total / 1024 / 1024:.1f} MB (máximo {max_mb} MB): muchos servidores "
                         "rechazan mails más grandes")
    m = EmailMessage()
    m["From"] = _sin_saltos(remitente)
    m["To"] = ", ".join(_sin_saltos(x) for x in para)
    if cc:
        m["Cc"] = ", ".join(_sin_saltos(x) for x in cc)
    if cco:
        m["Bcc"] = ", ".join(_sin_saltos(x) for x in cco)  # smtplib.send_message no lo transmite
    if responder_a:
        m["Reply-To"] = _sin_saltos(responder_a)
    m["Subject"] = _sin_saltos(asunto)[:200]
    m["Date"] = formatdate(fecha.timestamp() if fecha else None, localtime=True)
    dominio = parseaddr(remitente)[1].rpartition("@")[2] or "localhost"
    m["Message-ID"] = make_msgid(domain=dominio)
    m.set_content(cuerpo)
    for ruta in adjuntos:
        tipo, _ = mimetypes.guess_type(ruta.name)
        if ruta.suffix.lower() == ".docx":
            tipo = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        principal, secundario = (tipo or "application/octet-stream").split("/", 1)
        m.add_attachment(ruta.read_bytes(), maintype=principal, subtype=secundario, filename=ruta.name)
    return m


class EnviadorSMTP:
    def __init__(self, host: str, puerto: int = 587, seguridad: str = "starttls", usuario: str = "",
                 clave: str = "", timeout: int = 30, contexto_tls: ssl.SSLContext | None = None):
        self.host, self.puerto, self.seguridad = host, puerto, seguridad
        self.usuario, self._clave, self.timeout = usuario, clave, timeout
        self.contexto = contexto_tls or ssl.create_default_context()

    @property
    def es_real(self) -> bool:
        """SMTP de verdad (no el servidor local simulado de las pruebas y la demo)."""
        return self.host.strip().lower() not in _HOSTS_LOCALES

    def enviar(self, mensaje: EmailMessage) -> ResultadoEnvio:
        para = destinatarios(mensaje)
        ejemplo = [p for p in para if es_de_ejemplo(p)] if self.es_real else []
        if ejemplo:
            raise ErrorEnvio(f"Arreglo: en el YAML del informe, en envio, poné el mail real del cliente en lugar de "
                             f"{ejemplo[0]}")
        try:
            if self.seguridad == "ssl":
                conexion = smtplib.SMTP_SSL(self.host, self.puerto, timeout=self.timeout, context=self.contexto)
            else:
                conexion = smtplib.SMTP(self.host, self.puerto, timeout=self.timeout)
            with conexion as smtp:
                smtp.ehlo()
                if self.seguridad == "starttls":
                    smtp.starttls(context=self.contexto)
                    smtp.ehlo()  # la doc pide volver a saludar después de STARTTLS
                if self.usuario:
                    smtp.login(self.usuario, self._clave)
                rechazados = smtp.send_message(mensaje)
        except smtplib.SMTPAuthenticationError as e:
            raise ErrorEnvio("El servidor SMTP rechazó el usuario o la clave (en Gmail/Office 365 usar una "
                             "contraseña de aplicación)") from e
        except smtplib.SMTPRecipientsRefused as e:
            raise ErrorEnvio(f"El servidor rechazó todos los destinatarios: {', '.join(e.recipients)}") from e
        except smtplib.SMTPNotSupportedError as e:
            raise ErrorEnvio("El servidor no soporta STARTTLS: probar SMTP_SEGURIDAD=ssl y puerto 465") from e
        except (smtplib.SMTPException, OSError) as e:  # OSError incluye timeout y conexión rechazada
            raise ErrorEnvio(f"No se pudo enviar el email ({type(e).__name__}: {str(e)[:150]})") from e
        rechazados = {k: f"{v[0]} {v[1].decode(errors='replace') if isinstance(v[1], bytes) else v[1]}"
                      for k, v in (rechazados or {}).items()}
        aceptados = [p for p in para if p not in rechazados]
        if rechazados:
            log.warning("Destinatarios rechazados: %s", rechazados)
        return ResultadoEnvio(str(mensaje["Message-ID"]), aceptados, rechazados, f"SMTP {self.host}:{self.puerto}")


class EnviadorArchivo:
    """SMTP simulado: guarda cada mail como .eml (se abre con Outlook/Thunderbird para ver cómo llega)."""

    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta)
        self.enviados: list[EmailMessage] = []

    def enviar(self, mensaje: EmailMessage) -> ResultadoEnvio:
        self.carpeta.mkdir(parents=True, exist_ok=True)
        ident = re.sub(r"[^\w.-]+", "_", str(mensaje["Message-ID"]).strip("<>"))[:80]
        ruta = self.carpeta / f"{datetime.now():%Y%m%d_%H%M%S}_{ident}.eml"
        ruta.write_bytes(bytes(mensaje))
        self.enviados.append(mensaje)
        log.info("Email simulado guardado en %s", ruta)
        return ResultadoEnvio(str(mensaje["Message-ID"]), destinatarios(mensaje), {}, f"simulado: {ruta}")


def crear_enviador(ajustes) -> Enviador:
    if ajustes.email_modo == "smtp":
        return EnviadorSMTP(ajustes.smtp_host, ajustes.smtp_puerto, ajustes.smtp_seguridad, ajustes.smtp_usuario,
                            ajustes.smtp_clave, ajustes.smtp_timeout)
    return EnviadorArchivo(ajustes.carpeta_emails)
