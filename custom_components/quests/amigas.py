"""Amigas entre instâncias do Quests: convite, webhook de entrada e envio."""
from __future__ import annotations

import asyncio
import json
import logging
import re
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
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .const import DOMAIN, MAX_MOEDAS, MAX_TEXTO
from .convites import (
    CABECALHO_ASSINATURA,
    CABECALHO_QUANDO,
    assinar,
    codificar_convite,
    decodificar_convite,
    gerar_token,
    limpar_nome,
    token_do_webhook,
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
_ARQUIVO_STORE = f"{DOMAIN}_amigas"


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
    return {
        "amigas": amigas[:_MAX_AMIGAS],
        "convites": convites,
        "recebidas": recebidas,
        "amigas_store": store,
    }


async def _salvar(hass: HomeAssistant, dados: dict[str, Any]) -> None:
    store = dados.get("amigas_store")
    if store is None:
        return
    try:
        await store.async_save(
            {
                "amigas": dados.get("amigas") or [],
                "convites": dados.get("convites") or {},
                "recebidas": (dados.get("recebidas") or [])[-_MAX_RECEBIDAS:],
            }
        )
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: não consegui salvar as amigas", exc_info=True)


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


def registrar_webhooks(hass: HomeAssistant) -> None:
    for dados in _entries(hass):
        for token in (dados.get("convites") or {}).values():
            if token:
                _registrar_um(hass, token)


def desregistrar_webhooks(hass: HomeAssistant) -> None:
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
    existente = next((a for a in amigas if a.get("token") == conv["token"]), None)
    if existente is not None:
        existente["nome"] = conv["nome"]
        existente["url"] = conv["url"]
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
