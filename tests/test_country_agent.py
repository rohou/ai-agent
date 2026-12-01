import json
import unittest
from unittest.mock import patch
import urllib.error

import country_agent


class FakeResponse:
    def __init__(self, value):
        self.body = json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        del exc_type, exc_value, traceback
        return False

    def read(self):
        return self.body


class CountryToolTests(unittest.TestCase):
    def test_country_lookup_returns_requested_details(self):
        response = {
            "total": 1,
            "data": {"JP": {"country": "Japan", "region": "Asia"}},
        }
        with patch(
            "country_agent.urllib.request.urlopen",
            return_value=FakeResponse(response),
        ) as urlopen:
            result = country_agent.get_country_info("Japan")

        self.assertEqual(result["country"], "Japan")
        self.assertEqual(result["iso2"], "JP")
        self.assertEqual(result["region"], "Asia")
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.first.org/data/v1/countries?limit=300")
        self.assertEqual(request.get_header("Accept"), "application/json")

    def test_country_lookup_reports_unknown_country(self):
        response = {"total": 1, "data": {"JP": {"country": "Japan", "region": "Asia"}}}
        with patch(
            "country_agent.urllib.request.urlopen",
            return_value=FakeResponse(response),
        ):
            result = country_agent.get_country_info("Atlantis")

        self.assertFalse(result["found"])

    def test_empty_country_name_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "required"):
            country_agent.get_country_info(" ")

    def test_model_tool_call_is_executed_and_result_is_returned_to_model(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-country-1",
                                "type": "function",
                                "function": {
                                    "name": "get_country_info",
                                    "arguments": '{"country":"Japan"}',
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
                        "content": "Japan's capital is Tokyo.",
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "country assistant"}]
        country_info = {
            "found": True,
            "name": "Japan",
            "capital": ["Tokyo"],
            "source": "REST Countries",
        }

        with (
            patch(
                "country_agent.lm_studio_request",
                side_effect=[tool_response, final_response],
            ) as lm_request,
            patch(
                "country_agent.get_country_info", return_value=country_info
            ) as get_country_info,
        ):
            answer = country_agent.handle_user_message(
                messages, "Tell me about Japan", "test-model"
            )

        self.assertEqual(answer, "Japan's capital is Tokyo.")
        get_country_info.assert_called_once_with("Japan")
        tool_message = messages[-2]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(tool_message["tool_call_id"], "call-country-1")
        self.assertEqual(json.loads(tool_message["content"]), country_info)
        self.assertIn("tools", lm_request.call_args_list[0].args[1])

    def test_failed_follow_up_request_rolls_back_conversation_turn(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-country-1",
                                "function": {
                                    "name": "get_country_info",
                                    "arguments": '{"country":"Japan"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "country assistant"}]
        original_messages = list(messages)

        with (
            patch(
                "country_agent.lm_studio_request",
                side_effect=[tool_response, urllib.error.URLError("offline")],
            ),
            patch(
                "country_agent.get_country_info",
                return_value={"found": True, "name": "Japan"},
            ),
            self.assertRaises(urllib.error.URLError),
        ):
            country_agent.handle_user_message(
                messages, "Tell me about Japan", "test-model"
            )

        self.assertEqual(messages, original_messages)


if __name__ == "__main__":
    unittest.main()
