from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    BACKEND_CALDAV_PREFIX,
    BACKEND_LOCAL,
    DOMAIN,
    MAX_MOEDA,
    MOEDA_PADRAO,
    NOTIFY_AUTO,
    NOTIFY_OFF,
)


def _nome_moeda(valor: Any) -> str:
    """Nome das moedas (ex.: moedas, Puppy Points). Vazio = padrao."""
    nome = " ".join(str(valor or "").split())[:MAX_MOEDA].strip()
    return nome or MOEDA_PADRAO


async def _usuarios(hass: HomeAssistant) -> dict[str, str]:
    """Usuarios ativos nao-sistema do HA: id -> nome."""
    opcoes: dict[str, str] = {}
    for usuario in await hass.auth.async_get_users():
        if getattr(usuario, "system_generated", False):
            continue
        if not getattr(usuario, "is_active", True):
            continue
        opcoes[usuario.id] = usuario.name or usuario.id
    return opcoes


def _ordenar(usuarios: dict[str, str]) -> list[tuple[str, str]]:
    return sorted(usuarios.items(), key=lambda kv: (kv[1].casefold(), kv[0]))


def _backends(hass: HomeAssistant) -> dict[str, str]:
    opcoes = {
        BACKEND_LOCAL: "Listas locais do Home Assistant (automático)",
    }
    for entry in hass.config_entries.async_entries("caldav"):
        opcoes[f"{BACKEND_CALDAV_PREFIX}{entry.entry_id}"] = (
            f"CalDAV: {entry.title} (cria as listas no seu CalDAV)"
        )
    return opcoes


def _selector_backend(backends: dict[str, str]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=k, label=v) for k, v in backends.items()],
            multiple=False,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _opcoes_notify(hass: HomeAssistant, atual: str) -> tuple[list[SelectOptionDict], str]:
    servicos = sorted(
        s
        for s in (hass.services.async_services().get("notify", {}) or {})
        if s != "persistent_notification"
    )
    opcoes = [
        SelectOptionDict(value=NOTIFY_AUTO, label="Automático (detectar pelo nome do usuário)"),
        SelectOptionDict(value=NOTIFY_OFF, label="Desligado (sem notificações)"),
    ]
    opcoes.extend(
        SelectOptionDict(
            value=s,
            label=f"App Home Assistant: {s[len('mobile_app_'):]}" if s.startswith("mobile_app_") else s,
        )
        for s in servicos
    )
    if atual not in {o["value"] for o in opcoes}:
        atual = NOTIFY_AUTO
    return opcoes, atual


def _selector_notify(opcoes: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=opcoes, multiple=False, mode=SelectSelectorMode.DROPDOWN)
    )


class _PassosAparelho:
    """Passo repetido: um seletor de aparelho de notificacao por pessoa ativa."""

    _backend: str
    _moeda: str
    _pessoas: list[tuple[str, str]]
    _notify_map: dict[str, str]
    _idx: int

    async def _iniciar_aparelhos(
        self, backend: str, notify_map: dict[str, str], moeda: str
    ) -> FlowResult:
        self._backend = backend
        self._moeda = moeda
        self._notify_map = dict(notify_map)
        self._pessoas = _ordenar(await _usuarios(self.hass))
        self._idx = 0
        return await self._proximo_aparelho()

    async def _proximo_aparelho(self) -> FlowResult:
        if self._idx >= len(self._pessoas):
            return self._finalizar()
        return await self.async_step_aparelho()

    def _finalizar(self) -> FlowResult:
        raise NotImplementedError

    async def async_step_aparelho(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if self._idx >= len(self._pessoas):
            return await self._proximo_aparelho()
        uid, nome = self._pessoas[self._idx]
        if user_input is not None:
            self._notify_map[uid] = user_input.get("notify") or NOTIFY_AUTO
            self._idx += 1
            return await self._proximo_aparelho()
        atual = self._notify_map.get(uid, NOTIFY_AUTO)
        opcoes, atual = _opcoes_notify(self.hass, atual)
        return self.async_show_form(
            step_id="aparelho",
            data_schema=vol.Schema({vol.Required("notify", default=atual): _selector_notify(opcoes)}),
            description_placeholders={"pessoa": nome},
        )


class QuestsConfigFlow(_PassosAparelho, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._backend = BACKEND_LOCAL
        self._moeda = MOEDA_PADRAO
        self._pessoas = []
        self._notify_map = {}
        self._idx = 0

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            backend = user_input.get("backend") or BACKEND_LOCAL
            moeda = _nome_moeda(user_input.get("moeda"))
            return await self._iniciar_aparelhos(backend, {}, moeda)

        backends = _backends(self.hass)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required("backend", default=BACKEND_LOCAL): _selector_backend(backends),
                    vol.Optional("moeda", default=MOEDA_PADRAO): str,
                }
            ),
        )

    def _finalizar(self) -> FlowResult:
        ativos = {uid for uid, _ in self._pessoas}
        mapa = {uid: v for uid, v in self._notify_map.items() if uid in ativos}
        return self.async_create_entry(
            title="Quests",
            data={"backend": self._backend, "notify_map": mapa, "moeda": self._moeda},
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        return QuestsOptionsFlow()


class QuestsOptionsFlow(_PassosAparelho, config_entries.OptionsFlow):
    def __init__(self) -> None:
        super().__init__()
        self._backend = BACKEND_LOCAL
        self._moeda = MOEDA_PADRAO
        self._pessoas = []
        self._notify_map = {}
        self._idx = 0

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        atuais = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            backend = user_input.get("backend") or BACKEND_LOCAL
            moeda = _nome_moeda(user_input.get("moeda"))
            return await self._iniciar_aparelhos(
                backend, atuais.get("notify_map") or {}, moeda
            )

        backends = _backends(self.hass)
        backend_atual = atuais.get("backend") or BACKEND_LOCAL
        if backend_atual not in backends:
            backend_atual = BACKEND_LOCAL
        moeda_atual = atuais.get("moeda") or MOEDA_PADRAO
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required("backend", default=backend_atual): _selector_backend(backends),
                    vol.Optional("moeda", default=moeda_atual): str,
                }
            ),
        )

    def _finalizar(self) -> FlowResult:
        ativos = {uid for uid, _ in self._pessoas}
        mapa = {uid: v for uid, v in self._notify_map.items() if uid in ativos}
        return self.async_create_entry(
            title="",
            data={"backend": self._backend, "notify_map": mapa, "moeda": self._moeda},
        )
