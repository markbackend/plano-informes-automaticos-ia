"""Proveedores de IA: Anthropic (Claude), OpenAI (o compatible) y uno falso para pruebas y demo.

Adaptado de plano-chatbot-documentos-ia (docbot/ia.py). Interfaz única:

    redactar(sistema, mensaje, max_tokens) -> RespuestaIA

Reintentos según la doc de errores de Anthropic: se respeta `x-should-retry`; si no viene, se reintenta red,
408, 409, 429 y >= 500 (incluido 529 "overloaded") respetando `retry-after`. Un 429 por el tope mensual de
gasto del nivel de uso (sin retry-after, `enforced_spend_limit_reached`) no se reintenta: va a seguir fallando.
Un tope de gasto puesto por uno mismo devuelve 400, que tampoco se reintenta.
"""
from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from typing import Callable, Protocol

import httpx

log = logging.getLogger("informes.ia")


class ErrorIA(RuntimeError):
    """La IA no pudo contestar (sin clave, sin conexión, error de la API, respuesta vacía...)."""


@dataclass(frozen=True)
class RespuestaIA:
    texto: str
    tokens_entrada: int = 0
    tokens_salida: int = 0


class Proveedor(Protocol):
    nombre: str
    modelo: str

    def redactar(self, sistema: str, mensaje: str, max_tokens: int) -> RespuestaIA: ...


def _reintentable(r: httpx.Response) -> bool:
    deberia = (r.headers.get("x-should-retry") or "").lower()
    if deberia in ("true", "false"):
        return deberia == "true"
    if r.status_code == 429 and "enforced_spend_limit_reached" in r.text:
        return False
    return r.status_code in (408, 409, 429) or r.status_code >= 500


def post_con_reintento(http: httpx.Client, url: str, cuerpo: dict, encabezados: dict, servicio: str,
                       intentos: int = 3, espera: Callable[[float], None] = time.sleep) -> dict:
    for intento in range(intentos):
        ultimo = intento == intentos - 1
        try:
            r = http.post(url, json=cuerpo, headers=encabezados)
        except httpx.HTTPError as e:
            if not ultimo:
                log.warning("%s: error de conexión (%s), reintento", servicio, type(e).__name__)
                espera(min(0.5 * 2 ** intento + random.uniform(0, 0.5), 8))
                continue
            raise ErrorIA(f"{servicio}: no se pudo conectar ({type(e).__name__})") from e
        if r.status_code < 400:
            try:
                return r.json()
            except ValueError as e:
                raise ErrorIA(f"{servicio}: respuesta que no es JSON") from e
        pedido = r.headers.get("request-id") or r.headers.get("x-request-id") or "-"
        if not ultimo and _reintentable(r):
            try:
                segundos = min(float(r.headers.get("retry-after") or 0), 30) or min(0.5 * 2 ** intento, 8)
            except ValueError:
                segundos = 1.0
            log.warning("%s respondió %s (pedido %s), reintento en %.1fs", servicio, r.status_code, pedido, segundos)
            espera(segundos)
            continue
        # no se copia el cuerpo entero al mensaje: puede ser largo; el detalle va al log
        log.error("%s respondió %s (pedido %s): %s", servicio, r.status_code, pedido, r.text[:500])
        raise ErrorIA(f"{servicio} respondió {r.status_code}")
    raise ErrorIA(f"{servicio}: sin respuesta")


class ProveedorAnthropic:
    """Claude por la Messages API, con httpx directo (https://platform.claude.com/docs)."""

    nombre = "anthropic"

    def __init__(self, api_key: str, modelo: str, url: str = "https://api.anthropic.com",
                 http: httpx.Client | None = None, timeout: float = 30, version: str = "2023-06-01",
                 espera: Callable[[float], None] = time.sleep):
        if not api_key:
            raise ErrorIA("Falta ANTHROPIC_API_KEY en el .env")
        self.modelo, self.espera = modelo, espera
        self.url = url.rstrip("/") + "/v1/messages"
        self.http = http or httpx.Client(timeout=timeout)
        self.encabezados = {"x-api-key": api_key, "anthropic-version": version, "content-type": "application/json"}

    def redactar(self, sistema: str, mensaje: str, max_tokens: int) -> RespuestaIA:
        cuerpo = {"model": self.modelo, "max_tokens": max_tokens, "system": sistema,
                  "messages": [{"role": "user", "content": mensaje}]}
        datos = post_con_reintento(self.http, self.url, cuerpo, self.encabezados, "Anthropic", espera=self.espera)
        texto = "".join(b.get("text", "") for b in datos.get("content") or [] if b.get("type") == "text").strip()
        if not texto:
            raise ErrorIA(f"Anthropic devolvió una respuesta vacía (stop_reason={datos.get('stop_reason')})")
        if datos.get("stop_reason") == "max_tokens":
            raise ErrorIA("La respuesta de Anthropic se cortó por max_tokens (subir MAX_TOKENS_RESUMEN)")
        uso = datos.get("usage") or {}
        return RespuestaIA(texto, int(uso.get("input_tokens", 0) or 0), int(uso.get("output_tokens", 0) or 0))


