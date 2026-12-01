import json
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs, urlparse

import main


class FakeResponse:
    def __init__(self, value):
        self.body = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.body


class WeatherToolTests(unittest.TestCase):
    def test_get_weather_uses_geocoded_location_and_returns_current_conditions(self):
        geocoding = {
            "results": [
                {
                    "name": "Tokyo",
                    "admin1": "Tokyo",
                    "country": "Japan",
                    "latitude": 35.68,
                    "longitude": 139.69,
                    "timezone": "Asia/Tokyo",
                }
            ]
        }
        forecast = {
            "current": {
                "time": "2026-12-01T14:00",
                "temperature_2m": 14.2,
                "relative_humidity_2m": 55,
                "apparent_temperature": 13.1,
                "precipitation": 0.0,
                "weather_code": 1,
                "wind_speed_10m": 8.4,
            },
            "current_units": {
                "temperature_2m": "°C",
                "relative_humidity_2m": "%",
                "apparent_temperature": "°C",
                "precipitation": "mm",
                "wind_speed_10m": "km/h",
            },
        }
        with patch(
            "main.urllib.request.urlopen",
            side_effect=[FakeResponse(geocoding), FakeResponse(forecast)],
        ) as urlopen:
            result = main.get_weather("Tokyo")

        self.assertEqual(result["location"]["country"], "Japan")
        self.assertEqual(result["current"]["condition"], "Mainly clear")
        self.assertEqual(result["current"]["temperature"], {"value": 14.2, "unit": "°C"})
        forecast_request = urlopen.call_args_list[1].args[0]
        query = parse_qs(urlparse(forecast_request.full_url).query)
        self.assertEqual(query["latitude"], ["35.68"])
        self.assertEqual(query["longitude"], ["139.69"])

    def test_get_weather_returns_not_found_without_calling_forecast(self):
        with patch(
            "main.urllib.request.urlopen",
            return_value=FakeResponse({"results": []}),
        ) as urlopen:
            result = main.get_weather("No Such City")

        self.assertFalse(result["found"])
        self.assertEqual(urlopen.call_count, 1)

    def test_model_tool_call_is_executed_and_result_is_returned_to_model(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-weather-1",
                                "type": "function",
                                "function": {
                                    "name": "get_weather",
                                    "arguments": '{"city":"Tokyo"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        final_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Tokyo is 14.2 °C and mainly clear.",
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "weather assistant"}]
        weather_result = {
            "found": True,
            "current": {"temperature": {"value": 14.2, "unit": "°C"}},
        }

        with (
            patch(
                "main.lm_studio_request",
                side_effect=[tool_response, final_response],
            ) as lm_request,
            patch("main.get_weather", return_value=weather_result) as get_weather,
        ):
            answer = main.handle_user_message(messages, "Weather in Tokyo?", "test-model")

        self.assertEqual(answer, "Tokyo is 14.2 °C and mainly clear.")
        get_weather.assert_called_once_with("Tokyo")
        tool_message = messages[-2]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(tool_message["tool_call_id"], "call-weather-1")
        self.assertEqual(json.loads(tool_message["content"]), weather_result)
        self.assertIn("tools", lm_request.call_args_list[0].args[1])

    def test_failed_follow_up_request_does_not_leave_partial_turn_in_history(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-weather-1",
                                "function": {
                                    "name": "get_weather",
                                    "arguments": '{"city":"Tokyo"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "weather assistant"}]
        original_messages = list(messages)

        with (
            patch(
                "main.lm_studio_request",
                side_effect=[tool_response, urllib.error.URLError("offline")],
            ),
            patch("main.get_weather", return_value={"found": True}),
            self.assertRaises(urllib.error.URLError),
        ):
            main.handle_user_message(messages, "Weather in Tokyo?", "test-model")

        self.assertEqual(messages, original_messages)


if __name__ == "__main__":
    unittest.main()
