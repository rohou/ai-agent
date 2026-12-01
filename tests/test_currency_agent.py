import json
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs, urlparse

import currency_agent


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


class CurrencyToolTests(unittest.TestCase):
    def test_convert_currency_uses_frankfurter_rate(self):
        response = {
            "amount": 1,
            "base": "USD",
            "date": "2026-12-01",
            "rates": {"EUR": 0.92},
        }
        with patch(
            "currency_agent.urllib.request.urlopen",
            return_value=FakeResponse(response),
        ) as urlopen:
            result = currency_agent.convert_currency(100, "usd", "eur")

        self.assertEqual(result["converted_amount"], 92)
        self.assertEqual(result["date"], "2026-12-01")
        query = parse_qs(urlparse(urlopen.call_args.args[0].full_url).query)
        self.assertEqual(query, {"base": ["USD"], "symbols": ["EUR"]})

    def test_same_currency_does_not_make_an_api_request(self):
        with patch("currency_agent.urllib.request.urlopen") as urlopen:
            result = currency_agent.convert_currency(25, "usd", "USD")

        self.assertEqual(result["converted_amount"], 25)
        self.assertIsNone(result["date"])
        urlopen.assert_not_called()

    def test_invalid_amount_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            currency_agent.convert_currency(0, "USD", "EUR")

    def test_model_tool_call_is_executed_and_result_is_returned_to_model(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-currency-1",
                                "type": "function",
                                "function": {
                                    "name": "convert_currency",
                                    "arguments": (
                                        '{"amount":100,"from_currency":"USD",'
                                        '"to_currency":"EUR"}'
                                    ),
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
                        "content": "100 USD is 92 EUR at the latest rate.",
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "currency assistant"}]
        conversion = {
            "amount": 100,
            "from_currency": "USD",
            "to_currency": "EUR",
            "rate": 0.92,
            "converted_amount": 92,
            "date": "2026-12-01",
        }

        with (
            patch(
                "currency_agent.lm_studio_request",
                side_effect=[tool_response, final_response],
            ) as lm_request,
            patch(
                "currency_agent.convert_currency", return_value=conversion
            ) as convert,
        ):
            answer = currency_agent.handle_user_message(
                messages, "Convert 100 USD to EUR", "test-model"
            )

        self.assertEqual(answer, "100 USD is 92 EUR at the latest rate.")
        convert.assert_called_once_with(100, "USD", "EUR")
        tool_message = messages[-2]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(tool_message["tool_call_id"], "call-currency-1")
        self.assertEqual(json.loads(tool_message["content"]), conversion)
        self.assertIn("tools", lm_request.call_args_list[0].args[1])

    def test_failed_follow_up_request_rolls_back_conversation_turn(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-currency-1",
                                "function": {
                                    "name": "convert_currency",
                                    "arguments": (
                                        '{"amount":100,"from_currency":"USD",'
                                        '"to_currency":"EUR"}'
                                    ),
                                },
                            }
                        ],
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "currency assistant"}]
        original_messages = list(messages)

        with (
            patch(
                "currency_agent.lm_studio_request",
                side_effect=[tool_response, urllib.error.URLError("offline")],
            ),
            patch(
                "currency_agent.convert_currency",
                return_value={"converted_amount": 92},
            ),
            self.assertRaises(urllib.error.URLError),
        ):
            currency_agent.handle_user_message(
                messages, "Convert 100 USD to EUR", "test-model"
            )

        self.assertEqual(messages, original_messages)


if __name__ == "__main__":
    unittest.main()
