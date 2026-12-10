"""Data coordinator for NIU integration."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import math
import time
from time import gmtime, strftime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import NiuAPI, NiuAuthError, NiuConnectionError
from .address import AddressResolver
from .const import (
    CONF_MONITORED_VARIABLES,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SCOOTER_ID,
    CONF_USERNAME,
    DEFAULT_MONITORED_VARIABLES,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCOOTER_ID,
    MAX_BACKOFF_FACTOR,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SENSOR_TYPE_BAT,
    SENSOR_TYPE_DIST,
    SENSOR_TYPE_MOTO,
    SENSOR_TYPE_OVERALL,
    SENSOR_TYPE_POS,
    SENSOR_TYPE_TRACK,
    SENSOR_TYPE_TIRE,
    TIRE_SENSORS,
    TOKEN_MAX_AGE,
    VEHICLE_TITLE,
    get_conf,
)

from .track_ws import (
    RECENT_TRIP_LIMIT,
    _track_date,
    _tracks_from_response,
    track_points,
    trip_average_speed,
    trip_key,
    trip_summary,
)

_LOGGER = logging.getLogger(__name__)


class NiuDataCoordinator(DataUpdateCoordinator):
    """NIU data coordinator。

    与原版的区别：
    1. 轮询间隔可配（默认 300 秒，原版写死 30 秒）。
    2. 连续失败时指数退避，不再以固定频率反复冲击服务端。
    3. 失败时抛 UpdateFailed 交给 HA 处理，不再自己 _LOGGER.error 造成日志刷屏。
    4. 四个子接口全部失败时正确标记为失败，不再返回一坨 None 却报告成功。
    """

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        interval = int(get_conf(config_entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        interval = max(MIN_SCAN_INTERVAL, min(MAX_SCAN_INTERVAL, interval))

        super().__init__(
            hass,
            _LOGGER,
            name=VEHICLE_TITLE,
            update_interval=timedelta(seconds=interval),
        )

        self.config_entry = config_entry

        self._base_interval = interval
        self._fail_streak = 0

        self.api = NiuAPI(
            config_entry.data[CONF_USERNAME],
            config_entry.data[CONF_PASSWORD],
        )

        self.vehicle_name: str | None = None
        self.sn: str | None = None
        self.token: str | None = None
        self._token_ts: float = 0.0
        self._data_tire: dict[str, Any] = {}
        self._monitor_tires = bool(set(TIRE_SENSORS).intersection(
            get_conf(config_entry, CONF_MONITORED_VARIABLES, DEFAULT_MONITORED_VARIABLES)
        ))
        self._data_bat: dict[str, Any] | None = None
        self._data_moto: dict[str, Any] | None = None
        self._data_moto_info: dict[str, Any] | None = None
        self._data_track_info: dict[str, Any] | None = None
        self.recent_trips: list[dict] | None = None
        self._trip_cache_sn: str | None = None
        self._trip_store: Store[dict] = Store(hass, 1, f"niu.recent_trips.{config_entry.entry_id}")
        self.address_resolver = AddressResolver(hass, self.api)
        self.current_address: str | None = None


    # ------------------------------------------------------------------
    # 退避
    # ------------------------------------------------------------------

    def _apply_backoff(self) -> None:
        self._fail_streak += 1
        factor = min(2 ** (self._fail_streak - 1), MAX_BACKOFF_FACTOR)
        new_interval = timedelta(seconds=self._base_interval * factor)
        if new_interval != self.update_interval:
            self.update_interval = new_interval
            _LOGGER.debug(
                "NIU 连续失败 %s 次，轮询间隔退避至 %s",
                self._fail_streak,
                new_interval,
            )

    def _reset_backoff(self) -> None:
        if self._fail_streak:
            _LOGGER.debug("NIU 恢复正常，轮询间隔复位到 %ss", self._base_interval)
            self._fail_streak = 0
            self.update_interval = timedelta(seconds=self._base_interval)

    def _invalidate_token(self) -> None:
        self.token = None
        self.sn = None
        self._token_ts = 0.0

    # ------------------------------------------------------------------
    # 主更新流程
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        """Update data from NIU API."""
        try:
            await self._ensure_session()
            ok_count = await self._fetch_all()
        except NiuAuthError as err:
            self._invalidate_token()
            self._apply_backoff()
            raise UpdateFailed(f"NIU 认证失败: {err}") from err
        except NiuConnectionError as err:
            self._apply_backoff()
            raise UpdateFailed(f"连接 NIU API 失败: {err}") from err

        if ok_count == 0:
            # 登录成功但四个数据接口全挂，多半是 token 已失效或服务端异常，
            # 下一轮强制重新登录。
            self._invalidate_token()
            self._apply_backoff()
            raise UpdateFailed("NIU 所有数据接口均获取失败")

        if self._monitor_tires:
            self._data_tire = {}
            try:
                result = await self.hass.async_add_executor_job(
                    self.api.get_tire_info, self.sn, self.token
                )
                if isinstance(result, dict) and isinstance(result.get("data"), dict):
                    self._data_tire = result["data"]
            except (NiuAuthError, NiuConnectionError, AttributeError):
                _LOGGER.debug("胎压接口未返回可用数据")

        self._reset_backoff()
        return {
            "battery": self._data_bat,
            "motor": self._data_moto,
            "overall": self._data_moto_info,
            "track": self._data_track_info,
            "tires": self._data_tire,
        }

    async def _ensure_session(self) -> None:
        """确保持有可用的 token 和车辆 SN。"""
        expired = (
            self.token is None
            or self.sn is None
            or (time.time() - self._token_ts) > TOKEN_MAX_AGE
        )
        if not expired:
            return

        self.token = await self.hass.async_add_executor_job(self.api.get_token)
        self._token_ts = time.time()

        vehicles = await self.hass.async_add_executor_job(
            self.api.get_vehicles_info, self.token
        )
        scooter_id = self.config_entry.data.get(CONF_SCOOTER_ID, DEFAULT_SCOOTER_ID)
        try:
            items = vehicles["data"]["items"]
        except (KeyError, TypeError) as err:
            raise NiuConnectionError("车辆列表响应结构异常") from err

        # Config entries are identified by SN; cloud list order can change when
        # an account binds, unbinds, or changes its default vehicle.
        unique_id = self.config_entry.unique_id or ""
        prefix = "niu_scooter_"
        bound_sn = unique_id[len(prefix):] if unique_id.startswith(prefix) else None
        if bound_sn:
            vehicle = next(
                (item for item in items if str(item.get("sn_id")) == bound_sn),
                None,
            )
            if vehicle is None:
                raise NiuConnectionError("已绑定车辆不在当前账号车辆列表中")
        else:
            if not isinstance(scooter_id, int) or not 0 <= scooter_id < len(items):
                raise NiuConnectionError(
                    f"滑板车 ID {scooter_id} 超出范围（账号下共 {len(items)} 辆）"
                )
            vehicle = items[scooter_id]
        self.sn = vehicle["sn_id"]
        vehicle_name = vehicle.get("scooter_name")
        if isinstance(vehicle_name, str) and vehicle_name.strip():
            self.vehicle_name = vehicle_name.strip()

    async def _fetch_all(self) -> int:
        """拉取四个数据接口，返回成功的个数。

        单个接口失败不算致命（比如轨迹接口偶发抽风），保留上一轮的值即可；
        但全部失败要向上报错，否则 HA 会一直显示"正常"而数据全是空的。
        """
        jobs = (
            ("battery", self._update_battery_info),
            ("motor", self._update_motor_info),
            ("overall", self._update_overall_info),
            ("track", self._update_track_info),
        )
        ok = 0
        for name, job in jobs:
            try:
                await job()
                ok += 1
            except NiuAuthError:
                # 鉴权问题要冒泡上去触发重新登录
                raise
            except (NiuConnectionError, KeyError, TypeError) as err:
                _LOGGER.debug("NIU %s 接口获取失败: %s", name, err)
        return ok

    async def _update_battery_info(self) -> None:
        self._data_bat = await self.hass.async_add_executor_job(
            self.api.get_battery_info, self.sn, self.token
        )

    async def _update_motor_info(self) -> None:
        self._data_moto = await self.hass.async_add_executor_job(
            self.api.get_motor_info, self.sn, self.token
        )
        self.current_address = await self.address_resolver.resolve(
            self._data_moto.get("data", {}).get("postion")
        )

    async def _update_overall_info(self) -> None:
        self._data_moto_info = await self.hass.async_add_executor_job(
            self.api.get_overall_info, self.sn, self.token
        )

    async def _update_track_info(self) -> None:
        if self._trip_cache_sn != self.sn:
            self.recent_trips = None
            self._trip_cache_sn = self.sn
        response = await self.hass.async_add_executor_job(
            self.api.get_track_page, self.sn, self.token, "0", RECENT_TRIP_LIMIT
        )
        tracks = _tracks_from_response(response)
        if not tracks and self.recent_trips:
            return
        self._data_track_info = response
        await self._update_recent_trips(tracks)

    async def _async_setup(self) -> None:
        """Load saved routes before the first scheduled refresh."""
        saved = await self._trip_store.async_load()
        if saved and isinstance(saved.get("addresses"), dict):
            self.address_resolver.cache = {
                k: v for k, v in list(saved["addresses"].items())[-256:]
                if isinstance(k, str) and isinstance(v, str)
            }
        if saved and isinstance(saved.get("trips"), list):
            self._trip_cache_sn = saved.get("sn")
            self.recent_trips = []
            for trip in saved["trips"][:RECENT_TRIP_LIMIT]:
                trip = {**trip, "avespeed": trip_average_speed(trip)}
                if not saved.get("start_to_end") and trip.get("points"):
                    # Older versions reversed the cloud's order unconditionally.
                    trip["points"] = trip["points"][::-1]
                    trip["points_pending"] = True
                self.recent_trips.append(trip)

    async def _update_recent_trips(self, tracks: list[dict]) -> None:
        """Fetch details only for new, changed or incomplete recent trips."""
        previous = {trip_key(trip): trip for trip in self.recent_trips or []}
        recent = []
        for item in tracks[:RECENT_TRIP_LIMIT]:
            trip = trip_summary(item, self.api.rewrite_thumb_url)
            key = trip_key(trip)
            existing = previous.get(key)
            if existing and existing.get("endTime") == trip.get("endTime"):
                for field in ("start_address", "end_address"):
                    trip[field] = trip.get(field) or existing.get(field)
            await self.address_resolver.enrich_trip(trip)
            points = None
            if existing and existing["endTime"] == trip["endTime"] and not existing.get("points_pending"):
                points = existing["points"]
            if key[2] == "3":
                points = []
            elif points is None and key[0] and key[1] and key[2] in ("1", "2"):
                try:
                    response = await self.hass.async_add_executor_job(
                        self.api.get_track_detail, self.sn, key[0], key[1], self.token, int(key[2])
                    )
                    points = track_points(response) or None
                except (NiuAuthError, NiuConnectionError, ValueError) as err:
                    _LOGGER.debug("NIU 最近行程轨迹读取失败，下次轮询重试: %s", err)
                if points is None and existing:
                    points = existing["points"]
                    if points is not None:
                        # Keep the previous route and retry the changed trip at the next poll.
                        trip["points_pending"] = True
            trip["points"] = points
            recent.append(trip)
        if recent != self.recent_trips:
            self.recent_trips = recent
        self.save_trip_cache()

    def save_trip_cache(self) -> None:
        """Persist endpoint addresses together with the existing route cache."""
        self._trip_store.async_delay_save(
            lambda: {
                "sn": self._trip_cache_sn, "trips": self.recent_trips,
                "start_to_end": True, "addresses": self.address_resolver.cache,
            }, 1
        )

    # ------------------------------------------------------------------
    # 取数（字段名沿用小牛 API 原样，含其自带的 postion 拼写）
    # ------------------------------------------------------------------

    def get_battery_data(self, field: str) -> Any:
        if not self._data_bat or "data" not in self._data_bat:
            return None
        try:
            return self._data_bat["data"]["batteries"]["compartmentA"].get(field)
        except (KeyError, TypeError):
            return None

    def get_motor_data(self, field: str) -> Any:
        if not self._data_moto or "data" not in self._data_moto:
            return None
        return self._data_moto["data"].get(field)

    def get_distance_data(self, field: str) -> Any:
        if not self._data_moto or "data" not in self._data_moto:
            return None
        last_track = self._data_moto["data"].get("lastTrack")
        if not isinstance(last_track, dict):
            return None
        return last_track.get(field)

    def get_position_data(self, field: str) -> Any:
        if field == "address":
            return self.current_address
        if not self._data_moto or "data" not in self._data_moto:
            return None
        # "postion" 是小牛 API 自己的拼写错误，不是笔误
        position = self._data_moto["data"].get("postion")
        if not isinstance(position, dict):
            return None
        return position.get(field)

    def get_overall_data(self, field: str) -> Any:
        if not self._data_moto_info or "data" not in self._data_moto_info:
            return None
        return self._data_moto_info["data"].get(field)

    @property
    def latest_track(self) -> dict[str, Any] | None:
        tracks = self.recent_trips or _tracks_from_response(self._data_track_info or {})
        return tracks[0] if tracks else None

    def track_attributes(self) -> dict[str, Any]:
        latest = self.latest_track
        if latest is None:
            return {}
        return {
            "entry_id": self.config_entry.entry_id,
            "recent_trips": self.recent_trips or [],
            "trackId": str(latest.get("trackId") or ""),
            "trackCategory": latest.get("trackCategory"),
            "date": _track_date(latest),
            "startTime": latest.get("startTime"),
            "endTime": latest.get("endTime"),
            "start_address": latest.get("start_address"),
            "end_address": latest.get("end_address"),
            "distance": latest.get("distance"),
            "avespeed": self.get_track_data("avespeed"),
            "ridingtime": latest.get("ridingtime"),
            "power_consumption": latest.get("power_consumption"),
            "track_thumb": self.get_track_data("track_thumb"),
        }

    def get_track_data(self, field: str) -> Any:
        latest = self.latest_track
        if latest is None:
            return None

        try:
            if field in ("startTime", "endTime"):
                return datetime.fromtimestamp(latest[field] / 1000).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            if field == "avespeed":
                return trip_average_speed(latest)
            if field == "ridingtime":
                return strftime("%H:%M:%S", gmtime(latest[field]))
            if field == "track_thumb":
                return self.api.rewrite_thumb_url(latest.get(field))
        except (KeyError, TypeError, ValueError, OSError) as err:
            _LOGGER.debug("解析轨迹字段 %s 失败: %s", field, err)
            return None

        return latest.get(field)

    def tire_attributes(self, field: str) -> dict[str, Any]:
        wheel = self._data_tire.get(field.partition(".")[0])
        if not isinstance(wheel, dict):
            return {}
        status = wheel.get("status")
        attrs = {k: status[k] for k in ("paired", "connected") if k in status} if isinstance(status, dict) else {}
        if wheel.get("lastupdate") is not None:
            attrs["lastupdate"] = wheel["lastupdate"]
        return attrs

    def get_tire_data(self, field: str) -> float | None:
        wheel, _, metric = field.partition(".")
        tire = self._data_tire.get(wheel)
        if not isinstance(tire, dict):
            return None
        status = tire.get("status")
        if isinstance(status, dict) and status.get("paired") in (False, 0):
            return None
        value = tire.get(metric)
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return None
        try:
            value = float(value)
        except (ValueError, OverflowError):
            return None
        if not math.isfinite(value):
            return None
        return round(value, 2) if metric == "pressure" else value

    def get_data_by_type(self, sensor_type: str, field: str) -> Any:
        """按传感器分组分发到对应的取数方法。"""
        dispatch = {
            SENSOR_TYPE_BAT: self.get_battery_data,
            SENSOR_TYPE_MOTO: self.get_motor_data,
            SENSOR_TYPE_DIST: self.get_distance_data,
            SENSOR_TYPE_POS: self.get_position_data,
            SENSOR_TYPE_OVERALL: self.get_overall_data,
            SENSOR_TYPE_TIRE: self.get_tire_data,
            SENSOR_TYPE_TRACK: self.get_track_data,
        }
        getter = dispatch.get(sensor_type)
        return getter(field) if getter else None
