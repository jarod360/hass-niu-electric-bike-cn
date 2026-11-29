"""The NIU integration."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import VEHICLE_TITLE
from .coordinator import NiuDataCoordinator
from .track_ws import async_register as register_track_ws

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]

type MyConfigEntry = ConfigEntry[RuntimeData]


@dataclass
class RuntimeData:
    """Class to hold runtime data."""

    coordinator: DataUpdateCoordinator


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register shared views before vehicle entries are loaded."""
    await hass.http.async_register_static_paths([
        StaticPathConfig(
            "/niu/niu-track-map.js", str(Path(__file__).parent / "www" / "niu-track-map.js"), False
        )
    ])
    register_track_ws(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, config_entry: MyConfigEntry) -> bool:
    """Set up NIU integration from a config entry."""

    coordinator = NiuDataCoordinator(hass, config_entry)

    await coordinator.async_config_entry_first_refresh()

    if coordinator.last_update_success is False:
        raise ConfigEntryNotReady

    if config_entry.title.startswith(("NIU Scooter - ", "小牛电动车 - ", f"{VEHICLE_TITLE} - ")):
        nickname = coordinator.vehicle_name or config_entry.title.partition(" - ")[2]
        title = f"{VEHICLE_TITLE} - {nickname}"
        if config_entry.title != title:
            hass.config_entries.async_update_entry(config_entry, title=title)

    config_entry.async_on_unload(
        config_entry.add_update_listener(_async_update_listener)
    )

    config_entry.runtime_data = RuntimeData(coordinator)

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    return True


async def _async_update_listener(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Handle config options update."""
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Delete device if selected from UI."""
    return True


async def async_unload_entry(hass: HomeAssistant, config_entry: MyConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        config_entry, PLATFORMS
    )

    # 释放 requests.Session 的连接池，避免反复重载时泄漏 socket
    if unload_ok:
        runtime = getattr(config_entry, "runtime_data", None)
        if runtime is not None:
            await hass.async_add_executor_job(runtime.coordinator.api.close)

    return unload_ok
