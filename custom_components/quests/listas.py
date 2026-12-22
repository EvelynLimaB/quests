"""Criacao e resolucao das listas (CalDAV ou local_todo)."""
from __future__ import annotations

import asyncio
import base64
import logging
import ssl
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from .const import BACKEND_CALDAV_PREFIX, BACKEND_LOCAL, NOTIFY_AUTO, NOTIFY_OFF

_LOGGER = logging.getLogger(__name__)


def _norm(valor: str) -> str:
    return (valor or "").replace("-", "_").lower()


def _slug_unico(nome: str, usados: set[str]) -> str:
    base = slugify(nome) or "pessoa"
    slug = base
    i = 2
    while slug in usados:
        slug = f"{base}_{i}"
        i += 1
    usados.add(slug)
    return slug


def _servicos_notify(hass: HomeAssistant) -> dict[str, Any]:
    return hass.services.async_services().get("notify", {}) or {}


def _resolver_notify(
    servicos: dict[str, Any],
    uid: str,
    nome: str,
    slug: str,
    mapa: dict[str, str],
) -> tuple[str | None, bool]:
    """Devolve (servico_notify, resolvido). resolvido=False = sem aparelho escolhido."""
    escolha = (mapa or {}).get(uid)
    if escolha == NOTIFY_OFF:
        return None, True
    if escolha and escolha != NOTIFY_AUTO:
        if escolha in servicos:
            return escolha, True
        _LOGGER.warning(
            "quests: %s aponta para notify.%s, que nao existe; escolha o aparelho nas opcoes",
            nome, escolha,
        )
        return None, False
    candidatos = sorted(
        s
        for s in servicos
        if s == f"mobile_app_{slug}" or s.startswith(f"mobile_app_{slug}_")
    )
    if len(candidatos) == 1:
        return candidatos[0], True
    if len(candidatos) > 1:
        _LOGGER.warning(
            "quests: %s tem varios notify mobile_app_%s_* (%s); escolha o aparelho nas opcoes",
            nome, slug, ", ".join(candidatos),
        )
    return None, False


async def resolver_pessoas(
    hass: HomeAssistant, notify_map: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """Todos os usuarios ativos nao-sistema do HA, com nome/slug/notify."""
    usuarios = {u.id: u for u in await hass.auth.async_get_users()}
    servicos = _servicos_notify(hass)
    ativos = [
        u
        for u in usuarios.values()
        if not getattr(u, "system_generated", False) and getattr(u, "is_active", True)
    ]
    ativos.sort(key=lambda u: ((u.name or u.id).casefold(), u.id))
    pessoas: list[dict[str, Any]] = []
    usados: set[str] = set()
    for usuario in ativos:
        nome = usuario.name or usuario.id
        slug = _slug_unico(nome, usados)
        notify, notify_ok = _resolver_notify(servicos, usuario.id, nome, slug, notify_map or {})
        _LOGGER.debug("quests: pessoa %s (user %s, slug %s) notify=%s", nome, usuario.id, slug, notify)
        pessoas.append(
            {
                "user_id": usuario.id,
                "nome": nome,
                "slug": slug,
                "notify": notify,
                "notify_ok": notify_ok,
            }
        )
    return pessoas


# ---------------------------------------------------------------- local_todo

async def _local_entry(hass: HomeAssistant, key: str, title: str) -> ConfigEntry:
    for entry in hass.config_entries.async_entries("local_todo"):
        if entry.data.get("storage_key") == key:
            return entry
    flow = await hass.config_entries.flow.async_init(
        "local_todo", context={"source": SOURCE_USER}
    )
    if flow.get("type") != "form":
        raise RuntimeError(f"local_todo: fluxo inesperado ({flow.get('type')} {flow.get('reason')})")
    res = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"todo_list_name": title}
    )
    if res.get("type") != "create_entry":
        raise RuntimeError(
            f"local_todo: falha ao criar '{title}' ({res.get('reason') or res.get('errors')})"
        )
    entry = hass.config_entries.async_get_entry(res["result"].entry_id)
    if entry is None:
        raise RuntimeError(f"local_todo: entry nao encontrada para '{title}'")
    return entry


async def _todo_da_local(hass: HomeAssistant, entry: ConfigEntry, fallback: str) -> str:
    ent_reg = er.async_get(hass)
    for _ in range(40):
        for e in ent_reg.entities.values():
            if e.platform == "local_todo" and e.config_entry_id == entry.entry_id:
                return e.entity_id
        if hass.states.get(fallback):
            return fallback
        await asyncio.sleep(0.25)
    raise RuntimeError(f"local_todo: entidade todo.{fallback} nao apareceu")


async def _garantir_local(hass: HomeAssistant, pessoas: list[dict]) -> dict[str, Any]:
    mapa_p: dict[str, dict[str, str]] = {}
    for p in pessoas:
        slug, nome = p["slug"], p["nome"]
        q_entry = await _local_entry(hass, f"quests_{slug}", f"Quests - {nome}")
        m_entry = await _local_entry(hass, f"mimos_{slug}", f"Mimos - {nome}")
        q_ent = await _todo_da_local(hass, q_entry, f"quests_{slug}")
        m_ent = await _todo_da_local(hass, m_entry, f"mimos_{slug}")
        mapa_p[slug] = {"quests": q_ent, "mimos": m_ent}
    mural_entry = await _local_entry(hass, "mural", "Mural")
    mural_ent = await _todo_da_local(hass, mural_entry, "mural")
    return {"pessoas": mapa_p, "mural": mural_ent}


# ---------------------------------------------------------------- caldav

def _ctx(verify_ssl: bool) -> ssl.SSLContext | None:
    if verify_ssl:
        return None
    return ssl._create_unverified_context()


