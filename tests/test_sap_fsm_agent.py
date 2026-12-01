import base64
import json
import os
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs

import sap_fsm_agent


class FakeResponse:
    def __init__(self, value=None, status=200, body=None):
        self.body = json.dumps(value).encode("utf-8") if body is None else body
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        del exc_type, exc_value, traceback
        return False

    def read(self):
        return self.body


class SapFsmAgentTests(unittest.TestCase):
    def test_oauth_client_credentials_request_uses_basic_auth(self):
        token = {"access_token": "test-token", "token_type": "bearer"}
        with (
            patch.dict(
                os.environ,
                {
                    "SAP_FSM_CLIENT_ID": "client-id",
                    "SAP_FSM_CLIENT_SECRET": "client-secret",
                    "SAP_FSM_CLUSTER": "https://eu.fsm.cloud.sap",
                },
                clear=True,
            ),
            patch(
                "sap_fsm_agent.urllib.request.urlopen",
                return_value=FakeResponse(token),
            ) as urlopen,
        ):
            result = sap_fsm_agent.get_access_token()

        request = urlopen.call_args.args[0]
        expected = base64.b64encode(b"client-id:client-secret").decode("ascii")
        self.assertEqual(result, "test-token")
        self.assertEqual(
            request.full_url, "https://eu.fsm.cloud.sap/api/oauth2/v2/token"
        )
        self.assertEqual(request.get_header("Authorization"), f"Basic {expected}")
        self.assertEqual(
            parse_qs(request.data.decode("ascii")),
            {"grant_type": ["client_credentials"]},
        )

    def test_service_call_lookup_uses_local_config_and_required_headers(self):
        response = {"id": "123", "code": "SC-100", "subject": "Pump inspection"}
        config = {
            "account_id": "42",
            "company_id": "17",
            "app_id": "test-app",
            "app_version": "1.0",
            "api_base_url": "https://fsm.example.test/service-management",
        }
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("sap_fsm_agent.load_sap_config", return_value=config),
            patch("sap_fsm_agent.get_access_token", return_value="test-token"),
            patch(
                "sap_fsm_agent.urllib.request.urlopen",
                return_value=FakeResponse(response),
            ) as urlopen,
        ):
            result = sap_fsm_agent.get_service_call("code=SC-100")

        request = urlopen.call_args.args[0]
        self.assertEqual(result["subject"], "Pump inspection")
        self.assertEqual(
            request.full_url,
            "https://fsm.example.test/service-management/api/v2/"
            "composite-tree/service-calls/code=SC-100",
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(request.get_header("X-account-id"), "42")
        self.assertEqual(request.get_header("X-company-id"), "17")
        self.assertEqual(request.get_header("X-client-id"), "test-app")
        self.assertEqual(request.get_header("X-client-version"), "1.0")
        self.assertEqual(request.get_method(), "GET")

    def test_environment_value_overrides_local_config(self):
        with (
            patch.dict(os.environ, {"SAP_FSM_CLUSTER": "eu.fsm.cloud.sap"}),
            patch(
                "sap_fsm_agent.load_sap_config",
                return_value={"cluster": "de.fsm.cloud.sap"},
            ),
        ):
            cluster = sap_fsm_agent.get_setting(
                "SAP_FSM_CLUSTER", "cluster", "default.example"
            )

        self.assertEqual(cluster, "eu.fsm.cloud.sap")

    def test_blank_api_base_url_defaults_to_cluster_host(self):
        response = {"id": "123", "code": "SC-100"}
        config = {
            "cluster": "https://de.fsm.cloud.sap",
            "account_id": "42",
            "company_id": "17",
            "app_id": "test-app",
            "app_version": "1.0",
            "api_base_url": "",
        }
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("sap_fsm_agent.load_sap_config", return_value=config),
            patch("sap_fsm_agent.get_access_token", return_value="test-token"),
            patch(
                "sap_fsm_agent.urllib.request.urlopen",
                return_value=FakeResponse(response),
            ) as urlopen,
        ):
            sap_fsm_agent.get_service_call("123")

        request = urlopen.call_args.args[0]
        self.assertTrue(
            request.full_url.startswith(
                "https://de.fsm.cloud.sap/service-management/api/v2/"
            )
        )

    def test_missing_credentials_fail_before_network_request(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("sap_fsm_agent.load_sap_config", return_value={}),
            patch("sap_fsm_agent.urllib.request.urlopen") as urlopen,
            self.assertRaisesRegex(RuntimeError, "client_id"),
        ):
            sap_fsm_agent.get_access_token()
        urlopen.assert_not_called()

    def test_oauth_credentials_can_be_loaded_from_local_config(self):
        token = {"access_token": "test-token"}
        with (
            patch.dict(os.environ, {}, clear=True),
            patch(
                "sap_fsm_agent.load_sap_config",
                return_value={
                    "client_id": "file-client",
                    "client_secret": "file-secret",
                    "cluster": "de.fsm.cloud.sap",
                },
            ),
            patch(
                "sap_fsm_agent.urllib.request.urlopen",
                return_value=FakeResponse(token),
            ) as urlopen,
        ):
            result = sap_fsm_agent.get_access_token()

        request = urlopen.call_args.args[0]
        encoded = base64.b64encode(b"file-client:file-secret").decode("ascii")
        self.assertEqual(result, "test-token")
        self.assertEqual(request.get_header("Authorization"), f"Basic {encoded}")

    def test_empty_service_call_identifier_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "required"):
            sap_fsm_agent.get_service_call(" ")

    def test_empty_api_response_returns_no_data_found(self):
        with (
            patch.dict(
                os.environ,
                {
                    "SAP_FSM_ACCOUNT_ID": "42",
                    "SAP_FSM_COMPANY_ID": "17",
                    "SAP_FSM_APP_ID": "test-app",
                    "SAP_FSM_APP_VERSION": "1.0",
                },
                clear=True,
            ),
            patch("sap_fsm_agent.get_access_token", return_value="test-token"),
            patch(
                "sap_fsm_agent.urllib.request.urlopen",
                return_value=FakeResponse(status=204, body=b""),
            ),
        ):
            result = sap_fsm_agent.get_service_call("code=SC-100")

        self.assertFalse(result["found"])
        self.assertEqual(
            result["message"], "No data found for service call code=SC-100."
        )

    def test_service_call_not_found_http_status_returns_no_data(self):
        not_found = urllib.error.HTTPError(
            "https://fsm.example.test/service-call",
            404,
            "Not Found",
            {},
            None,
        )
        with (
            patch.dict(
                os.environ,
                {
                    "SAP_FSM_ACCOUNT_ID": "42",
                    "SAP_FSM_COMPANY_ID": "17",
                    "SAP_FSM_APP_ID": "test-app",
                    "SAP_FSM_APP_VERSION": "1.0",
                },
                clear=True,
            ),
            patch("sap_fsm_agent.get_access_token", return_value="test-token"),
            patch("sap_fsm_agent.urllib.request.urlopen", side_effect=not_found),
        ):
            result = sap_fsm_agent.get_service_call("80546632")

        self.assertFalse(result["found"])
        self.assertEqual(result["service_call_uid"], "80546632")

    def test_model_tool_call_is_executed_and_result_is_returned_to_model(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-service-1",
                                "type": "function",
                                "function": {
                                    "name": "get_service_call",
                                    "arguments": '{"service_call_uid":"code=SC-100"}',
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
                        "content": "Service call SC-100 is a pump inspection.",
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "read-only SAP assistant"}]
        service_call = {"code": "SC-100", "subject": "Pump inspection"}
        with (
            patch(
                "sap_fsm_agent.lm_studio_request",
                side_effect=[tool_response, final_response],
            ) as lm_request,
            patch(
                "sap_fsm_agent.get_service_call", return_value=service_call
            ) as get_service_call,
        ):
            answer = sap_fsm_agent.handle_user_message(
                messages, "Retrieve service call SC-100", "test-model"
            )

        self.assertEqual(answer, "Service call SC-100 is a pump inspection.")
        get_service_call.assert_called_once_with("code=SC-100")
        tool_message = messages[-2]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(tool_message["tool_call_id"], "call-service-1")
        self.assertEqual(json.loads(tool_message["content"]), service_call)
        self.assertIn("tools", lm_request.call_args_list[0].args[1])

    def test_agent_displays_no_data_without_follow_up_model_guess(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-service-empty",
                                "function": {
                                    "name": "get_service_call",
                                    "arguments": '{"service_call_uid":"80546632"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        no_data = {
            "found": False,
            "service_call_uid": "80546632",
            "message": "No data found for service call 80546632.",
        }
        messages = [{"role": "system", "content": "read-only SAP assistant"}]
        with (
            patch(
                "sap_fsm_agent.lm_studio_request",
                return_value=tool_response,
            ) as lm_request,
            patch("sap_fsm_agent.get_service_call", return_value=no_data),
        ):
            answer = sap_fsm_agent.handle_user_message(
                messages, "Look up service call 80546632", "test-model"
            )

        self.assertEqual(answer, no_data["message"])
        self.assertEqual(lm_request.call_count, 1)

    def test_failed_follow_up_request_rolls_back_conversation_turn(self):
        tool_response = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-service-1",
                                "function": {
                                    "name": "get_service_call",
                                    "arguments": '{"service_call_uid":"code=SC-100"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        messages = [{"role": "system", "content": "read-only SAP assistant"}]
        original_messages = list(messages)
        with (
            patch(
                "sap_fsm_agent.lm_studio_request",
                side_effect=[tool_response, urllib.error.URLError("offline")],
            ),
            patch(
                "sap_fsm_agent.get_service_call",
                return_value={"code": "SC-100"},
            ),
            self.assertRaises(urllib.error.URLError),
        ):
            sap_fsm_agent.handle_user_message(
                messages, "Retrieve service call SC-100", "test-model"
            )

        self.assertEqual(messages, original_messages)


if __name__ == "__main__":
    unittest.main()