class ProveedorOpenAI:
    """Modelos de OpenAI (o compatibles, como OpenRouter o un servidor local) por Chat Completions."""

    nombre = "openai"

    def __init__(self, api_key: str, modelo: str, url: str = "https://api.openai.com",
                 http: httpx.Client | None = None, timeout: float = 30,
                 espera: Callable[[float], None] = time.sleep):
        if not api_key:
            raise ErrorIA("Falta OPENAI_API_KEY en el .env")
        self.modelo, self.espera = modelo, espera
        self.url = url.rstrip("/") + "/v1/chat/completions"
        self.http = http or httpx.Client(timeout=timeout)
        self.encabezados = {"Authorization": f"Bearer {api_key}", "content-type": "application/json"}

    def redactar(self, sistema: str, mensaje: str, max_tokens: int) -> RespuestaIA:
        cuerpo = {"model": self.modelo, "max_completion_tokens": max_tokens,
                  "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": mensaje}]}
        datos = post_con_reintento(self.http, self.url, cuerpo, self.encabezados, "OpenAI", espera=self.espera)
        try:
            eleccion = datos["choices"][0]
            texto = (eleccion["message"].get("content") or "").strip()
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise ErrorIA("OpenAI devolvió un formato inesperado") from e
        if not texto:
            raise ErrorIA("OpenAI devolvió una respuesta vacía")
        if eleccion.get("finish_reason") == "length":
            raise ErrorIA("La respuesta de OpenAI se cortó por largo (subir MAX_TOKENS_RESUMEN)")
        uso = datos.get("usage") or {}
        return RespuestaIA(texto, int(uso.get("prompt_tokens", 0) or 0), int(uso.get("completion_tokens", 0) or 0))


_LINEA_INDICADOR = re.compile(
    r"^- (?P<titulo>[^:]+): (?P<valor>[^|]+?)(?: \| período anterior: (?P<anterior>[^|]+?))?"
    r"(?: \| variación: (?P<variacion>[+-][\d.,]+ (?:%|p\.p\.)))?$")


class ProveedorFalso:
    """IA de mentira para pruebas y demo: no usa internet ni claves.

    Por defecto arma un resumen copiando las líneas de indicadores del mensaje (como haría una IA obediente).
    `respuestas` permite fijar lo que contesta en cada llamada (para probar números inventados, etc.).
    """

    nombre = "falso"
    modelo = "falso"

    def __init__(self, respuestas: list[str] | None = None, falla: bool = False):
        self.respuestas = list(respuestas or [])
        self.falla = falla
        self.llamadas: list[dict] = []

    def redactar(self, sistema: str, mensaje: str, max_tokens: int) -> RespuestaIA:
        self.llamadas.append({"sistema": sistema, "mensaje": mensaje, "max_tokens": max_tokens})
        if self.falla:
            raise ErrorIA("IA falsa configurada para fallar")
        if self.respuestas:
            texto = self.respuestas.pop(0)
        else:
            oraciones = []
            for linea in mensaje.splitlines():
                m = _LINEA_INDICADOR.match(linea.strip())
                if not m:
                    continue
                oracion = f"{m['titulo']} fue de {m['valor']}"
                if m["variacion"] and m["anterior"]:
                    verbo = "subió" if m["variacion"].startswith("+") else "bajó"
                    oracion += f": {verbo} {m['variacion'][1:]} frente al período anterior ({m['anterior']})"
                oraciones.append(oracion + ".")
            texto = " ".join(oraciones[:6]) or "No hay datos suficientes para resumir este período."
        return RespuestaIA(texto, tokens_entrada=(len(sistema) + len(mensaje)) // 4, tokens_salida=len(texto) // 4)


def crear_proveedor(ajustes, http: httpx.Client | None = None) -> Proveedor | None:
    if ajustes.proveedor_ia == "ninguno":
        return None
    if ajustes.proveedor_ia == "falso":
        return ProveedorFalso()
    if ajustes.proveedor_ia == "openai":
        return ProveedorOpenAI(ajustes.openai_api_key, ajustes.openai_modelo, ajustes.openai_url, http,
                               ajustes.timeout_ia)
    return ProveedorAnthropic(ajustes.anthropic_api_key, ajustes.anthropic_modelo, ajustes.anthropic_url, http,
                              ajustes.timeout_ia, ajustes.anthropic_version)
