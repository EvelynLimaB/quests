"""Integracao Quests: listas (CalDAV/local), servicos, painel e card automaticos."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml

from homeassistant.auth import EVENT_USER_ADDED, EVENT_USER_REMOVED, EVENT_USER_UPDATED
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .const import (
    ARQUIVO_DASHBOARD,
    BACKEND_CALDAV_PREFIX,
    CARD_PATH,
    CARD_RESOURCE_URL,
    CARD_URL,
    DOMAIN,
    ICONE_PAINEL,
    MARKER,
    MAX_MOEDA,
    MOEDA_PADRAO,
    TITULO_PAINEL,
    URL_PAINEL,
)
from .amigas import (
    carregar_estado,
    desregistrar_webhooks,
    registrar_servicos as registrar_servicos_amigas,
    registrar_webhooks,
)
from .listas import garantir_listas, resolver_pessoas
from .services import registrar_eventos, registrar_servicos

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config) -> bool:
    hass.data.setdefault(DOMAIN, {})
    registrar_servicos(hass)
    registrar_servicos_amigas(hass)
    registrar_eventos(hass)
    registrar_usuarios(hass)
    return True


def _assinatura_pessoas(pessoas: list[dict[str, Any]]) -> tuple:
    return tuple(
        sorted((p["user_id"], p["nome"], p.get("notify"), bool(p.get("notify_ok", True))) for p in pessoas)
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    base = hass.data.setdefault(DOMAIN, {})
    if entry.unique_id != DOMAIN:
        hass.config_entries.async_update_entry(entry, unique_id=DOMAIN)
    registrar_servicos(hass)
    registrar_servicos_amigas(hass)
    registrar_eventos(hass)
    registrar_usuarios(hass)

    config = {**entry.data, **entry.options}
    backend = config.get("backend") or "local"
    moeda = " ".join(str(config.get("moeda") or "").split())[:MAX_MOEDA].strip() or MOEDA_PADRAO
    pessoas = await resolver_pessoas(hass, config.get("notify_map") or {})
    if not pessoas:
        raise ConfigEntryNotReady("Nenhum usuario ativo no Home Assistant")
    base["_assinatura"] = _assinatura_pessoas(pessoas)

    try:
        listas = await garantir_listas(hass, pessoas, backend)
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("quests: falha ao preparar listas (%s): %s", backend, err)
        if backend.startswith(BACKEND_CALDAV_PREFIX):
            ir.async_create_issue(
                hass, DOMAIN, "listas_caldav_falharam",
                is_fixable=False, is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="listas_caldav_falharam",
            )
        raise ConfigEntryNotReady(str(err)) from err

    ir.async_delete_issue(hass, DOMAIN, "listas_caldav_falharam")

    pessoas_map: dict[str, dict[str, Any]] = {}
    for p in pessoas:
        slug = p["slug"]
        info = dict(p)
        info["quests"] = listas["pessoas"][slug]["quests"]
        info["mimos"] = listas["pessoas"][slug]["mimos"]
        pessoas_map[slug] = info

    store = Store(hass, 1, f"{DOMAIN}_historico")
    try:
        carregado = await store.async_load() or {}
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: não consegui carregar o histórico de entregas", exc_info=True)
        carregado = {}
    historico = list(carregado.get("entregas") or []) if isinstance(carregado, dict) else []

    dados: dict[str, Any] = {
        "entry_id": entry.entry_id,
        "backend": backend,
        "moeda": moeda,
        "pessoas": pessoas_map,
        "mural": listas["mural"],
        "por_nome": {p["nome"].strip().casefold(): slug for slug, p in pessoas_map.items()},
        "por_user": {p["user_id"]: slug for slug, p in pessoas_map.items()},
        "por_quests": {p["quests"]: slug for slug, p in pessoas_map.items()},
        "por_mimos": {p["mimos"]: slug for slug, p in pessoas_map.items()},
        "coins": {},
        "historico": historico,
        "historico_store": store,
        "casa": " ".join(str(getattr(hass.config, "location_name", "") or "").split())[:60]
        or "Casa",
    }
    dados.update(await carregar_estado(hass))
    dados["por_quests"][listas["mural"]] = "mural"
    base[entry.entry_id] = dados
    registrar_webhooks(hass)

    await hass.config_entries.async_forward_entry_setups(entry, ["sensor"])

    entry.async_on_unload(entry.add_update_listener(_async_opcoes_alteradas))

    await _gerar_dashboard(hass, entry, dados)
    await hass.async_add_executor_job(_copiar_card, hass)
    await _registrar_recurso_card(hass)
    _registrar_painel(hass)
    _atualizar_reparo_notify(hass, pessoas)
    return True


async def _async_opcoes_alteradas(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, ["sensor"])
    if ok:
        desregistrar_webhooks(hass)
        base = hass.data.get(DOMAIN, {})
        base.pop(entry.entry_id, None)
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    try:
        from homeassistant.components import frontend

        frontend.async_remove_panel(hass, URL_PAINEL, warn_if_unknown=False)
    except Exception:  # noqa: BLE001
        pass
    ir.async_delete_issue(hass, DOMAIN, "sem_notificacao")


def _atualizar_reparo_notify(hass: HomeAssistant, pessoas: list[dict[str, Any]]) -> None:
    faltando = [p["nome"] for p in pessoas if not p.get("notify_ok", True)]
    try:
        if faltando:
            ir.async_create_issue(
                hass,
                DOMAIN,
                "sem_notificacao",
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="sem_notificacao",
                translation_placeholders={"pessoas": ", ".join(faltando)},
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, "sem_notificacao")
    except Exception:  # noqa: BLE001
        _LOGGER.debug("quests: nao consegui atualizar o reparo de notificacao", exc_info=True)


def registrar_usuarios(hass: HomeAssistant) -> None:
    """Recarrega a entry quando usuarios ou aparelhos de notificacao mudam."""
    base = hass.data.setdefault(DOMAIN, {})
    if base.get("_user_watcher"):
        return
    base["_user_watcher"] = True

    async def _verificar(_now) -> None:
        base["_user_timer"] = None
        entradas = hass.config_entries.async_entries(DOMAIN)
        if not entradas:
            return
        cfg = {**entradas[0].data, **entradas[0].options}
        try:
            pessoas = await resolver_pessoas(hass, cfg.get("notify_map") or {})
        except Exception:  # noqa: BLE001
            _LOGGER.debug("quests: falha ao verificar usuarios", exc_info=True)
            return
        if _assinatura_pessoas(pessoas) == base.get("_assinatura"):
            return
        for entry in entradas:
            await hass.config_entries.async_reload(entry.entry_id)

    @callback
    def _agendar(_event: Event) -> None:
        cancelar = base.get("_user_timer")
        if cancelar:
            cancelar()
        base["_user_timer"] = async_call_later(hass, 2.0, _verificar)

    @callback
    def _ao_registrar_servico(event: Event) -> None:
        if event.data.get("domain") == "notify":
            _agendar(event)

    ouvintes = [
        hass.bus.async_listen(ev, _agendar)
        for ev in (EVENT_USER_ADDED, EVENT_USER_UPDATED, EVENT_USER_REMOVED)
    ]
    ouvintes.append(hass.bus.async_listen("service_registered", _ao_registrar_servico))
    ouvintes.append(hass.bus.async_listen("service_removed", _ao_registrar_servico))
    base["_user_listeners"] = ouvintes


def _texto_dashboard(dados: dict[str, Any]) -> str:
    pessoas = list(dados["pessoas"].values())
    nomes = [p["nome"] for p in pessoas]
    moeda = dados.get("moeda") or MOEDA_PADRAO
    titulo_moeda = moeda[:1].upper() + moeda[1:]
    secoes: list[dict[str, Any]] = [
        {
            "type": "grid",
            "cards": [
                {"type": "heading", "heading": "Nova quest", "heading_style": "title", "icon": "mdi:sword-cross"},
                {"type": "custom:quests-integracao-form", "tipo": "quest", "pessoas": nomes, "moeda": moeda},
            ],
        },
        {
            "type": "grid",
            "cards": [
                {"type": "heading", "heading": "Recompensa sem quest", "heading_style": "title", "icon": "mdi:gift-outline"},
                {"type": "custom:quests-integracao-form", "tipo": "bonus", "pessoas": nomes, "moeda": moeda},
            ],
        },
    ]
    for p in pessoas:
        cards: list[dict[str, Any]] = [
            {"type": "heading", "heading": p["nome"], "heading_style": "title", "icon": "mdi:account"},
            {"type": "tile", "entity": f"sensor.quests_{p['slug']}_moedas", "name": titulo_moeda, "icon": "mdi:circle-multiple"},
            {"type": "custom:quests-integracao-list", "entity": p["quests"], "pessoa": p["nome"], "title": "Quests", "moeda": moeda},
            {
                "type": "custom:quests-integracao-list",
                "entity": p["mimos"],
                "pessoa": p["nome"],
                "tipo": "mimos",
                "title": "Mimos recebidos",
                "moeda": moeda,
                "visibility": [{"condition": "user", "users": [p["user_id"]]}],
            },
        ]
        secoes.append({"type": "grid", "cards": cards})
    secoes.append(
        {
            "type": "grid",
            "cards": [
                {"type": "heading", "heading": "Mural", "heading_style": "title", "icon": "mdi:account-group"},
                {"type": "custom:quests-integracao-list", "entity": dados["mural"], "pessoa": "Mural", "title": "Mural", "moeda": moeda},
                {
                    "type": "markdown",
                    "text_only": True,
                    "content": "Tarefas abertas para qualquer uma. Mural não tem recompensa nem notificação.",
                },
            ],
        }
    )
    secoes.append(
        {
            "type": "grid",
            "cards": [
                {"type": "heading", "heading": "Amigas", "heading_style": "title", "icon": "mdi:account-heart"},
                {
                    "type": "custom:quests-integracao-amigas",
                    "casa": dados.get("casa") or "Casa",
                    "moeda": moeda,
                },
            ],
        }
    )
    secoes.append(
        {
            "type": "grid",
            "cards": [
                {"type": "heading", "heading": "Histórico", "heading_style": "title", "icon": "mdi:history"},
                {
                    "type": "markdown",
                    "title": "Últimas entregas",
                    "content": (
                        "{% set itens = state_attr('sensor.quests_historico', 'entregas') or [] %}"
                        "{% if itens %}"
                        "{% for x in itens %}- {{ x }}\n{% endfor %}"
                        "{% else %}"
                        "Nenhuma entrega aprovada ainda."
                        "{% endif %}"
                    ),
                },
            ],
        }
    )
    doc = {
        "title": "Quests",
        "views": [
            {
                "title": "Quests",
                "path": "quests",
                "icon": ICONE_PAINEL,
                "type": "sections",
                "max_columns": 3,
                "sections": secoes,
            }
        ],
    }
    return MARKER + "\n" + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=4096)


async def _gerar_dashboard(hass: HomeAssistant, entry: ConfigEntry, dados: dict[str, Any]) -> None:
    caminho = Path(hass.config.path(ARQUIVO_DASHBOARD))
    texto = _texto_dashboard(dados)

    def _escrever() -> None:
        if caminho.exists():
            atual = caminho.read_text(encoding="utf-8")
            if not atual.startswith(MARKER):
                _LOGGER.info("quests: %s tem edicao manual; nao foi tocado", ARQUIVO_DASHBOARD)
                return
            if atual == texto:
                return
        caminho.parent.mkdir(parents=True, exist_ok=True)
        tmp = caminho.with_name(f"{caminho.name}.tmp")
        tmp.write_text(texto, encoding="utf-8")
        os.replace(tmp, caminho)

    await hass.async_add_executor_job(_escrever)


def _copiar_card(hass: HomeAssistant) -> None:
    origem = Path(__file__).parent / "quests-card.js"
    destino = Path(hass.config.path(CARD_PATH))
    try:
        conteudo = origem.read_text(encoding="utf-8")
        if destino.exists() and destino.read_text(encoding="utf-8") == conteudo:
            return
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(conteudo, encoding="utf-8")
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: nao consegui copiar o card para %s", CARD_PATH, exc_info=True)


async def _registrar_recurso_card(hass: HomeAssistant) -> None:
    try:
        from homeassistant.components.lovelace import LOVELACE_DATA

        dados_l = hass.data.get(LOVELACE_DATA)
        resources = getattr(dados_l, "resources", None)
        if resources is None or not hasattr(resources, "async_create_item"):
            _LOGGER.info("quests: recursos do Lovelace em modo YAML; adicione %s manualmente", CARD_RESOURCE_URL)
            return
        await resources.async_get_info()
        itens = resources.async_items() or []
        existente = next((i for i in itens if str(i.get("url", "")).startswith(CARD_URL)), None)
        if existente is None:
            await resources.async_create_item({"url": CARD_RESOURCE_URL, "res_type": "module"})
            _LOGGER.info("quests: recurso %s registrado", CARD_RESOURCE_URL)
        elif existente.get("url") != CARD_RESOURCE_URL and hasattr(resources, "async_update_item"):
            await resources.async_update_item(existente["id"], {"url": CARD_RESOURCE_URL})
            _LOGGER.info("quests: recurso atualizado para %s", CARD_RESOURCE_URL)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: nao consegui registrar o recurso do card", exc_info=True)


def _registrar_painel(hass: HomeAssistant) -> None:
    try:
        from homeassistant.components import frontend
        from homeassistant.components.lovelace import LOVELACE_DATA
        from homeassistant.components.lovelace.dashboard import LovelaceYAML

        dados_l = hass.data.get(LOVELACE_DATA)
        if dados_l is None:
            return
        if URL_PAINEL not in dados_l.dashboards:
            configuracao = {
                "mode": "yaml",
                "title": TITULO_PAINEL,
                "icon": ICONE_PAINEL,
                "show_in_sidebar": True,
                "require_admin": False,
                "filename": ARQUIVO_DASHBOARD,
            }
            dados_l.dashboards[URL_PAINEL] = LovelaceYAML(hass, URL_PAINEL, configuracao)
        if not frontend.async_panel_exists(hass, URL_PAINEL):
            frontend.async_register_built_in_panel(
                hass,
                "lovelace",
                frontend_url_path=URL_PAINEL,
                require_admin=False,
                show_in_sidebar=True,
                sidebar_title=TITULO_PAINEL,
                sidebar_icon=ICONE_PAINEL,
                config={"mode": "yaml"},
                update=False,
            )
        ir.async_delete_issue(hass, DOMAIN, "dashboard_nao_registrado")
        _LOGGER.info("quests: painel '%s' registrado", URL_PAINEL)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("quests: nao consegui registrar o painel automaticamente", exc_info=True)
        ir.async_create_issue(
            hass, DOMAIN, "dashboard_nao_registrado",
            is_fixable=False, is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="dashboard_nao_registrado",
            translation_placeholders={"arquivo": ARQUIVO_DASHBOARD},
        )
