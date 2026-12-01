import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlsplit


BASE_DIR = Path(__file__).resolve().parent
with (BASE_DIR / "config" / "settings.json").open(
    "r", encoding="utf-8"
) as settings_file:
    CONFIG = json.load(settings_file)

LLM_CONFIG = CONFIG["llm"]
BASE_URL = LLM_CONFIG["base_url"].rstrip("/")
TEMPERATURE = LLM_CONFIG.get("temperature", 0.2)
REQUEST_TIMEOUT = LLM_CONFIG.get("timeout_seconds", 300)
SAP_API_TIMEOUT = 30
MAX_TOOL_ROUNDS = 5
SAP_FSM_CONFIG_PATH = BASE_DIR / "config" / "sap_fsm.local.json"

with (BASE_DIR / "agents" / "sap-fsm-agent.md").open(
    "r", encoding="utf-8"
) as instructions_file:
    AGENT_INSTRUCTIONS = instructions_file.read()

SAP_FSM_TOOL = {
    "type": "function",
    "function": {
        "name": "get_service_call",
        "description": (
            "Retrieve a SAP FSM service call and its sub-resources by its ID, "
            "code, or external ID."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "service_call_uid": {
                    "type": "string",
                    "description": (
                        "Service-call ID, code, or external ID. Prefix with "
                        "'code=' or 'externalId=' when looking up by those values."
                    ),
                }
            },
            "required": ["service_call_uid"],
            "additionalProperties": False,
        },
    },
}


def lm_studio_request(
    endpoint: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    url = f"{BASE_URL}{endpoint}"
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("LM Studio returned an unexpected JSON response.")
    return result


def get_model() -> str:
    configured_model = LLM_CONFIG.get("model", "auto")
    if configured_model != "auto":
        return configured_model

    result = lm_studio_request("/models")
    models = result.get("data")
    if not isinstance(models, list) or not models:
        raise RuntimeError("No models are available in LM Studio.")
    model_id = models[0].get("id") if isinstance(models[0], dict) else None
    if not isinstance(model_id, str) or not model_id:
        raise RuntimeError("LM Studio did not return a valid model ID.")
    return model_id


def load_sap_config() -> dict[str, Any]:
    if not SAP_FSM_CONFIG_PATH.exists():
        return {}
    with SAP_FSM_CONFIG_PATH.open("r", encoding="utf-8") as config_file:
        result = json.load(config_file)
    if not isinstance(result, dict):
        raise RuntimeError(f"{SAP_FSM_CONFIG_PATH.name} must contain a JSON object.")
    return result


def get_setting(env_name: str, config_key: str, default: str = "") -> str:
    env_value = os.environ.get(env_name, "").strip()
    if env_value:
        return env_value

    config_value = load_sap_config().get(config_key, default)
    if config_value is None:
        return default
    if not isinstance(config_value, str):
        raise RuntimeError(f"{config_key} in {SAP_FSM_CONFIG_PATH.name} must be a string.")
    return config_value.strip() or default


def required_setting(env_name: str, config_key: str) -> str:
    value = get_setting(env_name, config_key)
    if not value:
        raise RuntimeError(
            f"Set {env_name} or {config_key} in {SAP_FSM_CONFIG_PATH.name}."
        )
    return value


def get_cluster_host() -> str:
    cluster = get_setting("SAP_FSM_CLUSTER", "cluster", "de.fsm.cloud.sap")
    if "://" not in cluster:
        cluster = f"https://{cluster}"
    parsed = urlsplit(cluster)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError(
            "SAP_FSM_CLUSTER must be a cluster hostname or HTTPS origin, "
            "without a path."
        )
    return parsed.netloc


def get_access_token() -> str:
    cluster = get_cluster_host()
    client_id = required_setting("SAP_FSM_CLIENT_ID", "client_id")
    client_secret = required_setting("SAP_FSM_CLIENT_SECRET", "client_secret")
    credentials = base64.b64encode(
        f"{client_id}:{client_secret}".encode("utf-8")
    ).decode("ascii")
    request = urllib.request.Request(
        f"https://{cluster}/api/oauth2/v2/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(
            "ascii"
        ),
        headers={
            "Accept": "application/json",
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=SAP_API_TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("SAP FSM returned an unexpected token response.")
    access_token = result.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise RuntimeError("SAP FSM did not return an access token.")
    return access_token


def no_service_call_data(service_call_uid: str) -> dict[str, Any]:
    return {
        "found": False,
        "service_call_uid": service_call_uid,
        "message": f"No data found for service call {service_call_uid}.",
    }


def get_service_call(service_call_uid: str) -> dict[str, Any]:
    service_call_uid = service_call_uid.strip()
    if not service_call_uid:
        raise ValueError("A service-call ID, code, or external ID is required.")
    if len(service_call_uid) > 200:
        raise ValueError("The service-call identifier must be 200 characters or fewer.")

    cluster = get_cluster_host()
    api_base_url = get_setting(
        "SAP_FSM_API_BASE_URL", "api_base_url"
    )
    if not api_base_url:
        api_base_url = f"https://{cluster}"
    if not api_base_url.startswith(("https://", "http://")):
        raise RuntimeError("SAP_FSM_API_BASE_URL must be an HTTP(S) URL.")

    account_id = required_setting("SAP_FSM_ACCOUNT_ID", "account_id")
    company_id = required_setting("SAP_FSM_COMPANY_ID", "company_id")
    client_app_id = required_setting("SAP_FSM_APP_ID", "app_id")
    client_app_version = required_setting("SAP_FSM_APP_VERSION", "app_version")
    if not account_id.isdecimal() or not company_id.isdecimal():
        raise RuntimeError("SAP_FSM_ACCOUNT_ID and SAP_FSM_COMPANY_ID must be integers.")

    token = get_access_token()
    encoded_uid = quote(service_call_uid, safe="=._~-")
    endpoint = (
        "/service-management/api/v2/composite-tree/service-calls/"
        f"{encoded_uid}"
    )
    url = urljoin(api_base_url.rstrip("/") + "/", endpoint)
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "X-Account-ID": account_id,
            "X-Company-ID": company_id,
            "X-Client-ID": client_app_id,
            "X-Client-Version": client_app_version,
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=SAP_API_TIMEOUT) as response:
            status = getattr(response, "status", 200)
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return no_service_call_data(service_call_uid)
        raise

    if status == 204 or not body.strip():
        return no_service_call_data(service_call_uid)
    result = json.loads(body)
    if not result:
        return no_service_call_data(service_call_uid)
    if isinstance(result, dict):
        for key in ("data", "result", "serviceCall"):
            if key in result and not result[key]:
                return no_service_call_data(service_call_uid)
    if not isinstance(result, dict):
        raise RuntimeError("SAP FSM returned an unexpected service-call response.")
    return result


def execute_tool(name: str, arguments_json: str) -> dict[str, Any]:
    if name != "get_service_call":
        return {"error": f"Unknown tool: {name}"}
    try:
        arguments = json.loads(arguments_json)
    except json.JSONDecodeError as error:
        return {"error": f"Tool arguments were not valid JSON: {error}"}
    if not isinstance(arguments, dict):
        return {"error": "Tool arguments must be a JSON object."}

    service_call_uid = arguments.get("service_call_uid")
    if not isinstance(service_call_uid, str) or not service_call_uid.strip():
        return {"error": "The service_call_uid argument must be a non-empty string."}
    try:
        return get_service_call(service_call_uid)
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
        ValueError,
    ) as error:
        return {"error": f"Could not retrieve SAP service call: {error}"}


