"""Servicos e regras das Quests (permissoes no backend por context.user_id)."""
from __future__ import annotations

import calendar
import logging
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any

import voluptuous as vol

from homeassistant.core import Context, Event, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN, MAX_MIMO, MAX_MOEDAS, MAX_TEXTO, MOEDA_PADRAO

_LOGGER = logging.getLogger(__name__)


def _moeda(dados: dict[str, Any]) -> str:
    return dados.get("moeda") or MOEDA_PADRAO


_REPETIR_TXT = {"diaria": "todos os dias", "semanal": "toda semana", "mensal": "todo mês"}
_REPETIR_ALIAS = {
    "diaria": "diaria",
    "diária": "diaria",
    "daily": "diaria",
    "semanal": "semanal",
    "weekly": "semanal",
    "mensal": "mensal",
    "monthly": "mensal",
}


def _limpar_repetir(valor: Any) -> str:
    return _REPETIR_ALIAS.get(str(valor or "").strip().casefold(), "")


def _montar_desc(
    remetente: str, moedas: int, mimo: str, repetir: str, permitir: bool, remota: bool = False
) -> str:
    partes = [f"De: {remetente}"]
    if remota:
        partes.append("amiga: 1")
    if permitir:
        if moedas > 0:
            partes.append(f"moedas: {moedas}")
        if mimo:
            partes.append(f"mimo: {mimo}")
        if repetir:
            partes.append(f"repete: {repetir}")
    return " | ".join(partes)


def _proxima_data(atual: Any, repetir: str) -> str:
    hoje = date.today()
    base = hoje
    if atual:
        try:
            d = date.fromisoformat(str(atual)[:10])
            base = d if d > hoje else hoje
        except ValueError:
            base = hoje
    if repetir == "diaria":
        nxt = base + timedelta(days=1)
    elif repetir == "semanal":
        nxt = base + timedelta(days=7)
    elif repetir == "mensal":
        mes = base.month + 1
        ano = base.year + (1 if mes > 12 else 0)
        if mes > 12:
            mes -= 12
        nxt = base.replace(year=ano, month=mes, day=min(base.day, calendar.monthrange(ano, mes)[1]))
    else:
        return ""
    return nxt.isoformat()


async def _registrar_entrega(
    hass: HomeAssistant,
    dados: dict[str, Any],
    de: str,
    para: str,
    quest: str,
    moedas: int,
    mimo: str,
) -> None:
    lista = dados.setdefault("historico", [])
    lista.append(
        {
            "quando": datetime.now().astimezone().isoformat(timespec="seconds"),
            "de": de,
            "para": para,
            "quest": quest,
            "moedas": moedas,
            "mimo": mimo,
        }
    )
    del lista[:-100]
    sensor = dados.get("historico_sensor")
    if sensor is not None:
        try:
            sensor.async_write_ha_state()
        except Exception:  # noqa: BLE001
            pass
    store = dados.get("historico_store")
    if store is not None:
        try:
            await store.async_save({"entregas": lista})
        except Exception:  # noqa: BLE001
            _LOGGER.warning("quests: não consegui salvar o histórico de entregas", exc_info=True)


def _entries(hass: HomeAssistant) -> list[dict[str, Any]]:
    base = hass.data.get(DOMAIN, {})
    return [v for v in base.values() if isinstance(v, dict) and "pessoas" in v]


def _ctx_slug(dados: dict[str, Any], call: ServiceCall | Context) -> str | None:
    ctx = call.context if isinstance(call, ServiceCall) else call
    uid = getattr(ctx, "user_id", None)
    return dados.get("por_user", {}).get(uid) if uid else None


def _entry_do_usuario(hass: HomeAssistant, call: ServiceCall) -> dict[str, Any]:
    for dados in _entries(hass):
        if _ctx_slug(dados, call):
            return dados
    raise ServiceValidationError("Não foi possível identificar quem está usando o Home Assistant.")


