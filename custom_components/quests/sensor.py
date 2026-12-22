"""Sensores de moedas por pessoa (persistidos com RestoreSensor)."""
from __future__ import annotations

from homeassistant.components.sensor import RestoreSensor, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    dados = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not dados:
        return
    entidades = [
        QuestsCoinsSensor(entry.entry_id, slug, p["nome"])
        for slug, p in dados["pessoas"].items()
    ]
    async_add_entities(entidades)


class QuestsCoinsSensor(RestoreSensor, SensorEntity):
    _attr_icon = "mdi:circle-multiple"
    _attr_native_unit_of_measurement = "moedas"
    _attr_should_poll = False

    def __init__(self, entry_id: str, slug: str, nome: str) -> None:
        self._entry_id = entry_id
        self._slug = slug
        self.entity_id = f"sensor.quests_{slug}_moedas"
        self._attr_unique_id = f"{entry_id}_{slug}_moedas"
        self._attr_name = f"Quests {nome} moedas"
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
