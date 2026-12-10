"""Read-only WebSocket access to NIU cloud trip points."""

from __future__ import annotations

from datetime import datetime
import logging
from math import isfinite

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .const import CONF_AMAP_KEY, CONF_AMAP_SECURITY, DOMAIN, get_conf
from .address import address_text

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


RECENT_TRIP_LIMIT = 10


def trip_average_speed(track: dict) -> float | None:
    """Use the reported km/h when available, or calculate it from metres and seconds."""
    try:
        reported = float(track.get("avespeed"))
        if isfinite(reported) and reported > 0:
            return reported
    except (TypeError, ValueError, OverflowError):
        pass

    try:
        distance = float(track.get("distance"))
        duration = float(track.get("ridingtime"))
    except (TypeError, ValueError, OverflowError):
        return None
    if isfinite(distance) and isfinite(duration) and distance >= 0 and duration > 0:
        return round(distance / duration * 3.6, 2)
    return None


def trip_summary(track: dict, rewrite_thumb_url) -> dict:
    """Build the shared trip schema used by the sensor and dashboard."""
    return {
        "id": str(track.get("id") or ""),
        "trackId": str(track.get("trackId") or ""),
        "trackCategory": track.get("trackCategory"),
        "date": _track_date(track),
        "startTime": track.get("startTime"),
        "endTime": track.get("endTime"),
        "distance": track.get("distance"),
        "avespeed": trip_average_speed(track),
        "ridingtime": track.get("ridingtime"),
        "power_consumption": track.get("power_consumption"),
        "track_thumb": rewrite_thumb_url(track.get("track_thumb")),
        "startPoint": track.get("startPoint"),
        "lastPoint": track.get("lastPoint"),
        "start_address": address_text(track.get("start_address")) or address_text(track.get("startPoint")),
        "end_address": address_text(track.get("end_address")) or address_text(track.get("lastPoint")),
    }


def trip_key(track: dict) -> tuple[str, str | None, str]:
    """Identify one route within a vehicle's cache."""
    return (track["trackId"], track["date"], str(track["trackCategory"]))


def track_points(response: dict) -> list[list[float]]:
    """Read valid GPS points in riding order."""
    data = response.get("data")
    items = data.get("trackItems") if isinstance(data, dict) else None
    if not isinstance(items, list) or len(items) > 50000:
        raise ValueError("Invalid NIU trackItems")
    points = []
    for item in items:
        point = _track_coordinate(item)
        if point is not None:
            points.append(point)

    if len(points) > 1:
        start = _track_coordinate(data.get("startPoint"))
        end = _track_coordinate(data.get("lastPoint"))
        first, last = points[0], points[-1]
        if _endpoint_distance(first, start) + _endpoint_distance(last, end) > (
            _endpoint_distance(last, start) + _endpoint_distance(first, end)
        ):
            points.reverse()
    return points


def _track_coordinate(item: object) -> list[float] | None:
    if not isinstance(item, dict):
        return None
    try:
        lng, lat = float(item["lng"]), float(item["lat"])
    except (KeyError, TypeError, ValueError):
        return None
    if -180 <= lng <= 180 and -90 <= lat <= 90:
        return [lng, lat]
    return None


def _endpoint_distance(point: list[float], endpoint: list[float] | None) -> float:
    if endpoint is None:
        return 0.0
    return (point[0] - endpoint[0]) ** 2 + (point[1] - endpoint[1]) ** 2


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
        trips = None
        if (
            msg["index"] == "0"
            and msg["page_size"] <= RECENT_TRIP_LIMIT
            and coordinator.recent_trips is not None
        ):
            trips = [
                {k: v for k, v in trip.items() if k != "points"}
                for trip in coordinator.recent_trips[:msg["page_size"]]
            ]
        if trips is None:
            await coordinator._ensure_session()
            response = await hass.async_add_executor_job(
                coordinator.api.get_track_page,
                coordinator.sn,
                coordinator.token,
                msg["index"],
                msg["page_size"],
            )
            trips = [
                trip_summary(track, coordinator.api.rewrite_thumb_url)
                for track in _tracks_from_response(response)
            ]
            for trip in trips:
                await coordinator.address_resolver.enrich_trip(trip)
            coordinator.save_trip_cache()
        connection.send_result(msg["id"], trips)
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
        key = (msg["track_id"], msg["date"], str(msg["track_category"]))
        cached = next((trip for trip in coordinator.recent_trips or [] if trip_key(trip) == key), None)
        if cached is not None:
            if cached["points"] is None:
                connection.send_error(msg["id"], "not_ready", "NIU route will retry at the next refresh")
                return
            points = cached["points"]
        else:
            await coordinator._ensure_session()
            response = await hass.async_add_executor_job(
                coordinator.api.get_track_detail,
                coordinator.sn,
                msg["track_id"],
                msg["date"],
                coordinator.token,
                msg["track_category"],
            )
            points = track_points(response)
        addresses = cached if cached is not None else trip_summary(response.get("data") or {}, coordinator.api.rewrite_thumb_url)
        await coordinator.address_resolver.enrich_trip(addresses)
        coordinator.save_trip_cache()
        connection.send_result(msg["id"], {
            "points": points, "count": len(points),
            "start_address": addresses.get("start_address"),
            "end_address": addresses.get("end_address"),
        })
    except Exception:
        _LOGGER.exception("Unable to fetch NIU trip detail")
        connection.send_error(msg["id"], "api_error", "NIU trip detail failed; see HA logs")


@websocket_api.websocket_command(
    {vol.Required("type"): "niu/map_config", vol.Required("entry_id"): str}
)
def ws_map_config(hass, connection, msg):
    """Return the public client settings required by the AMap web SDK."""
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "NIU integration not found")
        return
    key = get_conf(entry, CONF_AMAP_KEY, "")
    security = get_conf(entry, CONF_AMAP_SECURITY, "")
    connection.send_result(msg["id"], {"key": key, "security": security} if key and security else None)


def async_register(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_map_config)
    websocket_api.async_register_command(hass, ws_tracks)
    websocket_api.async_register_command(hass, ws_track_detail)
