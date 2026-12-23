"""Sensores de moedas por pessoa (RestoreSensor) e do histórico de entregas."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import RestoreSensor, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MOEDA_PADRAO


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    dados = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not dados:
        return
    moeda = dados.get("moeda") or MOEDA_PADRAO
    entidades: list[SensorEntity] = [
        QuestsCoinsSensor(entry.entry_id, slug, p["nome"], moeda)
        for slug, p in dados["pessoas"].items()
    ]
    entidades.append(
        QuestsHistorySensor(entry.entry_id, moeda, dados["historico"])
    )
    async_add_entities(entidades)


class QuestsCoinsSensor(RestoreSensor, SensorEntity):
    _attr_icon = "mdi:circle-multiple"
    _attr_should_poll = False

    def __init__(self, entry_id: str, slug: str, nome: str, moeda: str = MOEDA_PADRAO) -> None:
        self._entry_id = entry_id
        self._slug = slug
        self.entity_id = f"sensor.quests_{slug}_moedas"
        self._attr_unique_id = f"{entry_id}_{slug}_moedas"
        self._attr_name = f"Quests {nome} {moeda}"
        self._attr_native_unit_of_measurement = moeda
        self._attr_native_value = 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        ultimo = await self.async_get_last_sensor_data()
        if ultimo is not None and ultimo.native_value is not None:
            try:
                self._attr_native_value = max(0, int(float(ultimo.native_value)))
            except (TypeError, ValueError):
                pass
        base = self.hass.data.setdefault(DOMAIN, {})
        dados = base.get(self._entry_id)
        if dados is not None:
            dados.setdefault("coins", {})[self._slug] = self
        self.async_write_ha_state()

    def set_coins(self, valor: int) -> None:
        self._attr_native_value = max(0, int(valor))
        self.async_write_ha_state()


class QuestsHistorySensor(SensorEntity):
    """Histórico das últimas entregas aprovadas (atributo `entregas`)."""

    _attr_icon = "mdi:history"
    _attr_should_poll = False

    def __init__(self, entry_id: str, moeda: str, historico: list[dict[str, Any]]) -> None:
        self._entry_id = entry_id
        self._moeda = moeda
        self._historico = historico
        self.entity_id = "sensor.quests_historico"
        self._attr_unique_id = f"{entry_id}_historico"
        self._attr_name = "Quests histórico"

    @property
    def native_value(self) -> int:
        return len(self._historico)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        itens: list[str] = []
        for r in reversed(self._historico[-20:]):
            quando = ""
            try:
                quando = datetime.fromisoformat(str(r.get("quando") or "")).strftime("%d/%m %H:%M")
            except (TypeError, ValueError):
                pass
            extras: list[str] = []
            if r.get("moedas"):
                extras.append(f"+{r['moedas']} {self._moeda}")
            if r.get("mimo"):
                extras.append(f"mimo: {r['mimo']}")
            extra = f" ({', '.join(extras)})" if extras else ""
            itens.append(f"{quando} — {r.get('quest')}: {r.get('de')} → {r.get('para')}{extra}")
        return {"entregas": itens, "total": len(self._historico)}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        base = self.hass.data.setdefault(DOMAIN, {})
        dados = base.get(self._entry_id)
        if dados is not None:
            dados["historico_sensor"] = self
        self.async_write_ha_state()