def handle_user_message(
    messages: list[dict[str, Any]], user_text: str, model: str
) -> str:
    history_length = len(messages)
    try:
        return _handle_user_message(messages, user_text, model)
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
    ):
        del messages[history_length:]
        raise


def _handle_user_message(
    messages: list[dict[str, Any]], user_text: str, model: str
) -> str:
    messages.append({"role": "user", "content": user_text})

    for _ in range(MAX_TOOL_ROUNDS):
        result = lm_studio_request(
            "/chat/completions",
            {
                "model": model,
                "messages": messages,
                "temperature": TEMPERATURE,
                "tools": [SAP_FSM_TOOL],
                "tool_choice": "auto",
            },
        )
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("LM Studio returned no chat completion choices.")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise RuntimeError("LM Studio returned an invalid chat completion choice.")
        assistant_message = choice.get("message")
        if not isinstance(assistant_message, dict):
            raise RuntimeError("LM Studio returned an invalid assistant message.")

        tool_calls = assistant_message.get("tool_calls") or []
        if not isinstance(tool_calls, list):
            raise RuntimeError("LM Studio returned invalid tool calls.")
        if not tool_calls:
            answer = assistant_message.get("content")
            answer = answer if isinstance(answer, str) else ""
            messages.append({"role": "assistant", "content": answer})
            return answer

        messages.append(assistant_message)
        no_data_message = None
        for tool_call in tool_calls:
            if not isinstance(tool_call, dict):
                raise RuntimeError("LM Studio returned a malformed tool call.")
            function = tool_call.get("function")
            if not isinstance(function, dict):
                raise RuntimeError("LM Studio returned a malformed tool function.")
            call_id = tool_call.get("id")
            name = function.get("name")
            arguments_json = function.get("arguments")
            if not isinstance(call_id, str) or not isinstance(name, str):
                raise RuntimeError("LM Studio returned an incomplete tool call.")
            if not isinstance(arguments_json, str):
                raise RuntimeError("LM Studio returned invalid tool arguments.")

            tool_result = execute_tool(name, arguments_json)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": name,
                    "content": json.dumps(tool_result, ensure_ascii=False),
                }
            )
            if tool_result.get("found") is False:
                message = tool_result.get("message")
                no_data_message = (
                    message if isinstance(message, str) else "No data found."
                )

        if no_data_message is not None:
            messages.append({"role": "assistant", "content": no_data_message})
            return no_data_message

    raise RuntimeError("The model exceeded the maximum number of tool-call rounds.")


def main() -> int:
    try:
        model = get_model()
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        RuntimeError,
    ) as error:
        print(f"Could not connect to LM Studio: {error}")
        print("Check that LM Studio is running and its local server is started.")
        return 1

    print(f"SAP FSM Service Call Agent ({model})")
    print("Ask about a service call by ID, code, or external ID; type 'exit' to quit.\n")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": AGENT_INSTRUCTIONS}
    ]

    while True:
        try:
            user_text = input("You: ").strip()
        except EOFError:
            print()
            return 0
        if user_text.lower() in {"exit", "quit"}:
            return 0
        if not user_text:
            continue

        try:
            answer = handle_user_message(messages, user_text, model)
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            RuntimeError,
        ) as error:
            print(f"\nError: {error}\n")
            continue
        print(f"\nAgent: {answer}\n")


if __name__ == "__main__":
    raise SystemExit(main())