def _http(
    url: str,
    method: str,
    auth: str,
    verify_ssl: bool,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    h = {"Authorization": "Basic " + auth}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    ctx = _ctx(verify_ssl)
    try:
        with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _href_da_propriedade(xml: bytes, prop_local: str) -> str | None:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    for el in root.iter():
        if el.tag.split("}")[-1] == prop_local:
            for filho in el.iter():
                if filho.tag.split("}")[-1] == "href" and (filho.text or "").strip():
                    return filho.text.strip()
    return None


def _descobrir_home(base: str, username: str, auth: str, verify_ssl: bool) -> str:
    base = base.rstrip("/") + "/"
    corpo = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<D:propfind xmlns:D="DAV:"><D:prop><D:current-user-principal/></D:prop></D:propfind>'
    ).encode()
    try:
        status, data = _http(
            base, "PROPFIND", auth, verify_ssl, corpo,
            {"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
        )
        principal = _href_da_propriedade(data, "current-user-principal") if 200 <= status < 300 else None
        if principal:
            principal_url = urllib.parse.urljoin(base, principal)
            corpo2 = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<D:propfind xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
                '<D:prop><C:calendar-home-set/></D:prop></D:propfind>'
            ).encode()
            st2, data2 = _http(
                principal_url, "PROPFIND", auth, verify_ssl, corpo2,
                {"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
            )
            home = _href_da_propriedade(data2, "calendar-home-set") if 200 <= st2 < 300 else None
            if home:
                return urllib.parse.urljoin(principal_url, home).rstrip("/") + "/"
    except Exception:  # noqa: BLE001
        _LOGGER.debug("quests: descoberta CalDAV falhou; usando caminhos candidatos", exc_info=True)
    return base + urllib.parse.quote(username) + "/"


def _mkcalendar(home: str, collection: str, displayname: str, auth: str, verify_ssl: bool) -> None:
    url = home.rstrip("/") + "/" + urllib.parse.quote(collection) + "/"
    corpo = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
        "<D:set><D:prop>"
        f"<D:displayname>{displayname.replace('&', '&amp;').replace('<', '&lt;')}</D:displayname>"
        '<C:supported-calendar-component-set><C:comp name="VTODO"/></C:supported-calendar-component-set>'
        "</D:prop></D:set></C:mkcalendar>"
    ).encode()
    status, _ = _http(
        url, "MKCALENDAR", auth, verify_ssl, corpo,
        {"Content-Type": "application/xml; charset=utf-8"},
    )
    if status not in (200, 201, 405, 409):
        raise RuntimeError(f"CalDAV MKCALENDAR {collection}: HTTP {status}")


async def _garantir_caldav(
    hass: HomeAssistant, pessoas: list[dict], caldav_entry_id: str
) -> dict[str, Any]:
    entry = hass.config_entries.async_get_entry(caldav_entry_id)
    if entry is None:
        raise RuntimeError("config entry do CalDAV nao existe mais")
    data = entry.data
    base = (data.get("url") or "").rstrip("/")
    username = data.get("username") or ""
    password = data.get("password") or ""
    verify_ssl = bool(data.get("verify_ssl", True))
    if not base or not username:
        raise RuntimeError("CalDAV sem url/usuario na config entry")
    auth = base64.b64encode(f"{username}:{password}".encode()).decode()

    colecoes: list[tuple[str, str, str, str]] = []
    for p in pessoas:
        colecoes.append((p["slug"], "quests", f"quests_{p['slug']}", f"Quests - {p['nome']}"))
        colecoes.append((p["slug"], "mimos", f"mimos_{p['slug']}", f"Mimos - {p['nome']}"))
    colecoes.append(("mural", "mural", "quests_mural", "Mural"))

    home = await hass.async_add_executor_job(_descobrir_home, base, username, auth, verify_ssl)
    for _, _, col, display in colecoes:
        await hass.async_add_executor_job(_mkcalendar, home, col, display, auth, verify_ssl)

    # Recarrega o CalDAV para descobrir as colecoes novas.
    await hass.config_entries.async_reload(caldav_entry_id)

    ent_reg = er.async_get(hass)
    prefixo = f"{caldav_entry_id}-"

    async def resolver(collection: str) -> str:
        alvo = _norm(collection)
        for _ in range(40):
            for e in ent_reg.entities.values():
                if e.platform != "caldav" or e.config_entry_id != caldav_entry_id:
                    continue
                uid = e.unique_id or ""
                suffix = uid[len(prefixo):] if uid.startswith(prefixo) else uid
                if _norm(suffix) == alvo:
                    return e.entity_id
            candidato = f"todo.{collection}"
            if hass.states.get(candidato):
                return candidato
            await asyncio.sleep(0.25)
        raise RuntimeError(f"CalDAV: entidade todo.{collection} nao apareceu apos reload")

    mapa_p: dict[str, dict[str, str]] = {}
    for p in pessoas:
        slug = p["slug"]
        mapa_p[slug] = {
            "quests": await resolver(f"quests_{slug}"),
            "mimos": await resolver(f"mimos_{slug}"),
        }
    mural = await resolver("quests_mural")
    return {"pessoas": mapa_p, "mural": mural}


async def garantir_listas(
    hass: HomeAssistant, pessoas: list[dict], backend: str
) -> dict[str, Any]:
    if backend.startswith(BACKEND_CALDAV_PREFIX):
        return await _garantir_caldav(hass, pessoas, backend[len(BACKEND_CALDAV_PREFIX):])
    if backend != BACKEND_LOCAL:
        raise RuntimeError(f"backend desconhecido: {backend}")
    return await _garantir_local(hass, pessoas)
