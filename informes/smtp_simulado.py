"""Servidor SMTP mínimo en memoria para pruebas y demo (sin dependencias externas).

Habla lo justo del protocolo (EHLO/HELO, AUTH PLAIN/LOGIN, MAIL, RCPT, DATA, RSET, NOOP, QUIT) para que
`smtplib` real hable con él. Escucha solo en 127.0.0.1. Permite simular destinatarios rechazados y claves
inválidas. NO usar como servidor de verdad.
"""
from __future__ import annotations

import base64
import socket
import socketserver
import threading
from dataclasses import dataclass, field
from email import message_from_bytes, policy


@dataclass
class MailRecibido:
    remitente: str
    destinatarios: list[str]
    datos: bytes

    @property
    def mensaje(self):
        return message_from_bytes(self.datos, policy=policy.default)


@dataclass
class EstadoServidor:
    recibidos: list[MailRecibido] = field(default_factory=list)
    rechazar: set[str] = field(default_factory=set)       # direcciones que responden 550
    usuario: str | None = None                            # si se define, exige AUTH
    clave: str | None = None


class _Manejador(socketserver.StreamRequestHandler):
    timeout = 10

    def _responder(self, linea: str) -> None:
        self.wfile.write((linea + "\r\n").encode())

    def handle(self) -> None:
        estado: EstadoServidor = self.server.estado  # type: ignore[attr-defined]
        self._responder("220 smtp-simulado listo")
        remitente, destinatarios, autenticado = "", [], estado.usuario is None
        while True:
            try:
                linea = self.rfile.readline(65536)
            except (socket.timeout, ConnectionError):
                return
            if not linea:
                return
            comando = linea.decode(errors="replace").strip()
            verbo = comando.split(" ", 1)[0].upper()
            if verbo in ("EHLO", "HELO"):
                self._responder("250-smtp-simulado")
                self._responder("250 AUTH PLAIN LOGIN")
            elif verbo == "AUTH":
                partes = comando.split(" ")
                if len(partes) >= 2 and partes[1].upper() == "PLAIN":
                    if len(partes) == 3:
                        credencial = partes[2]
                    else:
                        self._responder("334 ")
                        credencial = self.rfile.readline().decode().strip()
                    _, usuario, clave = base64.b64decode(credencial).decode().split("\x00")
                else:  # LOGIN
                    self._responder("334 VXNlcm5hbWU6")
                    usuario = base64.b64decode(self.rfile.readline().strip()).decode()
                    self._responder("334 UGFzc3dvcmQ6")
                    clave = base64.b64decode(self.rfile.readline().strip()).decode()
                if usuario == estado.usuario and clave == estado.clave:
                    autenticado = True
                    self._responder("235 autenticado")
                else:
                    self._responder("535 credenciales inválidas")
            elif verbo == "MAIL":
                if not autenticado:
                    self._responder("530 autenticación requerida")
                    continue
                remitente, destinatarios = comando.split(":", 1)[1].strip().split(" ")[0].strip("<>"), []
                self._responder("250 ok")
            elif verbo == "RCPT":
                direccion = comando.split(":", 1)[1].strip().split(" ")[0].strip("<>")
                if direccion in estado.rechazar:
                    self._responder("550 buzón inexistente")
                else:
                    destinatarios.append(direccion)
                    self._responder("250 ok")
            elif verbo == "DATA":
                if not destinatarios:
                    self._responder("554 sin destinatarios válidos")
                    continue
                self._responder("354 terminar con <CRLF>.<CRLF>")
                partes = []
                while True:
                    renglon = self.rfile.readline(1_000_000)
                    if renglon in (b".\r\n", b".\n", b""):
                        break
                    partes.append(renglon[1:] if renglon.startswith(b"..") else renglon)
                estado.recibidos.append(MailRecibido(remitente, list(destinatarios), b"".join(partes)))
                self._responder("250 aceptado")
            elif verbo == "RSET":
                remitente, destinatarios = "", []
                self._responder("250 ok")
            elif verbo == "NOOP":
                self._responder("250 ok")
            elif verbo == "QUIT":
                self._responder("221 chau")
                return
            else:
                self._responder("502 comando no implementado")


class _Servidor(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class ServidorSMTPSimulado:
    """with ServidorSMTPSimulado() as s:  ... EnviadorSMTP('127.0.0.1', s.puerto, 'ninguna') ..."""

    def __init__(self, usuario: str | None = None, clave: str | None = None):
        self.estado = EstadoServidor(usuario=usuario, clave=clave)
        self._servidor = _Servidor(("127.0.0.1", 0), _Manejador)
        self._servidor.estado = self.estado  # type: ignore[attr-defined]
        self.puerto = self._servidor.server_address[1]
        self._hilo = threading.Thread(target=self._servidor.serve_forever, daemon=True)

    @property
    def recibidos(self) -> list[MailRecibido]:
        return self.estado.recibidos

    def __enter__(self) -> "ServidorSMTPSimulado":
        self._hilo.start()
        return self

    def __exit__(self, *exc) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()