def _entry_da_lista(hass: HomeAssistant, lista: str) -> dict[str, Any]:
    for dados in _entries(hass):
        if lista in dados.get("por_quests", {}) or lista in dados.get("por_mimos", {}) or lista == dados.get("mural"):
            return dados
    raise ServiceValidationError(f"Lista '{lista}' não pertence ao Quests.")


def _lista_quests(dados: dict[str, Any], slug: str) -> str:
    if slug == "mural":
        return dados["mural"]
    return dados["pessoas"][slug]["quests"]


def _nome(dados: dict[str, Any], slug: str) -> str:
    if slug == "mural":
        return "Mural"
    return dados["pessoas"][slug]["nome"]


def _notify(dados: dict[str, Any], slug: str) -> str | None:
    if slug == "mural":
        return None
    return dados["pessoas"].get(slug, {}).get("notify")


def _resolver_alvo(dados: dict[str, Any], para: str) -> str | None:
    alvo = (para or "").strip()
    if not alvo:
        return None
    if alvo.casefold() == "mural":
        return "mural"
    if alvo in dados["pessoas"]:
        return alvo
    return dados["por_nome"].get(alvo.casefold())


def _limpar_mimo(valor: Any) -> str:
    return str(valor or "").strip().replace("|", "/")[:MAX_MIMO]


def _data_br(valor: str | None) -> str:
    if not valor:
        return ""
    p = str(valor)[:10].split("-")
    if len(p) == 3 and len(p[0]) == 4:
        return f"{p[2]}/{p[1]}/{p[0]}"
    return str(valor)


def _partes(desc: str) -> list[str]:
    return [p.strip() for p in (desc or "").split(" | ") if p.strip()]


def _remetente(desc: str) -> str:
    partes = _partes(desc)
    head = partes[0] if partes else ""
    return head[4:].strip() if head.startswith("De:") else head


def _meta(desc: str, prefixo: str) -> str:
    for p in _partes(desc):
        if p.startswith(prefixo):
            return p[len(prefixo):].strip()
    return ""


def _eh_remota(desc: str) -> bool:
    """Quest recebida de outra instância (convite de amiga): sem remetente local."""
    return _meta(desc, "amiga: ") == "1"


def _limpar_remetente(valor: Any) -> str:
    nome = " ".join(str(valor or "").replace("|", "/").split())[:40].strip()
    return nome or "Amiga"


def _moedas_desc(desc: str) -> int:
    try:
        return max(0, int(_meta(desc, "moedas: ") or 0))
    except ValueError:
        return 0


def _recompensa_txt(moedas: int, mimo: str, nome_moeda: str = MOEDA_PADRAO) -> str:
    itens = []
    if moedas > 0:
        itens.append(f"{moedas} {nome_moeda}")
    if mimo:
        itens.append(f"mimo: {mimo}")
    return " + ".join(itens)


