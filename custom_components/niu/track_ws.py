"""Read-only WebSocket access to NIU cloud trip points."""

from __future__ import annotations

from datetime import datetime
import logging

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def _track_date(track: dict) -> str | None:
    """Use NIU's own trip date when possible; otherwise derive from start time."""
    value = track.get("date")
    if value is not None:
        value = str(value)
        if len(value) == 8 and value.isdigit():
            return value
    start = track.get("startTime")
    try:
        return datetime.fromtimestamp(float(start) / 1000).strftime("%Y%m%d")
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _tracks_from_response(response: dict) -> list[dict]:
    data = response.get("data")
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return [item for item in data["items"] if isinstance(item, dict)]
    return []


@websocket_api.websocket_command(
    {
        vol.Required("type"): "niu/tracks",
        vol.Required("entry_id"): str,
        vol.Optional("index", default="0"): vol.All(vol.Coerce(str), vol.Match(r"^\d{1,32}$")),
        vol.Optional("page_size", default=10): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
    }
)
@websocket_api.async_response
async def ws_tracks(hass, connection, msg):
    """List NIU cloud trips without exposing account credentials."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "NIU integration not found")
        return
    coordinator = entry.runtime_data.coordinator
    try:
        await coordinator._ensure_session()
        response = await hass.async_add_executor_job(
            coordinator.api.get_track_page,
            coordinator.sn,
            coordinator.token,
            msg["index"],
            msg["page_size"],
        )
        tracks = _tracks_from_response(response)
        connection.send_result(
            msg["id"],
            [
                {
                    "id": str(track.get("id", "")),
                    "trackId": str(track.get("trackId", "")),
                    "trackCategory": track.get("trackCategory"),
                    "date": _track_date(track),
                    "startTime": track.get("startTime"),
                    "endTime": track.get("endTime"),
                    "distance": track.get("distance"),
                    "avespeed": track.get("avespeed"),
                    "ridingtime": track.get("ridingtime"),
                    "track_thumb": coordinator.api.rewrite_thumb_url(track.get("track_thumb")),
                }
                for track in tracks
            ],
        )
    except Exception:
        _LOGGER.exception("Unable to list NIU trips")
        connection.send_error(msg["id"], "api_error", "NIU trip list failed; see HA logs")


@websocket_api.websocket_command(
    {
        vol.Required("type"): "niu/track_detail",
        vol.Required("entry_id"): str,
        vol.Required("track_id"): str,
        vol.Required("date"): vol.Match(r"^\d{8}$"),
        vol.Required("track_category"): vol.All(vol.Coerce(int), vol.In([1, 2, 3])),
    }
)
@websocket_api.async_response
async def ws_track_detail(hass, connection, msg):
    """Fetch real GPS coordinates for a selected trip on demand."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "NIU integration not found")
        return
    coordinator = entry.runtime_data.coordinator
    try:
        await coordinator._ensure_session()
        response = await hass.async_add_executor_job(
            coordinator.api.get_track_detail,
            coordinator.sn,
            msg["track_id"],
            msg["date"],
            coordinator.token,
            msg["track_category"],
        )
        data = response.get("data")
        if not isinstance(data, dict):
            raise ValueError("Track detail has no data object")
        items = data.get("trackItems")
        if not isinstance(items, list):
            raise ValueError("Track detail has no trackItems")
        if len(items) > 50000:
            raise ValueError("Trip has too many GPS points")
        points = []
        for item in reversed(items):
            if not isinstance(item, dict):
                continue
            try:
                lng, lat = float(item["lng"]), float(item["lat"])
            except (KeyError, TypeError, ValueError):
                continue
            if -180 <= lng <= 180 and -90 <= lat <= 90:
                points.append([lng, lat])
        connection.send_result(msg["id"], {"points": points, "count": len(points)})
    except Exception:
        _LOGGER.exception("Unable to fetch NIU trip detail")
        connection.send_error(msg["id"], "api_error", "NIU trip detail failed; see HA logs")


def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_tracks)
    websocket_api.async_register_command(hass, ws_track_detail)
