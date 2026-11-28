"""Acceso a Google con cuenta de servicio: JWT RS256 -> access_token, y cliente HTTP con reintentos.

Copiado y recortado de plano-google-calendar-sheets (app/google/auth.py y cliente.py): acá solo hace falta leer
planillas, así que queda la cuenta de servicio (sin OAuth de usuario).
"""
from __future__ import annotations

import base64
import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

log = logging.getLogger("informes.google")

TOKEN_URL_GOOGLE = "https://oauth2.googleapis.com/token"
GRANT_JWT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
SCOPE_SHEETS_LECTURA = "https://www.googleapis.com/auth/spreadsheets.readonly"
MARGEN_VENCIMIENTO = 60
ESTADOS_REINTENTABLES = {429, 500, 502, 503, 504}
RAZONES_CUOTA = {"rateLimitExceeded", "userRateLimitExceeded"}


class ErrorGoogle(RuntimeError):
    def __init__(self, estado: int, mensaje: str, razon: str = ""):
        super().__init__(f"Google respondió {estado}: {mensaje}" + (f" ({razon})" if razon else ""))
        self.estado, self.mensaje, self.razon = estado, mensaje, razon


def b64url(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode("ascii")


def b64url_decodificar(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def firmar_jwt(claims: dict[str, Any], clave_privada_pem: str, kid: str | None = None) -> str:
    cabecera: dict[str, Any] = {"alg": "RS256", "typ": "JWT"}
    if kid:
        cabecera["kid"] = kid
    compacto = lambda o: json.dumps(o, separators=(",", ":")).encode("utf-8")  # noqa: E731
    entrada = f"{b64url(compacto(cabecera))}.{b64url(compacto(claims))}"
    try:
        clave = serialization.load_pem_private_key(clave_privada_pem.encode("utf-8"), password=None)
    except (ValueError, TypeError) as e:
        raise ErrorGoogle(0, "La clave privada de la cuenta de servicio no es válida") from e
    firma = clave.sign(entrada.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    return f"{entrada}.{b64url(firma)}"


def verificar_jwt(token: str, clave_publica) -> dict:
    """Verifica la firma RS256 (lo usan las pruebas para comprobar el JWT que se manda a Google)."""
    entrada, _, firma = token.rpartition(".")
    try:
        clave_publica.verify(b64url_decodificar(firma), entrada.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as e:
        raise ErrorGoogle(0, "Firma del JWT inválida") from e
    return json.loads(b64url_decodificar(entrada.split(".")[1]))


def extraer_error(resp: httpx.Response) -> tuple[str, str]:
    """(mensaje, razón) del formato de error de Google: {"error": {"message", "errors": [{"reason"}]}}."""
    try:
        datos = resp.json()
    except ValueError:
        return (resp.text[:200] or resp.reason_phrase), ""
    error = datos.get("error") if isinstance(datos, dict) else None
    if isinstance(error, dict):
        errores = error.get("errors") or []
        razon = errores[0].get("reason", "") if errores and isinstance(errores[0], dict) else ""
        return error.get("message", resp.reason_phrase), razon or error.get("status", "")
    if isinstance(error, str):
        return datos.get("error_description", error), error
    return resp.reason_phrase, ""


class ProveedorToken(Protocol):
    def token(self) -> str: ...

    def invalidar(self) -> None: ...


class CuentaServicio:
    """Token OAuth a partir del JSON de una cuenta de servicio (la planilla se comparte con su email)."""

    def __init__(self, info: dict[str, Any], scopes: list[str], http: httpx.Client,
                 token_url: str | None = None, reloj: Callable[[], float] = time.time):
        faltan = [k for k in ("client_email", "private_key") if not info.get(k)]
        if faltan:
            raise ErrorGoogle(0, f"Al JSON de la cuenta de servicio le falta: {', '.join(faltan)}")
        self.email = info["client_email"]
        self._clave = info["private_key"]
        self._kid = info.get("private_key_id")
        self.token_url = token_url or info.get("token_uri") or TOKEN_URL_GOOGLE
        self.scopes, self.http, self.reloj = scopes, http, reloj
        self._token: str | None = None
        self._vence = 0.0
        self._lock = threading.Lock()

    @classmethod
    def desde_archivo(cls, ruta: str | Path, **kwargs) -> "CuentaServicio":
        ruta = Path(ruta)
        if not ruta.is_file():
            raise ErrorGoogle(0, f"No existe el archivo de credenciales {ruta} (GOOGLE_CREDENCIALES)")
        try:
            info = json.loads(ruta.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ErrorGoogle(0, f"{ruta.name} no es un JSON válido") from e
        if info.get("type") != "service_account":
            raise ErrorGoogle(0, f"{ruta.name} no es el JSON de una cuenta de servicio")
        return cls(info, **kwargs)

    def token(self) -> str:
        with self._lock:
            if self._token and self.reloj() < self._vence - MARGEN_VENCIMIENTO:
                return self._token
            ahora = int(self.reloj())
            claims = {"iss": self.email, "scope": " ".join(self.scopes), "aud": self.token_url,
                      "iat": ahora, "exp": ahora + 3600}
            try:
                resp = self.http.post(self.token_url, data={"grant_type": GRANT_JWT,
                                                            "assertion": firmar_jwt(claims, self._clave, self._kid)})
            except httpx.TransportError as e:
                raise ErrorGoogle(0, f"No se pudo conectar al servidor de tokens ({type(e).__name__})") from e
            if not resp.is_success:
                mensaje, razon = extraer_error(resp)
                raise ErrorGoogle(resp.status_code, f"Google rechazó la cuenta de servicio: {mensaje}", razon)
            datos = resp.json()
            self._token = datos["access_token"]
            self._vence = self.reloj() + int(datos.get("expires_in", 3600))
            return self._token

    def invalidar(self) -> None:
        with self._lock:
            self._token, self._vence = None, 0.0


class ClienteGoogle:
    """Agrega el token, reintenta 429/5xx con backoff exponencial + jitter, y renueva el token ante un 401."""

    def __init__(self, http: httpx.Client, auth: ProveedorToken, reintentos: int = 4,
                 espera: Callable[[float], None] = time.sleep, base_espera: float = 1.0, max_espera: float = 32):
        self.http, self.auth, self.reintentos = http, auth, reintentos
        self.espera, self.base_espera, self.max_espera = espera, base_espera, max_espera

    def get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        intento, token_renovado = 0, False
        while True:
            try:
                resp = self.http.get(url, params=params, headers={"Authorization": f"Bearer {self.auth.token()}"})
            except httpx.TransportError as e:
                if intento < self.reintentos:
                    self._esperar(intento, type(e).__name__)
                    intento += 1
                    continue
                raise ErrorGoogle(0, f"Error de red hablando con Google ({type(e).__name__})") from e
            if resp.status_code == 401 and not token_renovado:
                self.auth.invalidar()
                token_renovado = True
                continue
            if resp.is_success:
                return resp.json() if resp.content else {}
            mensaje, razon = extraer_error(resp)
            reintentable = resp.status_code in ESTADOS_REINTENTABLES or (
                resp.status_code == 403 and razon in RAZONES_CUOTA)
            if reintentable and intento < self.reintentos:
                self._esperar(intento, f"{resp.status_code} {razon}")
                intento += 1
                continue
            raise ErrorGoogle(resp.status_code, mensaje, razon)

    def _esperar(self, intento: int, motivo: str) -> None:
        # backoff exponencial truncado con jitter, como pide la doc de límites de Sheets
        segundos = min(self.base_espera * (2 ** intento) + random.uniform(0, 1), self.max_espera)
        log.warning("Google: reintento %s en %.1fs (%s)", intento + 1, segundos, motivo)
        self.espera(segundos)