async def _todo_items(hass: HomeAssistant, entity_id: str, status: list[str] | None = None) -> list[dict]:
    data: dict[str, Any] = {"entity_id": entity_id}
    if status:
        data["status"] = status
    try:
        res = await hass.services.async_call(
            "todo", "get_items", data, blocking=True, return_response=True
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("quests: get_items %s falhou: %s", entity_id, err)
        return []
    if not isinstance(res, dict):
        return []
    return list(((res.get(entity_id) or {}).get("items") or []))


async def _add_item(hass: HomeAssistant, entity_id: str, item: str, description: str, due: str | None = None) -> None:
    data: dict[str, Any] = {"entity_id": entity_id, "item": item, "description": description}
    if due:
        data["due_date"] = due
    await hass.services.async_call("todo", "add_item", data, blocking=True)


async def _update_item(hass: HomeAssistant, entity_id: str, uid: str, **campos: Any) -> None:
    data: dict[str, Any] = {"entity_id": entity_id, "item": uid}
    data.update(campos)
    await hass.services.async_call("todo", "update_item", data, blocking=True)


async def _remove_item(hass: HomeAssistant, entity_id: str, uid: str) -> None:
    await hass.services.async_call(
        "todo", "remove_item", {"entity_id": entity_id, "item": uid}, blocking=True
    )


async def _notificar(hass: HomeAssistant, servico: str | None, titulo: str, mensagem: str, data: dict | None = None) -> None:
    if not servico:
        return
    payload: dict[str, Any] = {"title": titulo, "message": mensagem}
    if data:
        payload["data"] = data
    try:
        await hass.services.async_call("notify", servico, payload, blocking=False)
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("quests: notify.%s falhou: %s", servico, err)


def _coins(hass: HomeAssistant, dados: dict[str, Any], slug: str) -> int:
    ent = dados.get("coins", {}).get(slug)
    if ent is None:
        return 0
    try:
        return int(float(ent.native_value or 0))
    except (TypeError, ValueError):
        return 0


def _set_coins(hass: HomeAssistant, dados: dict[str, Any], slug: str, valor: int) -> None:
    ent = dados.get("coins", {}).get(slug)
    if ent is not None:
        ent.set_coins(max(0, int(valor)))


def _achar_item(itens: list[dict], uid: str) -> dict | None:
    return next((i for i in itens if i.get("uid") == uid), None)


async def _talvez_pedir_aprovacao(hass: HomeAssistant, dados: dict[str, Any], owner: str, uid: str) -> None:
    if owner == "mural":
        return
    lista = _lista_quests(dados, owner)
    item = _achar_item(await _todo_items(hass, lista, ["completed"]), uid)
    if item is None:
        return
    desc = item.get("description") or ""
    remota = _eh_remota(desc)
    sender_slug = None if remota else dados["por_nome"].get(_remetente(desc).casefold())
    if not remota and (not sender_slug or sender_slug == owner):
        return
    moedas = _moedas_desc(desc)
    mimo = _meta(desc, "mimo: ")
    repete = _meta(desc, "repete: ")
    if moedas <= 0 and not mimo and not repete:
        return
    rec = _recompensa_txt(moedas, mimo, _moeda(dados))
    owner_nome = _nome(dados, owner)
    texto = f'{owner_nome} concluiu "{item.get("summary")}".'
    if rec:
        texto += f" Recompensa: {rec}."
    if repete:
        texto += f" Repete: {_REPETIR_TXT.get(repete, repete)}."
    mensagem = f"{texto} Aprovar?"
    if remota:
        # Sem remetente local: a própria dona aprova ou recusa a entrega.
        await _notificar(
            hass,
            _notify(dados, owner),
            "Quest de amiga concluída",
            mensagem,
            {
                "clickAction": "/quests/quests",
                "actions": [
                    {"action": f"quest_aprovar__{owner}__{uid}", "title": "Aprovar entrega"},
                    {"action": f"quest_recusar__{owner}__{uid}", "title": "Recusar"},
                ],
            },
        )
        return
    await _notificar(
        hass,
        _notify(dados, sender_slug),
        f"{owner_nome} concluiu uma quest",
        mensagem,
        {
            "clickAction": "/quests/quests",
            "actions": [
                {"action": f"quest_aprovar__{owner}__{uid}", "title": "Aprovar entrega"},
                {"action": f"quest_recusar__{owner}__{uid}", "title": "Recusar"},
            ],
        },
    )


async def _aprovar_item(hass: HomeAssistant, dados: dict[str, Any], owner: str, uid: str, caller: str | None) -> bool:
    if owner == "mural" or owner not in dados["pessoas"]:
        return False
    lista = _lista_quests(dados, owner)
    item = _achar_item(await _todo_items(hass, lista, ["completed"]), uid)
    if item is None:
        return False
    desc = item.get("description") or ""
    sender_nome = _remetente(desc)
    remota = _eh_remota(desc)
    if remota:
        if caller is not None and caller != owner:
            raise ServiceValidationError("Só a dona da lista pode aprovar ou recusar esta quest.")
    else:
        sender_slug = dados["por_nome"].get(sender_nome.casefold())
        if not sender_slug or sender_slug == owner:
            return False
        if caller is not None and caller != sender_slug:
            raise ServiceValidationError("Só quem enviou pode aprovar ou recusar.")
    moedas = _moedas_desc(desc)
    mimo = _meta(desc, "mimo: ")
    repete = _meta(desc, "repete: ")
    moeda = _moeda(dados)
    summary = item.get("summary") or ""
    if moedas > 0:
        _set_coins(hass, dados, owner, _coins(hass, dados, owner) + moedas)
    mimo_uid = None
    if mimo:
        mimos_ent = dados["pessoas"][owner].get("mimos")
        if mimos_ent:
            desc_mimo = f"De {sender_nome} · quest: {summary}"
            await _add_item(hass, mimos_ent, mimo, desc_mimo)
            itens_mimos = await _todo_items(hass, mimos_ent, ["needs_action"])
            for it in reversed(itens_mimos):
                if it.get("summary") == mimo and (it.get("description") or "") == desc_mimo:
                    mimo_uid = it.get("uid")
                    break
    owner_nome = _nome(dados, owner)
    if remota:
        recado = f'Entrega de "{summary}" aprovada.'
    else:
        recado = f'{sender_nome} aprovou a entrega de "{summary}".'
    if moedas > 0:
        recado += f" +{moedas} {moeda}."
    if mimo:
        recado += f" Mimo: {mimo}."
    proxima = _proxima_data(item.get("due"), repete) if repete else ""
    if proxima:
        recado += f" Próxima: {_data_br(proxima)}."
    data_notif = None
    if mimo_uid:
        data_notif = {
            "clickAction": "/quests/quests",
            "actions": [
                {"action": f"quest_resgatar_mimo__{owner}__{mimo_uid}", "title": "Resgatar mimo"}
            ],
        }
    await _registrar_entrega(hass, dados, sender_nome, owner_nome, summary, moedas, mimo)
    await _notificar(hass, _notify(dados, owner), "Entrega aprovada", recado, data_notif)
    await _remove_item(hass, lista, uid)
    if proxima:
        await _add_item(hass, lista, summary, desc, proxima)
    return True


async def _recusar_item(hass: HomeAssistant, dados: dict[str, Any], owner: str, uid: str, caller: str | None) -> bool:
    if owner == "mural" or owner not in dados["pessoas"]:
        return False
    lista = _lista_quests(dados, owner)
    item = _achar_item(await _todo_items(hass, lista, ["completed"]), uid)
    if item is None:
        return False
    desc = item.get("description") or ""
    sender_nome = _remetente(desc)
    if _eh_remota(desc):
        if caller is not None and caller != owner:
            raise ServiceValidationError("Só a dona da lista pode aprovar ou recusar esta quest.")
    else:
        sender_slug = dados["por_nome"].get(sender_nome.casefold())
        if not sender_slug or sender_slug == owner:
            return False
        if caller is not None and caller != sender_slug:
            raise ServiceValidationError("Só quem enviou pode aprovar ou recusar.")
    await _update_item(hass, lista, uid, status="needs_action")
    await _notificar(
        hass,
        _notify(dados, owner),
        "Entrega recusada",
        f'{sender_nome} recusou a entrega de "{item.get("summary")}". A quest voltou para sua lista.',
    )
    return True


# ---------------------------------------------------------------- servicos

async def _svc_enviar(hass: HomeAssistant, call: ServiceCall) -> None:
    texto = str(call.data.get("texto") or "").strip()[:MAX_TEXTO]
    if not texto:
        raise ServiceValidationError("Escreva o que fazer antes de enviar.")
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está enviando.")
    alvo = _resolver_alvo(dados, str(call.data.get("para") or ""))
    if not alvo:
        raise ServiceValidationError("Escolha quem recebe.")
    moedas = max(0, min(int(call.data.get("moedas") or 0), MAX_MOEDAS))
    mimo = _limpar_mimo(call.data.get("mimo") or "")
    prazo = str(call.data.get("prazo") or "").strip() or None
    repetir = _limpar_repetir(call.data.get("repetir"))
    recompensa_ok = alvo != "mural" and alvo != caller
    if not recompensa_ok:
        moedas, mimo, repetir = 0, "", ""
    descricao = _montar_desc(_nome(dados, caller), moedas, mimo, repetir, recompensa_ok)
    lista = _lista_quests(dados, alvo)
    await _add_item(hass, lista, texto, descricao, prazo)
    if alvo == "mural":
        return
    itens = await _todo_items(hass, lista, ["needs_action"])
    uid = None
    for it in reversed(itens):
        if it.get("summary") == texto and (it.get("description") or "") == descricao:
            uid = it.get("uid")
            break
    rec = _recompensa_txt(moedas, mimo, _moeda(dados))
    msg = texto
    if prazo:
        msg += f" (até {_data_br(prazo)})"
    if rec:
        msg += f" - recompensa: {rec}"
    if repetir:
        msg += f" - {_REPETIR_TXT.get(repetir, repetir)}"
    data: dict[str, Any] = {"clickAction": "/quests/quests"}
    if uid:
        data["actions"] = [{"action": f"quest_concluir__{alvo}__{uid}", "title": "Concluir"}]
    await _notificar(hass, _notify(dados, alvo), f"{_nome(dados, caller)} — Nova quest", msg, data)


async def _svc_concluir(hass: HomeAssistant, call: ServiceCall) -> None:
    lista = str(call.data.get("lista") or "")
    uid = str(call.data.get("uid") or "")
    dados = _entry_da_lista(hass, lista)
    owner = dados.get("por_quests", {}).get(lista)
    caller = _ctx_slug(dados, call)
    if not owner or not uid:
        raise ServiceValidationError("Quest inválida.")
    if not caller or (owner != "mural" and owner != caller):
        raise ServiceValidationError("Você não pode concluir esta quest.")
    await _update_item(hass, lista, uid, status="completed")
    await _talvez_pedir_aprovacao(hass, dados, owner, uid)


async def _svc_editar(hass: HomeAssistant, call: ServiceCall) -> None:
    lista = str(call.data.get("lista") or "")
    uid = str(call.data.get("uid") or "")
    texto = str(call.data.get("texto") or "").strip()[:MAX_TEXTO]
    prazo = str(call.data.get("prazo") or "").strip() or None
    dados = _entry_da_lista(hass, lista)
    caller = _ctx_slug(dados, call)
    if not texto or not uid:
        raise ServiceValidationError("Escreva o que fazer antes de salvar.")
    item = _achar_item(await _todo_items(hass, lista, ["needs_action", "completed"]), uid)
    desc = (item or {}).get("description") or ""
    owner = dados.get("por_quests", {}).get(lista)
    remota = _eh_remota(desc)
    if remota:
        permitido = bool(caller and caller == owner)
    else:
        permitido = bool(
            caller and dados["por_nome"].get(_remetente(desc).casefold()) == caller
        )
    if item is None or not permitido:
        raise ServiceValidationError("Só quem enviou pode editar esta quest.")
    sender_nome = _remetente(desc)
    permitir = remota or owner not in (None, "mural", caller)
    moedas = _moedas_desc(desc)
    mimo = _meta(desc, "mimo: ")
    repetir = _meta(desc, "repete: ")
    if "moedas" in call.data and call.data.get("moedas") is not None:
        moedas = max(0, min(int(call.data.get("moedas") or 0), MAX_MOEDAS))
    if "mimo" in call.data:
        mimo = _limpar_mimo(call.data.get("mimo") or "")
    if "repetir" in call.data:
        repetir = _limpar_repetir(call.data.get("repetir"))
    nova_desc = _montar_desc(sender_nome, moedas, mimo, repetir, permitir, remota)
    if prazo:
        await _update_item(hass, lista, uid, rename=texto, due_date=prazo, description=nova_desc)
    else:
        await _update_item(hass, lista, uid, rename=texto, due_date=None, description=nova_desc)


async def _svc_apagar(hass: HomeAssistant, call: ServiceCall) -> None:
    lista = str(call.data.get("lista") or "")
    uid = str(call.data.get("uid") or "")
    dados = _entry_da_lista(hass, lista)
    caller = _ctx_slug(dados, call)
    item = _achar_item(await _todo_items(hass, lista, ["needs_action", "completed"]), uid)
    if item is None or not caller:
        raise ServiceValidationError("Só quem enviou pode apagar esta quest.")
    desc = item.get("description") or ""
    if _eh_remota(desc):
        permitido = caller == dados.get("por_quests", {}).get(lista)
    else:
        permitido = dados["por_nome"].get(_remetente(desc).casefold()) == caller
    if not permitido:
        raise ServiceValidationError("Só quem enviou pode apagar esta quest.")
    await _remove_item(hass, lista, uid)


async def _svc_aprovar(hass: HomeAssistant, call: ServiceCall) -> None:
    lista = str(call.data.get("lista") or "")
    uid = str(call.data.get("uid") or "")
    dados = _entry_da_lista(hass, lista)
    owner = dados.get("por_quests", {}).get(lista)
    caller = _ctx_slug(dados, call)
    if not owner or not uid:
        raise ServiceValidationError("Quest inválida.")
    await _aprovar_item(hass, dados, owner, uid, caller)


async def _svc_recusar(hass: HomeAssistant, call: ServiceCall) -> None:
    lista = str(call.data.get("lista") or "")
    uid = str(call.data.get("uid") or "")
    dados = _entry_da_lista(hass, lista)
    owner = dados.get("por_quests", {}).get(lista)
    caller = _ctx_slug(dados, call)
    if not owner or not uid:
        raise ServiceValidationError("Quest inválida.")
    await _recusar_item(hass, dados, owner, uid, caller)


async def _svc_resgatar_mimo(hass: HomeAssistant, call: ServiceCall) -> None:
    lista = str(call.data.get("lista") or "")
    uid = str(call.data.get("uid") or "")
    dados = _entry_da_lista(hass, lista)
    owner = dados.get("por_mimos", {}).get(lista)
    caller = _ctx_slug(dados, call)
    if not owner or not uid:
        raise ServiceValidationError("Mimo inválido.")
    if not caller or caller != owner:
        raise ServiceValidationError("Só a dona pode resgatar este mimo.")
    await _update_item(hass, lista, uid, status="completed")


async def _svc_dar_bonus(hass: HomeAssistant, call: ServiceCall) -> None:
    dados = _entry_do_usuario(hass, call)
    caller = _ctx_slug(dados, call)
    if not caller:
        raise ServiceValidationError("Não foi possível identificar quem está dando a recompensa.")
    alvo = _resolver_alvo(dados, str(call.data.get("para") or ""))
    if not alvo or alvo == "mural":
        raise ServiceValidationError("Escolha para quem dar a recompensa.")
    if alvo == caller:
        raise ServiceValidationError("Você não pode dar recompensa para si mesma.")
    moedas = max(0, min(int(call.data.get("moedas") or 0), MAX_MOEDAS))
    mimo = _limpar_mimo(call.data.get("mimo") or "")
    if moedas <= 0 and not mimo:
        raise ServiceValidationError(f"Informe {_moeda(dados)} e/ou mimo.")
    if moedas > 0:
        _set_coins(hass, dados, alvo, _coins(hass, dados, alvo) + moedas)
    if mimo:
        mimos_ent = dados["pessoas"][alvo].get("mimos")
        if mimos_ent:
            await _add_item(hass, mimos_ent, mimo, f"De {_nome(dados, caller)} (bonus)")
    partes = []
    if moedas > 0:
        partes.append(f"+{moedas} {_moeda(dados)}")
    if mimo:
        partes.append(f"mimo: {mimo}")
    await _notificar(
        hass,
        _notify(dados, alvo),
        f"{_nome(dados, caller)} te deu uma recompensa",
        " e ".join(partes),
    )


# ---------------------------------------------------------------- evento notificacao

async def _ao_acao_notificacao(hass: HomeAssistant, event: Event) -> None:
    acao = str(event.data.get("action") or "")
    if not acao.startswith("quest_"):
        return
    partes = acao.split("__")
    if len(partes) != 3:
        return
    tipo, owner, uid = partes
    if tipo not in ("quest_concluir", "quest_aprovar", "quest_recusar", "quest_resgatar_mimo") or not uid:
        return
    for dados in _entries(hass):
        if owner == "mural" or owner not in dados["pessoas"]:
            continue
        if tipo == "quest_resgatar_mimo":
            mimos_lista = dados["pessoas"][owner].get("mimos")
            if not mimos_lista:
                return
            item = _achar_item(await _todo_items(hass, mimos_lista, ["needs_action"]), uid)
            if item is None:
                return
            await _update_item(hass, mimos_lista, uid, status="completed")
            return
        lista = _lista_quests(dados, owner)
        if tipo == "quest_concluir":
            item = _achar_item(await _todo_items(hass, lista, ["needs_action"]), uid)
            if item is None:
                return
            await _update_item(hass, lista, uid, status="completed")
            await _talvez_pedir_aprovacao(hass, dados, owner, uid)
            return
        if tipo == "quest_aprovar":
            await _aprovar_item(hass, dados, owner, uid, None)
            return
        if tipo == "quest_recusar":
            await _recusar_item(hass, dados, owner, uid, None)
            return


def registrar_eventos(hass: HomeAssistant) -> None:
    base = hass.data.setdefault(DOMAIN, {})
    if base.get("_listener"):
        return

    @callback
    def _agenda(ev: Event) -> None:
        hass.loop.call_soon_threadsafe(hass.async_create_task, _ao_acao_notificacao(hass, ev))

    base["_listener"] = hass.bus.async_listen("mobile_app_notification_action", _agenda)


def registrar_servicos(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "enviar"):
        return
    hass.services.async_register(
        DOMAIN,
        "enviar",
        partial(_svc_enviar, hass),
        schema=vol.Schema(
            {
                vol.Required("texto"): str,
                vol.Required("para"): str,
                vol.Optional("moedas", default=0): vol.Coerce(int),
                vol.Optional("mimo", default=""): str,
                vol.Optional("prazo", default=""): str,
                vol.Optional("repetir", default=""): str,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN, "concluir", partial(_svc_concluir, hass),
        schema=vol.Schema({vol.Required("lista"): str, vol.Required("uid"): str}),
    )
    hass.services.async_register(
        DOMAIN, "editar", partial(_svc_editar, hass),
        schema=vol.Schema(
            {
                vol.Required("lista"): str,
                vol.Required("uid"): str,
                vol.Required("texto"): str,
                vol.Optional("prazo", default=""): str,
                vol.Optional("moedas"): vol.Coerce(int),
                vol.Optional("mimo"): str,
                vol.Optional("repetir"): str,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN, "apagar", partial(_svc_apagar, hass),
        schema=vol.Schema({vol.Required("lista"): str, vol.Required("uid"): str}),
    )
    hass.services.async_register(
        DOMAIN, "aprovar", partial(_svc_aprovar, hass),
        schema=vol.Schema({vol.Required("lista"): str, vol.Required("uid"): str}),
    )
    hass.services.async_register(
        DOMAIN, "recusar", partial(_svc_recusar, hass),
        schema=vol.Schema({vol.Required("lista"): str, vol.Required("uid"): str}),
    )
    hass.services.async_register(
        DOMAIN, "resgatar_mimo", partial(_svc_resgatar_mimo, hass),
        schema=vol.Schema({vol.Required("lista"): str, vol.Required("uid"): str}),
    )
    hass.services.async_register(
        DOMAIN, "dar_bonus", partial(_svc_dar_bonus, hass),
        schema=vol.Schema(
            {
                vol.Required("para"): str,
                vol.Optional("moedas", default=0): vol.Coerce(int),
                vol.Optional("mimo", default=""): str,
            }
        ),
    )
