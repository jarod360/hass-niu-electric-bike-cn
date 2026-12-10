"""Address regressions; run with python -m unittest discover -s tests."""

import asyncio
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

# Load the integration modules without booting a Home Assistant instance.
ROOT = Path(__file__).resolve().parents[1]
package = ModuleType("niu_test")
package.__path__ = [str(ROOT / "custom_components/niu")]
sys.modules[package.__name__] = package
api_module = importlib.import_module("niu_test.api")
address_module = importlib.import_module("niu_test.address")

# Minimal HA boundary doubles. Business logic and NIU transport are real modules.
for name in ("homeassistant", "homeassistant.components", "homeassistant.core", "homeassistant.config_entries", "homeassistant.helpers", "homeassistant.helpers.storage", "homeassistant.helpers.update_coordinator"):
    sys.modules[name] = ModuleType(name)
ws_api = ModuleType("homeassistant.components.websocket_api")
ws_api.websocket_command = lambda schema: lambda fn: fn
ws_api.async_response = lambda fn: fn
sys.modules[ws_api.__name__] = ws_api
sys.modules["homeassistant.components"].websocket_api = ws_api
sys.modules["homeassistant.core"].HomeAssistant = object
sys.modules["homeassistant.config_entries"].ConfigEntry = object
sys.modules["homeassistant.helpers.storage"].Store = object
sys.modules["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = object
sys.modules["homeassistant.helpers.update_coordinator"].UpdateFailed = RuntimeError
track_module = importlib.import_module("niu_test.track_ws")
coordinator_module = importlib.import_module("niu_test.coordinator")


class AddressTests(unittest.TestCase):
    def test_app_label_and_fallbacks(self):
        lookup = address_module.niu_address
        self.assertEqual(lookup({"app_address": "北安小区", "address_info": {"recommend": "其他"}}), "北安小区")
        self.assertEqual(lookup({"app_address": "", "address_info": {"recommend": "体育场"}}), "体育场")
        self.assertEqual(lookup({"address_info": {"recommend": [], "formatted_address": "北京东路"}}), "北京东路")
        self.assertIsNone(lookup({"address_info": None}))

    def test_coordinate_validation(self):
        for point in (None, {}, {"lng": 0, "lat": 0}, {"lng": "nan", "lat": 30}, {"lng": 181, "lat": 30}):
            self.assertIsNone(address_module.coordinate(point))
        self.assertEqual(address_module.coordinate({"lng": "106.2", "lat": "38.4"}), (106.2, 38.4))

    def test_signed_niu_request(self):
        api = api_module.NiuAPI("example", "example")
        api._token = "test-token"
        api._request = Mock(return_value={"data": {"app_address": "北安小区"}})
        with patch.object(api_module.time, "time", return_value=1796922000):
            self.assertEqual(api.reverse_geocode("106.26134,38.48613"), {"app_address": "北安小区"})
        args, kwargs = api._request.call_args
        self.assertEqual(args, ("GET", "https://app-api.niu.com/v5/lbs/geocode/regeo"))
        self.assertEqual(kwargs["params"], {
            "lat": "38.48613", "lng": "106.26134", "timestamp": 1796922000,
            "app_id": "android_lbs", "sign": api_module.hashlib.md5(
                b"JBXkx7ogHxmTxtapp_id=android_lbs&timestamp=1796922000JBXkx7ogHxmTxt"
            ).hexdigest(),
        })
        self.assertEqual(kwargs["token"], "test-token")
        api.close()

    def test_request_timeout_override(self):
        api = api_module.NiuAPI("example", "example")
        response = Mock(status_code=200)
        response.json.return_value = {"status": 0}
        api._session.request = Mock(return_value=response)
        api._request("GET", "https://example.invalid", timeout=(5, 10))
        self.assertEqual(api._session.request.call_args.kwargs["timeout"], (5, 10))
        api.close()


class ResolverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = SimpleNamespace(reverse_geocode=Mock(return_value={"app_address": "北安小区"}))
        async def executor(fn, *args):
            return fn(*args)
        self.resolver = address_module.AddressResolver(SimpleNamespace(async_add_executor_job=executor), self.api)

    async def test_shared_location_only_queried_once(self):
        point = {"lng": 106.2613381, "lat": 38.4861271}
        result = await asyncio.gather(*(self.resolver.resolve(point) for _ in range(3)))
        self.assertEqual(result, ["北安小区"] * 3)
        self.api.reverse_geocode.assert_called_once_with("106.26134,38.48613")
        saved = json.loads(json.dumps(self.resolver.cache))
        self.resolver.cache = saved
        self.assertEqual(await self.resolver.resolve(point), "北安小区")
        self.assertEqual(self.api.reverse_geocode.call_count, 1)

    async def test_both_trip_endpoints_and_existing_names(self):
        self.api.reverse_geocode.side_effect = [{"app_address": "体育场"}, {"app_address": "北安小区"}]
        trip = {"startPoint": {"lng": 106.15, "lat": 38.49}, "lastPoint": {"lng": 106.26, "lat": 38.48}}
        await self.resolver.enrich_trip(trip)
        self.assertEqual((trip["start_address"], trip["end_address"]), ("体育场", "北安小区"))
        await self.resolver.enrich_trip(trip)
        self.assertEqual(self.api.reverse_geocode.call_count, 2)

    async def test_optional_address_failure_does_not_break_routes(self):
        self.api.reverse_geocode.side_effect = api_module.NiuConnectionError("offline")
        trip = {"startPoint": {"lng": 106.15, "lat": 38.49}, "lastPoint": {"lng": 106.26, "lat": 38.48}, "points": [[106.15, 38.49], [106.26, 38.48]]}
        await self.resolver.enrich_trip(trip)
        self.assertIsNone(trip["start_address"])
        self.assertIsNone(trip["end_address"])
        self.assertEqual(len(trip["points"]), 2)
        self.assertEqual(self.api.reverse_geocode.call_count, 1)
        self.resolver._retry_after = 0
        self.api.reverse_geocode.side_effect = None
        await self.resolver.enrich_trip(trip)
        self.assertEqual(trip["end_address"], "北安小区")

    async def test_zero_and_missing_positions_do_not_query(self):
        self.assertIsNone(await self.resolver.resolve({"lng": 0, "lat": 0}))
        await self.resolver.enrich_trip({})
        self.api.reverse_geocode.assert_not_called()


class TripFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        async def executor(fn, *args):
            return fn(*args)
        self.hass = SimpleNamespace(async_add_executor_job=executor)
        self.coordinator = coordinator_module.NiuDataCoordinator.__new__(coordinator_module.NiuDataCoordinator)
        self.coordinator.hass = self.hass
        self.coordinator.api = SimpleNamespace(
            rewrite_thumb_url=lambda url: url,
            reverse_geocode=Mock(side_effect=[{"app_address": "体育场"}, {"app_address": "北安小区"}]),
        )
        self.coordinator.address_resolver = address_module.AddressResolver(self.hass, self.coordinator.api)
        self.coordinator.recent_trips = []
        self.coordinator.sn = "test-vehicle"
        self.coordinator.token = "test-token"
        self.coordinator._trip_cache_sn = "test-vehicle"
        self.coordinator._trip_store = SimpleNamespace(async_delay_save=Mock())
        self.coordinator.config_entry = SimpleNamespace(entry_id="entry")
        self.track = {"trackId": "trip-1", "date": "20261210", "trackCategory": 3,
                      "startTime": 1000, "endTime": 2000,
                      "startPoint": {"lng": 106.15, "lat": 38.49},
                      "lastPoint": {"lng": 106.26, "lat": 38.48}}

    async def test_cache_upgrade_latest_sensor_attributes_and_refresh(self):
        await self.coordinator._update_recent_trips([self.track])
        self.coordinator._data_track_info = {"data": {"items": [self.track]}}
        attrs = self.coordinator.track_attributes()
        self.assertEqual(attrs["start_address"], "体育场")
        self.assertEqual(attrs["end_address"], "北安小区")
        self.assertEqual(self.coordinator.get_track_data("end_address"), "北安小区")
        self.assertEqual(attrs["recent_trips"][0]["start_address"], "体育场")
        await self.coordinator._update_recent_trips([self.track])
        self.assertEqual(self.coordinator.api.reverse_geocode.call_count, 2)
        payload = self.coordinator._trip_store.async_delay_save.call_args.args[0]()
        self.assertEqual(payload["trips"][0]["end_address"], "北安小区")
        self.assertEqual(len(payload["addresses"]), 2)

    async def test_history_websocket_includes_endpoint_addresses(self):
        self.coordinator._ensure_session = AsyncMock()
        self.coordinator.api.get_track_page = Mock(return_value={"data": {"items": [self.track]}})
        entry = SimpleNamespace(domain="niu", runtime_data=SimpleNamespace(coordinator=self.coordinator))
        self.hass.config_entries = SimpleNamespace(async_get_entry=lambda value: entry)
        connection = SimpleNamespace(send_result=Mock(), send_error=Mock())
        await track_module.ws_tracks(self.hass, connection, {
            "id": 1, "entry_id": "entry", "index": "2", "page_size": 10,
        })
        connection.send_error.assert_not_called()
        result = connection.send_result.call_args.args[1][0]
        self.assertEqual((result["start_address"], result["end_address"]), ("体育场", "北安小区"))

    async def test_cached_detail_returns_addresses_alongside_points(self):
        await self.coordinator._update_recent_trips([self.track])
        entry = SimpleNamespace(domain="niu", runtime_data=SimpleNamespace(coordinator=self.coordinator))
        self.hass.config_entries = SimpleNamespace(async_get_entry=lambda value: entry)
        connection = SimpleNamespace(send_result=Mock(), send_error=Mock())
        await track_module.ws_track_detail(self.hass, connection, {
            "id": 2, "entry_id": "entry", "track_id": "trip-1", "date": "20261210", "track_category": 3,
        })
        connection.send_error.assert_not_called()
        self.assertEqual(connection.send_result.call_args.args[1], {
            "points": [], "count": 0, "start_address": "体育场", "end_address": "北安小区",
        })


if __name__ == "__main__":
    unittest.main()
