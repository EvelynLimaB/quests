"""Amigas entre instâncias do Quests: convite, webhook de entrada e envio."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import urllib.parse
import uuid
from datetime import datetime
from functools import partial
from typing import Any

import aiohttp
import voluptuous as vol
from aiohttp import web

from homeassistant.components import webhook
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)
from homeassistant.helpers.storage import Store

from .const import DOMAIN, MAX_MOEDAS, MAX_TEXTO
from .convites import (
    CABECALHO_ASSINATURA,
    CABECALHO_QUANDO,
    VALIDADE_SEGUNDOS,
    WEBHOOK_PEDIDO,
    assinar,
    codificar_convite,
    decodificar_convite,
    gerar_token,
    limpar_nome,
    normalizar_endereco,
    token_do_webhook,
    token_valido,
    url_pedido,
    url_webhook,
    validar_url,
    verificar,
    webhook_id,
)
from .services import (
    _REPETIR_TXT,
    _add_item,
    _ctx_slug,
    _data_br,
    _entry_do_usuario,
    _entries,
    _limpar_mimo,
    _limpar_remetente,
    _limpar_repetir,
    _lista_quests,
    _moeda,
    _montar_desc,
    _nome,
    _notificar,
    _notify,
    _recompensa_txt,
    _todo_items,
)

_LOGGER = logging.getLogger(__name__)

_DATA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_CORPO = 16384
_MAX_RECEBIDAS = 200
_MAX_AMIGAS = 50
_MAX_PEDIDOS = 20
_MAX_VISTOS = 100
_MAX_PORTAS = 6
_PORTAS_PADRAO = "8123,8085"
_URL_TAILSCALE = "https://api.tailscale.com/api/v2/tailnet/-/devices"
_ARQUIVO_STORE = f"{DOMAIN}_amigas"
_HOST_LOCALAPI = "local-tailscaled.sock"
_URLS_LOCALAPI = (
    "http://100.100.100.100/localapi/v0/status",
    "http://127.0.0.1:41112/localapi/v0/status",
)
_SOCKETS_LOCALAPI = (
    "/run/tailscale/tailscaled.sock",
    "/var/run/tailscale/tailscaled.sock",
    "/var/run/tailscaled.socket",
)


def _parse_portas(valor: Any) -> list[int]:
    vistos: list[int] = []
    for parte in re.split(r"[,\s;]+", str(valor or "")):
        if not parte:
            continue
        try:
            porta = int(parte)
        except ValueError:
            return []
        if porta < 1 or porta > 65535:
            return []
        if porta not in vistos:
            vistos.append(porta)
    if not vistos or len(vistos) > _MAX_PORTAS:
        return []
    return vistos


def _dados_salvar(dados: dict[str, Any]) -> dict[str, Any]:
    return {
        "instancia": dados.get("instancia") or "",
        "amigas": dados.get("amigas") or [],
        "convites": dados.get("convites") or {},
        "recebidas": (dados.get("recebidas") or [])[-_MAX_RECEBIDAS:],
        "pedidos": dados.get("pedidos") or [],
        "pedidos_vistos": (dados.get("pedidos_vistos") or [])[-_MAX_VISTOS:],
        "tailscale_token": dados.get("tailscale_token") or "",
        "tailscale_portas": dados.get("tailscale_portas") or "",
        "localapi_url": dados.get("localapi_url") or "",
    }


# ---------------------------------------------------------------- storage


async def carregar_estado(hass: HomeAssistant) -> dict[str, Any]:
    """Carrega amigas, convites e ids recebidos do disco (uma vez por entry)."""
    store = Store(hass, 1, _ARQUIVO_STORE)
    try:
        salvo = await store.async_load() or {}
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: não consegui carregar as amigas", exc_info=True)
        salvo = {}
    amigas: list[dict[str, Any]] = []
    convites: dict[str, str] = {}
    recebidas: list[str] = []
    pedidos: list[dict[str, Any]] = []
    vistos: list[str] = []
    if isinstance(salvo, dict):
        for a in salvo.get("amigas") or []:
            if isinstance(a, dict) and a.get("id") and a.get("nome") and a.get("url") and a.get("token"):
                amigas.append(
                    {
                        "id": str(a["id"]),
                        "nome": str(a["nome"]),
                        "url": str(a["url"]),
                        "token": str(a["token"]),
                        "adicionada": str(a.get("adicionada") or ""),
                    }
                )
        bruto = salvo.get("convites") or {}
        if isinstance(bruto, dict):
            convites = {str(k): str(v) for k, v in bruto.items() if k and v}
        recebidas = [str(x) for x in (salvo.get("recebidas") or []) if x][-_MAX_RECEBIDAS:]
        for p in salvo.get("pedidos") or []:
            if isinstance(p, dict) and p.get("id") and p.get("nome") and p.get("url") and p.get("token"):
                pedidos.append(
                    {
                        "id": str(p["id"]),
                        "nome": str(p["nome"]),
                        "pessoa": str(p.get("pessoa") or "Amiga"),
                        "url": str(p["url"]),
                        "token": str(p["token"]),
                        "url_retorno": str(p.get("url_retorno") or ""),
                        "quando": str(p.get("quando") or ""),
                    }
                )
        vistos = [str(x) for x in (salvo.get("pedidos_vistos") or []) if x][-_MAX_VISTOS:]
    instancia = str(salvo.get("instancia") or "") if isinstance(salvo, dict) else ""
    nova_instancia = not instancia
    if nova_instancia:
        instancia = uuid.uuid4().hex[:16]
    estado = {
        "instancia": instancia,
        "amigas": amigas[:_MAX_AMIGAS],
        "convites": convites,
        "recebidas": recebidas,
        "pedidos": pedidos[:_MAX_PEDIDOS],
        "pedidos_vistos": vistos,
        "tailscale_token": str(salvo.get("tailscale_token") or "") if isinstance(salvo, dict) else "",
        "tailscale_portas": str(salvo.get("tailscale_portas") or "") if isinstance(salvo, dict) else "",
        "localapi_url": str(salvo.get("localapi_url") or "") if isinstance(salvo, dict) else "",
        "amigas_store": store,
    }
    if nova_instancia:
        await _salvar(hass, estado)
    return estado


async def _salvar(hass: HomeAssistant, dados: dict[str, Any]) -> None:
    store = dados.get("amigas_store")
    if store is None:
        return
    try:
        await store.async_save(_dados_salvar(dados))
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: não consegui salvar as amigas", exc_info=True)


def _amiga_existente(
    amigas: list[dict[str, Any]], token: str, url: str = ""
) -> dict[str, Any] | None:
    por_token = next((a for a in amigas if a.get("token") == token), None)
    if por_token is not None:
        return por_token
    if url:
        return next((a for a in amigas if a.get("url") == url), None)
    return None


def _achar_amiga(dados: dict[str, Any], alvo: str) -> dict[str, Any] | None:
    alvo = (alvo or "").strip()
    if not alvo:
        return None
    for amiga in dados.get("amigas") or []:
        if amiga.get("id") == alvo:
            return amiga
    for amiga in dados.get("amigas") or []:
        if str(amiga.get("nome") or "").casefold() == alvo.casefold():
            return amiga
    return None


# ---------------------------------------------------------------- webhook


def _entry_por_token(hass: HomeAssistant, token: str) -> tuple[dict[str, Any], str] | tuple[None, None]:
    for dados in _entries(hass):
        for slug, tok in (dados.get("convites") or {}).items():
            if tok and tok == token:
                return dados, slug
    return None, None


def _registrar_um(hass: HomeAssistant, token: str) -> None:
    wid = webhook_id(token)
    try:
        webhook.async_unregister(hass, wid)
    except Exception:  # noqa: BLE001
        pass
    webhook.async_register(hass, DOMAIN, "Quests amiga", wid, _ao_receber)


def _registrar_webhook_pedido(hass: HomeAssistant) -> None:
    try:
        webhook.async_unregister(hass, WEBHOOK_PEDIDO)
    except Exception:  # noqa: BLE001
        pass
    webhook.async_register(hass, DOMAIN, "Quests pedido de amiga", WEBHOOK_PEDIDO, _ao_receber_pedido)


def registrar_webhooks(hass: HomeAssistant) -> None:
    _registrar_webhook_pedido(hass)
    for dados in _entries(hass):
        for token in (dados.get("convites") or {}).values():
            if token:
                _registrar_um(hass, token)


def desregistrar_webhooks(hass: HomeAssistant) -> None:
    try:
        webhook.async_unregister(hass, WEBHOOK_PEDIDO)
    except Exception:  # noqa: BLE001
        pass
    for dados in _entries(hass):
        for token in (dados.get("convites") or {}).values():
            if not token:
                continue
            try:
                webhook.async_unregister(hass, webhook_id(token))
            except Exception:  # noqa: BLE001
                _LOGGER.debug("quests: não consegui remover o webhook do convite", exc_info=True)


def _int_faixa(valor: Any, minimo: int, maximo: int) -> int:
    try:
        numero = int(valor or 0)
    except (TypeError, ValueError):
        numero = 0
    return max(minimo, min(numero, maximo))


def _limpar_curto(valor: Any, limite: int, padrao: str) -> str:
    texto = " ".join(str(valor or "").replace("|", "/").split())[:limite].strip()
    return texto or padrao


async def _ao_receber(hass: HomeAssistant, wid: str, request: web.Request) -> web.Response:
    """Recebe a quest enviada pela instância de uma amiga (webhook autenticado)."""
    token = token_do_webhook(str(wid or ""))
    if not token:
        return web.json_response({"ok": False, "erro": "convite inválido"}, status=404)
    dados, slug = _entry_por_token(hass, token)
    if dados is None or not slug:
        return web.json_response({"ok": False, "erro": "convite inválido"}, status=404)

    try:
        corpo = await request.read()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "erro": "requisição inválida"}, status=400)
    if len(corpo) > _MAX_CORPO:
        return web.json_response({"ok": False, "erro": "mensagem grande demais"}, status=413)

    quando = request.headers.get(CABECALHO_QUANDO, "")
    assinatura = request.headers.get(CABECALHO_ASSINATURA, "")
    if not verificar(token, quando, corpo, assinatura):
        return web.json_response({"ok": False, "erro": "assinatura inválida"}, status=401)

    try:
        payload = json.loads(corpo.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "erro": "json inválido"}, status=400)
    if not isinstance(payload, dict) or payload.get("v") != 1:
        return web.json_response({"ok": False, "erro": "versão não suportada"}, status=400)

    tipo = str(payload.get("tipo") or "quest")
    if tipo == "aceite":
        return await _processar_aceite(hass, dados, slug, payload)
    if tipo != "quest":
        return web.json_response({"ok": False, "erro": "tipo desconhecido"}, status=400)

    texto = str(payload.get("texto") or "").strip()[:MAX_TEXTO]
    if not texto:
        return web.json_response({"ok": False, "erro": "quest vazia"}, status=400)

    pedido_id = str(payload.get("id") or "")[:64]
    recebidas: list[str] = dados.setdefault("recebidas", [])
    if pedido_id and pedido_id in recebidas:
        return web.json_response({"ok": True, "duplicada": True})

    if slug not in dados.get("pessoas", {}):
        return web.json_response({"ok": False, "erro": "pessoa não participa mais"}, status=409)

    remetente = _limpar_remetente(payload.get("remetente"))
    moedas = _int_faixa(payload.get("moedas"), 0, MAX_MOEDAS)
    mimo = _limpar_mimo(payload.get("mimo") or "")
    repetir = _limpar_repetir(payload.get("repetir"))
    prazo = str(payload.get("prazo") or "").strip()
    if not _DATA_RE.match(prazo):
        prazo = ""

    descricao = _montar_desc(f"{remetente} (amiga)", moedas, mimo, repetir, True, remota=True)
    lista = _lista_quests(dados, slug)
    try:
        await _add_item(hass, lista, texto, descricao, prazo or None)
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("quests: não consegui criar a quest recebida da amiga", exc_info=True)
        return web.json_response(
            {"ok": False, "erro": f"não consegui criar a quest: {err}"}, status=500
        )

    uid = None
    itens = await _todo_items(hass, lista, ["needs_action"])
    for item in reversed(itens):
        if item.get("summary") == texto and (item.get("description") or "") == descricao:
            uid = item.get("uid")
            break

    msg = texto
    if prazo:
        msg += f" (até {_data_br(prazo)})"
    rec = _recompensa_txt(moedas, mimo, _moeda(dados))
    if rec:
        msg += f" - recompensa: {rec}"
    if repetir:
        msg += f" - {_REPETIR_TXT.get(repetir, repetir)}"
    data_notif: dict[str, Any] = {"clickAction": "/quests/quests"}
    if uid:
        data_notif["actions"] = [
            {"action": f"quest_concluir__{slug}__{uid}", "title": "Concluir"}
        ]
    await _notificar(hass, _notify(dados, slug), f"{remetente} — Nova quest", msg, data_notif)

    if pedido_id:
        recebidas.append(pedido_id)
        del recebidas[:-_MAX_RECEBIDAS]
    await _salvar(hass, dados)
    return web.json_response({"ok": True, "id": pedido_id})


async def _processar_aceite(
    hass: HomeAssistant, dados: dict[str, Any], slug: str, payload: dict[str, Any]
) -> web.Response:
    """Mensagem assinada da amiga aceitando o pedido: cadastra a amiga no remetente."""
    pedido_id = str(payload.get("id") or "")[:64]
    recebidas: list[str] = dados.setdefault("recebidas", [])
    if pedido_id and pedido_id in recebidas:
        return web.json_response({"ok": True, "duplicada": True})
    try:
        url = validar_url(payload.get("url"))
    except ValueError:
        return web.json_response({"ok": False, "erro": "endereço inválido"}, status=400)
    outro_token = str(payload.get("token") or "")
    if not token_valido(outro_token):
        return web.json_response({"ok": False, "erro": "convite inválido"}, status=400)
    if slug not in dados.get("pessoas", {}):
        return web.json_response({"ok": False, "erro": "pessoa não participa mais"}, status=409)
    nome = limpar_nome(payload.get("nome"))
    pessoa = _limpar_curto(payload.get("pessoa"), 40, "Amiga")
    amigas = dados.setdefault("amigas", [])
    existente = _amiga_existente(amigas, outro_token, url)
    if existente is not None:
        existente["nome"] = nome
        existente["url"] = url
        existente["token"] = outro_token
        amiga = existente
    else:
        if len(amigas) >= _MAX_AMIGAS:
            return web.json_response({"ok": False, "erro": "limite de amigas atingido"}, status=409)
        amiga = {
            "id": uuid.uuid4().hex[:8],
            "nome": nome,
            "url": url,
            "token": outro_token,
            "adicionada": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        amigas.append(amiga)
    if pedido_id:
        recebidas.append(pedido_id)
        del recebidas[:-_MAX_RECEBIDAS]
    await _salvar(hass, dados)
    await _notificar(
        hass,
        _notify(dados, slug),
        "Amizade aceita — Quests",
        f"{pessoa} ({nome}) aceitou seu pedido de amizade. Agora dá para mandar quests pelo painel Quests.",
        {"clickAction": "/quests/quests"},
    )
    return web.json_response({"ok": True, "amiga": {"id": amiga["id"], "nome": amiga["nome"]}})


async def _ao_receber_pedido(hass: HomeAssistant, wid: str, request: web.Request) -> web.Response:
    """Pedido de amizade vindo de outra instância na tailnet (sem convite prévio)."""
    try:
        corpo = await request.read()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "erro": "requisição inválida"}, status=400)
    if len(corpo) > _MAX_CORPO:
        return web.json_response({"ok": False, "erro": "mensagem grande demais"}, status=413)
    try:
        payload = json.loads(corpo.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "erro": "json inválido"}, status=400)
    if not isinstance(payload, dict) or payload.get("v") != 1:
        return web.json_response({"ok": False, "erro": "versão não suportada"}, status=400)
    if str(payload.get("tipo") or "pedido") == "info":
        dados_info = next(iter(_entries(hass)), None)
        if dados_info is None:
            return web.json_response({"ok": False, "erro": "Quests não está pronto"}, status=503)
        return web.json_response(
            {
                "ok": True,
                "app": "quests",
                "v": 1,
                "nome": str(dados_info.get("casa") or "Casa"),
                "instancia": str(dados_info.get("instancia") or ""),
            }
        )
    if str(payload.get("tipo") or "pedido") != "pedido":
        return web.json_response({"ok": False, "erro": "tipo desconhecido"}, status=400)
    try:
        ts = int(payload.get("ts") or 0)
    except (TypeError, ValueError):
        ts = 0
    if abs(int(time.time()) - ts) > VALIDADE_SEGUNDOS:
        return web.json_response({"ok": False, "erro": "pedido expirado"}, status=400)
    pedido_id = str(payload.get("id") or "")[:64]
    if not pedido_id:
        return web.json_response({"ok": False, "erro": "pedido sem id"}, status=400)
    try:
        url_amiga = validar_url(payload.get("url"))
    except ValueError:
        return web.json_response({"ok": False, "erro": "endereço inválido"}, status=400)
    token_amiga = str(payload.get("token") or "")
    if not token_valido(token_amiga):
        return web.json_response({"ok": False, "erro": "convite inválido"}, status=400)
    nome = limpar_nome(payload.get("nome"))
    pessoa = _limpar_curto(payload.get("pessoa"), 40, "Amiga")

    host = str(getattr(request, "host", "") or request.headers.get("Host") or "")
    proto = str(
        request.headers.get("X-Forwarded-Proto") or getattr(request, "scheme", "http") or "http"
    ).split(",")[0].strip()
    try:
        url_retorno = validar_url(f"{proto}://{host}") if host else ""
    except ValueError:
        url_retorno = ""
    if not url_retorno:
        url_retorno = str(getattr(hass.config, "external_url", "") or "")

    dados = next(iter(_entries(hass)), None)
    if dados is None:
        return web.json_response({"ok": False, "erro": "Quests não está pronto"}, status=503)

    vistos = dados.setdefault("pedidos_vistos", [])
    if pedido_id in vistos:
        return web.json_response({"ok": True, "duplicado": True})
    amigas = dados.setdefault("amigas", [])
    if any(a.get("token") == token_amiga and a.get("url") == url_amiga for a in amigas):
        return web.json_response({"ok": True, "ja_amiga": True})
    pedidos = dados.setdefault("pedidos", [])
    existente = next(
        (p for p in pedidos if p.get("token") == token_amiga and p.get("url") == url_amiga),
        None,
    )
    if existente is not None:
        existente["nome"] = nome
        existente["pessoa"] = pessoa
        if url_retorno:
            existente["url_retorno"] = url_retorno
        await _salvar(hass, dados)
        return web.json_response({"ok": True, "id": existente["id"], "pendente": True})
    if len(pedidos) >= _MAX_PEDIDOS:
        return web.json_response({"ok": False, "erro": "muitos pedidos pendentes"}, status=429)
    pedidos.append(
        {
            "id": pedido_id,
            "nome": nome,
            "pessoa": pessoa,
            "url": url_amiga,
            "token": token_amiga,
            "url_retorno": url_retorno,
            "quando": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
    )
    await _salvar(hass, dados)
    for slug in dados.get("pessoas", {}):
        await _notificar(
            hass,
            _notify(dados, slug),
            "Pedido de amiga — Quests",
            f"{pessoa} ({nome}) quer te adicionar como amiga no Quests. Abra o painel Quests para aceitar.",
            {"clickAction": "/quests/quests"},
        )
    return web.json_response({"ok": True, "id": pedido_id})


# ---------------------------------------------------------------- serviços


async def _svc_gerar_convite(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está gerando o convite.")
    endereco = str(call.data.get("endereco") or "").strip() or str(hass.config.external_url or "")
    try:
        url = validar_url(endereco)
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    nome = str(call.data.get("nome") or "").strip() or str(
        getattr(hass.config, "location_name", "") or ""
    )
    convites = dados.setdefault("convites", {})
    token = convites.get(caller) or gerar_token()
    convites[caller] = token
    await _salvar(hass, dados)
    _registrar_um(hass, token)
    codigo = codificar_convite(limpar_nome(nome), url, token)
    return {"codigo": codigo, "url": url, "nome": limpar_nome(nome)}


async def _svc_revogar_convite(hass: HomeAssistant, call: ServiceCall) -> None:
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está revogando o convite.")
    token = (dados.setdefault("convites", {})).pop(caller, None)
    if token:
        try:
            webhook.async_unregister(hass, webhook_id(token))
        except Exception:  # noqa: BLE001
            _LOGGER.debug("quests: não consegui remover o webhook do convite", exc_info=True)
        await _salvar(hass, dados)


async def _svc_listar_amigas(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está usando o Home Assistant.")
    return {
        "amigas": [
            {"id": a["id"], "nome": a["nome"]} for a in (dados.get("amigas") or [])
        ],
        "convite_ativo": bool((dados.get("convites") or {}).get(caller)),
        "pedidos": [
            {
                "id": p["id"],
                "nome": p.get("nome") or "Casa",
                "pessoa": p.get("pessoa") or "Amiga",
            }
            for p in (dados.get("pedidos") or [])
        ],
        "tailscale_configurado": bool(dados.get("tailscale_token")),
        "tailscale_portas": dados.get("tailscale_portas") or _PORTAS_PADRAO,
    }


async def _svc_adicionar_amiga(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    if not _ctx_slug(dados, call):
        raise ServiceValidationError("Não foi possível identificar quem está adicionando a amiga.")
    try:
        conv = decodificar_convite(call.data.get("convite"))
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    amigas = dados.setdefault("amigas", [])
    existente = _amiga_existente(amigas, conv["token"], conv["url"])
    if existente is not None:
        existente["nome"] = conv["nome"]
        existente["url"] = conv["url"]
        existente["token"] = conv["token"]
        amiga = existente
    else:
        if len(amigas) >= _MAX_AMIGAS:
            raise ServiceValidationError("Limite de amigas atingido. Remova alguma antes de adicionar.")
        amiga = {
            "id": uuid.uuid4().hex[:8],
            "nome": conv["nome"],
            "url": conv["url"],
            "token": conv["token"],
            "adicionada": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        amigas.append(amiga)
    await _salvar(hass, dados)
    return {"id": amiga["id"], "nome": amiga["nome"]}


async def _svc_remover_amiga(hass: HomeAssistant, call: ServiceCall) -> None:
    dados = _entry_do_usuario(hass, call)
    if not _ctx_slug(dados, call):
        raise ServiceValidationError("Não foi possível identificar quem está removendo a amiga.")
    amigas = dados.setdefault("amigas", [])
    amiga = _achar_amiga(dados, str(call.data.get("amiga") or ""))
    if amiga is None:
        raise ServiceValidationError("Amiga não encontrada.")
    amigas.remove(amiga)
    await _salvar(hass, dados)


async def _svc_enviar_amiga(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    texto = str(call.data.get("texto") or "").strip()[:MAX_TEXTO]
    if not texto:
        raise ServiceValidationError("Escreva o que fazer antes de enviar.")
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está enviando.")
    amiga = _achar_amiga(dados, str(call.data.get("amiga") or ""))
    if amiga is None:
        raise ServiceValidationError("Escolha a amiga que vai receber.")
    moedas = _int_faixa(call.data.get("moedas"), 0, MAX_MOEDAS)
    mimo = _limpar_mimo(call.data.get("mimo") or "")
    prazo = str(call.data.get("prazo") or "").strip()
    if not _DATA_RE.match(prazo):
        prazo = ""
    repetir = _limpar_repetir(call.data.get("repetir"))
    payload = {
        "v": 1,
        "id": uuid.uuid4().hex,
        "texto": texto,
        "remetente": _nome(dados, caller),
        "origem": str(dados.get("casa") or "Casa"),
        "moedas": moedas,
        "mimo": mimo,
        "prazo": prazo,
        "repetir": repetir,
        "quando": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    corpo = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    quando, assinatura = assinar(amiga["token"], corpo)
    try:
        url = url_webhook(amiga["url"], amiga["token"])
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    sessao = async_get_clientsession(hass)
    try:
        async with sessao.post(
            url,
            data=corpo,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                CABECALHO_QUANDO: quando,
                CABECALHO_ASSINATURA: assinatura,
            },
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            corpo_resp = await resp.text()
            status = resp.status
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ServiceValidationError(
            f"Não consegui falar com o Home Assistant de {amiga['nome']}. "
            "Confira se o Tailscale está conectado e se o endereço do convite abre no navegador."
        ) from err

    resposta: Any = None
    if corpo_resp:
        try:
            resposta = json.loads(corpo_resp)
        except ValueError:
            resposta = None
    if status != 200 or not isinstance(resposta, dict) or not resposta.get("ok"):
        if status == 401:
            raise ServiceValidationError(
                f"O convite de {amiga['nome']} foi recusado (assinatura inválida). "
                "Gere um convite novo lá e adicione de novo."
            )
        raise ServiceValidationError(
            f"O Home Assistant de {amiga['nome']} respondeu {status}. "
            "Gere um convite novo lá e adicione de novo."
        )
    return {"ok": True, "id": payload["id"]}


async def _svc_pedir_amiga(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está pedindo amizade.")
    try:
        destino = normalizar_endereco(call.data.get("endereco"))
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    retorno_txt = str(call.data.get("retorno") or "").strip() or str(hass.config.external_url or "")
    try:
        retorno = validar_url(retorno_txt)
    except ValueError as err:
        raise ServiceValidationError(
            "Preencha o endereço deste Home Assistant na tailnet (ex.: http://pc-eve:8123)."
        ) from err
    convites = dados.setdefault("convites", {})
    token = convites.get(caller) or gerar_token()
    convites[caller] = token
    await _salvar(hass, dados)
    _registrar_um(hass, token)
    payload = {
        "v": 1,
        "tipo": "pedido",
        "id": uuid.uuid4().hex,
        "ts": int(time.time()),
        "nome": str(dados.get("casa") or "Casa"),
        "pessoa": _nome(dados, caller),
        "url": retorno,
        "token": token,
    }
    corpo = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sessao = async_get_clientsession(hass)
    try:
        async with sessao.post(
            url_pedido(destino),
            data=corpo,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            status = resp.status
            texto = await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ServiceValidationError(
            f"Não consegui falar com o Home Assistant em {destino}. "
            "Confira se o Tailscale está conectado e se o endereço abre no navegador."
        ) from err
    resposta: Any = None
    if texto:
        try:
            resposta = json.loads(texto)
        except ValueError:
            resposta = None
    if status == 200 and isinstance(resposta, dict) and resposta.get("ok"):
        return {"ok": True, "id": payload["id"], "nome": dados.get("casa") or "Casa"}
    erro = resposta.get("erro") if isinstance(resposta, dict) else ""
    if status == 429:
        raise ServiceValidationError(
            f"O Home Assistant em {destino} está com muitos pedidos pendentes. Tente de novo depois."
        )
    raise ServiceValidationError(
        f"O Home Assistant em {destino} respondeu {status}"
        + (f" ({erro})" if erro else "")
        + ". Confira se é o endereço certo e se lá também está na 0.4.0."
    )


async def _svc_aceitar_pedido(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está aceitando.")
    pedido_id = str(call.data.get("pedido") or "").strip()
    pedidos = dados.setdefault("pedidos", [])
    pedido = next((p for p in pedidos if p.get("id") == pedido_id), None)
    if pedido is None:
        raise ServiceValidationError("Pedido de amizade não encontrado (talvez já respondido).")
    convites = dados.setdefault("convites", {})
    token = convites.get(caller) or gerar_token()
    convites[caller] = token
    await _salvar(hass, dados)
    _registrar_um(hass, token)
    url_r = str(pedido.get("url_retorno") or "").strip() or str(hass.config.external_url or "")
    try:
        url_r = validar_url(url_r)
    except ValueError as err:
        raise ServiceValidationError(
            "Não sei o endereço deste Home Assistant para avisar a amiga. Abra o painel "
            "Quests pelo endereço da tailnet e tente aceitar de novo."
        ) from err
    payload = {
        "v": 1,
        "tipo": "aceite",
        "id": uuid.uuid4().hex,
        "nome": str(dados.get("casa") or "Casa"),
        "pessoa": _nome(dados, caller),
        "url": url_r,
        "token": token,
        "ts": int(time.time()),
    }
    corpo = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    quando, assinatura = assinar(str(pedido["token"]), corpo)
    try:
        url = url_webhook(pedido["url"], pedido["token"])
    except ValueError as err:
        raise ServiceValidationError(str(err)) from err
    sessao = async_get_clientsession(hass)
    try:
        async with sessao.post(
            url,
            data=corpo,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                CABECALHO_QUANDO: quando,
                CABECALHO_ASSINATURA: assinatura,
            },
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            status = resp.status
            texto = await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ServiceValidationError(
            f"Não consegui avisar o Home Assistant de {pedido['nome']}. "
            "Confira se o Tailscale está conectado e tente aceitar de novo."
        ) from err
    resposta: Any = None
    if texto:
        try:
            resposta = json.loads(texto)
        except ValueError:
            resposta = None
    if status != 200 or not isinstance(resposta, dict) or not resposta.get("ok"):
        raise ServiceValidationError(
            f"O Home Assistant de {pedido['nome']} não aceitou a resposta (HTTP {status}). "
            "Confira se lá também está na 0.4.0 e tente de novo."
        )
    amigas = dados.setdefault("amigas", [])
    existente = _amiga_existente(amigas, pedido["token"], pedido["url"])
    if existente is not None:
        existente["nome"] = pedido["nome"]
        existente["url"] = pedido["url"]
        existente["token"] = pedido["token"]
        amiga = existente
    else:
        if len(amigas) >= _MAX_AMIGAS:
            raise ServiceValidationError("Limite de amigas atingido. Remova alguma antes de adicionar.")
        amiga = {
            "id": uuid.uuid4().hex[:8],
            "nome": pedido["nome"],
            "url": pedido["url"],
            "token": pedido["token"],
            "adicionada": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        amigas.append(amiga)
    pedidos.remove(pedido)
    vistos = dados.setdefault("pedidos_vistos", [])
    vistos.append(pedido_id)
    del vistos[:-_MAX_VISTOS]
    await _salvar(hass, dados)
    return {"ok": True, "amiga": {"id": amiga["id"], "nome": amiga["nome"]}}


async def _svc_recusar_pedido(hass: HomeAssistant, call: ServiceCall) -> None:
    dados = _entry_do_usuario(hass, call)
    if not _ctx_slug(dados, call):
        raise ServiceValidationError("Não foi possível identificar quem está recusando.")
    pedido_id = str(call.data.get("pedido") or "").strip()
    pedidos = dados.setdefault("pedidos", [])
    pedido = next((p for p in pedidos if p.get("id") == pedido_id), None)
    if pedido is None:
        raise ServiceValidationError("Pedido de amizade não encontrado (talvez já respondido).")
    pedidos.remove(pedido)
    vistos = dados.setdefault("pedidos_vistos", [])
    vistos.append(pedido_id)
    del vistos[:-_MAX_VISTOS]
    await _salvar(hass, dados)


async def _svc_configurar_tailscale(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    if not _ctx_slug(dados, call):
        raise ServiceValidationError("Não foi possível identificar quem está configurando.")
    if call.data.get("limpar_token"):
        dados.pop("tailscale_token", None)
    token = str(call.data.get("token") or "").strip()
    if token:
        if len(token) > 200 or any(c.isspace() for c in token):
            raise ServiceValidationError("Token do Tailscale inválido.")
        dados["tailscale_token"] = token
    portas_txt = str(call.data.get("portas") or "").strip()
    if portas_txt:
        portas = _parse_portas(portas_txt)
        if not portas:
            raise ServiceValidationError(
                "Portas inválidas. Use números separados por vírgula (ex.: 8123,8085)."
            )
        dados["tailscale_portas"] = ",".join(str(p) for p in portas)
    localapi_txt = str(call.data.get("localapi") or "").strip()
    if localapi_txt:
        try:
            dados["localapi_url"] = normalizar_endereco(localapi_txt)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
    elif bool(call.data.get("limpar_localapi")):
        dados.pop("localapi_url", None)
    await _salvar(hass, dados)
    return {
        "ok": True,
        "configurado": bool(dados.get("tailscale_token")),
        "portas": dados.get("tailscale_portas") or _PORTAS_PADRAO,
        "localapi": dados.get("localapi_url") or "",
    }


async def _probar_instancia(
    sessao: Any, url: str, instancia_propria: str
) -> dict[str, str] | None:
    try:
        destino = url_pedido(url)
    except ValueError:
        return None
    try:
        async with sessao.post(
            destino,
            json={"v": 1, "tipo": "info"},
            timeout=aiohttp.ClientTimeout(total=3),
        ) as resp:
            if resp.status != 200:
                return None
            texto = await resp.text()
    except Exception:  # noqa: BLE001
        _LOGGER.debug("quests: sonda em %s falhou", url, exc_info=True)
        return None
    try:
        resposta = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(resposta, dict) or resposta.get("app") != "quests":
        return None
    if instancia_propria and str(resposta.get("instancia") or "") == instancia_propria:
        return None
    return {"nome": limpar_nome(resposta.get("nome")), "url": url}


async def _ler_status_localapi(
    sessao: Any, url: str
) -> dict[str, Any] | None:
    try:
        async with sessao.get(
            url,
            headers={"Host": _HOST_LOCALAPI},
            timeout=aiohttp.ClientTimeout(total=2),
        ) as resp:
            if resp.status != 200:
                return None
            texto = await resp.text()
    except Exception:  # noqa: BLE001
        return None
    try:
        dados = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(dados, dict) or ("Peer" not in dados and "BackendState" not in dados):
        return None
    return dados


def _peers_do_status(dados: dict[str, Any]) -> list[dict[str, Any]]:
    peers: list[dict[str, Any]] = []
    for node in (dados.get("Peer") or {}).values():
        if not isinstance(node, dict):
            continue
        if not node.get("Online", True):
            continue
        if str(node.get("OS") or "").lower() in ("android", "ios", "ipados", "visionos"):
            continue
        ips = [str(ip) for ip in (node.get("TailscaleIPs") or []) if str(ip).startswith("100.")]
        if not ips:
            continue
        peers.append({"ip": ips[0], "os": str(node.get("OS") or ""), "online": True})
    return peers


async def _peers_localapi(hass: HomeAssistant, dados: dict[str, Any]) -> list[dict[str, Any]] | None:
    """LocalAPI do tailscaled, sem token: URL configurada, portas conhecidas ou socket local."""
    sessao = async_get_clientsession(hass)
    tentativas: list[str] = []
    url_cfg = str(dados.get("localapi_url") or "").strip()
    if url_cfg:
        try:
            tentativas.append(normalizar_endereco(url_cfg) + "/localapi/v0/status")
        except ValueError:
            pass
    tentativas.extend(_URLS_LOCALAPI)
    for url in tentativas:
        status = await _ler_status_localapi(sessao, url)
        if status is not None:
            return _peers_do_status(status)
    if hasattr(aiohttp, "UnixConnector"):
        for caminho in _SOCKETS_LOCALAPI:
            try:
                existe = await hass.async_add_executor_job(os.path.exists, caminho)
            except Exception:  # noqa: BLE001
                existe = False
            if not existe:
                continue
            try:
                conn = aiohttp.UnixConnector(path=caminho)
                sessao_unix = async_create_clientsession(hass, connector=conn)
                status = await _ler_status_localapi(
                    sessao_unix, f"http://{_HOST_LOCALAPI}/localapi/v0/status"
                )
            except Exception:  # noqa: BLE001
                status = None
            if status is not None:
                return _peers_do_status(status)
    return None


async def _peers_api_tailscale(
    hass: HomeAssistant, token_ts: str
) -> tuple[list[dict[str, Any]], int]:
    sessao = async_get_clientsession(hass)
    try:
        async with sessao.get(
            _URL_TAILSCALE,
            headers={"Authorization": f"Bearer {token_ts}"},
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            status = resp.status
            texto = await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as err:
        raise ServiceValidationError(
            "Não consegui falar com a API do Tailscale. Confira a internet e o token."
        ) from err
    if status in (401, 403):
        raise ServiceValidationError(
            "A API do Tailscale recusou o token. Gere um novo em Settings → Keys."
        )
    if status != 200:
        raise ServiceValidationError(f"A API do Tailscale respondeu {status}.")
    try:
        corpo = json.loads(texto)
    except ValueError as err:
        raise ServiceValidationError("Resposta inesperada da API do Tailscale.") from err
    devices = corpo.get("devices") if isinstance(corpo, dict) else None
    if not isinstance(devices, list):
        raise ServiceValidationError("Resposta inesperada da API do Tailscale.")
    peers: list[dict[str, Any]] = []
    for dev in devices:
        if not isinstance(dev, dict):
            continue
        if dev.get("connectedToControl") is False:
            continue
        if str(dev.get("os") or "").lower() in ("android", "ios", "ipados", "visionos"):
            continue
        for ip in dev.get("addresses") or []:
            if str(ip).startswith("100."):
                peers.append({"ip": str(ip), "os": str(dev.get("os") or ""), "online": True})
                break
    return peers, len(devices)


async def _svc_buscar_amigas(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    dados = _entry_do_usuario(hass, call)
    if not _ctx_slug(dados, call):
        raise ServiceValidationError("Não foi possível identificar quem está buscando amigas.")
    portas = _parse_portas(dados.get("tailscale_portas") or _PORTAS_PADRAO) or _parse_portas(
        _PORTAS_PADRAO
    )
    origem = "localapi"
    peers = await _peers_localapi(hass, dados)
    total = len(peers) if peers is not None else 0
    if peers is None:
        token_ts = str(dados.get("tailscale_token") or "").strip()
        if not token_ts:
            raise ServiceValidationError(
                "Não consegui acessar a LocalAPI do Tailscale daqui e não há token da API "
                "configurado. Cole um token em 'Token da API do Tailscale' ou digite o "
                "endereço da amiga manualmente."
            )
        origem = "tailscale_api"
        peers, total = await _peers_api_tailscale(hass, token_ts)
    instancia = str(dados.get("instancia") or "")
    sessao = async_get_clientsession(hass)
    tarefas = []
    for peer in peers:
        for porta in portas:
            tarefas.append(_probar_instancia(sessao, f"http://{peer['ip']}:{porta}", instancia))
    if not tarefas:
        return {"encontradas": [], "dispositivos": total, "origem": origem}
    resultados = await asyncio.gather(*tarefas)
    achadas: list[dict[str, str]] = []
    vistos: set[str] = set()
    for item in resultados:
        if not item or item["url"] in vistos:
            continue
        vistos.add(item["url"])
        achadas.append(item)
    achadas.sort(key=lambda x: x["nome"].casefold())
    return {"encontradas": achadas, "dispositivos": total, "origem": origem}


def registrar_servicos(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "gerar_convite"):
        return
    hass.services.async_register(
        DOMAIN,
        "gerar_convite",
        partial(_svc_gerar_convite, hass),
        schema=vol.Schema(
            {
                vol.Optional("endereco", default=""): str,
                vol.Optional("nome", default=""): str,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "revogar_convite",
        partial(_svc_revogar_convite, hass),
        schema=vol.Schema({}),
    )
    hass.services.async_register(
        DOMAIN,
        "listar_amigas",
        partial(_svc_listar_amigas, hass),
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "adicionar_amiga",
        partial(_svc_adicionar_amiga, hass),
        schema=vol.Schema({vol.Required("convite"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "remover_amiga",
        partial(_svc_remover_amiga, hass),
        schema=vol.Schema({vol.Required("amiga"): str}),
    )
    hass.services.async_register(
        DOMAIN,
        "enviar_amiga",
        partial(_svc_enviar_amiga, hass),
        schema=vol.Schema(
            {
                vol.Required("amiga"): str,
                vol.Required("texto"): str,
                vol.Optional("moedas", default=0): vol.Coerce(int),
                vol.Optional("mimo", default=""): str,
                vol.Optional("prazo", default=""): str,
                vol.Optional("repetir", default=""): str,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "pedir_amiga",
        partial(_svc_pedir_amiga, hass),
        schema=vol.Schema(
            {
                vol.Required("endereco"): str,
                vol.Optional("retorno", default=""): str,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "aceitar_pedido",
        partial(_svc_aceitar_pedido, hass),
        schema=vol.Schema({vol.Required("pedido"): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "recusar_pedido",
        partial(_svc_recusar_pedido, hass),
        schema=vol.Schema({vol.Required("pedido"): str}),
    )
    hass.services.async_register(
        DOMAIN,
        "configurar_tailscale",
        partial(_svc_configurar_tailscale, hass),
        schema=vol.Schema(
            {
                vol.Optional("token", default=""): str,
                vol.Optional("portas", default=""): str,
                vol.Optional("limpar_token", default=False): bool,
                vol.Optional("localapi", default=""): str,
                vol.Optional("limpar_localapi", default=False): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        "buscar_amigas",
        partial(_svc_buscar_amigas, hass),
        schema=vol.Schema({vol.Optional("retorno", default=""): str}),
        supports_response=SupportsResponse.OPTIONAL,
    )
