"""Resolve NIU's GCJ-02 coordinates without depending on an open dashboard."""

from __future__ import annotations

import asyncio
import logging
from math import isfinite
from time import monotonic

from .api import NiuAuthError, NiuConnectionError

_LOGGER = logging.getLogger(__name__)


def coordinate(value: object) -> tuple[float, float] | None:
    """Validate a NIU point; zero positions are not usable locations."""
    if not isinstance(value, dict):
        return None
    try:
        lng, lat = float(value["lng"]), float(value["lat"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if isfinite(lng) and isfinite(lat) and -180 <= lng <= 180 and -90 <= lat <= 90 and (lng, lat) != (0, 0):
        return lng, lat
    return None


def address_text(value: object) -> str | None:
    """Accept text only, including optional address fields from NIU."""
    if isinstance(value, str) and value.strip():
        return value.strip()[:255]
    if isinstance(value, dict):
        for key in ("name", "address", "formatted_address"):
            text = address_text(value.get(key))
            if text:
                return text
    return None


def niu_address(data: dict) -> str | None:
    """Prefer NIU's app label, retaining the cloud's own address choice."""
    info = data.get("address_info")
    if not isinstance(info, dict):
        info = {}
    return (address_text(data.get("app_address"))
            or address_text(info.get("recommend"))
            or address_text(info.get("formatted_address")))


class AddressResolver:
    """Cache successful lookups; back off after provider errors."""

    def __init__(self, hass, api) -> None:
        self.hass = hass
        self.api = api
        self.cache: dict[str, str] = {}
        self._retry_after = 0.0
        self._lock = asyncio.Lock()

    async def resolve(self, point: object) -> str | None:
        if text := address_text(point):
            return text
        coords = coordinate(point)
        if coords is None:
            return None
        location = f"{coords[0]:.5f},{coords[1]:.5f}"
        async with self._lock:
            if location in self.cache:
                return self.cache[location]
            if monotonic() < self._retry_after:
                return None
            try:
                data = await self.hass.async_add_executor_job(
                    self.api.reverse_geocode, location
                )
                text = niu_address(data)
            except (NiuAuthError, NiuConnectionError) as err:
                self._retry_after = monotonic() + 300
                _LOGGER.debug("NIU address lookup unavailable: %s", err)
                return None
            if text:
                self.cache[location] = text
                if len(self.cache) > 256:
                    del self.cache[next(iter(self.cache))]
            else:
                self._retry_after = monotonic() + 300
            return text

    async def enrich_trip(self, trip: dict) -> dict:
        for field, endpoint in (("start_address", "startPoint"), ("end_address", "lastPoint")):
            if not trip.get(field):
                trip[field] = await self.resolve(trip.get(endpoint))
        return trip
