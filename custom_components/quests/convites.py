"""Convites de amizade e assinatura das mensagens entre instâncias do Quests.

Funções puras (só stdlib) para codificar/decodificar o convite e assinar o
corpo enviado ao webhook da outra casa.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
from typing import Any

CONVITE_PREFIXO = "QST1."
WEBHOOK_PREFIXO = "quests_"
WEBHOOK_PEDIDO = "quests_amiga_pedido"
CABECALHO_QUANDO = "X-Quests-Quando"
CABECALHO_ASSINATURA = "X-Quests-Assinatura"
VALIDADE_SEGUNDOS = 600
MAX_TOKEN = 128
_TOKEN_OK = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")


def gerar_token() -> str:
    return secrets.token_urlsafe(24)


def _b64(texto: bytes) -> str:
    return base64.urlsafe_b64encode(texto).decode("ascii").rstrip("=")


def _desb64(texto: str) -> bytes:
    sobra = len(texto) % 4
    if sobra:
        texto += "=" * (4 - sobra)
    return base64.urlsafe_b64decode(texto.encode("ascii"))


def limpar_nome(valor: Any) -> str:
    nome = " ".join(str(valor or "").split())[:60].strip()
    return nome or "Casa"


def token_valido(token: Any) -> bool:
    texto = str(token or "")
    return bool(texto) and len(texto) <= MAX_TOKEN and all(c in _TOKEN_OK for c in texto)


def validar_url(valor: Any) -> str:
    url = str(valor or "").strip().rstrip("/")
    partes = urllib.parse.urlsplit(url)
    if partes.scheme not in ("http", "https") or not partes.netloc:
        raise ValueError("Endereço inválido. Use algo como http://100.64.0.10:8123")
    if partes.query or partes.fragment:
        raise ValueError("O endereço não pode ter ? nem #.")
    return url


def normalizar_endereco(valor: Any) -> str:
    """Endereço digitado pela pessoa (ex.: gotei13:8085) -> URL http(s) válida."""
    texto = str(valor or "").strip().rstrip("/")
    if not texto:
        raise ValueError("Informe o endereço do Home Assistant da amiga (ex.: gotei13:8085).")
    if "://" not in texto:
        texto = "http://" + texto
    try:
        return validar_url(texto)
    except ValueError as err:
        raise ValueError(
            "Endereço inválido. Use o endereço na tailnet (ex.: gotei13:8085 ou http://100.64.0.10:8123)."
        ) from err


def url_pedido(base: Any) -> str:
    return normalizar_endereco(base) + "/api/webhook/" + WEBHOOK_PEDIDO


def codificar_convite(nome: Any, url: Any, token: str) -> str:
    dados = {"v": 1, "nome": limpar_nome(nome), "url": validar_url(url), "token": token}
    bruto = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return CONVITE_PREFIXO + _b64(bruto)


def decodificar_convite(codigo: Any) -> dict[str, str]:
    texto = "".join(str(codigo or "").split())
    if not texto.startswith(CONVITE_PREFIXO):
        raise ValueError("Código de convite inválido. Cole o código completo (começa com QST1.).")
    try:
        dados = json.loads(_desb64(texto[len(CONVITE_PREFIXO):]).decode("utf-8"))
    except Exception as err:  # noqa: BLE001
        raise ValueError("Código de convite inválido ou corrompido.") from err
    if not isinstance(dados, dict) or dados.get("v") != 1:
        raise ValueError("Este convite é de uma versão diferente do Quests.")
    token = str(dados.get("token") or "")
    if not token_valido(token):
        raise ValueError("Código de convite inválido.")
    try:
        url = validar_url(dados.get("url"))
    except ValueError as err:
        raise ValueError("Código de convite inválido.") from err
    return {"nome": limpar_nome(dados.get("nome")), "url": url, "token": token}


def webhook_id(token: str) -> str:
    return WEBHOOK_PREFIXO + token


def token_do_webhook(wid: str) -> str:
    return wid[len(WEBHOOK_PREFIXO):] if wid.startswith(WEBHOOK_PREFIXO) else ""


def url_webhook(base: str, token: str) -> str:
    return validar_url(base) + "/api/webhook/" + urllib.parse.quote(webhook_id(token), safe="")


def _assinatura(token: str, quando: str, corpo: bytes) -> str:
    mensagem = quando.encode("ascii") + b"." + corpo
    return hmac.new(token.encode("utf-8"), mensagem, hashlib.sha256).hexdigest()


def assinar(token: str, corpo: bytes, quando: int | None = None) -> tuple[str, str]:
    ts = str(int(time.time() if quando is None else quando))
    return ts, _assinatura(token, ts, corpo)


def verificar(
    token: str, quando: str, corpo: bytes, assinatura: str, agora: int | None = None
) -> bool:
    ts = str(quando or "")
    try:
        int(ts)
    except ValueError:
        return False
    atual = int(time.time() if agora is None else agora)
    if abs(atual - int(ts)) > VALIDADE_SEGUNDOS:
        return False
    esperado = _assinatura(token, ts, corpo)
    return hmac.compare_digest(esperado, str(assinatura or ""))
